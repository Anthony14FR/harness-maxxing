//go:build linux

package main

// The windows on the X screen, bottom to top, with the app (process) of each: private mode and background targets
// (apptarget_linux.go), the app in front and the element tree (ax_linux.go). Own X connection, so that it works
// without a backend (`harness-link private`) and never waits for the backend's lock.

import (
	"errors"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jezek/xgb"
	"github.com/jezek/xgb/res"
	"github.com/jezek/xgb/xproto"
)

// xWin is one window on screen: a child of the root window (the frame a window manager draws around an app's window,
// or a menu / popup drawn without one), in root-window pixels.
type xWin struct {
	top      xproto.Window // the root's child (the frame)
	client   xproto.Window // the app's own window (WM_STATE), the same as top for a menu or a popup
	pid      int32         // 0: unknown
	r        treeRect
	managed  bool // a window of the window manager's list (not a menu, a tooltip, an overlay)
	instance string
	class    string
	appID    string // _GTK_APPLICATION_ID
}

var (
	xwMu      sync.Mutex
	xwConn    *xgb.Conn
	xwRoot    xproto.Window
	xwResOK   bool
	xwAtoms   = map[string]xproto.Atom{}
	xwSkip    = map[xproto.Window]bool{} // our own windows (banner_linux.go): never an app's
	xwSkipMu  sync.Mutex
	errNoX11  = errors.New("no X11 display")
	xwLastErr time.Time
)

// xwConnect opens the shared connection (called with xwMu held).
func xwConnect() error {
	if xwConn != nil {
		return nil
	}
	if os.Getenv("DISPLAY") == "" || isWayland() {
		return errNoX11
	}
	if !xwLastErr.IsZero() && time.Since(xwLastErr) < 2*time.Second {
		return errNoX11
	}
	c, err := xgb.NewConn()
	if err != nil {
		xwLastErr = time.Now()
		return err
	}
	xwConn, xwRoot = c, xproto.Setup(c).DefaultScreen(c).Root
	xwResOK = res.Init(c) == nil
	clear(xwAtoms)
	return nil
}

func xwDrop() {
	if xwConn != nil {
		xwConn.Close()
		xwConn = nil
	}
}

func xwAtom(name string) xproto.Atom {
	if a, ok := xwAtoms[name]; ok {
		return a
	}
	r, err := xproto.InternAtom(xwConn, false, uint16(len(name)), name).Reply()
	if err != nil {
		return 0
	}
	xwAtoms[name] = r.Atom
	return r.Atom
}

// xwSkipWindow marks a window of this process as not an app's (the banner).
func xwSkipWindow(w xproto.Window, on bool) {
	xwSkipMu.Lock()
	defer xwSkipMu.Unlock()
	if on {
		xwSkip[w] = true
	} else {
		delete(xwSkip, w)
	}
}

func xwSkipped(w xproto.Window) bool {
	xwSkipMu.Lock()
	defer xwSkipMu.Unlock()
	return xwSkip[w]
}

// xWindows lists the visible windows, bottom to top.
func xWindows() ([]xWin, error) {
	xwMu.Lock()
	defer xwMu.Unlock()
	if err := xwConnect(); err != nil {
		return nil, err
	}
	l, err := xwList()
	if err != nil {
		xwDrop()
	}
	return l, err
}

func xwList() ([]xWin, error) {
	c := xwConn
	tree, err := xproto.QueryTree(c, xwRoot).Reply()
	if err != nil {
		return nil, err
	}
	kids := tree.Children
	attrs := make([]xproto.GetWindowAttributesCookie, len(kids))
	geos := make([]xproto.GetGeometryCookie, len(kids))
	for i, w := range kids {
		attrs[i] = xproto.GetWindowAttributes(c, w)
		geos[i] = xproto.GetGeometry(c, xproto.Drawable(w))
	}
	var out []xWin
	for i, w := range kids {
		a, aerr := attrs[i].Reply()
		g, gerr := geos[i].Reply()
		if aerr != nil || gerr != nil || a.MapState != xproto.MapStateViewable || a.Class == xproto.WindowClassInputOnly ||
			xwSkipped(w) || g.Width <= 1 || g.Height <= 1 {
			continue
		}
		bw := float64(g.BorderWidth) * 2
		xw := xWin{top: w, r: treeRect{float64(g.X), float64(g.Y), float64(g.Width) + bw, float64(g.Height) + bw}}
		xw.client = xwClient(w, 3)
		xw.managed = xw.client != 0 && !a.OverrideRedirect
		if xw.client == 0 {
			xw.client = w
		}
		out = append(out, xw)
	}
	// the app of each window: _NET_WM_PID, else the X-Resource extension; and its names
	pidAtom, classAtom, gtkAtom := xwAtom("_NET_WM_PID"), xproto.Atom(xproto.AtomWmClass), xwAtom("_GTK_APPLICATION_ID")
	utf8 := xwAtom("UTF8_STRING")
	pids := make([]xproto.GetPropertyCookie, len(out))
	classes := make([]xproto.GetPropertyCookie, len(out))
	ids := make([]xproto.GetPropertyCookie, len(out))
	for i, w := range out {
		pids[i] = xproto.GetProperty(c, false, w.client, pidAtom, xproto.AtomCardinal, 0, 1)
		classes[i] = xproto.GetProperty(c, false, w.client, classAtom, xproto.AtomString, 0, 64)
		ids[i] = xproto.GetProperty(c, false, w.client, gtkAtom, utf8, 0, 64)
	}
	for i := range out {
		if p, err := pids[i].Reply(); err == nil && p.Format == 32 && len(p.Value) >= 4 {
			out[i].pid = int32(xgb.Get32(p.Value))
		}
		if p, err := classes[i].Reply(); err == nil && p.Format == 8 {
			parts := strings.Split(string(p.Value), "\x00")
			if len(parts) > 0 {
				out[i].instance = parts[0]
			}
			if len(parts) > 1 {
				out[i].class = parts[1]
			}
		}
		if p, err := ids[i].Reply(); err == nil && p.Format == 8 {
			out[i].appID = string(p.Value)
		}
		if out[i].pid == 0 && xwResOK {
			out[i].pid = xwResPID(out[i].client)
		}
	}
	return out, nil
}

