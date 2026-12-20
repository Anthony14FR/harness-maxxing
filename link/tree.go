package main

// Pure logic of the Linux element tree (ax_linux.go, AT-SPI2): which elements are kept, their role names and the
// same output as the Mac tree (ax_darwin.go): {"id", "role", "b": [x, y, w, h] in the space of the latest screenshot,
// "text", "desc", "click", "edit", "focus"}, at most treeMaxOut elements (the actionable ones first), repeated
// elements and labels that only repeat their button dropped, a tab bar of many tabs summed up in one line. Kept free
// of build tags so it is tested on every platform.

import (
	"fmt"
	"math"
	"strings"
)

const (
	treeMaxVisit  = 5000 // elements read at most per tree
	treeMaxDepth  = 60
	treeMaxOut    = 300 // elements sent to the server (its own limit)
	treeTabsShown = 6   // a tab bar of more tabs lists only the selected one, the others in one summary line
	treeGone      = "an element of an older tree (ids change with every ui_tree): call ui_tree again"
)

// Refusals of tap_element / set_text before any real click or key (every system): the element of the tree is checked
// again just before, since a step before it (in an `act` batch) may have opened a dialog or moved the window.
const (
	treeNotFront = "the app of this element is no longer in front (another app or window came up): call ui_tree again"
	treeOffNow   = "this element is no longer on the screen (it moved or closed): call ui_tree again"
	treeNotEdit  = "this element is not a text field (no edit in ui_tree): set_text needs a field; nothing was typed"
	treeNoFocus  = "the field did not take the focus: nothing was typed (call ui_tree again)"
)

// AT-SPI state bits (AtspiStateType).
const (
	stActive     = 1
	stChecked    = 4
	stEditable   = 7
	stEnabled    = 8
	stFocusable  = 11
	stFocused    = 12
	stIconified  = 15
	stMultiLine  = 17
	stSelected   = 23
	stSensitive  = 24
	stShowing    = 25
	stVisible    = 30
	stManagesDsc = 31
	stSingleLine = 26
	stReadOnly   = 43
)

// AT-SPI roles (AtspiRole) used by the tree.
const (
	rCheckBox      = 7
	rCheckMenuItem = 8
	rColumnHeader  = 10
	rComboBox      = 11
	rDialog        = 16
	rFrame         = 23
	rIcon          = 26
	rImage         = 27
	rLabel         = 29
	rList          = 31
	rListItem      = 32
	rMenu          = 33
	rMenuBar       = 34
	rMenuItem      = 35
	rPageTab       = 37
	rPageTabList   = 38
	rPanel         = 39
	rPasswordText  = 40
	rPopupMenu     = 41
	rPushButton    = 43
	rRadioButton   = 44
	rRadioMenuItem = 45
	rScrollPane    = 49
	rSlider        = 51
	rSpinButton    = 52
	rTable         = 55
	rTableCell     = 56
	rTerminal      = 60
	rText          = 61
	rToggleButton  = 62
	rToolBar       = 63
	rTree          = 65
	rTreeTable     = 66
	rViewport      = 68
	rWindow        = 69
	rHeader        = 71
	rParagraph     = 73
	rApplication   = 75
	rEntry         = 79
	rDocFrame      = 82
	rHeading       = 83
	rSection       = 85
	rForm          = 87
	rLink          = 88
	rTableRow      = 90
	rTreeItem      = 91
	rDocSheet      = 92
	rDocPresent    = 93
	rDocText       = 94
	rDocWeb        = 95
	rListBox       = 98
	rGrouping      = 99
	rStatic        = 116
	rPushButtonMnu = 129
	rSwitch        = 130
)

