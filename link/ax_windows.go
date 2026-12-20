//go:build windows

package main

// Windows element tree: the UI Automation tree of the app in front (or of a named app, in front or not), in the same
// format as the Mac one (ax_darwin.go, uitree.go), so that Claude acts on an element (ui_tree, tap_element, set_text)
// instead of guessing pixels on a picture. The COM side is in uia_windows.go (its own thread, timeouts). Frames are in
// physical desktop pixels (the process is per-monitor DPI aware), mapped to the chosen screen and to the size of the
// latest screenshot.

import (
	"fmt"
	"strings"
	"sync"
	"time"
	"unsafe"
)

const (
	uiWalkBudget = 2500 * time.Millisecond
	uiTreeJob    = 12 * time.Second // a whole tree job, Chromium's first wake-up included
	uiActJob     = 6 * time.Second
)

// uiNodeRef is one element of the latest tree, kept (referenced) until the next tree.
type uiNodeRef struct {
	el     *comObj
	w      *uiaWorker // the worker whose thread made it (an abandoned worker's elements are never used again)
	role   string
	cx, cy float64 // centre, desktop pixels, when the tree was read (fresh() reads it again before a real click)
	bg     bool    // of an app not in front: never a real click, never real keys
	edit   bool    // a text field (set_text refuses anything else)
	pid    uint32  // the app whose window the tree was read from (a UWP app: its frame host)
}

// fresh is where the element is now (on the worker's thread), checked just before a real click or keys: its app
// still the one in front, the element still there with a frame (a step before may have opened a dialog or moved the
// window).
func (n uiNodeRef) fresh() (cx, cy float64, err error) {
	if _, fpid := frontWindow(); fpid != n.pid {
		return 0, 0, badRequest(treeNotFront)
	}
	var r winRect
	if failed(n.el.call(ueCurrentBoundingRect, uintptr(unsafe.Pointer(&r)))) || r.Right <= r.Left || r.Bottom <= r.Top {
		return 0, 0, badRequest(treeOffNow)
	}
	return float64(r.Left+r.Right) / 2, float64(r.Top+r.Bottom) / 2, nil
}

// hasFocus: the element says it has the keyboard focus now.
func (n uiNodeRef) hasFocus() bool {
	var v int32
	return !failed(n.el.call(ueCurrentHasKeyboardFocus, uintptr(unsafe.Pointer(&v)))) && v != 0
}

// uiTree: the latest tree (uistore.go); a late tree of an abandoned worker never replaces a newer worker's.
var uiTree = workerTree[*uiaWorker, uiNodeRef]{owner: func(n uiNodeRef) *uiaWorker { return n.w }}

var (
	chromiumAsked   = map[uint32]bool{}
	chromiumAskedMu sync.Mutex
)

// isChromiumPID: a Chromium browser or an Electron app, which builds its accessibility tree only once asked.
func isChromiumPID(pid uint32) bool {
	exe := strings.ToLower(processExe(pid))
	for _, k := range []string{"chrome", "msedge", "brave", "opera", "vivaldi", "chromium", "arc.exe", "comet"} {
		if strings.Contains(exe, k) {
			return true
		}
	}
	for _, w := range appWindows(pid) {
		for _, c := range childWindows(w.hwnd) {
			if strings.HasPrefix(className(c), "Chrome_") {
				return true
			}
		}
	}
	return false
}

// Tree is the elements of the window in front and of its open menus, frames in the space sw x sh of the latest
// screenshot.
func (b *winBackend) Tree(sw, sh float64) ([]map[string]any, error) {
	h, pid := frontWindow()
	if h == 0 || pid == 0 {
		return nil, &opError{"failed", "no window in front"}
	}
	return b.treeOf(pid, h, false, sw, sh, treeRead{})
}

// TreeOf is the elements of a named app's main window, in front or not (background target, private mode): read
// without bringing it forward.
func (b *winBackend) TreeOf(name string, sw, sh float64) ([]map[string]any, error) {
	return b.treeOfName(name, sw, sh, treeRead{})
}

