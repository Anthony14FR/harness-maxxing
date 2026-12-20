//go:build darwin

package main

// macOS element tree: the accessibility tree of the frontmost app, read with
// the AXUIElement API through purego (no cgo), so that Claude acts on an element (ui_tree, tap_element, set_text)
// instead of guessing pixels on a picture. Same permission as the input (Accessibility, given to the terminal).
// Ideas taken from Freefall (MIT, github.com/walidboulanouar/freefall): one IPC per element with
// AXUIElementCopyMultipleAttributeValues, AXManualAccessibility for Chromium / Electron apps, a short messaging
// timeout so that a frozen app never blocks Harness Link.

import (
	"fmt"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"time"
	"unsafe"

	"github.com/ebitengine/purego"
)

const (
	axTimeoutS      = 1.0 // seconds an app may take to answer one AX call
	axWalkBudget    = 2500 * time.Millisecond
	axMaxVisit      = 5000 // elements read at most per tree
	axMaxDepth      = 60
	axMaxOut        = 300 // elements sent to the server (its own limit)
	axTabsShown     = 6   // a tab bar of more tabs lists only the selected one, the others in one summary line
	axErrCannotDo   = -25204
	cfUTF8          = 0x08000100
	cfNumberDouble  = 13
	axValueCGPoint  = 1
	axValueCGSize   = 2
	axValueAXError  = 5
	axGoneAfterTree = "an element of an older tree (ids change with every ui_tree): call ui_tree again"
)

var (
	axCreateSystemWide  func() uintptr
	axCreateApplication func(pid int32) uintptr
	axCopyAttr          func(el, attr uintptr, out *uintptr) int32
	axCopyMulti         func(el, attrs uintptr, opts uint32, out *uintptr) int32
	axSetAttr           func(el, attr, val uintptr) int32
	axPerform           func(el, action uintptr) int32
	axSetTimeout        func(el uintptr, t float32) int32
	axValueGetType      func(v uintptr) uint32
	axValueGetValue     func(v uintptr, typ uint32, out unsafe.Pointer) bool
	axValueTypeID       func() uintptr
	cfGetTypeID         func(uintptr) uintptr
	cfStringTypeID      func() uintptr
	cfArrayTypeID       func() uintptr
	cfBooleanTypeID     func() uintptr
	cfNumberTypeID      func() uintptr
	cfBooleanGetValue   func(uintptr) bool
	cfRetain            func(uintptr) uintptr
	cfStringCreate      func(alloc uintptr, s string, enc uint32) uintptr
	cfStringLen         func(uintptr) int
	cfStringMaxSize     func(n int, enc uint32) int
	cfStringGetCString  func(s uintptr, buf *byte, size int, enc uint32) bool
	cfArrayCreate       func(alloc uintptr, vals *uintptr, n int, cb uintptr) uintptr
	cfArrayCallBacks    uintptr // &kCFTypeArrayCallBacks
	cfTrue              uintptr // kCFBooleanTrue
	kCGWindowOwnerPID   uintptr
	axLoadErr           error
	axLoadOnce          sync.Once
	axStr               = map[string]uintptr{} // CFStrings made once, never released
	axStrMu             sync.Mutex
	axAttrs             uintptr // CFArray of the attributes read for each element
	axAttrNames         = []string{"AXRole", "AXSubrole", "AXTitle", "AXValue", "AXDescription", "AXPlaceholderValue",
		"AXPosition", "AXSize", "AXFocused", "AXEnabled", "AXChildren"}
)

