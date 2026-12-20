package main

import (
	"reflect"
	"strings"
	"testing"
)

var utScr = utRect{1920, 0, 1920, 1080} // a second screen, right of the main one

func TestUtScaleMapsDesktopToScreenshot(t *testing.T) {
	// a 1920x1080 screen shot at 1280x720: two thirds
	got := utScale(utRect{1920 + 300, 150, 600, 90}, utScr, 1280, 720)
	if want := []int{200, 100, 400, 60}; !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
	if got := utScale(utRect{10, 10, 5, 5}, utRect{}, 100, 100); !reflect.DeepEqual(got, []int{0, 0, 0, 0}) {
		t.Fatalf("empty screen: %v", got)
	}
}

func TestUtNodeButton(t *testing.T) {
	inf := utInfo{Type: uiaButton, Name: "Save", Enabled: true, Invoke: true, Focused: true,
		Rect: utRect{1920 + 100, 200, 80, 30}, Selected: -1}
	c, ok, visible, _ := utNode(inf, utScr, utScr, 1920, 1080)
	if !ok || !visible {
		t.Fatal("a button is kept")
	}
	want := map[string]any{"role": "Button", "b": []int{100, 200, 80, 30}, "text": "Save", "click": true, "focus": true}
	if !reflect.DeepEqual(c.node, want) {
		t.Fatalf("got %v", c.node)
	}
	if !c.act || c.cx != 1920+140 || c.cy != 215 {
		t.Fatalf("act %v centre %v,%v", c.act, c.cx, c.cy)
	}
}

func TestUtNodeEditShowsValueAndLabel(t *testing.T) {
	inf := utInfo{Type: uiaEdit, Name: "Search", Value: "cats", ValuePat: true, Enabled: true,
		Rect: utRect{1920, 10, 300, 24}, Selected: -1}
	c, ok, _, _ := utNode(inf, utScr, utScr, 1920, 1080)
	if !ok || c.node["role"] != "TextField" || c.node["text"] != "cats" || c.node["desc"] != "Search" ||
		c.node["edit"] != true || c.node["click"] != true {
		t.Fatalf("got %v", c.node)
	}
	// a password field never shows its value
	inf.Password, inf.Value = true, "hunter2"
	c, _, _, _ = utNode(inf, utScr, utScr, 1920, 1080)
	if _, has := c.node["text"]; has || !strings.Contains(c.node["desc"].(string), "password field") {
		t.Fatalf("password: %v", c.node)
	}
	// read-only: no edit
	inf = utInfo{Type: uiaEdit, Value: "x", ValuePat: true, ReadOnly: true, Enabled: true, Rect: utRect{1920, 0, 10, 10}}
	c, _, _, _ = utNode(inf, utScr, utScr, 1920, 1080)
	if c.node["edit"] == true {
		t.Fatalf("read-only edit: %v", c.node)
	}
}

func TestUtNodeContainersAndTexts(t *testing.T) {
	cases := []struct {
		inf  utInfo
		keep bool
		role string
	}{
		{utInfo{Type: uiaPane, Name: "Main"}, false, ""},                                  // a named pane: a container
		{utInfo{Type: uiaWindow, Name: "Notepad"}, false, ""},                             // the window title
		{utInfo{Type: uiaText, Name: "Hello"}, true, "StaticText"},                        // a text
		{utInfo{Type: uiaText, Name: "Intro", Aria: "heading"}, true, "Heading"},          // a web heading
		{utInfo{Type: uiaImage, Name: "Logo"}, true, "Image"},                             // an image with a label
		{utInfo{Type: uiaImage}, false, ""},                                               // without
		{utInfo{Type: uiaProgressBar, Name: "Download"}, true, "ProgressIndicator"},       // says something
		{utInfo{Type: uiaListItem, Name: "a.txt"}, true, "Row"},                           // a row: its text
		{utInfo{Type: uiaListItem, Name: "a.txt", Select: true, Enabled: true}, true, ""}, // chosen: acts
		{utInfo{Type: uiaMenuBar, Name: "Application"}, false, ""},
		{utInfo{Type: uiaDocument, Name: "Page"}, false, ""}, // a web area
	}
	for i, c := range cases {
		c.inf.Rect, c.inf.Selected = utRect{1920, 0, 50, 20}, -1
		got, ok, _, _ := utNode(c.inf, utScr, utScr, 1920, 1080)
		if ok != c.keep || (c.role != "" && got.node["role"] != c.role) {
			t.Errorf("case %d: kept %v %v", i, ok, got.node)
		}
	}
	// a row that cannot be chosen does not say click
	got, _, _, _ := utNode(utInfo{Type: uiaListItem, Name: "a", Enabled: true, Rect: utRect{1920, 0, 50, 20}}, utScr, utScr, 1920, 1080)
	if got.node["click"] == true {
		t.Errorf("row: %v", got.node)
	}
	got, _, _, _ = utNode(utInfo{Type: uiaListItem, Name: "a", Enabled: true, Select: true, Rect: utRect{1920, 0, 50, 20}}, utScr, utScr, 1920, 1080)
	if got.node["click"] != true {
		t.Errorf("selectable row: %v", got.node)
	}
}

