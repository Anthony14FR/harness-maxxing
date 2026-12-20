package main

// Pure part of the Windows element tree (ax_windows.go, UI Automation): what one element becomes in the list sent to
// the server, in the same format as the Mac tree (ax_darwin.go) - {id, role, text, desc, b: [x, y, w, h] in the space
// of the latest screenshot, click, edit, focus} - so that the server (devices/tools.py) and Claude read the same
// thing on both. No OS call here: tested on every platform.

import (
	"fmt"
	"strings"
)

const (
	utMaxVisit   = 5000 // elements read at most per tree (ax_darwin.go axMaxVisit)
	utMaxDepth   = 60
	utMaxOut     = 300 // elements sent to the server (its own limit)
	utTabsShown  = 6   // a tab bar of more tabs lists only the selected one, the others in one summary line
	utMaxText    = 300 // characters of a text or a description
	utGoneInTree = "an element of an older tree (ids change with every ui_tree): call ui_tree again"
)

// UI Automation control type ids (UIAutomationClient.h, UIA_*ControlTypeId).
const (
	uiaButton       = 50000
	uiaCalendar     = 50001
	uiaCheckBox     = 50002
	uiaComboBox     = 50003
	uiaEdit         = 50004
	uiaHyperlink    = 50005
	uiaImage        = 50006
	uiaListItem     = 50007
	uiaList         = 50008
	uiaMenu         = 50009
	uiaMenuBar      = 50010
	uiaMenuItem     = 50011
	uiaProgressBar  = 50012
	uiaRadioButton  = 50013
	uiaScrollBar    = 50014
	uiaSlider       = 50015
	uiaSpinner      = 50016
	uiaStatusBar    = 50017
	uiaTab          = 50018
	uiaTabItem      = 50019
	uiaText         = 50020
	uiaToolBar      = 50021
	uiaToolTip      = 50022
	uiaTree         = 50023
	uiaTreeItem     = 50024
	uiaCustom       = 50025
	uiaGroup        = 50026
	uiaThumb        = 50027
	uiaDataGrid     = 50028
	uiaDataItem     = 50029
	uiaDocument     = 50030
	uiaSplitButton  = 50031
	uiaWindow       = 50032
	uiaPane         = 50033
	uiaHeader       = 50034
	uiaHeaderItem   = 50035
	uiaTable        = 50036
	uiaTitleBar     = 50037
	uiaSeparator    = 50038
	uiaSemanticZoom = 50039
	uiaAppBar       = 50040
)

// utRoles names the UI Automation control types with the role names of the Mac tree (AXButton -> "Button"...), so
// that Claude reads one vocabulary on both systems.
var utRoles = map[int]string{
	uiaButton: "Button", uiaCalendar: "Group", uiaCheckBox: "CheckBox", uiaComboBox: "ComboBox", uiaEdit: "TextField",
	uiaHyperlink: "Link", uiaImage: "Image", uiaListItem: "Row", uiaList: "List", uiaMenu: "Menu", uiaMenuBar: "MenuBar",
	uiaMenuItem: "MenuItem", uiaProgressBar: "ProgressIndicator", uiaRadioButton: "RadioButton", uiaScrollBar: "ScrollBar",
	uiaSlider: "Slider", uiaSpinner: "Incrementor", uiaStatusBar: "Group", uiaTab: "TabGroup", uiaTabItem: "Tab",
	uiaText: "StaticText", uiaToolBar: "Toolbar", uiaToolTip: "Help", uiaTree: "Outline", uiaTreeItem: "Row",
	uiaCustom: "Group", uiaGroup: "Group", uiaThumb: "ValueIndicator", uiaDataGrid: "Table", uiaDataItem: "Row",
	uiaDocument: "WebArea", uiaSplitButton: "MenuButton", uiaWindow: "Window", uiaPane: "Group", uiaHeader: "Group",
	uiaHeaderItem: "Button", uiaTable: "Table", uiaTitleBar: "Group", uiaSeparator: "Splitter",
	uiaSemanticZoom: "Group", uiaAppBar: "Toolbar",
}

var (
	// roles that act when pressed (as clickRoles of the Mac tree)
	utClickRoles = utSet("Button", "CheckBox", "RadioButton", "MenuButton", "MenuItem", "Link", "ComboBox",
		"Incrementor", "Slider", "Tab", "Row")
	// roles kept only for their text when they are a text (StaticText, Heading), or an image with a description
	utTextRoles = utSet("StaticText", "Heading", "Image", "Group", "WebArea", "List", "Table", "Outline", "ScrollArea",
		"Sheet", "Dialog", "Window", "Toolbar", "TabGroup", "ValueIndicator", "MenuBar", "Menu", "ScrollBar", "Splitter")
	// a real click rather than a UI Automation pattern: they open a menu (the pattern call would wait for it) or take
	// the keyboard focus
	utClickFirst = utSet("ComboBox", "MenuButton", "TextField", "TextArea")
)