// loadAX registers the AX and CoreFoundation functions the tree needs (after loadCG).
func loadAX() error {
	axLoadOnce.Do(func() {
		if err := loadCG(); err != nil {
			axLoadErr = err
			return
		}
		ax, err := purego.Dlopen(axPath, purego.RTLD_NOW|purego.RTLD_GLOBAL)
		if err != nil {
			axLoadErr = err
			return
		}
		cf, err := purego.Dlopen(cfPath, purego.RTLD_NOW|purego.RTLD_GLOBAL)
		if err != nil {
			axLoadErr = err
			return
		}
		defer func() { // a missing symbol panics in RegisterLibFunc: said as an error, never a crash
			if p := recover(); p != nil {
				axLoadErr = fmt.Errorf("accessibility API: %v", p)
			}
		}()
		purego.RegisterLibFunc(&axCreateSystemWide, ax, "AXUIElementCreateSystemWide")
		purego.RegisterLibFunc(&axCreateApplication, ax, "AXUIElementCreateApplication")
		purego.RegisterLibFunc(&axCopyAttr, ax, "AXUIElementCopyAttributeValue")
		purego.RegisterLibFunc(&axCopyMulti, ax, "AXUIElementCopyMultipleAttributeValues")
		purego.RegisterLibFunc(&axSetAttr, ax, "AXUIElementSetAttributeValue")
		purego.RegisterLibFunc(&axPerform, ax, "AXUIElementPerformAction")
		purego.RegisterLibFunc(&axSetTimeout, ax, "AXUIElementSetMessagingTimeout")
		purego.RegisterLibFunc(&axValueGetType, ax, "AXValueGetType")
		purego.RegisterLibFunc(&axValueGetValue, ax, "AXValueGetValue")
		purego.RegisterLibFunc(&axValueTypeID, ax, "AXValueGetTypeID")
		purego.RegisterLibFunc(&axGetPidFn, ax, "AXUIElementGetPid")
		purego.RegisterLibFunc(&cfGetTypeID, cf, "CFGetTypeID")
		purego.RegisterLibFunc(&cfStringTypeID, cf, "CFStringGetTypeID")
		purego.RegisterLibFunc(&cfArrayTypeID, cf, "CFArrayGetTypeID")
		purego.RegisterLibFunc(&cfBooleanTypeID, cf, "CFBooleanGetTypeID")
		purego.RegisterLibFunc(&cfNumberTypeID, cf, "CFNumberGetTypeID")
		purego.RegisterLibFunc(&cfBooleanGetValue, cf, "CFBooleanGetValue")
		purego.RegisterLibFunc(&cfRetain, cf, "CFRetain")
		purego.RegisterLibFunc(&cfStringCreate, cf, "CFStringCreateWithCString")
		purego.RegisterLibFunc(&cfStringLen, cf, "CFStringGetLength")
		purego.RegisterLibFunc(&cfStringMaxSize, cf, "CFStringGetMaximumSizeForEncoding")
		purego.RegisterLibFunc(&cfStringGetCString, cf, "CFStringGetCString")
		purego.RegisterLibFunc(&cfArrayCreate, cf, "CFArrayCreate")
		if p, err := purego.Dlsym(cf, "kCFTypeArrayCallBacks"); err == nil {
			cfArrayCallBacks = p // the address of the structure, not its content
		}
		if p, err := purego.Dlsym(cf, "kCFBooleanTrue"); err == nil {
			cfTrue = deref(p)
		}
		if cg, err := purego.Dlopen(cgPath, purego.RTLD_NOW|purego.RTLD_GLOBAL); err == nil {
			if p, err := purego.Dlsym(cg, "kCGWindowOwnerPID"); err == nil {
				kCGWindowOwnerPID = deref(p)
			}
		}
		if cfArrayCallBacks == 0 || cfTrue == 0 || cfReadersMissing() {
			axLoadErr = fmt.Errorf("accessibility API: CoreFoundation symbols missing")
			return
		}
		names := make([]uintptr, len(axAttrNames))
		for i, n := range axAttrNames {
			names[i] = cfs(n)
		}
		axAttrs = cfArrayCreate(0, &names[0], len(names), cfArrayCallBacks)
	})
	return axLoadErr
}

// cfReadersMissing is true when the array readers of backend_darwin.go are missing (very old macOS).
func cfReadersMissing() bool {
	return cfArrayGetCount == nil || cfArrayGetValueAtIndex == nil || cfNumberGetValue == nil
}

// cfs is a CFString made once per name (attribute and action names), kept for the life of the process.
func cfs(s string) uintptr {
	axStrMu.Lock()
	defer axStrMu.Unlock()
	if v, ok := axStr[s]; ok {
		return v
	}
	v := cfStringCreate(0, s, cfUTF8)
	axStr[s] = v
	return v
}

// goStr reads a CFString ("" for anything else).
func goStr(v uintptr) string {
	if v == 0 || cfGetTypeID(v) != cfStringTypeID() {
		return ""
	}
	n := cfStringLen(v)
	if n <= 0 {
		return ""
	}
	if n > 2000 { // a long text (a document): its start is enough to recognise it
		n = 2000
	}
	size := cfStringMaxSize(n, cfUTF8) + 1
	buf := make([]byte, size)
	if !cfStringGetCString(v, &buf[0], size, cfUTF8) {
		// longer than the buffer: read with the full size
		full := cfStringMaxSize(cfStringLen(v), cfUTF8) + 1
		if full > 1<<20 {
			return ""
		}
		buf = make([]byte, full)
		if !cfStringGetCString(v, &buf[0], full, cfUTF8) {
			return ""
		}
	}
	s := string(buf[:strings.IndexByte(string(buf), 0)])
	if r := []rune(s); len(r) > 300 {
		s = string(r[:300])
	}
	return s
}

