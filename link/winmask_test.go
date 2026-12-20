package main

import (
	"image"
	"image/color"
	"testing"
)

func white(w, h int) *image.RGBA {
	img := image.NewRGBA(image.Rect(0, 0, w, h))
	for i := range img.Pix {
		img.Pix[i] = 0xff
	}
	return img
}

func isWhite(img image.Image, x, y int) bool {
	r, g, b, _ := img.At(x, y).RGBA()
	return r == 0xffff && g == 0xffff && b == 0xffff
}

func TestWmMaskKeepsOnlyTheAppAndRespectsZOrder(t *testing.T) {
	scr := utRect{0, 0, 100, 100}
	wins := []wmWin{ // front to back
		{pid: 9, r: utRect{0, 0, 100, 100}, overlay: true}, // a click-through overlay: hides nothing
		{pid: 2, r: utRect{40, 40, 20, 20}},                // another app over ours
		{pid: 1, r: utRect{10, 10, 60, 60}},                // the app
		{pid: 3, r: utRect{0, 0, 100, 100}},                // the desktop, behind
	}
	m := wmMask(white(100, 100), wins, 1, scr)
	for _, c := range []struct {
		x, y int
		want bool
	}{{15, 15, true}, {65, 65, true}, {45, 45, false}, {5, 5, false}, {80, 80, false}} {
		if isWhite(m, c.x, c.y) != c.want {
			t.Errorf("(%d,%d): shown %v", c.x, c.y, !c.want)
		}
	}
	if m.At(5, 5) != (color.RGBA{0, 0, 0, 0xff}) {
		t.Errorf("masked = opaque black, got %v", m.At(5, 5))
	}
}

func TestWmMaskScalesAndOffsetsScreens(t *testing.T) {
	// the second screen (x 1000..1200, y 0..100) captured at half size
	scr := utRect{1000, 0, 200, 100}
	m := wmMask(white(100, 50), []wmWin{{pid: 1, r: utRect{1100, 50, 100, 50}}}, 1, scr)
	if !isWhite(m, 75, 40) || isWhite(m, 25, 10) {
		t.Fatal("scaled window misplaced")
	}
	if m := wmMask(white(10, 10), nil, 1, utRect{}); isWhite(m, 5, 5) {
		t.Fatal("unknown geometry: nothing shown")
	}
}

func TestWmPointIn(t *testing.T) {
	scr := utRect{0, 0, 100, 100}
	wins := []wmWin{{pid: 9, r: utRect{0, 0, 100, 100}, overlay: true}, {pid: 2, r: utRect{40, 40, 20, 20}}, {pid: 1, r: utRect{10, 10, 60, 60}}}
	if !wmPointIn(wins, 1, scr, 15, 15, 100, 100) || wmPointIn(wins, 1, scr, 45, 45, 100, 100) || wmPointIn(wins, 1, scr, 90, 90, 100, 100) {
		t.Fatal("point in app")
	}
	if !wmPointIn(wins, 1, scr, 7.5, 7.5, 50, 50) { // a half-size screenshot
		t.Fatal("scaled point")
	}
}

func TestWmNames(t *testing.T) {
	if wmAppName(`C:\Program Files\Google\Chrome\Application\chrome.exe`, "Google Chrome") != "Google Chrome" ||
		wmAppName(`C:\x\Tool.EXE`, "") != "Tool" {
		t.Fatal("names")
	}
	exe := `C:\Windows\System32\notepad.exe`
	for _, w := range []string{"notepad", "Notepad.exe", "Accessories/Notepad", "bloc-notes", " NOTEPAD "} {
		want := w != "bloc-notes"
		if wmMatches(w, exe, "Bloc-notes Windows") != want {
			t.Errorf("%q", w)
		}
	}
	if !wmMatches("Bloc-notes Windows", exe, "Bloc-notes Windows") || wmMatches("", exe, "") {
		t.Fatal("by description")
	}
}

func TestAppNamesWithOddSpaces(t *testing.T) {
	exe := `C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe`
	if !wmMatches("Windows PowerShell 5.1", exe, "Windows PowerShell\u00a05.1") || !wmMatches("powershell", exe, "") {
		t.Fatal("a no-break space in the description must match a plain one")
	}
	if wmAppName(exe, "Windows PowerShell\u00a05.1") != "Windows PowerShell 5.1" || appKey(" Text\u00a0Edit.app") != "text edit" {
		t.Fatal("names are said with plain spaces")
	}
}
