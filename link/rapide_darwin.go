//go:build darwin

package main

// macOS side of rapide.go (customization "Harness Link rapide"): find a running app by name, mask a capture to one
// app's windows (private mode), and send keys to an app in the background (CGEventPostToPid).

import (
	"fmt"
	"image"
	"image/draw"
	"image/jpeg"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"unsafe"

	"github.com/ebitengine/purego"
)

const privateSupported = true

var (
	rapideOnce         sync.Once
	kCGWindowOwnerName uintptr
	cgEventPostToPid   func(pid int32, ev uintptr)

	postMu  sync.Mutex
	postPid int32 // != 0: the input events go to this app only (background keys), not to the app in front
)

// loadRapide finds the few symbols this file needs on top of backend_darwin.go and ax_darwin.go.
func loadRapide() {
	_ = loadCG() // the window list and the CoreFoundation readers (also in a plain `harness-link private`)
	_ = loadAX() // kCGWindowOwnerPID, goStr
	rapideOnce.Do(func() {
		cg, err := purego.Dlopen(cgPath, purego.RTLD_NOW|purego.RTLD_GLOBAL)
		if err != nil {
			return
		}
		if p, err := purego.Dlsym(cg, "kCGWindowOwnerName"); err == nil {
			kCGWindowOwnerName = deref(p)
		}
		optional(cg, &cgEventPostToPid, "CGEventPostToPid")
	})
}

// cgWin is one window on screen (CGWindowList, front to back).
type cgWin struct {
	pid   int32
	layer int32
	name  string // the owner app's name, as the person sees it (localized: "Calculette")
	r     cgRect // global points
	alpha float64
}

// onScreenWindows lists the windows on screen, front to back (no Screen Recording needed for these fields).
func onScreenWindows() []cgWin {
	loadRapide()
	if cgWindowListCopyWindowInfo == nil || cgRectMakeWithDictionaryRep == nil || cfArrayGetCount == nil ||
		cfArrayGetValueAtIndex == nil || cfDictionaryGetValue == nil || cfNumberGetValue == nil ||
		kCGWindowOwnerPID == 0 || kCGWindowLayer == 0 || kCGWindowBounds == 0 {
		return nil
	}
	const onScreenOnly, excludeDesktop = 1 << 0, 1 << 4
	const sint32, float64Type = 3, 6
	list := cgWindowListCopyWindowInfo(onScreenOnly|excludeDesktop, 0)
	if list == 0 {
		return nil
	}
	defer cfRelease(list)
	axOK := loadAX() == nil // goStr needs the CoreFoundation string readers
	var out []cgWin
	for i, n := 0, cfArrayGetCount(list); i < n; i++ {
		d := cfArrayGetValueAtIndex(list, i)
		w := cgWin{alpha: 1}
		if v := cfDictionaryGetValue(d, kCGWindowOwnerPID); v == 0 || !cfNumberGetValue(v, sint32, unsafe.Pointer(&w.pid)) {
			continue
		}
		if v := cfDictionaryGetValue(d, kCGWindowLayer); v != 0 {
			cfNumberGetValue(v, sint32, unsafe.Pointer(&w.layer))
		}
		if v := cfDictionaryGetValue(d, kCGWindowBounds); v == 0 || !cgRectMakeWithDictionaryRep(v, &w.r) {
			continue
		}
		if kCGWindowAlpha != 0 {
			if v := cfDictionaryGetValue(d, kCGWindowAlpha); v != 0 {
				cfNumberGetValue(v, float64Type, unsafe.Pointer(&w.alpha))
			}
		}
		if kCGWindowOwnerName != 0 && axOK {
			if v := cfDictionaryGetValue(d, kCGWindowOwnerName); v != 0 {
				w.name = goStr(v)
			}
		}
		out = append(out, w)
	}
	return out
}

// appPID is the process of a running app named name (its name as shown, or its bundle name, "Google Chrome",
// "Calculette" or "Calculator"); 0 = not running. Of several processes (two Chrome profiles), the one with the
// window nearest the front.
func appPID(name string) int32 {
	want := strings.ToLower(strings.TrimSuffix(strings.TrimSpace(name), ".app"))
	if i := strings.LastIndex(want, "/"); i >= 0 {
		want = want[i+1:]
	}
	if want == "" {
		return 0
	}
	wins := onScreenWindows()
	for _, w := range wins { // front to back: the app as the person names it
		if w.layer == 0 && strings.ToLower(w.name) == want {
			return w.pid
		}
	}
	// by its program: /Applications/<Name>.app/Contents/MacOS/<exe> (never a helper inside another app)
	out, err := exec.Command("ps", "-axo", "pid=,comm=").Output()
	if err != nil {
		return 0
	}
	var cands []int32
	for _, line := range strings.Split(string(out), "\n") {
		f := strings.SplitN(strings.TrimSpace(line), " ", 2)
		if len(f) != 2 {
			continue
		}
		path := strings.ToLower(strings.TrimSpace(f[1]))
		if strings.Contains(path, "/"+want+".app/contents/macos/") {
			if pid, err := strconv.Atoi(f[0]); err == nil {
				cands = append(cands, int32(pid))
			}
		}
	}
	if len(cands) == 0 {
		return 0
	}
	front := frontAppPID()
	for _, c := range cands {
		if c == front {
			return c
		}
	}
	for _, w := range wins {
		for _, c := range cands {
			if w.pid == c && w.layer == 0 {
				return c
			}
		}
	}
	return cands[0]
}