// axNode is one element of the latest tree: kept (retained) until the next tree.
type axNode struct {
	el     uintptr
	role   string
	center cgPoint // global points, when the tree was read (fresh() reads it again before a real click)
	bg     bool    // of an app not in front (background target): never a real click, never real keys
	pid    int32   // its app
	edit   bool    // a text field (set_text refuses anything else)
}

// fresh is where the element is now, checked just before a real click or keys: its app still in front, the element
// still there with a frame (a step before may have opened a dialog or moved the window).
func (n axNode) fresh() (cgPoint, error) {
	if frontPID() != n.pid {
		return cgPoint{}, badRequest(treeNotFront)
	}
	inf, ok := readInfo(n.el)
	if inf.res != 0 {
		defer cfRelease(inf.res)
	}
	if !ok || !inf.hasFrame || inf.size.X < 1 || inf.size.Y < 1 {
		return cgPoint{}, badRequest(treeOffNow)
	}
	return cgPoint{inf.pos.X + inf.size.X/2, inf.pos.Y + inf.size.Y/2}, nil
}

// axIsFocused: the element says it has the keyboard focus (false when it cannot be read).
func axIsFocused(el uintptr) bool {
	var v uintptr
	if axCopyAttr(el, cfs("AXFocused"), &v) != 0 || v == 0 {
		return false
	}
	defer cfRelease(v)
	return cfGetTypeID(v) == cfBooleanTypeID() && cfBooleanGetValue(v)
}

type axTree struct {
	mu    sync.Mutex
	gen   int
	nodes map[string]axNode
}

var tree axTree

// replace releases the elements of the previous tree and keeps these ones.
func (t *axTree) replace(nodes map[string]axNode) int {
	t.mu.Lock()
	defer t.mu.Unlock()
	for _, n := range t.nodes {
		cfRelease(n.el)
	}
	t.gen++
	t.nodes = nodes
	return t.gen
}

func (t *axTree) get(id string) (axNode, bool) {
	t.mu.Lock()
	defer t.mu.Unlock()
	n, ok := t.nodes[id]
	if ok {
		cfRetain(n.el) // the caller releases it: a new tree may release the map's own reference meanwhile
	}
	return n, ok
}

var (
	clickRoles = set("AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXMenuItem",
		"AXMenuBarItem", "AXLink", "AXDisclosureTriangle", "AXComboBox", "AXIncrementor", "AXSlider", "AXColorWell",
		"AXTab", "AXCell", "AXRow", "AXSwitch", "AXToggle", "AXDockItem", "AXSegmentedControl")
	editRoles = set("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField")
	textRoles = set("AXStaticText", "AXHeading", "AXImage", "AXGroup", "AXWebArea", "AXList", "AXTable", "AXOutline",
		"AXScrollArea", "AXSheet", "AXDialog", "AXWindow", "AXToolbar", "AXTabGroup", "AXValueIndicator")
	// pressing these with AXPress blocks until their menu closes: a real click instead
	menuOpeners = set("AXPopUpButton", "AXMenuButton", "AXMenuBarItem", "AXComboBox")
	// apps that build their tree only when asked (AXManualAccessibility): Chromium browsers and Electron apps
	asked   = map[int32]bool{}
	askedMu sync.Mutex
)

func set(l ...string) map[string]bool {
	m := map[string]bool{}
	for _, s := range l {
		m[s] = true
	}
	return m
}

