//go:build linux

package main

// Linux (X11) side of apptarget.go: find a running app by name, mask a capture to one app's windows (private mode),
// and send keys and text to an app in the background. Windows come from the X server (xwin_linux.go: the root's
// children bottom to top, the app of each by _NET_WM_PID or X-Resource), names from WM_CLASS, the GTK application
// id, /proc and the .desktop files (appnames.go).
//
// Background keys and text, what really works without taking the focus from the person:
//   - text: inserted through accessibility (AT-SPI EditableText.InsertText at the caret of the app's focused
//     field) when the app exposes it (GTK, Qt, LibreOffice, Firefox, Chromium with accessibility on); else sent as
//     key events to the app's window (XSendEvent), as for keys;
//   - keys: XSendEvent to the app's window. GTK 3 and most toolkits handle them; xterm ignores them unless
//     allowSendEvents is set, and some apps (Chromium, games) drop synthetic events: the reply is ok all the same, so
//     check the result (ui_tree or a screenshot).

import (
	"context"
	"fmt"
	"image"
	"image/draw"
	"image/jpeg"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"sync"
	"time"

	"github.com/godbus/dbus/v5"
)

// privateSupported: a Wayland desktop does not tell an app where the windows are, so nothing could be masked.
var privateSupported = !isWayland()

var (
	postMu  sync.Mutex
	postPid int32 // != 0: the input events go to this app only (background keys), not to the app in front

	appsIdxMu sync.Mutex
	appsIdx   []desktopApp
	appsIdxAt time.Time
)

// desktopIndex is the .desktop entries (cached a minute: appPID runs before every input in private mode).
func desktopIndex() []desktopApp {
	appsIdxMu.Lock()
	defer appsIdxMu.Unlock()
	if appsIdx != nil && time.Since(appsIdxAt) < time.Minute {
		return appsIdx
	}
	var l []desktopApp
	for _, a := range desktopApps(xdgAppDirs()) {
		f, err := os.Open(a.target)
		if err != nil {
			continue
		}
		e, _ := parseDesktopFile(io.LimitReader(f, 256<<10))
		f.Close()
		l = append(l, desktopApp{ID: a.ID, Name: a.Name, WMClass: e.WMClass, Exec: e.Exec})
	}
	if l == nil {
		l = []desktopApp{}
	}
	appsIdx, appsIdxAt = l, time.Now()
	return l
}

// winKeys is the keys of a window (appnames.go).
func winKeys(w xWin) []string {
	comm, exe := procName(w.pid)
	return windowKeys(w.instance, w.class, w.appID, comm, exe)
}

// appPID is the process of a running app named name (as the person names it, its .desktop id or name, its WM_CLASS
// or its program); 0 = not running. Of several, the one with the window nearest the front.
func appPID(name string) int32 {
	keys := appNameKeys(name, desktopIndex())
	if len(keys) == 0 {
		return 0
	}
	wins, _ := xWindows()
	for i := len(wins) - 1; i >= 0; i-- { // top to bottom
		if w := wins[i]; w.pid > 0 && keysMatch(keys, winKeys(w)) {
			return w.pid
		}
	}
	// running without a window on screen (minimized, another workspace): by its process
	ents, err := os.ReadDir("/proc")
	if err != nil {
		return 0
	}
	me := os.Getpid()
	for _, e := range ents {
		pid, err := strconv.Atoi(e.Name())
		if err != nil || pid == me {
			continue
		}
		comm, exe := procName(int32(pid))
		if keysMatch(keys, windowKeys("", "", "", comm, exe)) {
			return int32(pid)
		}
	}
	return 0
}

// frontAppPID is the app of the active window (0 = unknown).
func frontAppPID() int32 { return xActivePID() }