// frontAppPID is the app in front (0 = unknown).
func frontAppPID() int32 {
	if loadAX() != nil {
		return 0
	}
	return frontPID()
}

// screenSpace is the chosen display in global points and the capture size in pixels.
func screenSpace(be backend) (cgRect, int, int, bool) {
	mb, ok := be.(*macBackend)
	if !ok {
		return cgRect{}, 0, 0, false
	}
	ms, _, i := mb.screens()
	if i < 0 || i >= len(ms) || ms[i].bounds.W <= 0 || ms[i].bounds.H <= 0 {
		return cgRect{}, 0, 0, false
	}
	return ms[i].bounds, ms[i].pw, ms[i].ph, true
}

// maskToApp keeps only what the app pid shows on screen: the windows are painted back to front on black, the app's
// with the captured pixels, every other one (another app, the Dock, the menu bar...) in black over them.
func maskToApp(be backend, img image.Image, pid int32) (image.Image, error) {
	b := img.Bounds()
	out := image.NewRGBA(b)
	draw.Draw(out, b, image.Black, image.Point{}, draw.Src)
	scr, _, _, ok := screenSpace(be)
	if !ok {
		return out, nil // unknown geometry: nothing shown rather than too much
	}
	fx, fy := float64(b.Dx())/scr.W, float64(b.Dy())/scr.H
	wins := onScreenWindows()
	for i := len(wins) - 1; i >= 0; i-- {
		w := wins[i]
		if w.pid != pid && overlay(w, scr) {
			continue // the Dock's or an invisible layer over the whole screen: hides nothing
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
	return out, nil
}

// pointInApp tells whether the point x, y (in a capture of sw x sh) falls on a window of the app pid, the topmost
// window there.
func pointInApp(be backend, x, y, sw, sh float64, pid int32) bool {
	scr, pw, ph, ok := screenSpace(be)
	if !ok || pw <= 0 || ph <= 0 {
		return false
	}
	if sw <= 0 {
		sw = float64(pw)
	}
	if sh <= 0 {
		sh = float64(ph)
	}
	gx, gy := scr.X+x/sw*scr.W, scr.Y+y/sh*scr.H
	for _, w := range onScreenWindows() { // front to back: the first window under the point
		if w.pid != pid && overlay(w, scr) {
			continue
		}
		if gx >= w.r.X && gx < w.r.X+w.r.W && gy >= w.r.Y && gy < w.r.Y+w.r.H {
			return w.pid == pid
		}
	}
	return false
}

// postToApp runs f (keys, text) with its events sent to the app pid only: it gets them even in the background, and
// the app in front, the pointer and the person's typing are left alone.
func postToApp(pid int32, f func() error) error {
	loadRapide()
	if cgEventPostToPid == nil {
		return &opError{"unsupported", "this macOS cannot send keys to an app in the background"}
	}
	postMu.Lock()
	postPid = pid
	postMu.Unlock()
	defer func() {
		postMu.Lock()
		postPid = 0
		postMu.Unlock()
	}()
	return f()
}

// postTarget is the app the input events go to (0 = the system, as a person's keyboard and mouse).
func postTarget() int32 {
	postMu.Lock()
	defer postMu.Unlock()
	return postPid
}

// overlay is a window drawn over the screen that hides nothing: invisible, or not a normal window and as big as the
// screen (the Dock and some utilities keep a transparent window over everything).
func overlay(w cgWin, scr cgRect) bool {
	if w.alpha <= 0.01 {
		return true
	}
	return w.layer != 0 && w.r.W*w.r.H >= 0.8*scr.W*scr.H
}

// runningApps is the names of the apps with a window on screen (to tell the person what name to give).
func runningApps() []string {
	seen := map[string]bool{}
	var out []string
	for _, w := range onScreenWindows() {
		n := strings.TrimLeft(w.name, "\u200e\u200f ")
		if w.layer == 0 && n != "" && !seen[n] {
			seen[n] = true
			out = append(out, n)
		}
	}
	return out
}

// privateCheck says what the private mode finds now (`harness-link private` without a name): the app's process,
// its windows on screen, and a masked capture saved for the person to look at.
func privateCheck(app string) string {
	pid := appPID(app)
	if pid == 0 {
		return fmt.Sprintf("%q is not running.%s", app, appsHint())
	}
	n := 0
	for _, w := range onScreenWindows() {
		if w.pid == pid {
			n++
		}
	}
	msg := fmt.Sprintf("%q: process %d, %d window(s) on screen.", app, pid, n)
	if os.Getenv("HL_DEBUG") != "" {
		be0 := newBackend(os.TempDir(), func(string, ...any) {})
		scr, pw, ph, ok := screenSpace(be0)
		msg += fmt.Sprintf("\nscreen %+v %dx%d %v", scr, pw, ph, ok)
		for _, w := range onScreenWindows() {
			msg += fmt.Sprintf("\n  pid %d layer %d alpha %.2f %q %+v overlay %v", w.pid, w.layer, w.alpha, w.name, w.r, overlay(w, scr))
		}
	}
	be := newBackend(os.TempDir(), func(string, ...any) {})
	img, err := be.Capture()
	if err != nil {
		return msg + " Capture failed: " + err.Error()
	}
	m, _ := maskToApp(be, img, pid)
	path := filepath.Join(os.TempDir(), "harness-link-private.jpg")
	if f, err := os.Create(path); err == nil {
		_ = jpeg.Encode(f, m, &jpeg.Options{Quality: 60})
		f.Close()
		msg += " What Claude sees: " + path
	}
	return msg
}