// treeRoleNames: AT-SPI roles named as on the Mac (ax_darwin.go strips "AX"), so that Claude reads the same words on
// both; the others keep their AT-SPI name in CamelCase.
var treeRoleNames = map[uint32]string{
	rPushButton: "Button", rToggleButton: "Toggle", rPushButtonMnu: "MenuButton", rCheckBox: "CheckBox",
	rSwitch: "Switch", rRadioButton: "RadioButton", rComboBox: "PopUpButton", rMenuItem: "MenuItem",
	rCheckMenuItem: "MenuItem", rRadioMenuItem: "MenuItem", rMenu: "MenuBarItem", rMenuBar: "MenuBar",
	rPopupMenu: "Menu", rLink: "Link", rEntry: "TextField", rPasswordText: "TextField", rText: "TextArea",
	rLabel: "StaticText", rStatic: "StaticText", rParagraph: "StaticText", rHeading: "Heading", rImage: "Image",
	rIcon: "Image", rPageTab: "Tab", rPageTabList: "TabGroup", rSlider: "Slider", rSpinButton: "Incrementor",
	rTableCell: "Cell", rTableRow: "Row", rTreeItem: "Row", rListItem: "Row", rList: "List", rListBox: "List",
	rTable: "Table", rTree: "Outline", rTreeTable: "Outline", rScrollPane: "ScrollArea", rViewport: "ScrollArea",
	rDocWeb: "WebArea", rDocFrame: "WebArea", rDocText: "TextArea", rDialog: "Dialog", rFrame: "Window",
	rWindow: "Window", rToolBar: "Toolbar", rPanel: "Group", rSection: "Group", rGrouping: "Group", rForm: "Group",
	rTerminal: "TextArea", rColumnHeader: "Cell",
}

var (
	treeClickRoles = map[uint32]bool{rPushButton: true, rToggleButton: true, rPushButtonMnu: true, rCheckBox: true,
		rSwitch: true, rRadioButton: true, rComboBox: true, rMenuItem: true, rCheckMenuItem: true, rRadioMenuItem: true,
		rMenu: true, rLink: true, rPageTab: true, rSlider: true, rSpinButton: true, rTableCell: true, rTreeItem: true,
		rListItem: true, rColumnHeader: true}
	treeEditRoles = map[uint32]bool{rEntry: true, rPasswordText: true, rText: true, rSpinButton: true, rTerminal: true}
	// roles that only hold others: kept only for a title (a static text, a heading) or an image description
	treeHolderRoles = map[uint32]bool{rLabel: true, rStatic: true, rParagraph: true, rHeading: true, rImage: true,
		rIcon: true, rPanel: true, rSection: true, rGrouping: true, rForm: true, rDocWeb: true, rDocFrame: true,
		rList: true, rListBox: true, rTable: true, rTree: true, rTreeTable: true, rScrollPane: true, rViewport: true,
		rDialog: true, rFrame: true, rWindow: true, rToolBar: true, rPageTabList: true, rTableRow: true,
		rApplication: true, rHeader: true, rMenuBar: true, rPopupMenu: true}
	// clipping roles: what is inside is cut to their frame
	treeClipRoles = map[uint32]bool{rFrame: true, rWindow: true, rDialog: true, rScrollPane: true, rViewport: true,
		rDocWeb: true, rDocFrame: true}
	// pressing these with their action would open a menu that the toolkit may run modally: a real click instead
	treeMenuOpeners = map[uint32]bool{rComboBox: true, rMenu: true, rPushButtonMnu: true}
)

// treeRole is the role name of an AT-SPI role number (roleName: AT-SPI's own name, used for the unknown ones).
func treeRole(role uint32, roleName string) string {
	if n, ok := treeRoleNames[role]; ok {
		return n
	}
	var b strings.Builder
	up := true
	for _, r := range roleName {
		if r == ' ' || r == '-' || r == '_' {
			up = true
			continue
		}
		if up && r >= 'a' && r <= 'z' {
			r -= 'a' - 'A'
		}
		up = false
		b.WriteRune(r)
	}
	if b.Len() == 0 {
		return "Unknown"
	}
	return b.String()
}

// treeRect is a rectangle in the pixels of the X screen (root window).
type treeRect struct{ X, Y, W, H float64 }

func (a treeRect) intersect(b treeRect) treeRect {
	x1, y1 := math.Max(a.X, b.X), math.Max(a.Y, b.Y)
	x2, y2 := math.Min(a.X+a.W, b.X+b.W), math.Min(a.Y+a.H, b.Y+b.H)
	if x2 <= x1 || y2 <= y1 {
		return treeRect{}
	}
	return treeRect{x1, y1, x2 - x1, y2 - y1}
}

// treeInfo is what one element says about itself.
type treeInfo struct {
	Role        uint32
	RoleName    string
	Name, Desc  string
	Text        string // its text (an entry's content, a label's text) when the name is empty
	Placeholder string
	States      uint64
	Frame       treeRect // screen pixels
	HasFrame    bool
}