// frontPID is the process of the frontmost app: the focused application of the system, else the owner of the
// frontmost normal window.
func frontPID() int32 {
	sys := axCreateSystemWide()
	if sys != 0 {
		defer cfRelease(sys)
		axSetTimeout(sys, axTimeoutS)
		var app uintptr
		if axCopyAttr(sys, cfs("AXFocusedApplication"), &app) == 0 && app != 0 {
			defer cfRelease(app)
			var pid int32
			if axGetPid(app, &pid) {
				return pid
			}
		}
	}
	if cgWindowListCopyWindowInfo == nil || kCGWindowOwnerPID == 0 || kCGWindowLayer == 0 {
		return 0
	}
	list := cgWindowListCopyWindowInfo(1|1<<4, 0)
	if list == 0 {
		return 0
	}
	defer cfRelease(list)
	for i, n := 0, cfArrayGetCount(list); i < n; i++ {
		w := cfArrayGetValueAtIndex(list, i)
		var layer, pid int32
		if v := cfDictionaryGetValue(w, kCGWindowLayer); v == 0 || !cfNumberGetValue(v, 3, unsafe.Pointer(&layer)) || layer != 0 {
			continue
		}
		if v := cfDictionaryGetValue(w, kCGWindowOwnerPID); v != 0 && cfNumberGetValue(v, 3, unsafe.Pointer(&pid)) {
			return pid
		}
	}
	return 0
}

var axGetPidFn func(el uintptr, pid *int32) int32

func axGetPid(el uintptr, pid *int32) bool { return axGetPidFn != nil && axGetPidFn(el, pid) == 0 }

// axInfo is what one element says about itself (one IPC).
type axInfo struct {
	role, subrole, title, value, desc, placeholder string
	pos                                            cgPoint
	size                                           cgPoint
	hasFrame, focused, enabled                     bool
	off                                            bool      // AXValue is the boolean false (a tab not selected)
	children                                       []uintptr // not retained: valid while res is alive
	res                                            uintptr   // the CFArray answer, released by the caller
}

func readInfo(el uintptr) (axInfo, bool) {
	inf := axInfo{enabled: true}
	var res uintptr
	if axCopyMulti(el, axAttrs, 0, &res) != 0 || res == 0 {
		return inf, false
	}
	inf.res = res
	if cfArrayGetCount(res) < len(axAttrNames) {
		return inf, true
	}
	val := func(i int) uintptr { return cfArrayGetValueAtIndex(res, i) }
	isAXValue := func(v uintptr) bool { return v != 0 && cfGetTypeID(v) == axValueTypeID() }
	inf.role, inf.subrole, inf.title = goStr(val(0)), goStr(val(1)), goStr(val(2))
	switch v := val(3); {
	case v == 0:
	case cfGetTypeID(v) == cfStringTypeID():
		inf.value = goStr(v)
	case cfGetTypeID(v) == cfBooleanTypeID(): // Chrome's tabs: selected or not
		inf.off = !cfBooleanGetValue(v)
	case cfGetTypeID(v) == cfNumberTypeID():
		var d float64
		if cfNumberGetValue(v, cfNumberDouble, unsafe.Pointer(&d)) {
			inf.value = fmt.Sprintf("%g", d)
		}
	}
	inf.desc, inf.placeholder = goStr(val(4)), goStr(val(5))
	p, s := val(6), val(7)
	if isAXValue(p) && isAXValue(s) && axValueGetType(p) == axValueCGPoint && axValueGetType(s) == axValueCGSize {
		inf.hasFrame = axValueGetValue(p, axValueCGPoint, unsafe.Pointer(&inf.pos)) &&
			axValueGetValue(s, axValueCGSize, unsafe.Pointer(&inf.size))
	}
	if v := val(8); v != 0 && cfGetTypeID(v) == cfBooleanTypeID() {
		inf.focused = cfBooleanGetValue(v)
	}
	if v := val(9); v != 0 && cfGetTypeID(v) == cfBooleanTypeID() {
		inf.enabled = cfBooleanGetValue(v)
	}
	if v := val(10); v != 0 && cfGetTypeID(v) == cfArrayTypeID() {
		for i, n := 0, cfArrayGetCount(v); i < n; i++ {
			inf.children = append(inf.children, cfArrayGetValueAtIndex(v, i))
		}
	}
	return inf, true
}

// askManual asks a Chromium / Electron app to build its accessibility tree (once per process); the first tree after
// it may still be thin: the app builds it within a moment.
func askManual(app uintptr, pid int32) bool {
	askedMu.Lock()
	defer askedMu.Unlock()
	if asked[pid] {
		return false
	}
	asked[pid] = true
	if axSetAttr(app, cfs("AXManualAccessibility"), cfTrue) == 0 {
		return true // Electron apps
	}
	// Chrome refuses AXManualAccessibility (attribute unsupported) but builds the tree of its pages on
	// AXEnhancedUserInterface, as for VoiceOver (it answers "cannot complete" yet does it): only for Chromium
	// browsers, since the flag slows down window moves in other apps
	if isChromium(pid) {
		axSetAttr(app, cfs("AXEnhancedUserInterface"), cfTrue)
		return true
	}
	return false
}