// TreeSample is TreeOf for settle: the elements are not kept (the ids of the latest ui_tree stay valid).
func (b *winBackend) TreeSample(name string, budget time.Duration) ([]map[string]any, error) {
	return b.treeOfName(name, 1000, 1000, treeRead{sample: true, budget: budget})
}

func (b *winBackend) treeOfName(name string, sw, sh float64, o treeRead) ([]map[string]any, error) {
	pid := appPID(name)
	if pid == 0 {
		return nil, &opError{"not_found", fmt.Sprintf("%q is not running (open it first)", name)}
	}
	fh, fpid := frontWindow()
	if uint32(pid) == fpid && fh != 0 {
		return b.treeOf(fpid, fh, false, sw, sh, o)
	}
	w, ok := mainWindow(uint32(pid))
	if !ok {
		return nil, &opError{"not_found", fmt.Sprintf("%q shows no window (open it first)", name)}
	}
	return b.treeOf(uint32(pid), w.hwnd, true, sw, sh, o)
}

func (b *winBackend) treeOf(pid uint32, main uintptr, bg bool, sw, sh float64, o treeRead) ([]map[string]any, error) {
	scr, ok := screenSpaceWin(b)
	if !ok {
		return nil, &opError{"no_display", "no screen"}
	}
	if sw <= 0 || sh <= 0 {
		sw, sh = scr.W, scr.H
	}
	// a window entirely on another screen than the latest picture: say so, not an empty tree (a minimized one, at
	// -32000, is left to the tree)
	if wr, ok := windowFrame(main); ok && wr.X > -30000 {
		if err := treeOffScreen(treeRect(wr), treeRect(scr)); err != nil {
			return nil, err
		}
	}
	// the roots: the main window, then the windows of the same app in front of it (menus, drop-downs, dialogs)
	roots := []uintptr{main}
	for _, w := range topWindows() {
		if w.hwnd == main {
			break
		}
		if w.pid == pid && !w.overlay {
			roots = append(roots, w.hwnd)
		}
	}
	chromiumAskedMu.Lock()
	wake := !chromiumAsked[pid]
	chromiumAsked[pid] = true
	chromiumAskedMu.Unlock()
	wake = wake && isChromiumPID(pid)
	var list []map[string]any
	err := uiaRun(uiTreeJob, func(w *uiaWorker) error {
		if wake { // the first time: let Chromium / Electron build its tree (about 1 s)
			if el, err := w.fromHandle(main, false); err == nil {
				el.release()
				time.Sleep(1200 * time.Millisecond)
			}
		}
		var els []*comObj
		for _, h := range roots {
			if el, err := w.fromHandle(h, true); err == nil {
				els = append(els, el)
			}
		}
		if len(els) == 0 {
			return &opError{"failed", "the app in front does not answer UI Automation (an app running as administrator answers " +
				"only a Harness Link running as administrator): use screenshots"}
		}
		list = w.walk(els, scr, sw, sh, bg, pid, o)
		return nil
	})
	if err != nil {
		return nil, err
	}
	return list, nil
}