// treeKeep decides whether an element is listed and builds its line (frame in the screen space scr scaled to the
// screenshot sw x sh). clip is the visible part of its parent; it returns the clip for its children and whether its
// children are worth reading (visible).
func treeKeep(inf treeInfo, clip, scr treeRect, sw, sh float64) (node map[string]any, act bool, childClip treeRect, descend bool) {
	childClip = clip
	descend = true
	enabled := stateOn(inf.States, stEnabled) || stateOn(inf.States, stSensitive)
	showing := stateOn(inf.States, stShowing)
	var fr treeRect
	visible := true
	if inf.HasFrame {
		fr = inf.Frame.intersect(clip)
		visible = fr.W >= 2 && fr.H >= 2
		if visible && treeClipRoles[inf.Role] {
			childClip = fr
		}
	}
	if inf.States != 0 && !showing && inf.Role != rApplication {
		visible = false // hidden (a closed menu, another tab's page)
	}
	if !visible {
		// a hidden element's children are hidden too; one without a frame may still hold visible ones
		return nil, false, childClip, !inf.HasFrame && (inf.States == 0 || showing)
	}
	if !inf.HasFrame {
		return nil, false, childClip, true
	}
	edit := enabled && (treeEditRoles[inf.Role] || (stateOn(inf.States, stEditable) && !stateOn(inf.States, stReadOnly) && inf.Role != rDocWeb &&
		inf.Role != rDocFrame && inf.Role != rSection && inf.Role != rParagraph))
	act = enabled && (treeClickRoles[inf.Role] || edit)
	secure := inf.Role == rPasswordText
	text := inf.Name
	if text == "" && !secure && inf.Role != rImage && inf.Role != rIcon {
		text = inf.Text
	}
	desc := inf.Desc
	if desc == "" && edit {
		desc = inf.Placeholder
	}
	if secure {
		desc = strings.TrimSpace(desc + " password field")
	}
	holder := treeHolderRoles[inf.Role]
	keep := act || ((text != "" || desc != "") && !holder) ||
		(text != "" && (inf.Role == rLabel || inf.Role == rStatic || inf.Role == rHeading || inf.Role == rParagraph)) ||
		((inf.Role == rImage || inf.Role == rIcon) && (desc != "" || inf.Name != ""))
	if !keep {
		return nil, false, childClip, true
	}
	if (inf.Role == rImage || inf.Role == rIcon) && desc == "" {
		desc, text = inf.Name, ""
	}
	x := (fr.X - scr.X) * sw / scr.W
	y := (fr.Y - scr.Y) * sh / scr.H
	role := treeRole(inf.Role, inf.RoleName)
	if inf.Role == rText && stateOn(inf.States, stSingleLine) { // SINGLE_LINE: GTK's entry
		role = "TextField"
	}
	n := map[string]any{"role": role,
		"b": []int{int(x), int(y), int(fr.W * sw / scr.W), int(fr.H * sh / scr.H)}}
	if text = clipText(text); text != "" {
		n["text"] = text
	}
	if desc = clipText(desc); desc != "" && desc != text {
		n["desc"] = desc
	}
	if act {
		n["click"] = true
	}
	if edit {
		n["edit"] = true
	}
	if stateOn(inf.States, stFocused) {
		n["focus"] = true
	}
	return n, act || edit, childClip, true
}

func stateOn(s uint64, bit int) bool { return s&(1<<bit) != 0 }

// clipText keeps the first 300 characters of a text (a document: its start is enough to recognise it), on one line.
func clipText(s string) string {
	s = strings.TrimSpace(s)
	if r := []rune(s); len(r) > 300 {
		s = string(r[:300])
	}
	return s
}

// treeCand is one element kept: its line, whether it acts, and the index of the element behind it (-1: none).
type treeCand struct {
	Node map[string]any
	Act  bool
	Ref  int
}