// isChromium tells whether the process runs a Chromium browser (Chrome, Brave, Edge, Arc, Opera, Vivaldi...), from
// the path of its program.
func isChromium(pid int32) bool {
	out, err := exec.Command("ps", "-o", "comm=", "-p", strconv.Itoa(int(pid))).Output()
	if err != nil {
		return false
	}
	p := strings.ToLower(string(out))
	for _, k := range []string{"chrome", "chromium", "brave", "microsoft edge", "arc.app", "opera", "vivaldi", "comet"} {
		if strings.Contains(p, k) {
			return true
		}
	}
	return false
}

// Tree is the elements of the frontmost app's focused window (and of an open menu), frames in the space sw x sh of
// the latest screenshot.
func (b *macBackend) Tree(sw, sh float64) ([]map[string]any, error) {
	if err := loadAX(); err != nil {
		return nil, &opError{"unsupported", err.Error()}
	}
	pid := frontPID()
	if pid == 0 {
		return nil, &opError{"failed", "no frontmost app"}
	}
	return b.treeOfPID(pid, false, sw, sh, treeRead{})
}

// TreeOf is the elements of a named app's focused window, in front or not (background target, private mode): read
// without bringing it forward.
func (b *macBackend) TreeOf(name string, sw, sh float64) ([]map[string]any, error) {
	return b.treeOfName(name, sw, sh, treeRead{})
}

// TreeSample is TreeOf for settle: the elements are not kept (the ids of the latest ui_tree stay valid).
func (b *macBackend) TreeSample(name string, budget time.Duration) ([]map[string]any, error) {
	return b.treeOfName(name, 1000, 1000, treeRead{sample: true, budget: budget})
}

func (b *macBackend) treeOfName(name string, sw, sh float64, o treeRead) ([]map[string]any, error) {
	if err := loadAX(); err != nil {
		return nil, &opError{"unsupported", err.Error()}
	}
	pid := appPID(name)
	if pid == 0 {
		return nil, &opError{"not_found", fmt.Sprintf("%q is not running (open it first)", name)}
	}
	return b.treeOfPID(pid, pid != frontPID(), sw, sh, o)
}

