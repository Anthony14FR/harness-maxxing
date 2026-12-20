package main

// Pure part of the Windows private mode (apptarget_windows.go): which pixels of a capture belong to one app, from the
// list of top-level windows front to back. No OS call here: tested on every platform.

import (
	"image"
	"image/draw"
	"strings"
	"unicode"
)

// wmWin is one top-level window on screen, as apptarget_windows.go lists them (front to back).
type wmWin struct {
	pid     uint32 // the app's process (a Store app: its own, not ApplicationFrameHost's)
	r       utRect // desktop pixels (the visible frame, without the invisible resize border)
	overlay bool   // hides nothing: click-through, fully transparent, or Harness Link's own banner
}

// wmMask keeps only what the app pid shows: the windows are painted back to front on black, the app's with the
// captured pixels, every other one (another app, the taskbar, the desktop...) in black over them. scr is the screen
// of the capture in desktop pixels, img its picture (any size: scaled).
func wmMask(img image.Image, wins []wmWin, pid uint32, scr utRect) *image.RGBA {
	b := img.Bounds()
	out := image.NewRGBA(b)
	draw.Draw(out, b, image.Black, image.Point{}, draw.Src)
	if scr.empty() || pid == 0 {
		return out // unknown geometry: nothing shown rather than too much
	}
	fx, fy := float64(b.Dx())/scr.W, float64(b.Dy())/scr.H
	for i := len(wins) - 1; i >= 0; i-- {
		w := wins[i]
		if w.overlay && w.pid != pid {
			continue
		}
		r := image.Rect(b.Min.X+int((w.r.X-scr.X)*fx), b.Min.Y+int((w.r.Y-scr.Y)*fy),
			b.Min.X+int((w.r.X-scr.X+w.r.W)*fx+0.999), b.Min.Y+int((w.r.Y-scr.Y+w.r.H)*fy+0.999)).Intersect(b)
		if r.Empty() {
			continue
		}
		if w.pid == pid {
			draw.Draw(out, r, img, r.Min, draw.Src)
		} else {
			draw.Draw(out, r, image.Black, image.Point{}, draw.Src)
		}
	}
	return out
}

// wmPointIn tells whether the point x, y of a capture of sw x sh falls on a window of the app pid, the topmost there.
func wmPointIn(wins []wmWin, pid uint32, scr utRect, x, y, sw, sh float64) bool {
	if scr.empty() || sw <= 0 || sh <= 0 {
		return false
	}
	gx, gy := scr.X+x/sw*scr.W, scr.Y+y/sh*scr.H
	for _, w := range wins { // front to back: the first window under the point
		if w.overlay && w.pid != pid {
			continue
		}
		if gx >= w.r.X && gx < w.r.X+w.r.W && gy >= w.r.Y && gy < w.r.Y+w.r.H {
			return w.pid == pid
		}
	}
	return false
}

// wmAppName is the name of an app as the person says it: "Google Chrome" (the description of its program), else the
// program's name without .exe ("chrome").
func wmAppName(exe, description string) string {
	if d := normSpaces(description); d != "" {
		return d
	}
	base := exe
	if i := strings.LastIndexAny(base, `\/`); i >= 0 {
		base = base[i+1:]
	}
	if len(base) > 4 && strings.EqualFold(base[len(base)-4:], ".exe") {
		base = base[:len(base)-4]
	}
	return base
}

// wmMatches tells whether want (a name given by the person or Claude: "Google Chrome", "chrome", "chrome.exe",
// "Programs/Google Chrome") names the app of program exe described as description.
func wmMatches(want, exe, description string) bool {
	w := strings.ToLower(normSpaces(want))
	if i := strings.LastIndexAny(w, `\/`); i >= 0 {
		w = w[i+1:]
	}
	w = strings.TrimSuffix(strings.TrimSuffix(w, ".lnk"), ".exe")
	if w == "" {
		return false
	}
	base := strings.ToLower(wmAppName(exe, ""))
	return w == base || w == strings.ToLower(normSpaces(description))
}

// normSpaces turns every kind of space (no-break space of a version string, tabs...) into one plain space, trimmed:
// "Windows PowerShell\u00a05.1" is said and typed "Windows PowerShell 5.1".
func normSpaces(s string) string {
	return strings.Join(strings.FieldsFunc(s, func(r rune) bool { return unicode.IsSpace(r) || r == '\u00a0' || r == '\u202f' }), " ")
}
