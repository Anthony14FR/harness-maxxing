package main

// Tests of apptarget.go: private mode setting, app names, screen signature.

import (
	"context"
	"image"
	"image/color"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestParsePrivate(t *testing.T) {
	for in, want := range map[string]string{`"Google Chrome"`: "Google Chrome", "Notes": "Notes", "off": "", "OFF": ""} {
		got, ok := parsePrivate([]string{in})
		if !ok || got != want {
			t.Errorf("parsePrivate(%q) = %q, %v", in, got, ok)
		}
	}
	if _, ok := parsePrivate(nil); ok {
		t.Error("no words: only a question")
	}
}

func TestMatchApp(t *testing.T) {
	yes := []string{"Google Chrome", "google chrome", "/Applications/Google Chrome.app", "/Applications/Google Chrome.app/"}
	for _, n := range yes {
		if !matchApp(n, "Google Chrome") {
			t.Errorf("%q should match", n)
		}
	}
	for _, n := range []string{"", "Chrome", "/Applications/Safari.app", "Google Chrome Canary"} {
		if matchApp(n, "Google Chrome") {
			t.Errorf("%q should not match", n)
		}
	}
}

func TestMatchAppSameOnBothSides(t *testing.T) {
	for _, c := range [][2]string{
		{"TextEdit.app", "TextEdit.app"}, {"TextEdit", "TextEdit.app"}, {"/Applications/TextEdit.app", "TextEdit.app"},
		{`C:\Windows\System32\notepad.exe`, "Notepad"}, {"Accessories/Notepad", "notepad.exe"},
		{"org.gnome.TextEditor.desktop", "org.gnome.TextEditor"},
	} {
		if !matchApp(c[0], c[1]) || !matchApp(c[1], c[0]) {
			t.Errorf("%q and %q are the same app", c[0], c[1])
		}
	}
	if matchApp("TextEdit.app", "Text") || matchApp("", "") {
		t.Error("different apps")
	}
}

// TestPrivateGateOwnApp: the private app chosen by one name is never refused under another of its names (an id of
// the app list, its process), and a tree read in it lends its ids.
func TestPrivateGateOwnApp(t *testing.T) {
	oa, of, ol := gateAppPID, gateFrontPID, gateApps
	t.Cleanup(func() { gateAppPID, gateFrontPID, gateApps = oa, of, ol })
	gateApps = func(backend) []app {
		return []app{{ID: "calc", Name: "Calculator"}, {ID: "notepad", Name: "Notepad"}, {ID: "/Applications/TextEdit.app", Name: "TextEdit"}}
	}
	gateAppPID = func(n string) int32 {
		switch appKey(n) {
		case "calculator", "calculatorapp":
			return 42
		}
		return 0
	}
	gateFrontPID = func() int32 { return 42 }
	a := &agent{priv: newPrivacy(t.TempDir())}
	if err := a.priv.set("Calculator"); err != nil {
		t.Fatal(err)
	}
	for _, r := range []request{
		{T: "open", App: "calc"},                                     // the app list's id of the chosen app
		{T: "input", A: "type", Text: "1", App: "CalculatorApp.exe"}, // its process
	} {
		r := r
		if err := a.privateGate(&r); err != nil {
			t.Fatalf("its own app refused: %+v: %v", r, err)
		}
	}
	for _, r := range []request{{T: "open", App: "notepad"}, {T: "input", A: "type", Text: "1", App: "Notepad"}} {
		r := r
		if a.privateGate(&r) == nil {
			t.Fatalf("another app allowed: %+v", r)
		}
	}
	if err := a.priv.set("TextEdit.app"); err != nil {
		t.Fatal(err)
	}
	r := request{T: "tree"}
	if err := a.privateGate(&r); err != nil {
		t.Fatal(err)
	}
	a.treeApp.Store(&r.App)
	if r := (request{T: "tap_node", Node: "1.1"}); a.privateGate(&r) != nil {
		t.Fatal("the ids of a tree of the private app itself (TextEdit.app) refused")
	}
	if r := (request{T: "open", App: "/Applications/TextEdit.app"}); a.privateGate(&r) != nil {
		t.Fatal("open of the private app by its path refused")
	}
}

func TestPrivacyFileAndReload(t *testing.T) {
	dir := t.TempDir()
	p := newPrivacy(dir)
	if p.get() != "" {
		t.Fatal("off by default")
	}
	if err := p.set("Notes"); err != nil || p.get() != "Notes" {
		t.Fatalf("set: %v %q", err, p.get())
	}
	if st, err := os.Stat(filepath.Join(dir, privateName)); err != nil || st.Mode().Perm() != 0o600 {
		t.Fatalf("file: %v", err)
	}
	// another terminal turns it off
	time.Sleep(10 * time.Millisecond)
	if code := cliPrivate(dir, []string{"off"}); code != 0 {
		t.Fatal("cli off")
	}
	if !p.reload() || p.get() != "" {
		t.Fatalf("reload: %q", p.get())
	}
	if p.reload() {
		t.Fatal("nothing changed")
	}
	var nilP *privacy
	if nilP.get() != "" || nilP.reload() {
		t.Fatal("nil-safe")
	}
}

func TestThumbSig(t *testing.T) {
	a := image.NewRGBA(image.Rect(0, 0, 640, 400))
	b := image.NewRGBA(image.Rect(0, 0, 640, 400))
	if thumbSig(a) != thumbSig(b) {
		t.Fatal("same screens, same signature")
	}
	b.Set(5, 5, color.White) // a blinking cursor: no change
	if thumbSig(a) != thumbSig(b) {
		t.Fatal("one pixel must not count")
	}
	for y := 0; y < 200; y++ { // half of the screen redrawn: a change
		for x := 0; x < 640; x++ {
			b.Set(x, y, color.White)
		}
	}
	if thumbSig(a) == thumbSig(b) {
		t.Fatal("a page that loads must count")
	}
}

func TestPrivateGateRefusesOtherApps(t *testing.T) {
	a := &agent{priv: newPrivacy(t.TempDir())}
	r := request{T: "open", App: "Safari"}
	if err := a.privateGate(&r); err != nil {
		t.Fatal("off: everything allowed")
	}
	if err := a.priv.set("Notes"); err != nil {
		t.Fatal(err)
	}
	if err := a.privateGate(&r); err == nil {
		t.Fatal("another app must be refused")
	}
	r = request{T: "open", App: "/System/Applications/Notes.app"}
	if err := a.privateGate(&r); err != nil {
		t.Fatalf("the private app may be opened: %v", err)
	}
	r = request{T: "tree"}
	if err := a.privateGate(&r); err != nil || r.App != "Notes" {
		t.Fatalf("tree is forced on the private app: %v %q", err, r.App)
	}
	if privateSupported {
		return // input on a Mac depends on what runs
	}
	x, y := 10.0, 10.0
	r = request{T: "input", A: "click", X: &x, Y: &y}
	if err := a.privateGate(&r); err == nil {
		t.Fatal("input refused when the app cannot be found")
	}
	img := image.NewRGBA(image.Rect(0, 0, 10, 10))
	img.Set(1, 1, color.White)
	m, err := a.shotMask(img)
	if err != nil || m.(*image.RGBA).RGBAAt(1, 1).R != 0 {
		t.Fatal("app not running: the capture is masked entirely")
	}
}

func TestPrivateGateKeysStayInTheApp(t *testing.T) {
	a := &agent{priv: newPrivacy(t.TempDir())}
	if err := a.priv.set("Notes"); err != nil {
		t.Fatal(err)
	}
	oa, of := gateAppPID, gateFrontPID
	t.Cleanup(func() { gateAppPID, gateFrontPID = oa, of })
	gateAppPID = func(n string) int32 { // only the private app runs
		if matchApp(n, "Notes") {
			return 42
		}
		return 0
	}
	gateFrontPID = func() int32 { return 42 } // the private app is in front
	for _, r := range []request{
		{T: "input", A: "type", Text: "x", App: "Mail"}, // background keys to another app
		{T: "input", A: "key", Keys: "enter", App: "Terminal"},
		{T: "input", A: "key", Keys: "alt+tab"}, // system shortcuts, every system
		{T: "input", A: "key", Keys: "ctrl+alt+t"},
		{T: "input", A: "key", Keys: "a b ctrl+esc"}, // one combo of a sequence is enough
		{T: "tap_node", Node: "1.2"},                 // no tree read in the private app yet
	} {
		r := r
		if err := a.privateGate(&r); err == nil {
			t.Fatalf("must be refused in private mode: %+v", r)
		}
	}
	other := "Mail"
	a.treeApp.Store(&other)
	if r := (request{T: "set_text", Node: "1.2", Text: "x"}); a.privateGate(&r) == nil {
		t.Fatal("ids of a tree of another app must be refused")
	}
	r := request{T: "tree"}
	if err := a.privateGate(&r); err != nil {
		t.Fatal(err)
	}
	a.treeApp.Store(&r.App) // what the handler stores after the tree it forced
	for _, r := range []request{
		{T: "tap_node", Node: "1.2"},
		{T: "input", A: "type", Text: "x"},
		{T: "input", A: "key", Keys: "ctrl+c"},
		{T: "input", A: "type", Text: "x", App: "Notes"},
	} {
		r := r
		if err := a.privateGate(&r); err != nil {
			t.Fatalf("the private app's own actions must pass: %+v: %v", r, err)
		}
	}
	gateFrontPID = func() int32 { return 7 }
	if r := (request{T: "input", A: "type", Text: "x"}); a.privateGate(&r) == nil {
		t.Fatal("keys to the app in front when it is another app")
	}
}

func TestSystemCombo(t *testing.T) {
	for _, c := range []struct {
		keys, goos string
		sys        bool
	}{
		{"cmd+space", "darwin", true}, {"cmd+tab", "darwin", true}, {"cmd+c", "darwin", false},
		{"ctrl+up", "darwin", true}, {"cmd", "windows", true}, {"win+r", "windows", true},
		{"super+t", "linux", true}, {"ctrl+c", "linux", false}, {"alt+f4", "windows", false},
		{"alt+f2", "linux", true}, {"ctrl+shift+esc", "windows", true}, {"enter", "darwin", false},
	} {
		if got := systemCombo(c.keys, c.goos) != ""; got != c.sys {
			t.Errorf("systemCombo(%q, %s) = %v, want %v", c.keys, c.goos, got, c.sys)
		}
	}
}

// treeFake is a backend with an element tree whose samples (settle) are counted apart from the trees Claude gets.
type treeFake struct {
	*fakeBackend
	sampleWait time.Duration
	samples    []time.Duration // the budget of each sample
	trees      int             // TreeOf / Tree: the trees that replace the element ids
}

func (f *treeFake) Info() backendInfo {
	i := f.fakeBackend.Info()
	i.Tree = true
	return i
}
func (f *treeFake) Tree(sw, sh float64) ([]map[string]any, error) { f.trees++; return nil, nil }
func (f *treeFake) TreeOf(app string, sw, sh float64) ([]map[string]any, error) {
	f.trees++
	return nil, nil
}
func (f *treeFake) TapNode(id string) error       { return nil }
func (f *treeFake) SetText(id, text string) error { return nil }
func (f *treeFake) TreeSample(app string, budget time.Duration) ([]map[string]any, error) {
	f.samples = append(f.samples, budget)
	time.Sleep(min(f.sampleWait, budget))
	return []map[string]any{{"id": "9.1", "role": "Button", "text": "Same"}}, nil
}

func TestSettleKeepsTheTreeIdsAndItsDeadline(t *testing.T) {
	f := &treeFake{fakeBackend: newFakeBackend(), sampleWait: 300 * time.Millisecond}
	a := &agent{be: f}
	t0 := time.Now()
	res, err := a.settle(context.Background(), request{MS: 700, App: "Notes"})
	took := time.Since(t0)
	if err != nil || res["changed"] != false {
		t.Fatalf("settle = %v, %v", res, err)
	}
	if f.trees != 0 || len(f.samples) == 0 {
		t.Fatalf("settle replaced the tree (%d) or never sampled (%d): the ids of the latest ui_tree must stay valid", f.trees, len(f.samples))
	}
	if took > 900*time.Millisecond { // 700 ms asked: a slow sample is cut to the time left, never a whole walk more
		t.Fatalf("settle took %v for 700 ms", took)
	}
	for _, b := range f.samples[1:] {
		if b > 700*time.Millisecond {
			t.Fatalf("a sample was given %v, more than the wait", b)
		}
	}
}

func TestTreeReadWalkBudget(t *testing.T) {
	if (treeRead{}).walk(2*time.Second) != 2*time.Second || (treeRead{budget: time.Second}).walk(2*time.Second) != time.Second ||
		(treeRead{budget: 3 * time.Second}).walk(2*time.Second) != 2*time.Second {
		t.Fatal("the walk keeps to the smaller of its own budget and the time left")
	}
}