// xwClient finds the app's window inside a frame: the window with WM_STATE (depth levels down); 0 when none.
func xwClient(w xproto.Window, depth int) xproto.Window {
	wmState := xwAtom("WM_STATE")
	if p, err := xproto.GetProperty(xwConn, false, w, wmState, xproto.AtomAny, 0, 0).Reply(); err == nil && p.Format != 0 {
		return w
	}
	if depth <= 0 {
		return 0
	}
	t, err := xproto.QueryTree(xwConn, w).Reply()
	if err != nil {
		return 0
	}
	for i := len(t.Children) - 1; i >= 0; i-- {
		if cw := xwClient(t.Children[i], depth-1); cw != 0 {
			return cw
		}
	}
	return 0
}

// xwResPID asks the X server which process owns the window (X-Resource 1.2); 0 when unknown.
func xwResPID(w xproto.Window) int32 {
	r, err := res.QueryClientIds(xwConn, 1, []res.ClientIdSpec{{Client: uint32(w), Mask: res.ClientIdMaskLocalClientPID}}).Reply()
	if err != nil {
		return 0
	}
	for _, id := range r.Ids {
		if id.Spec.Mask&res.ClientIdMaskLocalClientPID != 0 && len(id.Value) > 0 {
			return int32(id.Value[0])
		}
	}
	return 0
}

// xActivePID is the process of the active window: _NET_ACTIVE_WINDOW of the window manager, else the window with
// the keyboard focus; 0 when unknown.
func xActivePID() int32 {
	xwMu.Lock()
	defer xwMu.Unlock()
	if err := xwConnect(); err != nil {
		return 0
	}
	c := xwConn
	var win xproto.Window
	if p, err := xproto.GetProperty(c, false, xwRoot, xwAtom("_NET_ACTIVE_WINDOW"), xproto.AtomWindow, 0, 1).Reply(); err == nil &&
		p.Format == 32 && len(p.Value) >= 4 {
		win = xproto.Window(xgb.Get32(p.Value))
	} else if err != nil {
		xwDrop()
		return 0
	}
	if win == 0 {
		f, err := xproto.GetInputFocus(c).Reply()
		if err != nil || f.Focus <= 1 || f.Focus == xwRoot { // None, PointerRoot
			return 0
		}
		win = f.Focus
		for i := 0; i < 8; i++ { // up to the root's child, then down to the app's window
			t, err := xproto.QueryTree(c, win).Reply()
			if err != nil || t.Parent == xwRoot || t.Parent == 0 {
				break
			}
			win = t.Parent
		}
		if cw := xwClient(win, 3); cw != 0 {
			win = cw
		}
	}
	if p, err := xproto.GetProperty(c, false, win, xwAtom("_NET_WM_PID"), xproto.AtomCardinal, 0, 1).Reply(); err == nil &&
		p.Format == 32 && len(p.Value) >= 4 {
		return int32(xgb.Get32(p.Value))
	}
	if xwResOK {
		return xwResPID(win)
	}
	return 0
}

// procName is the process name and program of pid (/proc).
func procName(pid int32) (comm, exe string) {
	if pid <= 0 {
		return "", ""
	}
	base := filepath.Join("/proc", strconv.Itoa(int(pid)))
	if b, err := os.ReadFile(filepath.Join(base, "comm")); err == nil {
		comm = strings.TrimSpace(string(b))
	}
	exe, _ = os.Readlink(filepath.Join(base, "exe"))
	return comm, exe
}

// xwKeyListener is w, or the first window inside it (depth levels down), on which a client selected core key
// presses; 0 when none.
func xwKeyListener(w xproto.Window, depth int) xproto.Window {
	xwMu.Lock()
	defer xwMu.Unlock()
	if err := xwConnect(); err != nil {
		return 0
	}
	var find func(w xproto.Window, depth int) xproto.Window
	find = func(w xproto.Window, depth int) xproto.Window {
		if a, err := xproto.GetWindowAttributes(xwConn, w).Reply(); err == nil && a.AllEventMasks&xproto.EventMaskKeyPress != 0 {
			return w
		}
		if depth <= 0 {
			return 0
		}
		t, err := xproto.QueryTree(xwConn, w).Reply()
		if err != nil {
			return 0
		}
		for _, k := range t.Children {
			if f := find(k, depth-1); f != 0 {
				return f
			}
		}
		return 0
	}
	return find(w, depth)
}
