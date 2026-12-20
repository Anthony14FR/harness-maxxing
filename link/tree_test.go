package main

import (
	"strings"
	"testing"
)

func TestTreeRole(t *testing.T) {
	for _, c := range []struct {
		role uint32
		name string
		want string
	}{
		{rPushButton, "push button", "Button"},
		{rEntry, "entry", "TextField"},
		{rLabel, "label", "StaticText"},
		{rPageTab, "page tab", "Tab"},
		{rDocWeb, "document web", "WebArea"},
		{77, "editbar", "Editbar"},
		{999, "tool-tip window", "ToolTipWindow"},
		{999, "", "Unknown"},
	} {
		if got := treeRole(c.role, c.name); got != c.want {
			t.Errorf("treeRole(%d, %q) = %q, want %q", c.role, c.name, got, c.want)
		}
	}
}

func bits(l ...int) uint64 {
	var s uint64
	for _, b := range l {
		s |= 1 << b
	}
	return s
}

func TestTreeKeep(t *testing.T) {
	scr := treeRect{100, 0, 1000, 500} // the second screen of a desktop, captured at half size
	shown := bits(stEnabled, stSensitive, stShowing, stVisible)
	// a button: kept, frame moved to the screen and halved
	n, act, _, down := treeKeep(treeInfo{Role: rPushButton, Name: "OK", States: shown | bits(stFocused),
		Frame: treeRect{300, 100, 80, 30}, HasFrame: true}, scr, scr, 500, 250)
	if n == nil || !act || !down || n["role"] != "Button" || n["text"] != "OK" || n["click"] != true || n["focus"] != true {
		t.Fatalf("button: %v %v", n, act)
	}
	if b := n["b"].([]int); b[0] != 100 || b[1] != 50 || b[2] != 40 || b[3] != 15 {
		t.Fatalf("frame %v", b)
	}
	// GTK's entry: role text, single line, editable: a TextField with its placeholder, and its content as text
	n, _, _, _ = treeKeep(treeInfo{Role: rText, States: shown | bits(stEditable, 26, stFocusable), Text: "abc",
		Placeholder: "Your name", Frame: treeRect{200, 10, 100, 20}, HasFrame: true}, scr, scr, 1000, 500)
	if n["role"] != "TextField" || n["edit"] != true || n["text"] != "abc" || n["desc"] != "Your name" {
		t.Fatalf("entry: %v", n)
	}
	// a password field never shows its content
	n, _, _, _ = treeKeep(treeInfo{Role: rPasswordText, States: shown | bits(stEditable), Text: "secret",
		Frame: treeRect{200, 10, 100, 20}, HasFrame: true}, scr, scr, 1000, 500)
	if n["text"] != nil || !strings.Contains(n["desc"].(string), "password") {
		t.Fatalf("password: %v", n)
	}
	// disabled: listed, not clickable
	n, act, _, _ = treeKeep(treeInfo{Role: rPushButton, Name: "Save", States: bits(stShowing, stVisible),
		Frame: treeRect{200, 10, 100, 20}, HasFrame: true}, scr, scr, 1000, 500)
	if n == nil || act || n["click"] != nil || n["text"] != "Save" {
		t.Fatalf("disabled button: %v", n)
	}
	// hidden (not showing): neither it nor its children
	n, _, _, down = treeKeep(treeInfo{Role: rPanel, States: bits(stEnabled), Frame: treeRect{200, 10, 100, 20}, HasFrame: true},
		scr, scr, 1000, 500)
	if n != nil || down {
		t.Fatal("a hidden panel is read")
	}
	// outside its scroll area: dropped; a scroll area clips its children
	clip := treeRect{200, 100, 300, 100}
	n, _, _, _ = treeKeep(treeInfo{Role: rPushButton, Name: "Far", States: shown, Frame: treeRect{200, 400, 50, 20}, HasFrame: true},
		clip, scr, 1000, 500)
	if n != nil {
		t.Fatal("an element outside its clip is listed")
	}
	_, _, cc, _ := treeKeep(treeInfo{Role: rScrollPane, States: shown, Frame: treeRect{250, 50, 100, 100}, HasFrame: true},
		clip, scr, 1000, 500)
	if cc != (treeRect{250, 100, 100, 50}) {
		t.Fatalf("scroll clip %v", cc)
	}
	// a nameless panel is not listed but read; an element without frame is read too
	if n, _, _, down = treeKeep(treeInfo{Role: rPanel, States: shown, Frame: treeRect{200, 10, 100, 20}, HasFrame: true},
		scr, scr, 1000, 500); n != nil || !down {
		t.Fatal("panel")
	}
	if n, _, _, down = treeKeep(treeInfo{Role: rSection, States: shown}, scr, scr, 1000, 500); n != nil || !down {
		t.Fatal("frameless section")
	}
	// an image: its name as description
	n, _, _, _ = treeKeep(treeInfo{Role: rImage, Name: "Logo", States: shown, Frame: treeRect{200, 10, 100, 20}, HasFrame: true},
		scr, scr, 1000, 500)
	if n["role"] != "Image" || n["desc"] != "Logo" || n["text"] != nil {
		t.Fatalf("image %v", n)
	}
}

