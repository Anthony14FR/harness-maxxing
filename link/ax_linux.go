//go:build linux

package main

// Linux element tree: the AT-SPI2 tree (atspi_linux.go) of the app of the active window (or of a named app, in front
// or not), in the same form as the Mac's (ax_darwin.go, tree.go), so that Claude acts on an element (ui_tree,
// tap_element, set_text) instead of guessing pixels. The tree is read level by level with every call of a level sent
// at once (one round trip per level, not per element), each level with its own timeout: a frozen app never blocks.

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"

	"github.com/godbus/dbus/v5"
)

const atWalkBudget = 2500 * time.Millisecond

// atNode is one element of the latest tree.
type atNode struct {
	ref    atspiRef
	pid    int32
	role   uint32
	center treeRect // X, Y: the middle, root-window pixels, when the tree was read (fresh() reads it again)
	bg     bool     // of an app not in front: never a real click, never real keys
	edit   bool     // a text field (set_text refuses anything else)
	k      float64  // the app's scale when the tree was read (logical -> root-window pixels)
}

// fresh reads the element again just before a real click or keys: its app still in front, the element still shown
// with a frame (a step before may have opened a dialog or moved the window); its middle now, and whether it has the
// keyboard focus.
func (n atNode) fresh(b *x11Backend, c *dbus.Conn) (x, y float64, focused bool, err error) {
	if frontAppPID() != n.pid {
		return 0, 0, false, badRequest(treeNotFront)
	}
	infos, _ := atRead(c, []atspiRef{n.ref}, n.k)
	if len(infos) == 0 || !infos[0].HasFrame || !stateOn(infos[0].States, stShowing) {
		return 0, 0, false, badRequest(treeOffNow)
	}
	f := infos[0].Frame
	if scr, ok := screenRect(b); ok {
		if g := f.intersect(scr); g.W > 0 {
			f = g
		}
	}
	if f.W < 1 || f.H < 1 {
		return 0, 0, false, badRequest(treeOffNow)
	}
	return f.X + f.W/2, f.Y + f.H/2, stateOn(infos[0].States, stFocused), nil
}

var atTree struct {
	mu    sync.Mutex
	gen   int
	nodes map[string]atNode
}

var (
	atLastMu sync.Mutex
	atLast   = map[int32]atspiRef{} // per app: the field Claude used last (background typing goes there)
)

func atUsedField(n atNode) {
	atLastMu.Lock()
	defer atLastMu.Unlock()
	atLast[n.pid] = n.ref
}

func atLastField(pid int32) (atspiRef, bool) {
	atLastMu.Lock()
	defer atLastMu.Unlock()
	r, ok := atLast[pid]
	return r, ok
}

func atGet(id string) (atNode, bool) {
	atTree.mu.Lock()
	defer atTree.mu.Unlock()
	n, ok := atTree.nodes[id]
	return n, ok
}

// Tree is the elements of the active window's app (its focused window and open menus), frames in the space sw x sh
// of the latest screenshot.
func (b *x11Backend) Tree(sw, sh float64) ([]map[string]any, error) {
	pid := frontAppPID()
	if pid == 0 {
		return nil, &opError{"failed", "no active window"}
	}
	return b.treeOfPID(pid, false, sw, sh, treeRead{})
}

// TreeOf is the elements of a named app's window, in front or not (background target, private mode): read without
// bringing it forward.
func (b *x11Backend) TreeOf(name string, sw, sh float64) ([]map[string]any, error) {
	return b.treeOfName(name, sw, sh, treeRead{})
}

// TreeSample is TreeOf for settle: the elements are not kept (the ids of the latest ui_tree stay valid).
func (b *x11Backend) TreeSample(name string, budget time.Duration) ([]map[string]any, error) {
	return b.treeOfName(name, 1000, 1000, treeRead{sample: true, budget: budget})
}

func (b *x11Backend) treeOfName(name string, sw, sh float64, o treeRead) ([]map[string]any, error) {
	pid := appPID(name)
	if pid == 0 {
		return nil, &opError{"not_found", fmt.Sprintf("%q is not running (open it first)", name)}
	}
	return b.treeOfPID(pid, pid != frontAppPID(), sw, sh, o)
}