func (b *macBackend) treeOfPID(pid int32, bg bool, sw, sh float64, o treeRead) ([]map[string]any, error) {
	if !inputAllowed() {
		return nil, &opError{"permission", accessibilityPane + " is off for " + terminalApp() + ": the element tree needs it"}
	}
	app := axCreateApplication(pid)
	if app == 0 {
		return nil, &opError{"failed", "cannot reach the frontmost app"}
	}
	defer cfRelease(app)
	axSetTimeout(app, axTimeoutS)
	if askManual(app, pid) {
		time.Sleep(1200 * time.Millisecond) // the first time: let Chromium / Electron build the tree (Chrome needs about 1 s)
	}
	ms, _, i := b.screens()
	scr := ms[i].bounds
	if sw <= 0 || sh <= 0 {
		sw, sh = float64(ms[i].pw), float64(ms[i].ph)
	}
	// the roots: the focused window (else the first one), and the menus open on the app
	var roots []uintptr
	var win uintptr
	if axCopyAttr(app, cfs("AXFocusedWindow"), &win) != 0 || win == 0 {
		var wins uintptr
		if axCopyAttr(app, cfs("AXWindows"), &wins) == 0 && wins != 0 {
			if cfGetTypeID(wins) == cfArrayTypeID() && cfArrayGetCount(wins) > 0 {
				win = cfRetain(cfArrayGetValueAtIndex(wins, 0))
			}
			cfRelease(wins)
		}
	}
	if win != 0 {
		roots = append(roots, win)
	}
	var kids uintptr
	if axCopyAttr(app, cfs("AXChildren"), &kids) == 0 && kids != 0 {
		if cfGetTypeID(kids) == cfArrayTypeID() {
			for j, n := 0, cfArrayGetCount(kids); j < n; j++ {
				k := cfArrayGetValueAtIndex(kids, j)
				var role uintptr
				if axCopyAttr(k, cfs("AXRole"), &role) == 0 && role != 0 {
					if goStr(role) == "AXMenu" {
						roots = append(roots, cfRetain(k))
					}
					cfRelease(role)
				}
			}
		}
		cfRelease(kids)
	}
	if len(roots) == 0 {
		return nil, &opError{"failed", "the frontmost app shows no window (or does not answer the accessibility API)"}
	}
	if win != 0 { // a window entirely on another screen than the latest picture: say so, not an empty tree
		if wi, ok := readInfo(win); ok {
			cfRelease(wi.res)
			if wi.hasFrame {
				if err := treeOffScreen(treeRect{wi.pos.X, wi.pos.Y, wi.size.X, wi.size.Y}, treeRect(scr)); err != nil {
					for _, r := range roots {
						cfRelease(r)
					}
					return nil, err
				}
			}
		}
	}
	// the visible part: the window's frame on the chosen screen
	type cand struct {
		node   map[string]any
		el     uintptr
		role   string
		center cgPoint
		act    bool
	}
	var out []cand
	visited := 0
	deadline := time.Now().Add(o.walk(axWalkBudget))
	var clip cgRect
	type item struct {
		el    uintptr
		depth int
		clip  cgRect
		tabs  bool // a child of a tab bar of many tabs (a browser's): only the selected tab is listed
	}
	var otherTabs []string // titles of the tabs left out
	var tabsFrame cgRect
	stack := []item{}
	for j := len(roots) - 1; j >= 0; j-- {
		stack = append(stack, item{roots[j], 0, scr, false})
	}
	for len(stack) > 0 {
		it := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		if visited >= axMaxVisit || time.Now().After(deadline) {
			cfRelease(it.el)
			continue
		}
		visited++
		inf, ok := readInfo(it.el)
		if !ok {
			cfRelease(it.el)
			continue
		}
		// a tab not selected in a bar of many tabs: one summary line instead of the tab and its close button
		if it.tabs && inf.subrole == "AXTabButton" && (inf.off || inf.value == "0") {
			if t := []rune(inf.title); len(t) > 40 {
				otherTabs = append(otherTabs, string(t[:40])+"…")
			} else if inf.title != "" {
				otherTabs = append(otherTabs, inf.title)
			}
			if inf.hasFrame && tabsFrame.W == 0 {
				tabsFrame = cgRect{inf.pos.X, inf.pos.Y, inf.size.X, inf.size.Y}
			}
			cfRelease(inf.res)
			cfRelease(it.el)
			continue
		}
		clip = it.clip
		var fr cgRect
		visible := true
		if inf.hasFrame {
			fr = cgRect{inf.pos.X, inf.pos.Y, inf.size.X, inf.size.Y}
			fr = intersect(fr, clip)
			visible = fr.W >= 2 && fr.H >= 2
			// a window, a scroll area, a web area or a list clips what is inside it
			if visible && (inf.role == "AXWindow" || inf.role == "AXScrollArea" || inf.role == "AXWebArea" ||
				inf.role == "AXSheet") {
				clip = fr
			}
		}
		kept := false
		if visible && inf.hasFrame {
			act := inf.enabled && (clickRoles[inf.role] || editRoles[inf.role] || inf.subrole == "AXSearchField")
			edit := inf.enabled && (editRoles[inf.role] || inf.subrole == "AXSearchField")
			secure := inf.subrole == "AXSecureTextField"
			text := inf.title
			if text == "" && !secure && inf.role != "AXImage" {
				text = inf.value
			}
			desc := inf.desc
			if desc == "" && edit {
				desc = inf.placeholder
			}
			if secure {
				desc = strings.TrimSpace(desc + " password field")
			}
			if act || ((text != "" || desc != "") && !textRoles[inf.role]) || (textRoles[inf.role] && text != "" &&
				(inf.role == "AXStaticText" || inf.role == "AXHeading")) || (inf.role == "AXImage" && desc != "") {
				x := (fr.X - scr.X) * sw / scr.W
				y := (fr.Y - scr.Y) * sh / scr.H
				w := fr.W * sw / scr.W
				h := fr.H * sh / scr.H
				n := map[string]any{"role": strings.TrimPrefix(inf.role, "AX"), "b": []int{int(x), int(y), int(w), int(h)}}
				if text != "" {
					n["text"] = text
				}
				if desc != "" && desc != text {
					n["desc"] = desc
				}
				if act {
					n["click"] = true
				}
				if edit {
					n["edit"] = true
				}
				if inf.focused {
					n["focus"] = true
				}
				out = append(out, cand{n, it.el, inf.role, cgPoint{fr.X + fr.W/2, fr.Y + fr.H/2}, act || edit})
				kept = true
			}
		}
		if (visible || !inf.hasFrame) && it.depth < axMaxDepth {
			manyTabs := inf.role == "AXTabGroup" && len(inf.children) > axTabsShown
			for j := len(inf.children) - 1; j >= 0; j-- {
				stack = append(stack, item{cfRetain(inf.children[j]), it.depth + 1, clip, manyTabs})
			}
		}
		cfRelease(inf.res)
		if !kept {
			cfRelease(it.el)
		}
	}
	out = dedupe(out, func(c cand) (map[string]any, uintptr, bool) { return c.node, c.el, c.act })
	if len(otherTabs) > 0 {
		fr := intersect(tabsFrame, scr)
		x, y := (fr.X-scr.X)*sw/scr.W, (fr.Y-scr.Y)*sh/scr.H
		n := map[string]any{"role": "StaticText", "b": []int{int(x), int(y), int(fr.W * sw / scr.W), int(fr.H * sh / scr.H)},
			"text": fmt.Sprintf("%d other tabs (switch: cmd+1..9 or the tab search button): %s", len(otherTabs),
				strings.Join(otherTabs, " · "))}
		out = append(out, cand{n, 0, "AXStaticText", cgPoint{fr.X + fr.W/2, fr.Y + fr.H/2}, false})
	}
	// too many: every element that acts first, then the texts, in their order, at most axMaxOut in all
	if len(out) > axMaxOut {
		room := axMaxOut
		for _, c := range out {
			if c.act {
				room--
			}
		}
		kept := out[:0]
		for _, c := range out {
			if (c.act || room > 0) && len(kept) < axMaxOut {
				if !c.act {
					room--
				}
				kept = append(kept, c)
				continue
			}
			if c.el != 0 { // 0: the summary line of the tabs, no element behind it
				cfRelease(c.el)
			}
		}
		out = kept
	}
	if o.sample { // a comparison only: nothing kept, the latest tree's ids stay valid
		list := make([]map[string]any, 0, len(out))
		for _, c := range out {
			if c.el != 0 {
				cfRelease(c.el)
			}
			list = append(list, c.node)
		}
		return list, nil
	}
	nodes := map[string]axNode{}
	tree.mu.Lock()
	gen := tree.gen + 1
	tree.mu.Unlock()
	list := make([]map[string]any, 0, len(out))
	for k, c := range out {
		id := fmt.Sprintf("%d.%d", gen, k+1)
		c.node["id"] = id
		if c.el != 0 { // the summary line of the tabs has no element to press
			edit, _ := c.node["edit"].(bool)
			nodes[id] = axNode{c.el, c.role, c.center, bg, pid, edit}
		}
		list = append(list, c.node)
	}
	tree.replace(nodes)
	return list, nil
}