func TestTreeDedupeLimitTabs(t *testing.T) {
	c := func(role, text string, b []int, act bool) treeCand {
		n := map[string]any{"role": role, "b": b}
		if text != "" {
			n["text"] = text
		}
		return treeCand{Node: n, Act: act}
	}
	out := treeDedupe([]treeCand{
		c("Button", "OK", []int{10, 10, 100, 30}, true),
		c("StaticText", "OK", []int{20, 15, 30, 10}, false), // the label of the button
		c("Cell", "", []int{0, 100, 10, 10}, true),
		c("Cell", "", []int{0, 100, 10, 10}, true), // the same twice
		c("StaticText", "OK", []int{300, 300, 30, 10}, false),
	})
	if len(out) != 3 {
		t.Fatalf("dedupe: %d", len(out))
	}
	var many []treeCand
	for i := 0; i < 10; i++ {
		many = append(many, c("StaticText", "t", []int{i, 0, 1, 1}, false), c("Button", "b", []int{i, 1, 1, 1}, true))
	}
	l := treeLimit(many, 12)
	acts := 0
	for _, x := range l {
		if x.Act {
			acts++
		}
	}
	if len(l) != 12 || acts != 10 || l[0].Act || !l[1].Act {
		t.Fatalf("limit: %d elements, %d acting", len(l), acts)
	}
	line := treeTabsLine([]string{"Mail", tabTitle(strings.Repeat("x", 60))}, treeRect{0, 0, 200, 30}, treeRect{0, 0, 1000, 500}, 500, 250)
	if line.Ref != -1 || !strings.HasPrefix(line.Node["text"].(string), "2 other tabs") || !strings.Contains(line.Node["text"].(string), "…") {
		t.Fatalf("tabs line %v", line.Node)
	}
}

func TestTreeCenterIsInTheVisiblePart(t *testing.T) {
	// a tall field of which only the top 20 pixels show in a scroll pane: the click goes there, not below the pane
	pane := treeRect{0, 100, 400, 200}
	c := treeCenter(treeRect{10, 280, 300, 400}, pane)
	if c.X != 160 || c.Y != 290 {
		t.Fatalf("center %+v", c)
	}
	if c := treeCenter(treeRect{10, 500, 20, 20}, pane); c.X != 20 || c.Y != 510 {
		t.Fatalf("nothing visible: the whole frame's middle, %+v", c)
	}
}

func TestTreeOffScreen(t *testing.T) {
	scr := treeRect{0, 0, 1920, 1080}
	if treeOffScreen(treeRect{100, 100, 800, 600}, scr) != nil || treeOffScreen(treeRect{1800, 100, 800, 600}, scr) != nil {
		t.Fatal("a window (partly) on the screen")
	}
	if treeOffScreen(treeRect{}, scr) != nil {
		t.Fatal("no frame: no verdict")
	}
	err := treeOffScreen(treeRect{2000, 100, 800, 600}, scr)
	if e, ok := err.(*opError); !ok || e.Code != "other_screen" {
		t.Fatalf("a window on another screen: %v", err)
	}
}

func TestTreeScale(t *testing.T) {
	e := treeRect{60, 80, 420, 200}
	if k := treeScale(e, []treeRect{{120, 160, 842, 401}}); k != 2 {
		t.Fatalf("200%%: %v", k)
	}
	if k := treeScale(e, []treeRect{{60, 80, 422, 210}, {120, 160, 842, 401}}); k != 1 {
		t.Fatalf("a window 1:1: %v", k)
	}
	if k := treeScale(e, []treeRect{{900, 700, 842, 401}}); k != 1 {
		t.Fatalf("a window twice the size elsewhere (another window of the app): %v", k)
	}
	if k := treeScale(treeRect{}, []treeRect{{0, 0, 10, 10}}); k != 1 {
		t.Fatal("no frame")
	}
}