// atRaw is one element read, with what the walk decided.
type atRaw struct {
	ref      atspiRef
	inf      treeInfo
	clip     treeRect // the visible part of its parents (its click goes to the middle of what is visible)
	node     map[string]any
	act      bool
	kids     []int
	tabsSkip bool // a tab left out of a bar of many tabs (summed up)
}

func (b *x11Backend) treeOfPID(pid int32, bg bool, sw, sh float64, o treeRead) ([]map[string]any, error) {
	c, err := a11yBus()
	if err != nil {
		return nil, &opError{"unsupported", "the element tree needs the accessibility bus (at-spi2-core): " + err.Error()}
	}
	app := atspiAppOf(c, pid)
	if app.null() {
		return nil, &opError{"failed", "this app does not answer the accessibility API (GTK, Qt, Firefox, Chromium and " +
			"LibreOffice do; an app opened before accessibility was turned on may need a restart): use screenshot"}
	}
	scr, ok := screenRect(b)
	if !ok {
		return nil, &opError{"no_display", "no screen"}
	}
	if sw <= 0 || sh <= 0 {
		sw, sh = scr.W, scr.H
	}
	deadline := time.Now().Add(o.walk(atWalkBudget))
	roots, err := atRoots(c, app)
	if err != nil {
		return nil, err
	}
	k := atScale(c, roots[0], pid)
	var all []atRaw
	type item struct {
		ref   atspiRef
		clip  treeRect
		depth int
		tabs  bool // a child of a tab bar of many tabs
		up    int  // index of the parent in all (-1: a root)
	}
	level := make([]item, 0, len(roots))
	for _, r := range roots {
		level = append(level, item{r, scr, 0, false, -1})
	}
	var tabTitles []string
	var tabsFrame treeRect
	var rootIdx []int
	for len(level) > 0 && len(all) < treeMaxVisit && time.Now().Before(deadline) {
		if n := treeMaxVisit - len(all); len(level) > n {
			level = level[:n]
		}
		refs := make([]atspiRef, len(level))
		for i, it := range level {
			refs[i] = it.ref
		}
		infos, kids := atRead(c, refs, k)
		var next []item
		for i, it := range level {
			inf := infos[i]
			if inf.RoleName == "" && inf.Role == 0 && inf.States == 0 {
				continue // did not answer (gone, or the app froze)
			}
			raw := atRaw{ref: it.ref, inf: inf, clip: it.clip}
			idx := len(all)
			if it.tabs && inf.Role == rPageTab && !stateOn(inf.States, stSelected) {
				if inf.Name != "" {
					tabTitles = append(tabTitles, tabTitle(inf.Name))
				}
				if inf.HasFrame && tabsFrame.W == 0 {
					tabsFrame = inf.Frame
				}
				raw.tabsSkip = true
				all = append(all, raw)
				if it.up >= 0 {
					all[it.up].kids = append(all[it.up].kids, idx)
				}
				continue
			}
			node, act, clip, descend := treeKeep(inf, it.clip, scr, sw, sh)
			raw.node, raw.act = node, act
			all = append(all, raw)
			if it.up >= 0 {
				all[it.up].kids = append(all[it.up].kids, idx)
			} else {
				rootIdx = append(rootIdx, idx)
			}
			if descend && it.depth < treeMaxDepth {
				many := inf.Role == rPageTabList && len(kids[i]) > treeTabsShown
				for _, kr := range kids[i] {
					next = append(next, item{kr, clip, it.depth + 1, many, idx})
				}
			}
		}
		level = next
	}
	if len(rootIdx) > 0 && all[rootIdx[0]].inf.HasFrame {
		if err := treeOffScreen(all[rootIdx[0]].inf.Frame, scr); err != nil {
			return nil, err
		}
	}
	// document order: depth first from each root
	var out []treeCand
	var walk func(i int)
	walk = func(i int) {
		r := all[i]
		if r.node != nil {
			out = append(out, treeCand{Node: r.node, Act: r.act, Ref: i})
		}
		for _, k := range r.kids {
			walk(k)
		}
	}
	for _, i := range rootIdx {
		walk(i)
	}
	out = treeDedupe(out)
	if len(tabTitles) > 0 {
		out = append(out, treeTabsLine(tabTitles, tabsFrame, scr, sw, sh))
	}
	out = treeLimit(out, treeMaxOut)
	if o.sample { // a comparison only: the latest tree's ids stay valid
		list := make([]map[string]any, 0, len(out))
		for _, c := range out {
			list = append(list, c.Node)
		}
		return list, nil
	}
	atTree.mu.Lock()
	defer atTree.mu.Unlock()
	atTree.gen++
	nodes := map[string]atNode{}
	list := make([]map[string]any, 0, len(out))
	for n, c := range out {
		id := fmt.Sprintf("%d.%d", atTree.gen, n+1)
		c.Node["id"] = id
		if c.Ref >= 0 {
			r := all[c.Ref]
			edit, _ := c.Node["edit"].(bool)
			nodes[id] = atNode{r.ref, pid, r.inf.Role, treeCenter(r.inf.Frame, r.clip), bg, edit, k}
		}
		list = append(list, c.Node)
	}
	atTree.nodes = nodes
	return list, nil
}