// treeDedupe drops what repeats in a tree: the same element twice (same role, text and frame), and a text that only
// repeats the element that holds it (the label of a button or a link).
func treeDedupe(out []treeCand) []treeCand {
	seen := map[string]bool{}
	kept := out[:0]
	var lastText string
	var lastB []int
	for _, c := range out {
		n := c.Node
		text, _ := n["text"].(string)
		desc, _ := n["desc"].(string)
		b, _ := n["b"].([]int)
		key := fmt.Sprint(n["role"], "|", text, "|", desc, "|", b)
		inside := len(b) == 4 && len(lastB) == 4 && b[0] >= lastB[0] && b[1] >= lastB[1] &&
			b[0]+b[2] <= lastB[0]+lastB[2] && b[1]+b[3] <= lastB[1]+lastB[3]
		label := !c.Act && n["role"] == "StaticText" && text != "" && text == lastText && inside
		if seen[key] || label {
			continue
		}
		seen[key] = true
		if c.Act || n["role"] == "Heading" {
			lastText, lastB = text, b
			if lastText == "" {
				lastText = desc
			}
		}
		kept = append(kept, c)
	}
	return kept
}

// treeLimit keeps at most max elements: every one that acts first, then the texts, in their order.
func treeLimit(out []treeCand, max int) []treeCand {
	if len(out) <= max {
		return out
	}
	room := max
	for _, c := range out {
		if c.Act {
			room--
		}
	}
	kept := out[:0]
	for _, c := range out {
		if (c.Act || room > 0) && len(kept) < max {
			if !c.Act {
				room--
			}
			kept = append(kept, c)
		}
	}
	return kept
}

// treeTabsLine is the summary line of the tabs left out of a bar of many tabs.
func treeTabsLine(titles []string, fr, scr treeRect, sw, sh float64) treeCand {
	fr = fr.intersect(scr)
	x, y := (fr.X-scr.X)*sw/scr.W, (fr.Y-scr.Y)*sh/scr.H
	return treeCand{Node: map[string]any{"role": "StaticText", "b": []int{int(x), int(y), int(fr.W * sw / scr.W), int(fr.H * sh / scr.H)},
		"text": fmt.Sprintf("%d other tabs (switch: ctrl+1..9 or ctrl+page down): %s", len(titles), strings.Join(titles, " · "))},
		Ref: -1}
}

// tabTitle is the title of a tab left out, cut to 40 characters.
func tabTitle(s string) string {
	if t := []rune(s); len(t) > 40 {
		return string(t[:40]) + "…"
	}
	return s
}

// treeCenter is where an element is clicked: the middle of its visible part (its frame cut to the visible part of
// its parents, clip, as the frame the tree reports), else of its whole frame (nothing visible: a last resort).
func treeCenter(frame, clip treeRect) treeRect {
	f := frame.intersect(clip)
	if f.W == 0 {
		f = frame
	}
	return treeRect{X: f.X + f.W/2, Y: f.Y + f.H/2}
}

// treeOffScreen is the error of a tree asked for a window that lies entirely outside the chosen screen (scr, the
// screen of the latest screenshot, whose space the frames are in): nothing of it could be listed, so the tree would
// look empty; nil when the window is (partly) on that screen or its frame is unknown.
func treeOffScreen(win, scr treeRect) error {
	if win.W <= 0 || win.H <= 0 || scr.W <= 0 || scr.H <= 0 || win.intersect(scr).W > 0 {
		return nil
	}
	return &opError{"other_screen", "the window is on another screen than the latest screenshot (its frames would be " +
		"outside it): take a screenshot of the screen it is on (screenshot follows the window in front; screenshot " +
		"with display for another one), then ui_tree again"}
}

// treeScale is the factor from an app's accessibility coordinates to X pixels, measured on its window: e is the
// window's frame as the accessibility API reports it, wins the X frames of the same process's windows. 1 unless one
// window is a usual scale factor bigger in size and position (GDK_SCALE / QT_SCALE_FACTOR); 1 as soon as one matches
// 1:1.
func treeScale(e treeRect, wins []treeRect) float64 {
	if e.W <= 0 || e.H <= 0 {
		return 1
	}
	best := 1.0
	for _, w := range wins {
		kx, ky := w.W/e.W, w.H/e.H
		if math.Abs(kx-1) < 0.15 && math.Abs(ky-1) < 0.15 {
			return 1
		}
		for _, f := range []float64{1.25, 1.5, 1.75, 2, 2.5, 3} {
			// same size times f, and the same place times f (a window manager's frame moves it a little)
			if math.Abs(kx-f) < 0.08 && math.Abs(ky-f) < 0.08 && math.Abs(w.X-e.X*f) <= 80 && math.Abs(w.Y-e.Y*f) <= 80 {
				best = f
			}
		}
	}
	return best
}