func utSet(l ...string) map[string]bool {
	m := map[string]bool{}
	for _, s := range l {
		m[s] = true
	}
	return m
}

// utRect is a rectangle in pixels (the virtual desktop of Windows, or the screenshot).
type utRect struct{ X, Y, W, H float64 }

func (r utRect) empty() bool { return r.W <= 0 || r.H <= 0 }

func utIntersect(a, b utRect) utRect {
	x1, y1 := max(a.X, b.X), max(a.Y, b.Y)
	x2, y2 := min(a.X+a.W, b.X+b.W), min(a.Y+a.H, b.Y+b.H)
	if x2 <= x1 || y2 <= y1 {
		return utRect{}
	}
	return utRect{x1, y1, x2 - x1, y2 - y1}
}

// utScale maps a frame of the desktop (r) into the space sw x sh of a screenshot of the screen scr: [x, y, w, h].
func utScale(r, scr utRect, sw, sh float64) []int {
	if scr.empty() {
		return []int{0, 0, 0, 0}
	}
	return []int{int((r.X - scr.X) * sw / scr.W), int((r.Y - scr.Y) * sh / scr.H), int(r.W * sw / scr.W), int(r.H * sh / scr.H)}
}

// utInfo is what one UI Automation element says about itself (its cached properties).
type utInfo struct {
	Type                         int // control type id
	Name, Value, Help, Aria      string
	Rect                         utRect // desktop pixels; empty: none
	Enabled, Focused, Password   bool
	Offscreen                    bool
	Invoke, Toggle, Select, Expd bool // patterns available
	ValuePat, ReadOnly, Scroll   bool
	Selected                     int // SelectionItem.IsSelected: -1 unknown, 0, 1
}

// utRoleOf is the role shown for an element.
func utRoleOf(inf utInfo) string {
	if strings.EqualFold(inf.Aria, "heading") {
		return "Heading"
	}
	switch {
	case inf.Type == uiaPane && inf.Scroll:
		return "ScrollArea"
	case inf.Type == uiaDocument && inf.ValuePat && !inf.ReadOnly:
		return "TextArea" // a document one types into (Word, a rich text editor)
	case inf.Type == uiaWindow && inf.Aria == "dialog":
		return "Dialog"
	}
	if r, ok := utRoles[inf.Type]; ok {
		return r
	}
	return "Group"
}

// utEditable: an element that takes text.
func utEditable(inf utInfo) bool {
	switch inf.Type {
	case uiaEdit:
		return !inf.ReadOnly || !inf.ValuePat
	case uiaDocument, uiaComboBox:
		return inf.ValuePat && !inf.ReadOnly
	}
	return false
}

// utClips: the elements that clip what is inside them (a window, a scrolled area, a web page, a list).
func utClips(role string) bool {
	switch role {
	case "Window", "Dialog", "ScrollArea", "WebArea", "List", "Outline", "Table", "Sheet":
		return true
	}
	return false
}

func utCut(s string) string {
	s = strings.TrimSpace(s)
	if r := []rune(s); len(r) > utMaxText {
		s = string(r[:utMaxText])
	}
	return s
}

// utCand is one element of the list before ids: ref is the caller's handle of the element (-1: none, the summary
// line of the tabs), cx, cy its centre on the desktop.
type utCand struct {
	node   map[string]any
	ref    int
	act    bool
	cx, cy float64
}