// atRoots are the roots of an app's tree: its active window (else the first one shown), then its open menus and
// popups (separate windows in GTK).
func atRoots(c *dbus.Conn, app atspiRef) ([]atspiRef, error) {
	var wins []atspiRef
	if err := atspiCall(c, app, atspiAccessible+".GetChildren").Store(&wins); err != nil {
		return nil, &opError{"failed", "the app does not answer the accessibility API: " + err.Error()}
	}
	infos, _ := atReadBasic(c, wins)
	main := -1
	for i, inf := range infos {
		if stateOn(inf.States, stActive) && !stateOn(inf.States, stIconified) {
			main = i
			break
		}
	}
	if main < 0 {
		for i, inf := range infos {
			if stateOn(inf.States, stShowing) && !stateOn(inf.States, stIconified) &&
				(inf.Role == rFrame || inf.Role == rDialog || inf.Role == rWindow) {
				main = i
				break
			}
		}
	}
	if main < 0 {
		return nil, &opError{"failed", "the app shows no window (or does not answer the accessibility API)"}
	}
	roots := []atspiRef{wins[main]}
	for i, inf := range infos {
		if i != main && stateOn(inf.States, stShowing) && (inf.Role == rWindow || inf.Role == rPopupMenu || inf.Role == rMenu) {
			roots = append(roots, wins[i])
		}
	}
	return roots, nil
}

// atReadBasic reads role and state of each element (one round trip for all).
func atReadBasic(c *dbus.Conn, refs []atspiRef) ([]treeInfo, error) {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	roles := make([]*dbus.Call, len(refs))
	states := make([]*dbus.Call, len(refs))
	for i, r := range refs {
		o := c.Object(r.Bus, r.Path)
		roles[i] = o.GoWithContext(ctx, atspiAccessible+".GetRole", 0, nil)
		states[i] = o.GoWithContext(ctx, atspiAccessible+".GetState", 0, nil)
	}
	out := make([]treeInfo, len(refs))
	for i := range refs {
		<-roles[i].Done
		<-states[i].Done
		_ = roles[i].Store(&out[i].Role)
		var st []uint32
		if states[i].Store(&st) == nil {
			out[i].States = atspiStates(st)
		}
	}
	return out, nil
}