// walk reads the elements under the roots (released by it) and keeps the tree.
func (w *uiaWorker) walk(roots []*comObj, scr utRect, sw, sh float64, bg bool, pid uint32, o treeRead) []map[string]any {
	type item struct {
		el    *comObj
		depth int
		clip  utRect
		tabs  bool // a child of a tab bar of many tabs (a browser's): only the selected tab is listed
	}
	deadline := time.Now().Add(o.walk(uiWalkBudget))
	var stack []item
	for j := len(roots) - 1; j >= 0; j-- {
		stack = append(stack, item{roots[j], 0, scr, false})
	}
	var (
		out       []utCand
		els       []*comObj
		otherTabs []string
		tabsFrame utRect
		visited   int
	)
	for len(stack) > 0 {
		it := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		if visited >= utMaxVisit || time.Now().After(deadline) {
			it.el.release()
			continue
		}
		visited++
		inf := readInfoWin(it.el)
		role := utRoleOf(inf)
		// a tab not selected in a bar of many tabs: one summary line instead of the tab and its close button
		if it.tabs && role == "Tab" && inf.Selected == 0 {
			if t := utTabTitle(inf.Name); t != "" {
				otherTabs = append(otherTabs, t)
			}
			if tabsFrame.empty() && !inf.Rect.empty() {
				tabsFrame = inf.Rect
			}
			it.el.release()
			continue
		}
		c, ok, visible, childClip := utNode(inf, it.clip, scr, sw, sh)
		if ok {
			c.ref = len(els)
			els = append(els, it.el)
			out = append(out, c)
		}
		if (visible || inf.Rect.empty()) && it.depth < utMaxDepth && visited+len(stack) < utMaxVisit {
			kids := w.children(it.el, 2000, deadline)
			many := role == "TabGroup" && len(kids) > utTabsShown
			for j := len(kids) - 1; j >= 0; j-- {
				stack = append(stack, item{kids[j], it.depth + 1, childClip, many})
			}
		}
		if !ok {
			it.el.release()
		}
	}
	out, _ = utDedupe(out)
	if len(otherTabs) > 0 {
		out = append(out, utTabsLine(otherTabs, tabsFrame, scr, sw, sh, "ctrl+1..9"))
	}
	out, _ = utLimit(out, utMaxOut)
	if o.sample { // a comparison only: nothing kept, the latest tree's ids stay valid
		for _, el := range els {
			el.release()
		}
		return utNumber(out, 0)
	}
	gen := uiTree.next()
	nodes := map[string]uiNodeRef{}
	used := make([]bool, len(els))
	list := utNumber(out, gen)
	for _, c := range out {
		if c.ref >= 0 {
			used[c.ref] = true
			id, _ := c.node["id"].(string)
			role, _ := c.node["role"].(string)
			edit, _ := c.node["edit"].(bool)
			nodes[id] = uiNodeRef{el: els[c.ref], w: w, role: role, cx: c.cx, cy: c.cy, bg: bg, edit: edit, pid: pid}
		}
	}
	for i, el := range els {
		if !used[i] {
			el.release()
		}
	}
	if !uiTree.publish(w, w.dead.Load, nodes, func(n uiNodeRef) { n.el.release() }) {
		for _, n := range nodes { // abandoned while it read: its tree is dropped here, on its own thread
			n.el.release()
		}
		return nil
	}
	return list
}

// hrDone: the call worked, or timed out once the app had it (a dialog it opened answers late): done.
func hrDone(hr uintptr) bool { return hr == 0 || uint32(hr) == hrUIATimeout }

// pressPatterns presses an element through UI Automation (Invoke, Toggle, SelectionItem, ExpandCollapse, then the
// default action of the old accessibility API); false when none of them did it.
func pressPatterns(el *comObj) bool {
	try := func(id, slot int) bool {
		p := pattern(el, id)
		if p == nil {
			return false
		}
		defer p.release()
		return hrDone(p.call(slot))
	}
	if try(patInvoke, upInvoke) || try(patToggle, upToggle) || try(patSelectItem, upSelect) {
		return true
	}
	if p := pattern(el, patExpand); p != nil {
		var st int32
		slot := upExpand
		if !failed(p.call(upExpandState, uintptr(unsafe.Pointer(&st)))) && (st == 1 || st == 2) { // expanded, partially
			slot = upCollapse
		}
		ok := hrDone(p.call(slot))
		p.release()
		if ok {
			return true
		}
	}
	return try(patLegacy, upLegacyDoDefault)
}

// clickAt is a real left click at a point of the desktop: the pointer moves there.
func (b *winBackend) clickAt(gx, gy float64) error {
	l, i, ok := b.screen()
	if !ok {
		return &opError{"no_display", "no screen"}
	}
	if err := b.Move(int(gx)-l[i].X, int(gy)-l[i].Y); err != nil {
		return err
	}
	time.Sleep(30 * time.Millisecond)
	if err := b.Button("left", true, 1); err != nil {
		return err
	}
	time.Sleep(40 * time.Millisecond)
	return b.Button("left", false, 1)
}