// utNode turns one element into a line of the tree; ok false when it says nothing worth a line. clip is the visible
// part of its parents (desktop pixels), scr the screen of the screenshot, sw x sh its size. It also says whether the
// element is visible (its children are read only then, or when it has no frame) and the clip of its children.
func utNode(inf utInfo, clip, scr utRect, sw, sh float64) (c utCand, ok, visible bool, childClip utRect) {
	childClip = clip
	role := utRoleOf(inf)
	hasFrame := !inf.Rect.empty()
	visible = true
	var fr utRect
	if hasFrame {
		fr = utIntersect(inf.Rect, clip)
		visible = fr.W >= 2 && fr.H >= 2 && !inf.Offscreen
		if visible && utClips(role) {
			childClip = fr
		}
	} else if inf.Offscreen {
		visible = false
	}
	if !visible || !hasFrame {
		return c, false, visible, childClip
	}
	edit := inf.Enabled && utEditable(inf)
	act := inf.Enabled && (utClickRoles[role] || edit || inf.Invoke || inf.Toggle || inf.Expd || inf.Select)
	if role == "Row" && !(inf.Invoke || inf.Select || inf.Toggle || inf.Expd) {
		act = false // a row of a list that cannot be chosen: only its text
	}
	name, value, help := utCut(inf.Name), utCut(inf.Value), utCut(inf.Help)
	var text, desc string
	switch {
	case utEditable(inf):
		if !inf.Password {
			text = value
		}
		desc = name
		if desc == "" {
			desc = help
		}
	case role == "Image":
		desc = name
		if desc == "" {
			desc = help
		}
	default:
		text = name
		if text == "" && !inf.Password {
			text = value
		}
		desc = help
	}
	if inf.Password {
		desc = strings.TrimSpace(desc + " password field")
	}
	if !(act || ((text != "" || desc != "") && !utTextRoles[role]) ||
		(utTextRoles[role] && text != "" && (role == "StaticText" || role == "Heading")) || (role == "Image" && desc != "")) {
		return c, false, visible, childClip
	}
	n := map[string]any{"role": role, "b": utScale(fr, scr, sw, sh)}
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
	if inf.Focused {
		n["focus"] = true
	}
	return utCand{node: n, ref: -1, act: act || edit, cx: fr.X + fr.W/2, cy: fr.Y + fr.H/2}, true, visible, childClip
}

// utDedupe drops what repeats in a tree (ax_darwin.go dedupe): the same element twice (same role, text and frame), and
// a text that only repeats the element that holds it (the label of a link or a button). The refs of the dropped
// elements are returned (the caller releases them).
func utDedupe(out []utCand) (kept []utCand, dropped []int) {
	seen := map[string]bool{}
	var lastText string
	var lastB []int
	for _, c := range out {
		n := c.node
		text, _ := n["text"].(string)
		desc, _ := n["desc"].(string)
		b, _ := n["b"].([]int)
		key := fmt.Sprint(n["role"], "|", text, "|", desc, "|", b)
		inside := len(b) == 4 && len(lastB) == 4 && b[0] >= lastB[0] && b[1] >= lastB[1] &&
			b[0]+b[2] <= lastB[0]+lastB[2] && b[1]+b[3] <= lastB[1]+lastB[3]
		label := !c.act && n["role"] == "StaticText" && text != "" && text == lastText && inside
		if seen[key] || label {
			if c.ref >= 0 {
				dropped = append(dropped, c.ref)
			}
			continue
		}
		seen[key] = true
		if c.act || n["role"] == "Heading" {
			lastText, lastB = text, b
			if lastText == "" {
				lastText = desc
			}
		}
		kept = append(kept, c)
	}
	return kept, dropped
}

// utLimit keeps at most max lines: every element that acts first, then the texts, in their order.
func utLimit(out []utCand, max int) (kept []utCand, dropped []int) {
	if len(out) <= max {
		return out, nil
	}
	room := max
	for _, c := range out {
		if c.act {
			room--
		}
	}
	for _, c := range out {
		if (c.act || room > 0) && len(kept) < max {
			if !c.act {
				room--
			}
			kept = append(kept, c)
			continue
		}
		if c.ref >= 0 {
			dropped = append(dropped, c.ref)
		}
	}
	return kept, dropped
}

// utTabsLine is the summary line of the tabs left out of a long tab bar (a browser's).
func utTabsLine(titles []string, frame, scr utRect, sw, sh float64, switchKeys string) utCand {
	fr := utIntersect(frame, scr)
	n := map[string]any{"role": "StaticText", "b": utScale(fr, scr, sw, sh),
		"text": fmt.Sprintf("%d other tabs (switch: %s or the tab search button): %s", len(titles), switchKeys,
			strings.Join(titles, " · "))}
	return utCand{node: n, ref: -1, cx: fr.X + fr.W/2, cy: fr.Y + fr.H/2}
}

// utTabTitle is how a left-out tab is named in that line.
func utTabTitle(name string) string {
	if t := []rune(strings.TrimSpace(name)); len(t) > 40 {
		return string(t[:40]) + "…"
	}
	return strings.TrimSpace(name)
}

// utNumber gives the ids ("<gen>.<n>", as on the Mac) and returns the list sent to the server.
func utNumber(out []utCand, gen int) []map[string]any {
	l := make([]map[string]any, 0, len(out))
	for k, c := range out {
		c.node["id"] = fmt.Sprintf("%d.%d", gen, k+1)
		l = append(l, c.node)
	}
	return l
}