// atRead reads everything the tree needs about each element, every call sent at once: role, state, name and
// description, frame (screen pixels, times k), children; then the text of the nameless fields and labels and the
// placeholder of the fields.
func atRead(c *dbus.Conn, refs []atspiRef, k float64) ([]treeInfo, [][]atspiRef) {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	type calls struct{ role, rname, state, props, ext, kids *dbus.Call }
	cs := make([]calls, len(refs))
	for i, r := range refs {
		o := c.Object(r.Bus, r.Path)
		cs[i] = calls{
			role:  o.GoWithContext(ctx, atspiAccessible+".GetRole", 0, nil),
			rname: o.GoWithContext(ctx, atspiAccessible+".GetRoleName", 0, nil),
			state: o.GoWithContext(ctx, atspiAccessible+".GetState", 0, nil),
			props: o.GoWithContext(ctx, "org.freedesktop.DBus.Properties.GetAll", 0, nil, atspiAccessible),
			ext:   o.GoWithContext(ctx, atspiComponent+".GetExtents", 0, nil, uint32(0)), // 0: screen coordinates
			kids:  o.GoWithContext(ctx, atspiAccessible+".GetChildren", 0, nil),
		}
	}
	infos := make([]treeInfo, len(refs))
	kids := make([][]atspiRef, len(refs))
	for i := range refs {
		x := cs[i]
		for _, call := range []*dbus.Call{x.role, x.rname, x.state, x.props, x.ext, x.kids} {
			<-call.Done
		}
		inf := &infos[i]
		_ = x.role.Store(&inf.Role)
		_ = x.rname.Store(&inf.RoleName)
		var st []uint32
		if x.state.Store(&st) == nil {
			inf.States = atspiStates(st)
		}
		var props map[string]dbus.Variant
		if x.props.Store(&props) == nil {
			inf.Name, _ = props["Name"].Value().(string)
			inf.Desc, _ = props["Description"].Value().(string)
		}
		if e, ok := atExtents(x.ext); ok {
			inf.HasFrame = true
			inf.Frame = treeRect{e.X * k, e.Y * k, e.W * k, e.H * k}
		}
		var l []atspiRef
		if x.kids.Store(&l) == nil {
			for _, r := range l {
				if !r.null() {
					kids[i] = append(kids[i], r)
				}
			}
		}
		inf.Name, inf.Desc = strings.TrimSpace(inf.Name), strings.TrimSpace(inf.Desc)
	}
	// second round: the text of nameless fields and labels, the placeholder of fields
	type more struct {
		i          int
		text, attr *dbus.Call
	}
	var ms []more
	for i, inf := range infos {
		textual := treeEditRoles[inf.Role] || inf.Role == rLabel || inf.Role == rStatic || inf.Role == rParagraph ||
			inf.Role == rHeading || inf.Role == rTableCell || inf.Role == rLink || inf.Role == rListItem
		if !textual || !stateOn(inf.States, stShowing) || inf.Role == rPasswordText {
			continue
		}
		m := more{i: i}
		o := c.Object(refs[i].Bus, refs[i].Path)
		if inf.Name == "" {
			m.text = o.GoWithContext(ctx, atspiText+".GetText", 0, nil, int32(0), int32(301))
		}
		if treeEditRoles[inf.Role] {
			m.attr = o.GoWithContext(ctx, atspiAccessible+".GetAttributes", 0, nil)
		}
		if m.text != nil || m.attr != nil {
			ms = append(ms, m)
		}
	}
	for _, m := range ms {
		if m.text != nil {
			<-m.text.Done
			var s string
			if m.text.Store(&s) == nil {
				infos[m.i].Text = strings.ReplaceAll(s, "\ufffc", "") // embedded objects
			}
		}
		if m.attr != nil {
			<-m.attr.Done
			var a map[string]string
			if m.attr.Store(&a) == nil {
				infos[m.i].Placeholder = a["placeholder-text"]
			}
		}
	}
	return infos, kids
}

// atScale is the factor from the app's accessibility coordinates to X pixels: 1, unless the app reports its frames in
// scaled units (GDK_SCALE / QT_SCALE_FACTOR); measured on its window against the X window of the same process.
func atScale(c *dbus.Conn, win atspiRef, pid int32) float64 {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	e, ok := atExtents(c.Object(win.Bus, win.Path).CallWithContext(ctx, atspiComponent+".GetExtents", 0, uint32(0)))
	if !ok {
		return 1
	}
	xw, _ := xWindows()
	var wins []treeRect
	for _, w := range xw {
		if w.pid == pid {
			wins = append(wins, w.r)
		}
	}
	return treeScale(e, wins)
}

// atExtents reads the answer of Component.GetExtents: one (iiii) structure, x, y, width, height; false when the
// call failed or the element has no frame (empty, or far off: a hidden element).
func atExtents(call *dbus.Call) (treeRect, bool) {
	if call == nil || call.Err != nil || len(call.Body) != 1 {
		return treeRect{}, false
	}
	v, ok := call.Body[0].([]any)
	if !ok || len(v) != 4 {
		return treeRect{}, false
	}
	var e [4]int32
	for i := range e {
		if e[i], ok = v[i].(int32); !ok {
			return treeRect{}, false
		}
	}
	if e[2] <= 0 || e[3] <= 0 || e[0] <= -100000 {
		return treeRect{}, false
	}
	return treeRect{float64(e[0]), float64(e[1]), float64(e[2]), float64(e[3])}, true
}