func intersect(a, b cgRect) cgRect {
	x1, y1 := max(a.X, b.X), max(a.Y, b.Y)
	x2, y2 := min(a.X+a.W, b.X+b.W), min(a.Y+a.H, b.Y+b.H)
	if x2 <= x1 || y2 <= y1 {
		return cgRect{}
	}
	return cgRect{x1, y1, x2 - x1, y2 - y1}
}

// clickAt is a real left click at a point (global points): the pointer moves there.
func (b *macBackend) clickAt(p cgPoint) error {
	b.mu.Lock()
	b.pos = p
	b.mu.Unlock()
	if err := post(cgEventCreateMouseEvent(0, evMoved, p, 0)); err != nil {
		return err
	}
	time.Sleep(30 * time.Millisecond)
	down := cgEventCreateMouseEvent(0, evLeftDown, p, 0)
	if down != 0 {
		cgEventSetIntegerValueField(down, fieldClickState, 1)
	}
	if err := post(down); err != nil {
		return err
	}
	time.Sleep(40 * time.Millisecond)
	up := cgEventCreateMouseEvent(0, evLeftUp, p, 0)
	if up != 0 {
		cgEventSetIntegerValueField(up, fieldClickState, 1)
	}
	return post(up)
}

// TapNode presses an element: its AXPress action, else (no such action, a menu opener) a real click on its middle.
func (b *macBackend) TapNode(id string) error {
	if err := loadAX(); err != nil {
		return &opError{"unsupported", err.Error()}
	}
	n, ok := tree.get(id)
	if !ok {
		return badRequest(axGoneAfterTree)
	}
	defer cfRelease(n.el)
	if n.bg { // an app in the background: accessibility actions only, the pointer stays with the person
		axSetTimeout(n.el, axTimeoutS)
		if editRoles[n.role] {
			if axSetAttr(n.el, cfs("AXFocused"), cfTrue) == 0 {
				return nil
			}
		}
		for _, action := range []string{"AXPress", "AXShowMenu", "AXConfirm"} {
			if e := axPerform(n.el, cfs(action)); e == 0 || e == axErrCannotDo {
				return nil
			}
		}
		return &opError{"failed", "this element cannot be pressed in the background: bring the app forward (open_app) and tap it again"}
	}
	axSetTimeout(n.el, axTimeoutS)
	if menuOpeners[n.role] || editRoles[n.role] {
		p, err := n.fresh()
		if err != nil {
			return err
		}
		return b.clickAt(p)
	}
	switch e := axPerform(n.el, cfs("AXPress")); e {
	case 0, axErrCannotDo: // done, or done but the app answered late (a dialog it opened)
		return nil
	default:
		p, err := n.fresh()
		if err != nil {
			return err
		}
		return b.clickAt(p)
	}
}