// postToApp runs f (keys, text) with its events sent to the app pid only: it gets them in the background, and the app
// in front, the pointer and the person's typing are left alone (x11Backend.Key / Text check postTarget).
func postToApp(pid int32, f func() error) error {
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

// screenRect is the screen Claude sees, in root-window pixels (the capture is of this rectangle, 1:1).
func screenRect(be backend) (treeRect, bool) {
	xb, ok := be.(*x11Backend)
	if !ok {
		return treeRect{}, false
	}
	inf := xb.Info()
	if inf.Screen == nil || inf.Display < 0 || inf.Display >= len(inf.Displays) {
		return treeRect{}, false
	}
	d := inf.Displays[inf.Display]
	return treeRect{float64(d.X), float64(d.Y), float64(d.W), float64(d.H)}, d.W > 0 && d.H > 0
}

// overlayWin is a window drawn over the screen that hides nothing of the app: not a window of the window manager's
// list and as big as the screen (a compositor's overlay, a transparent layer).
func overlayWin(w xWin, scr treeRect) bool {
	return !w.managed && w.r.W*w.r.H >= 0.8*scr.W*scr.H
}

// maskToApp keeps only what the app pid shows on screen: the windows are painted bottom to top on black, the app's
// with the captured pixels, every other one (another app, a panel, the desktop) in black over them.
func maskToApp(be backend, img image.Image, pid int32) (image.Image, error) {
	b := img.Bounds()
	out := image.NewRGBA(b)
	draw.Draw(out, b, image.Black, image.Point{}, draw.Src)
	scr, ok := screenRect(be)
	if !ok {
		return out, nil // unknown geometry: nothing shown rather than too much
	}
	wins, err := xWindows()
	if err != nil {
		return out, nil
	}
	maskWindows(out, img, wins, pid, scr)
	return out, nil
}

// maskWindows paints wins (bottom to top) on out: the app's from img, the others in black.
func maskWindows(out *image.RGBA, img image.Image, wins []xWin, pid int32, scr treeRect) {
	b := out.Bounds()
	fx, fy := float64(b.Dx())/scr.W, float64(b.Dy())/scr.H
	for _, w := range wins {
		if w.pid != pid && overlayWin(w, scr) {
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
}

// pointInApp tells whether the point x, y (in a capture of sw x sh) falls on a window of the app pid, the topmost
// window there.
func pointInApp(be backend, x, y, sw, sh float64, pid int32) bool {
	scr, ok := screenRect(be)
	if !ok {
		return false
	}
	if sw <= 0 {
		sw = scr.W
	}
	if sh <= 0 {
		sh = scr.H
	}
	wins, err := xWindows()
	if err != nil {
		return false
	}
	return topAt(wins, scr.X+x/sw*scr.W, scr.Y+y/sh*scr.H, scr) == pid
}

// topAt is the app of the topmost window at the point (root pixels); 0 when none.
func topAt(wins []xWin, gx, gy float64, scr treeRect) int32 {
	for i := len(wins) - 1; i >= 0; i-- {
		w := wins[i]
		if overlayWin(w, scr) {
			continue
		}
		if gx >= w.r.X && gx < w.r.X+w.r.W && gy >= w.r.Y && gy < w.r.Y+w.r.H {
			return w.pid
		}
	}
	return 0
}

// runningApps is the names of the apps with a window on screen (to tell the person what name to give).
func runningApps() []string {
	wins, _ := xWindows()
	apps := desktopIndex()
	seen := map[string]bool{}
	var out []string
	for i := len(wins) - 1; i >= 0; i-- {
		w := wins[i]
		if !w.managed || w.pid <= 0 || w.pid == int32(os.Getpid()) {
			continue
		}
		comm, _ := procName(w.pid)
		n := appDisplayName(winKeys(w), w.class, comm, apps)
		if n != "" && !seen[n] {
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
	wins, _ := xWindows()
	for _, w := range wins {
		if w.pid == pid {
			n++
		}
	}
	msg := fmt.Sprintf("%q: process %d, %d window(s) on screen.", app, pid, n)
	be := newBackend(os.TempDir(), func(string, ...any) {})
	defer be.Close()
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

// appWindow is the app's window to send background keys to: its topmost window of the window manager's list.
func appWindow(pid int32) (xWin, bool) {
	wins, _ := xWindows()
	for i := len(wins) - 1; i >= 0; i-- {
		if wins[i].pid == pid && wins[i].managed {
			return wins[i], true
		}
	}
	return xWin{}, false
}

// a11yInsertText types s into the app pid through accessibility (no key event, no focus change): at the caret of
// its focused field, else at the end of the field Claude used last in it (set_text, tap_element), else of its only
// field; false when none of these is found.
func a11yInsertText(pid int32, s string) bool {
	c, err := a11yBus()
	if err != nil {
		return false
	}
	app := atspiAppOf(c, pid)
	if app.null() {
		return false
	}
	focused, fields := atspiFields(c, app, 1500*time.Millisecond)
	target := focused
	if target.null() {
		if last, ok := atLastField(pid); ok {
			for _, f := range fields {
				if f == last {
					target = f
				}
			}
		}
	}
	if target.null() && len(fields) == 1 {
		target = fields[0]
	}
	if target.null() {
		return false
	}
	return atInsert(c, target, s, target == focused)
}

// atInsert puts s in a field: at its caret, or at its end.
func atInsert(c *dbus.Conn, target atspiRef, s string, atCaret bool) bool {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	obj := c.Object(target.Bus, target.Path)
	var caret int32 = -1
	if atCaret { // the field with the focus: at its caret; another one: at its end
		if v, err := atspiGetProp(ctx, c, target, atspiText, "CaretOffset"); err == nil {
			caret, _ = v.Value().(int32)
		}
	}
	if caret < 0 {
		if v, err := atspiGetProp(ctx, c, target, atspiText, "CharacterCount"); err == nil {
			caret, _ = v.Value().(int32)
		}
		caret = max(caret, 0)
	}
	n := int32(len([]rune(s))) // characters: where the caret goes; the length given to InsertText is in bytes
	var done bool
	if obj.CallWithContext(ctx, atspiEditable+".InsertText", 0, caret, s, atInsertLen(s)).Store(&done) != nil || !done {
		return false
	}
	_ = obj.CallWithContext(ctx, atspiText+".SetCaretOffset", 0, caret+n).Err
	return true
}

// atActiveField is the field with the keyboard focus, whatever its app (Wayland does not say which app is in front): the
// one of the active window, else the only one that says it has the focus (the dialogs of GTK 4 never say they are
// active); null when no app says so, or two do.
func atActiveField(c *dbus.Conn) atspiRef {
	apps, _, err := atspiApps(c)
	if err != nil {
		return atspiRef{}
	}
	var others []atspiRef
	for _, app := range apps {
		var wins []atspiRef
		if app.null() || atspiCall(c, app, atspiAccessible+".GetChildren").Store(&wins) != nil {
			continue
		}
		for _, w := range wins {
			var st []uint32
			if w.null() || atspiCall(c, w, atspiAccessible+".GetState").Store(&st) != nil || !stateOn(atspiStates(st), stShowing) {
				continue
			}
			f, _ := atspiFields(c, w, 1500*time.Millisecond)
			if f.null() {
				continue
			}
			if stateOn(atspiStates(st), stActive) {
				return f
			}
			others = append(others, f)
		}
	}
	if len(others) == 1 {
		return others[0]
	}
	return atspiRef{}
}

// atspiFields walks the app's showing elements (within budget): its focused editable field (null when none, as in a
// window in the background) and every editable field shown.
func atspiFields(c *dbus.Conn, app atspiRef, budget time.Duration) (atspiRef, []atspiRef) {
	deadline := time.Now().Add(budget)
	level := []atspiRef{app}
	seen := 0
	var fields []atspiRef
	var focused atspiRef
	for len(level) > 0 && time.Now().Before(deadline) && seen < treeMaxVisit {
		ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
		states := make([]*dbus.Call, len(level))
		kids := make([]*dbus.Call, len(level))
		for i, r := range level {
			o := c.Object(r.Bus, r.Path)
			states[i] = o.GoWithContext(ctx, atspiAccessible+".GetState", 0, nil)
			kids[i] = o.GoWithContext(ctx, atspiAccessible+".GetChildren", 0, nil)
		}
		var next []atspiRef
		for i, r := range level {
			<-states[i].Done
			<-kids[i].Done
			seen++
			var st []uint32
			if states[i].Store(&st) != nil {
				continue
			}
			s := atspiStates(st)
			if r != app {
				if !stateOn(s, stShowing) {
					continue
				}
				if stateOn(s, stEditable) && !stateOn(s, stReadOnly) && (stateOn(s, stFocusable) || stateOn(s, stFocused)) {
					fields = append(fields, r)
					if stateOn(s, stFocused) && focused.null() {
						focused = r
					}
				}
			}
			var l []atspiRef
			if kids[i].Store(&l) == nil {
				for _, k := range l {
					if !k.null() {
						next = append(next, k)
					}
				}
			}
		}
		cancel()
		level = next
	}
	return focused, fields
}
