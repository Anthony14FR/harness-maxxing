//go:build linux

package main

import (
	"image"
	"image/color"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestBackgroundEntryLinux(t *testing.T) {
	e := backgroundEntry(`/home/a b/.local/bin/harness-link`)
	if !strings.Contains(e, `Exec="/home/a b/.local/bin/harness-link" menubar`) || !strings.Contains(e, "Type=Application") ||
		!strings.Contains(e, "Terminal=false") {
		t.Fatalf("entry %s", e)
	}
	if e := backgroundEntry(`/x/$HOME"q`); !strings.Contains(e, `Exec="/x/\$HOME\"q" menubar`) {
		t.Fatalf("escaped %s", e)
	}
	t.Setenv("XDG_CONFIG_HOME", "/cfg")
	if p := backgroundDesktop(); p != "/cfg/autostart/harness-link-background.desktop" {
		t.Fatalf("desktop %s", p)
	}
	t.Setenv("XDG_STATE_HOME", "/st")
	if p := menubarLogPath(); p != "/st/harness-link/harness-link.log" {
		t.Fatalf("log %s", p)
	}
	if isBackgroundApp(os.Getpid()) {
		t.Fatal("the test is not a background app")
	}
	if parentPID(os.Getpid()) != os.Getppid() {
		t.Fatal("parentPID")
	}
	// no background app: status says off; a state file of a dead process is ignored
	dir := t.TempDir()
	t.Setenv("HARNESS_LINK_CONFIG_DIR", dir)
	t.Setenv("XDG_CONFIG_HOME", dir)
	if s := backgroundStatus(); !strings.Contains(s, "off") {
		t.Fatalf("status %s", s)
	}
	_ = os.WriteFile(filepath.Join(dir, backgroundStateName), []byte(`{"pid":1,"tray":true}`), 0o600)
	if _, ok := readBgState(dir); ok {
		t.Fatal("pid 1 taken for a background app")
	}
}

func TestMaskWindowsLinux(t *testing.T) {
	scr := treeRect{0, 0, 100, 100}
	img := image.NewRGBA(image.Rect(0, 0, 100, 100))
	for i := range img.Pix {
		img.Pix[i] = 200
	}
	wins := []xWin{ // bottom to top
		{pid: 0, r: treeRect{0, 0, 100, 100}},                // an overlay over everything: hides nothing
		{pid: 7, r: treeRect{10, 10, 50, 50}, managed: true}, // the app
		{pid: 8, r: treeRect{40, 40, 50, 50}, managed: true}, // another app over it
	}
	out := image.NewRGBA(img.Bounds())
	maskWindows(out, img, wins, 7, scr)
	at := func(x, y int) color.RGBA { return out.RGBAAt(x, y) }
	if at(20, 20).R != 200 || at(50, 50).R != 0 || at(5, 5).R != 0 || at(95, 95).R != 0 {
		t.Fatalf("mask %v %v %v %v", at(20, 20), at(50, 50), at(5, 5), at(95, 95))
	}
	if topAt(wins, 20, 20, scr) != 7 || topAt(wins, 50, 50, scr) != 8 || topAt(wins, 5, 5, scr) != 0 {
		t.Fatal("topAt")
	}
}