// SetText puts text into an editable element: it is focused (AXFocused, else a click), its content selected, then
// the text is typed with real keys, so that web pages (React...) see it like a person's typing.
func (b *macBackend) SetText(id, text string) error {
	if err := loadAX(); err != nil {
		return &opError{"unsupported", err.Error()}
	}
	n, ok := tree.get(id)
	if !ok {
		return badRequest(axGoneAfterTree)
	}
	defer cfRelease(n.el)
	if !n.edit {
		return badRequest(treeNotEdit)
	}
	axSetTimeout(n.el, axTimeoutS)
	if n.bg { // an app in the background: the value is set through accessibility, no key reaches the person's app
		v := cfStringCreate(0, text, 0x08000100)
		if v == 0 {
			return &opError{"failed", "cannot make the text"}
		}
		defer cfRelease(v)
		axSetAttr(n.el, cfs("AXFocused"), cfTrue)
		if e := axSetAttr(n.el, cfs("AXValue"), v); e != 0 {
			return &opError{"failed", fmt.Sprintf("this field does not take text in the background (error %d): bring the app forward and set_text again", e)}
		}
		return nil
	}
	p, err := n.fresh() // its app still in front, the field still there: else the keys would land elsewhere
	if err != nil {
		return err
	}
	if axSetAttr(n.el, cfs("AXFocused"), cfTrue) != 0 {
		if err := b.clickAt(p); err != nil {
			return err
		}
		time.Sleep(80 * time.Millisecond)
		if !axIsFocused(n.el) { // the click reached something else (a dialog over it): no select-all, no typing
			return badRequest(treeNoFocus)
		}
	}
	time.Sleep(80 * time.Millisecond)
	if err := pressCombo(b, []string{"cmd", "a"}); err != nil {
		return err
	}
	time.Sleep(40 * time.Millisecond)
	if text == "" {
		return pressCombo(b, []string{"backspace"})
	}
	return b.Text(text)
}

// dedupe drops what repeats in a tree: the same element twice (same role, text and frame, as the cells of some
// tables), and a text that only repeats the element that holds it (the label of a link or a button). Dropped
// elements are released.
func dedupe[C any](out []C, get func(C) (map[string]any, uintptr, bool)) []C {
	seen := map[string]bool{}
	kept := out[:0]
	var lastText string
	var lastB []int
	for _, c := range out {
		n, el, act := get(c)
		text, _ := n["text"].(string)
		desc, _ := n["desc"].(string)
		b, _ := n["b"].([]int)
		key := fmt.Sprint(n["role"], "|", text, "|", desc, "|", b)
		inside := len(b) == 4 && len(lastB) == 4 && b[0] >= lastB[0] && b[1] >= lastB[1] &&
			b[0]+b[2] <= lastB[0]+lastB[2] && b[1]+b[3] <= lastB[1]+lastB[3]
		label := !act && n["role"] == "StaticText" && text != "" && text == lastText && inside
		// an empty cell or row repeated: same frame, nothing to say
		if seen[key] || label {
			if el != 0 {
				cfRelease(el)
			}
			continue
		}
		seen[key] = true
		if act || n["role"] == "Heading" { // a heading holds its text too
			lastText, lastB = text, b
			if lastText == "" {
				lastText = desc
			}
		}
		kept = append(kept, c)
	}
	return kept
}