func TestUtNodeClipping(t *testing.T) {
	// outside the screen (on the main one): not visible, children not read
	_, ok, visible, _ := utNode(utInfo{Type: uiaButton, Name: "x", Enabled: true, Rect: utRect{10, 10, 50, 20}}, utScr, utScr, 1920, 1080)
	if ok || visible {
		t.Fatal("a button on another screen is left out")
	}
	// off screen (scrolled away)
	_, ok, visible, _ = utNode(utInfo{Type: uiaButton, Name: "x", Enabled: true, Offscreen: true, Rect: utRect{1930, 10, 50, 20}}, utScr, utScr, 1920, 1080)
	if ok || visible {
		t.Fatal("an off-screen element is left out")
	}
	// no frame: not listed, but its children are read
	_, ok, visible, _ = utNode(utInfo{Type: uiaGroup}, utScr, utScr, 1920, 1080)
	if ok || !visible {
		t.Fatal("no frame: children read")
	}
	// a scrolled pane clips its children
	_, _, _, clip := utNode(utInfo{Type: uiaPane, Scroll: true, Rect: utRect{2000, 100, 400, 300}}, utScr, utScr, 1920, 1080)
	if clip != (utRect{2000, 100, 400, 300}) {
		t.Fatalf("clip %v", clip)
	}
	c, ok, _, _ := utNode(utInfo{Type: uiaButton, Name: "half", Enabled: true, Invoke: true, Rect: utRect{2350, 350, 100, 100}}, clip, utScr, 1920, 1080)
	if !ok || !reflect.DeepEqual(c.node["b"], []int{430, 350, 50, 50}) {
		t.Fatalf("clipped frame: %v", c.node)
	}
	// a plain group does not clip
	_, _, _, clip = utNode(utInfo{Type: uiaGroup, Rect: utRect{2000, 100, 10, 10}}, utScr, utScr, 1920, 1080)
	if clip != utScr {
		t.Fatalf("group clip %v", clip)
	}
}

func TestUtRoles(t *testing.T) {
	for _, c := range []struct {
		inf  utInfo
		want string
	}{
		{utInfo{Type: uiaHyperlink}, "Link"}, {utInfo{Type: uiaTabItem}, "Tab"}, {utInfo{Type: uiaTab}, "TabGroup"},
		{utInfo{Type: uiaPane}, "Group"}, {utInfo{Type: uiaPane, Scroll: true}, "ScrollArea"},
		{utInfo{Type: uiaDocument}, "WebArea"}, {utInfo{Type: uiaDocument, ValuePat: true}, "TextArea"},
		{utInfo{Type: 12345}, "Group"}, {utInfo{Type: uiaSplitButton}, "MenuButton"},
	} {
		if got := utRoleOf(c.inf); got != c.want {
			t.Errorf("%d: %s, want %s", c.inf.Type, got, c.want)
		}
	}
}

func cand(role, text string, b []int, act bool, ref int) utCand {
	n := map[string]any{"role": role, "b": b}
	if text != "" {
		n["text"] = text
	}
	return utCand{node: n, ref: ref, act: act}
}

func TestUtDedupe(t *testing.T) {
	out := []utCand{
		cand("Link", "Docs", []int{0, 0, 100, 20}, true, 0),
		cand("StaticText", "Docs", []int{5, 2, 50, 16}, false, 1), // the link's own label
		cand("Row", "", []int{0, 30, 100, 20}, false, 2),
		cand("Row", "", []int{0, 30, 100, 20}, false, 3),           // the same empty row twice
		cand("StaticText", "Docs", []int{0, 60, 50, 16}, false, 4), // the same word elsewhere: kept
	}
	kept, dropped := utDedupe(out)
	if len(kept) != 3 || !reflect.DeepEqual(dropped, []int{1, 3}) {
		t.Fatalf("kept %d dropped %v", len(kept), dropped)
	}
}

func TestUtLimitKeepsActionsFirst(t *testing.T) {
	var out []utCand
	for i := 0; i < 10; i++ {
		out = append(out, cand("StaticText", "t", []int{i, 0, 1, 1}, i%3 == 0, i))
	}
	kept, dropped := utLimit(out, 6)
	if len(kept) != 6 {
		t.Fatalf("kept %d", len(kept))
	}
	acts := 0
	for _, c := range kept {
		if c.act {
			acts++
		}
	}
	if acts != 4 || len(dropped) != 4 {
		t.Fatalf("acts %d dropped %v", acts, dropped)
	}
	if k, d := utLimit(out[:3], 6); len(k) != 3 || d != nil {
		t.Fatal("under the limit: unchanged")
	}
}

func TestUtTabsLineAndIDs(t *testing.T) {
	c := utTabsLine([]string{"Mail", utTabTitle(strings.Repeat("x", 50))}, utRect{1920, 0, 200, 30}, utScr, 1920, 1080, "ctrl+1..9")
	text := c.node["text"].(string)
	if !strings.HasPrefix(text, "2 other tabs (switch: ctrl+1..9") || !strings.Contains(text, "Mail · "+strings.Repeat("x", 40)+"…") {
		t.Fatalf("text %q", text)
	}
	l := utNumber([]utCand{c, cand("Button", "OK", []int{0, 0, 1, 1}, true, 0)}, 7)
	if l[0]["id"] != "7.1" || l[1]["id"] != "7.2" {
		t.Fatalf("ids %v %v", l[0]["id"], l[1]["id"])
	}
}