// clickRoot is a real left click at a point of the root window: the pointer moves there.
func (b *x11Backend) clickRoot(x, y float64) error {
	b.mu.Lock()
	defer b.mu.Unlock()
	if err := b.fake(6 /* MotionNotify */, 0, int16(x), int16(y)); err != nil {
		return err
	}
	time.Sleep(30 * time.Millisecond)
	if err := b.fake(4 /* ButtonPress */, 1, 0, 0); err != nil {
		return err
	}
	time.Sleep(40 * time.Millisecond)
	return b.fake(5 /* ButtonRelease */, 1, 0, 0)
}

// atActed is what an element's action did.
type atActed int

const (
	atActNone   atActed = iota // it has none, or refused: not done (a real click may do it)
	atActDone                  // done
	atActUnsure                // no answer in time (a slow app, a modal dialog it opened): it may have run, never repeat it
)

// atActOutcome classifies the answer of Action.DoAction: an error answered by the app (no such action, refused) is
// "not done"; no answer at all (timeout, connection lost) is "unknown", since the app may have run it.
func atActOutcome(err error, ok bool) atActed {
	if err == nil {
		if ok {
			return atActDone
		}
		return atActNone
	}
	var de dbus.Error
	var dp *dbus.Error
	if errors.As(err, &de) || errors.As(err, &dp) {
		return atActNone
	}
	return atActUnsure
}

// errActUnsure: the action was sent but the app did not answer; pressing again could press twice (submit a form
// twice, toggle back).
var errActUnsure = &opError{"timeout", "the app did not answer in time: the element may have been pressed. Look " +
	"(screenshot or ui_tree) before pressing it again"}

// atDoAction runs the element's main action (click, press, activate, toggle, jump...).
func atDoAction(c *dbus.Conn, r atspiRef) atActed {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	o := c.Object(r.Bus, r.Path)
	var acts []struct{ Name, Desc, Keys string }
	if o.CallWithContext(ctx, atspiAction+".GetActions", 0).Store(&acts) != nil || len(acts) == 0 {
		var n int32
		if v, err := atspiGetProp(ctx, c, r, atspiAction, "NActions"); err != nil {
			return atActNone
		} else if n, _ = v.Value().(int32); n <= 0 {
			return atActNone
		}
		acts = []struct{ Name, Desc, Keys string }{{Name: "click"}}
	}
	pick := 0
	for _, want := range []string{"click", "press", "activate", "toggle", "jump", "open", "select"} {
		found := false
		for i, a := range acts {
			if strings.EqualFold(a.Name, want) {
				pick, found = i, true
				break
			}
		}
		if found {
			break
		}
	}
	var ok bool
	err := o.CallWithContext(ctx, atspiAction+".DoAction", 0, int32(pick)).Store(&ok)
	return atActOutcome(err, ok)
}

func atGrabFocus(c *dbus.Conn, r atspiRef) bool {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	var ok bool
	return c.Object(r.Bus, r.Path).CallWithContext(ctx, atspiComponent+".GrabFocus", 0).Store(&ok) == nil && ok
}

// TapNode presses an element: its action, else (no action, a menu opener, a field) a real click on its middle. For
// an app in the background, accessibility only: the pointer stays with the person.
func (b *x11Backend) TapNode(id string) error {
	n, ok := atGet(id)
	if !ok {
		return badRequest(treeGone)
	}
	c, err := a11yBus()
	if err != nil {
		return &opError{"unsupported", err.Error()}
	}
	if treeEditRoles[n.role] {
		atUsedField(n)
	}
	if n.bg {
		if treeEditRoles[n.role] && atGrabFocus(c, n.ref) {
			return nil
		}
		switch atDoAction(c, n.ref) {
		case atActDone:
			return nil
		case atActUnsure:
			return errActUnsure
		}
		return &opError{"failed", "this element cannot be pressed in the background: bring the app forward (open_app) and tap it again"}
	}
	if !treeMenuOpeners[n.role] && !treeEditRoles[n.role] {
		switch atDoAction(c, n.ref) {
		case atActDone:
			return nil
		case atActUnsure: // never a click on top of an action that may have run
			return errActUnsure
		}
	}
	x, y, _, err := n.fresh(b, c) // a real click: where the element is now, its app still in front
	if err != nil {
		return err
	}
	return b.clickRoot(x, y)
}