// TapNode presses an element: its UI Automation pattern, else (none, or a control that opens a menu or takes the
// keyboard) a real click on its middle. An element of an app in the background: patterns only.
func (b *winBackend) TapNode(id string) error {
	var click bool
	var n uiNodeRef
	err := uiaRun(uiActJob, func(w *uiaWorker) error {
		var ok bool
		if n, ok = uiTree.get(w, id); !ok {
			return badRequest(utGoneInTree)
		}
		if n.bg { // the pointer stays with the person
			if n.role == "TextField" || n.role == "TextArea" {
				return &opError{"failed", "a field of an app in the background: put text in it with set_text (it keeps the app in the background)"}
			}
			defer keepFront()() // some Win32 apps activate themselves when pressed through UI Automation
			if pressPatterns(n.el) {
				return nil
			}
			return &opError{"failed", "this element cannot be pressed in the background: bring the app forward (open_app) and tap it again"}
		}
		if !utClickFirst[n.role] && pressPatterns(n.el) {
			return nil
		}
		click = true
		var err error
		n.cx, n.cy, err = n.fresh() // a real click: where the element is now, its app still in front
		return err
	})
	if err != nil || !click {
		return err
	}
	return b.clickAt(n.cx, n.cy)
}

// SetText puts text into an editable element. In front: it is focused (else clicked), its content selected, then the
// text is typed with real keys, so that web pages (React...) see it like a person's typing; the UI Automation value
// is set directly only when the field cannot be focused. In the background: the value is set through UI Automation
// (ValuePattern), no key reaches the person's app.
func (b *winBackend) SetText(id, text string) error {
	var n uiNodeRef
	var focused bool
	setValue := func(el *comObj) error {
		p := pattern(el, patValue)
		if p == nil {
			return &opError{"failed", "this element does not take text"}
		}
		defer p.release()
		s, err := newBSTR(text)
		if err != nil {
			return &opError{"failed", "cannot make the text"}
		}
		defer pSysFreeString.Call(uintptr(unsafe.Pointer(s)))
		if hr := p.call(upSetValue, uintptr(unsafe.Pointer(s))); !hrDone(hr) {
			return &opError{"failed", fmt.Sprintf("this field does not take text this way (error 0x%08x): bring the app forward and set_text again", uint32(hr))}
		}
		return nil
	}
	err := uiaRun(uiActJob, func(w *uiaWorker) error {
		var ok bool
		if n, ok = uiTree.get(w, id); !ok {
			return badRequest(utGoneInTree)
		}
		if !n.edit {
			return badRequest(treeNotEdit)
		}
		if n.bg {
			defer keepFront()() // some Win32 apps activate themselves when their field is set
			return setValue(n.el)
		}
		var err error
		if n.cx, n.cy, err = n.fresh(); err != nil { // its app still in front: else the keys would land elsewhere
			return err
		}
		focused = hrDone(n.el.call(ueSetFocus))
		return nil
	})
	if err != nil || n.bg {
		return err
	}
	if !focused {
		if err := b.clickAt(n.cx, n.cy); err == nil {
			time.Sleep(80 * time.Millisecond)
			var has bool
			if e := uiaRun(uiActJob, func(w *uiaWorker) error {
				if m, ok := uiTree.get(w, id); ok {
					has = m.hasFocus()
				}
				return nil
			}); e != nil || !has { // the click reached something else (a dialog over it): no select-all, no typing
				return badRequest(treeNoFocus)
			}
		} else {
			return uiaRun(uiActJob, func(w *uiaWorker) error { // no focus, no click: the value itself
				if n, ok := uiTree.get(w, id); ok {
					return setValue(n.el)
				}
				return badRequest(utGoneInTree)
			})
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
