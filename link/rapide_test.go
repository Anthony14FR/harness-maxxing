package main

// Tests of rapide.go (customization "Harness Link rapide"): private mode setting, app names, screen signature.

import (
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