// SetText puts text into an editable element. In front: it is focused (else clicked), its content selected, then
// the text is typed with real keys, so that web pages see it like a person's typing. In the background: the content
// is replaced through accessibility (EditableText), no key reaches any app.
func (b *x11Backend) SetText(id, text string) error {
	n, ok := atGet(id)
	if !ok {
		return badRequest(treeGone)
	}
	if !n.edit {
		return badRequest(treeNotEdit)
	}
	c, err := a11yBus()
	if err != nil {
		return &opError{"unsupported", err.Error()}
	}
	atUsedField(n)
	if n.bg {
		if atSetContents(c, n.ref, text) {
			return nil
		}
		return &opError{"failed", "this field does not take text in the background: bring the app forward and set_text again"}
	}
	x, y, _, err := n.fresh(b, c) // its app still in front, the field still there: else the keys would land elsewhere
	if err != nil {
		return err
	}
	if !atGrabFocus(c, n.ref) {
		if err := b.clickRoot(x, y); err != nil {
			return err
		}
		time.Sleep(80 * time.Millisecond)
		if _, _, focused, err := n.fresh(b, c); err != nil || !focused { // the click reached something else
			return badRequest(treeNoFocus)
		}
	}
	time.Sleep(80 * time.Millisecond)
	if err := pressCombo(b, []string{"ctrl", "a"}); err != nil {
		return err
	}
	time.Sleep(40 * time.Millisecond)
	if text == "" {
		return pressCombo(b, []string{"backspace"})
	}
	return b.Text(text)
}

// atSetContents replaces the content of an editable element through accessibility.
func atSetContents(c *dbus.Conn, r atspiRef, text string) bool {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	o := c.Object(r.Bus, r.Path)
	return atReplace(atEditOps{
		setContents: func(s string) (ok bool, err error) {
			err = o.CallWithContext(ctx, atspiEditable+".SetTextContents", 0, s).Store(&ok)
			return
		},
		count: func() (int32, error) {
			v, err := atspiGetProp(ctx, c, r, atspiText, "CharacterCount")
			if err != nil {
				return 0, err
			}
			n, ok := v.Value().(int32)
			if !ok {
				return 0, errors.New("no character count")
			}
			return n, nil
		},
		del: func(start, end int32) (ok bool, err error) {
			err = o.CallWithContext(ctx, atspiEditable+".DeleteText", 0, start, end).Store(&ok)
			return
		},
		insert: func(pos int32, s string) (ok bool, err error) {
			err = o.CallWithContext(ctx, atspiEditable+".InsertText", 0, pos, s, atInsertLen(s)).Store(&ok)
			return
		},
	}, text)
}

// atEditOps are the EditableText / Text calls of one field (functions, so that atReplace is tested without a bus).
type atEditOps struct {
	setContents func(string) (bool, error)
	count       func() (int32, error)                // characters
	del         func(start, end int32) (bool, error) // character offsets
	insert      func(pos int32, s string) (bool, error)
}

// atReplace replaces a field's text: SetTextContents, else delete everything then insert. Each step must be
// confirmed (the count read, the deletion done and checked): a field that refuses the deletion would otherwise get
// the new text in front of the old one, and it is reported as a failure, never as done.
func atReplace(op atEditOps, text string) bool {
	if ok, err := op.setContents(text); err == nil && ok {
		return true
	}
	n, err := op.count()
	if err != nil || n < 0 {
		return false
	}
	if n > 0 {
		if ok, err := op.del(0, n); err != nil || !ok {
			return false
		}
		if left, err := op.count(); err != nil || left != 0 {
			return false
		}
	}
	if text == "" {
		return true
	}
	ok, err := op.insert(0, text)
	return err == nil && ok
}

// atInsertLen is the length argument of EditableText.InsertText: in bytes of the UTF-8 text (GTK and the AT-SPI
// bridge read it so; a count of characters cuts a text with accents or symbols short). Positions stay in characters.
func atInsertLen(s string) int32 { return int32(len(s)) }
