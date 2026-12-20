//go:build xvfb && linux

// Real test of the Linux ports of the Mac functions (not part of `go test`): a private D-Bus session, Xvfb, openbox
// when installed, the accessibility bus (at-spi2-core) and two small GTK 3 windows (testdata/gtkapp.py), then the
// element tree, tap / set_text in front and in the background, background typing, private mode's mask, the banner
// left out of captures, the tray icon registered with a fake StatusNotifierWatcher, and keep-awake with a fake
// org.freedesktop.ScreenSaver.
//
//	go test -tags xvfb -run Linux -v   # needs Xvfb, dbus-daemon, at-spi2-core, python3-gi + gir1.2-gtk-3.0
package main

import (
	"bufio"
	"context"
	"fmt"
	"image"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"github.com/godbus/dbus/v5"
	"github.com/jezek/xgb"
	"github.com/jezek/xgb/shape"
	"github.com/jezek/xgb/xproto"
)

// startProc starts a process in its own group and stops it (and its children) at the end of the test.
func startProc(t *testing.T, name string, args ...string) *exec.Cmd {
	t.Helper()
	c := exec.Command(name, args...)
	c.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	if err := c.Start(); err != nil {
		t.Skipf("%s: %v", name, err)
	}
	t.Cleanup(func() {
		_ = syscall.Kill(-c.Process.Pid, syscall.SIGTERM)
		done := make(chan struct{})
		go func() { c.Wait(); close(done) }()
		select {
		case <-done:
		case <-time.After(3 * time.Second):
			_ = syscall.Kill(-c.Process.Pid, syscall.SIGKILL)
			<-done
		}
	})
	return c
}

// linuxSession: a private session bus, Xvfb on a free display, openbox (when installed).
func linuxSession(t *testing.T) {
	t.Helper()
	disp := ""
	for n := 94; n < 120; n++ {
		if _, err := os.Stat(fmt.Sprintf("/tmp/.X11-unix/X%d", n)); os.IsNotExist(err) {
			if _, err := os.Stat(fmt.Sprintf("/tmp/.X%d-lock", n)); os.IsNotExist(err) {
				disp = fmt.Sprintf(":%d", n)
				break
			}
		}
	}
	if disp == "" {
		t.Skip("no free X display")
	}
	bus := exec.Command("dbus-daemon", "--session", "--nofork", "--print-address=1")
	bus.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	out, err := bus.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := bus.Start(); err != nil {
		t.Skipf("dbus-daemon: %v", err)
	}
	t.Cleanup(func() { _ = syscall.Kill(-bus.Process.Pid, syscall.SIGTERM); bus.Wait() })
	addr, err := bufio.NewReader(out).ReadString('\n')
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("DBUS_SESSION_BUS_ADDRESS", strings.TrimSpace(addr))
	t.Setenv("DBUS_SYSTEM_BUS_ADDRESS", strings.TrimSpace(addr)) // never the host's logind
	t.Setenv("AT_SPI_BUS_ADDRESS", "")
	t.Setenv("DISPLAY", disp)
	t.Setenv("WAYLAND_DISPLAY", "")
	t.Setenv("XDG_SESSION_TYPE", "x11")
	t.Setenv("GTK_A11Y", "atspi")
	t.Setenv("NO_AT_BRIDGE", "0")
	startProc(t, "Xvfb", disp, "-screen", "0", "1280x800x24", "-nolisten", "tcp")
	deadline := time.Now().Add(10 * time.Second)
	for {
		c, err := xgb.NewConn()
		if err == nil {
			c.Close()
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("Xvfb did not start: %v", err)
		}
		time.Sleep(100 * time.Millisecond)
	}
	if _, err := exec.LookPath("openbox"); err == nil {
		startProc(t, "openbox")
		time.Sleep(500 * time.Millisecond)
	}
	// the package keeps its connections: a new session each test
	atspiMu.Lock()
	if atspiConn != nil {
		atspiConn.Close()
	}
	atspiConn, atspiErr, atspiTried = nil, nil, time.Time{}
	atspiMu.Unlock()
	xwMu.Lock()
	xwDrop()
	xwLastErr = time.Time{}
	xwMu.Unlock()
	a11yCapMu.Lock()
	a11yCapAt = time.Time{}
	a11yCapMu.Unlock()
}

// gtkApp starts testdata/gtkapp.py as a program of its own name (its WM_CLASS) and returns the file it writes.
func gtkApp(t *testing.T, name, title string) string {
	t.Helper()
	if exec.Command("python3", "-c", "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk").Run() != nil {
		t.Skip("python3-gi with GTK 3 is not installed")
	}
	dir := t.TempDir()
	src, err := os.ReadFile("testdata/gtkapp.py")
	if err != nil {
		t.Fatal(err)
	}
	script := filepath.Join(dir, name+".py")
	if err := os.WriteFile(script, src, 0o644); err != nil {
		t.Fatal(err)
	}
	out := filepath.Join(dir, "state.txt")
	startProc(t, "python3", script, out, title)
	deadline := time.Now().Add(10 * time.Second)
	for appPID(name+".py") == 0 || !fileExists(out) {
		if time.Now().After(deadline) {
			t.Fatalf("%s did not start", name)
		}
		time.Sleep(100 * time.Millisecond)
	}
	time.Sleep(500 * time.Millisecond)
	return out
}

func readState(t *testing.T, path string) string {
	t.Helper()
	time.Sleep(300 * time.Millisecond)
	b, _ := os.ReadFile(path)
	return strings.TrimSpace(string(b))
}

func findNode(nodes []map[string]any, role, text string) map[string]any {
	for _, n := range nodes {
		t, _ := n["text"].(string)
		d, _ := n["desc"].(string)
		if n["role"] == role && (t == text || d == text) {
			return n
		}
	}
	return nil
}

func TestLinuxTreeBackgroundMaskBanner(t *testing.T) {
	linuxSession(t)
	st1 := gtkApp(t, "hlone", "HL One")
	be := newBackend(t.TempDir(), testLog).(*x11Backend)
	defer be.Close()
	inf := be.Info()
	if !inf.Tree || !strings.Contains(strings.Join(inf.capsList(), ","), "tree") {
		t.Fatalf("no tree cap: %+v %v", inf, inf.capsList())
	}

	// the tree of the app in front, frames in a half-size screenshot space
	nodes, err := be.Tree(640, 400)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("tree:\n%s", diagTreeText(nodes))
	btn, field := findNode(nodes, "Button", "Press me"), findNode(nodes, "TextField", "Your name")
	if btn == nil || field == nil || btn["click"] != true || field["edit"] != true {
		t.Fatalf("button or field missing: %v", nodes)
	}
	// the frame is inside the app's window (X geometry), at half scale
	var win xWin
	wins, _ := xWindows()
	for _, w := range wins {
		if w.pid == appPID("hlone.py") && w.managed {
			win = w
		}
	}
	b := btn["b"].([]int)
	if float64(b[0]*2) < win.r.X || float64(b[1]*2) < win.r.Y || float64((b[0]+b[2])*2) > win.r.X+win.r.W+2 ||
		float64((b[1]+b[3])*2) > win.r.Y+win.r.H+2 || b[2] < 100 || b[3] < 10 {
		t.Fatalf("button frame %v not inside the window %+v", b, win.r)
	}
	// the pixels at the button's frame are the button's (lighter than the window around it)
	if err := be.TapNode(btn["id"].(string)); err != nil {
		t.Fatal(err)
	}
	if s := readState(t, st1); !strings.Contains(s, "presses=1") {
		t.Fatalf("tap: %q", s)
	}
	if err := be.SetText(field["id"].(string), "Héllo wörld"); err != nil {
		t.Fatal(err)
	}
	if s := readState(t, st1); !strings.Contains(s, "text=Héllo wörld") {
		t.Fatalf("set_text: %q", s)
	}
	if err := be.TapNode(btn["id"].(string) + "0"); err == nil || !strings.Contains(err.Error(), "ids change") {
		t.Fatalf("unknown id: %v", err)
	}
	// set_text on a button: refused before any click or key
	if err := be.SetText(btn["id"].(string), "oops"); err == nil || !strings.Contains(err.Error(), "not a text field") {
		t.Fatalf("set_text on a button: %v", err)
	}
	if s := readState(t, st1); !strings.Contains(s, "presses=1") || !strings.Contains(s, "text=Héllo wörld") {
		t.Fatalf("set_text on a button changed something: %q", s)
	}
	frontField := field["id"].(string) // read while hlone was in front

	// a second app in front: the first one in the background
	st2 := gtkApp(t, "hltwo", "HL Two")
	if frontAppPID() != appPID("hltwo.py") {
		t.Fatalf("front %d, hltwo %d", frontAppPID(), appPID("hltwo.py"))
	}
	if exec.Command("xdotool", "search", "--name", "^HL Two$", "windowmove", "300", "260").Run() != nil {
		t.Log("xdotool missing: windows overlap fully")
	}
	time.Sleep(500 * time.Millisecond)
	// an element read in front, its app no longer in front: no real click nor keys (they would reach hltwo)
	if err := be.SetText(frontField, "zzz"); err == nil || !strings.Contains(err.Error(), "no longer in front") {
		t.Fatalf("set_text on an element whose app left the front: %v", err)
	}
	nodes, err = be.TreeOf("hlone.py", 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	btn, field = findNode(nodes, "Button", "Press me"), findNode(nodes, "TextField", "Your name")
	if btn == nil || field == nil {
		t.Fatalf("background tree: %v", nodes)
	}
	if err := be.TapNode(btn["id"].(string)); err != nil {
		t.Fatal(err)
	}
	if err := be.SetText(field["id"].(string), "abc"); err != nil {
		t.Fatal(err)
	}
	r := request{T: "input", A: "type", Text: "dé€f", App: "hlone.py"} // InsertText's length is in bytes
	if err := postToApp(appPID("hlone.py"), func() error { return doInput(be, r) }); err != nil {
		t.Fatal(err)
	}
	if s := readState(t, st1); !strings.Contains(s, "presses=2") || !strings.Contains(s, "text=abcdé€f") {
		t.Fatalf("background: %q", s)
	}
	if s := readState(t, st2); !strings.Contains(s, "presses=0") || !strings.Contains(s, "text=\n") && !strings.HasSuffix(s, "text=") {
		t.Fatalf("the app in front got something: %q", s)
	}
	if frontAppPID() != appPID("hltwo.py") {
		t.Fatal("the background actions brought the app forward")
	}
	k := request{T: "input", A: "key", Keys: "x", App: "hlone.py"}
	err = postToApp(appPID("hlone.py"), func() error { return doInput(be, k) })
	t.Logf("background key to GTK: %v", err)
	if err == nil {
		t.Fatal("background keys to a GTK app should be refused (XInput 2 only), not lost")
	}

	// settle (the act tool's wait_change): by the tree of an app in the background, then by the screen
	ag := newAgent(&Config{}, be, testLog)
	for _, app := range []string{"hlone.py", ""} {
		still, err := ag.settle(context.Background(), request{MS: 1200, App: app})
		if err != nil || still["changed"] != false {
			t.Fatalf("settle %q on a still screen: %v %v", app, still, err)
		}
		go func() {
			time.Sleep(400 * time.Millisecond)
			if app == "" { // the screen: a window moves (a label's digit is below the screen comparison's grain)
				_ = exec.Command("xdotool", "search", "--name", "^HL Two$", "windowmove", "640", "380").Run()
				return
			}
			nodes, _ := be.TreeOf("hlone.py", 0, 0)
			if n := findNode(nodes, "Button", "Press me"); n != nil {
				_ = be.TapNode(n["id"].(string)) // the label changes ("Pressed n")
			}
		}()
		start := time.Now()
		moved, err := ag.settle(context.Background(), request{MS: 5000, App: app})
		if err != nil || moved["changed"] != true || time.Since(start) > 4*time.Second {
			t.Fatalf("settle %q on a change: %v %v after %v", app, moved, err, time.Since(start))
		}
		t.Logf("settle %q: %v", app, moved)
	}
	// a settle on the app's tree keeps the ids Claude was given (act: wait_change then tap_element)
	nodes, err = be.TreeOf("hlone.py", 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	keep := findNode(nodes, "Button", "Press me")
	if _, err := ag.settle(context.Background(), request{MS: 600, App: "hlone.py"}); err != nil {
		t.Fatal(err)
	}
	if keep == nil {
		t.Fatalf("no button: %v", nodes)
	}
	if err := be.TapNode(keep["id"].(string)); err != nil {
		t.Fatalf("an id of the tree read before a settle: %v", err)
	}

	// private mode: only hlone's windows, the part under hltwo black
	img, err := be.Capture()
	if err != nil {
		t.Fatal(err)
	}
	m, err := maskToApp(be, img, appPID("hlone.py"))
	if err != nil {
		t.Fatal(err)
	}
	wins, _ = xWindows()
	var one, two treeRect
	for _, w := range wins {
		if w.pid == appPID("hlone.py") && w.managed {
			one = w.r
		}
		if w.pid == appPID("hltwo.py") && w.managed {
			two = w.r
		}
	}
	same := func(a, b image.Image, x, y int) bool {
		r1, g1, b1, _ := a.At(x, y).RGBA()
		r2, g2, b2, _ := b.At(x, y).RGBA()
		return r1 == r2 && g1 == g2 && b1 == b2
	}
	black := func(a image.Image, x, y int) bool {
		r, g, b, _ := a.At(x, y).RGBA()
		return r == 0 && g == 0 && b == 0
	}
	if !same(m, img, int(one.X)+20, int(one.Y)+40) || !black(m, int(two.X+two.W)-20, int(two.Y+two.H)-20) ||
		!black(m, 1270, 790) {
		t.Fatalf("mask: one %+v two %+v", one, two)
	}
	if !pointInApp(be, one.X+20, one.Y+40, 0, 0, appPID("hlone.py")) || pointInApp(be, two.X+two.W-20, two.Y+two.H-20, 0, 0, appPID("hlone.py")) {
		t.Fatal("pointInApp")
	}
	if l := runningApps(); len(l) < 2 {
		t.Fatalf("running apps %v", l)
	}

	// banner: a window under the pill; the capture while the banner shows equals the one before it
	_ = exec.Command("xdotool", "search", "--name", "^HL One$", "windowmove", "400", "0").Run()
	_ = exec.Command("xdotool", "search", "--name", "^HL One$", "windowactivate").Run()
	time.Sleep(700 * time.Millisecond)
	before, err := be.Capture()
	if err != nil {
		t.Fatal(err)
	}
	before = cloneImage(before)
	dir := t.TempDir()
	if err := writePilotBanner(dir, pilotBanner{PID: os.Getpid(), Since: time.Now(), Accent: "violet"}); err != nil {
		t.Fatal(err)
	}
	stop := startPilotBanner(dir, be, testLog)
	defer stop()
	deadline := time.Now().Add(3 * time.Second)
	for len(bannerWindows()) == 0 && time.Now().Before(deadline) {
		time.Sleep(50 * time.Millisecond)
	}
	bw := bannerWindows()
	if len(bw) != 5 {
		t.Fatalf("banner windows: %d", len(bw))
	}
	time.Sleep(500 * time.Millisecond)
	// the banner is on screen (a capture by another client sees the frame and the pill), click-through
	xc, err := xgb.NewConn()
	if err != nil {
		t.Fatal(err)
	}
	defer xc.Close()
	root := xproto.Setup(xc).DefaultScreen(xc).Root
	raw, err := xproto.GetImage(xc, xproto.ImageFormatZPixmap, xproto.Drawable(root), 640, 2, 1, 1, 0xffffffff).Reply()
	if err != nil || len(raw.Data) < 3 || !(raw.Data[2] > 150 && raw.Data[0] > 200 && raw.Data[1] < 120) { // BGRX violet 194,90,244
		t.Fatalf("frame not on screen: %v %v", raw.Data, err)
	}
	if shape.Init(xc) == nil {
		for _, w := range bw {
			rs, err := shape.GetRectangles(xc, w, shape.SkInput).Reply()
			if err != nil || len(rs.Rectangles) != 0 {
				t.Fatalf("banner window %d takes clicks: %v %v", w, rs, err)
			}
		}
	}
	if still, err := ag.settle(context.Background(), request{MS: 1500}); err != nil || still["changed"] != false {
		t.Fatalf("settle sees the banner as a change: %v %v", still, err)
	}
	for _, wait := range []time.Duration{0, bnRepaint} {
		old := bnRepaint
		bnRepaint = wait
		start := time.Now()
		during, err := be.Capture()
		took := time.Since(start)
		bnRepaint = old
		if err != nil {
			t.Fatal(err)
		}
		diff, pill := 0, image.Rect(300, 0, 980, 60)
		for y := pill.Min.Y; y < pill.Max.Y; y++ {
			for x := pill.Min.X; x < pill.Max.X; x++ {
				if !same(before, during, x, y) {
					diff++
				}
			}
		}
		t.Logf("banner off for a capture with %v wait: %v hidden, %d pixels of the pill area differ from a capture without banner", wait, took, diff)
		if wait > 0 && diff > 50 {
			t.Fatalf("the banner is in the capture: %d pixels differ", diff)
		}
		for x := 0; x < 1280; x += 97 { // the frame's place: as before
			if !same(before, during, x, 1) && wait > 0 {
				t.Fatalf("frame in the capture at %d", x)
			}
		}
	}
	if a, err := xproto.GetWindowAttributes(xc, bw[0]).Reply(); err != nil || a.MapState != xproto.MapStateViewable {
		t.Fatal("the banner did not come back after the capture")
	}
	pb, _ := readPilotBanner(dir)
	pb.DoneAt = time.Now()
	_ = writePilotBanner(dir, pb)
	time.Sleep(time.Second)
	raw, _ = xproto.GetImage(xc, xproto.ImageFormatZPixmap, xproto.Drawable(root), 640, 2, 1, 1, 0xffffffff).Reply()
	if raw == nil || !(raw.Data[1] > 150 && raw.Data[2] < 100) { // green 51,199,102
		t.Fatalf("done frame not green: %v", raw)
	}
	time.Sleep(bannerDoneShow + time.Second)
	if len(bannerWindows()) != 0 {
		t.Fatal("banner still shown after done")
	}
}

// TestLinuxTreeHiDPI: an app drawn at 200% (GDK_SCALE=2) reports its accessibility frames in logical units; the
// tree finds the factor on its window and gives X pixels, and a click on an element's middle lands on it.
func TestLinuxTreeHiDPI(t *testing.T) {
	linuxSession(t)
	t.Setenv("GDK_SCALE", "2")
	st := gtkApp(t, "hlbig", "HL Big")
	be := newBackend(t.TempDir(), testLog).(*x11Backend)
	defer be.Close()
	nodes, err := be.Tree(0, 0)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("tree:\n%s", diagTreeText(nodes))
	btn, field := findNode(nodes, "Button", "Press me"), findNode(nodes, "TextField", "Your name")
	if btn == nil || field == nil {
		t.Fatalf("button or field missing: %v", nodes)
	}
	var win xWin
	wins, _ := xWindows()
	for _, w := range wins {
		if w.pid == appPID("hlbig.py") && w.managed {
			win = w
		}
	}
	b := btn["b"].([]int)
	if float64(b[0]) < win.r.X || float64(b[1]) < win.r.Y || float64(b[0]+b[2]) > win.r.X+win.r.W+2 ||
		float64(b[1]+b[3]) > win.r.Y+win.r.H+2 || b[2] < 300 {
		t.Fatalf("button frame %v not in X pixels inside the window %+v", b, win.r)
	}
	// a field in front is pressed with a real click at its middle (the button has the focus): typed text lands in it
	if err := be.TapNode(field["id"].(string)); err != nil {
		t.Fatal(err)
	}
	time.Sleep(200 * time.Millisecond)
	if err := be.Text("big"); err != nil {
		t.Fatal(err)
	}
	if s := readState(t, st); !strings.Contains(s, "text=big") {
		t.Fatalf("set_text: %q", s)
	}
}

func cloneImage(img image.Image) image.Image {
	b := img.Bounds()
	out := image.NewRGBA(b)
	for y := b.Min.Y; y < b.Max.Y; y++ {
		for x := b.Min.X; x < b.Max.X; x++ {
			out.Set(x, y, img.At(x, y))
		}
	}
	return out
}

// fakeWatcher is a StatusNotifierWatcher (a desktop's tray) on the session bus.
type fakeWatcher struct {
	mu    sync.Mutex
	items []string
}

func (w *fakeWatcher) RegisterStatusNotifierItem(service string, sender dbus.Sender) *dbus.Error {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.items = append(w.items, service)
	return nil
}

type fakeSaver struct {
	mu     sync.Mutex
	active map[uint32]string
	next   uint32
}

func (s *fakeSaver) Inhibit(app, why string) (uint32, *dbus.Error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.next++
	s.active[s.next] = why
	return s.next, nil
}

func (s *fakeSaver) UnInhibit(c uint32) *dbus.Error {
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.active, c)
	return nil
}

func TestLinuxTrayAndAwake(t *testing.T) {
	linuxSession(t)
	// no watcher: headless
	tr0, err := newTray("Harness Link", trayPixmaps(iconIdle, 1))
	if err != nil {
		t.Fatal(err)
	}
	if tr0.register() {
		t.Fatal("registered without a watcher")
	}
	tr0.close()

	wc, err := sessionBus()
	if err != nil {
		t.Fatal(err)
	}
	defer wc.Close()
	w := &fakeWatcher{}
	if err := wc.Export(w, "/StatusNotifierWatcher", sniWatcher); err != nil {
		t.Fatal(err)
	}
	if r, err := wc.RequestName(sniWatcher, 0); err != nil || r != dbus.RequestNameReplyPrimaryOwner {
		t.Fatal(err)
	}
	clicked := make(chan int32, 4)
	tr, err := newTray("Harness Link", trayPixmaps(iconIdle, 1))
	if err != nil {
		t.Fatal(err)
	}
	defer tr.close()
	opened := make(chan bool, 4)
	tr.onOpen = func() { opened <- true }
	tr.setMenu([]trayItem{{ID: 1, Label: "Harness Link 0.4.0", Disabled: true}, {ID: 2, Sep: true},
		{ID: 3, Label: "Modules", Children: []trayItem{{ID: 100, Label: "Montage", Children: []trayItem{{ID: 200, Label: "Install…", OnClick: func() { clicked <- 200 }}}}}},
		{ID: 4, Label: "Quit Harness Link", OnClick: func() { clicked <- 4 }}})
	if !tr.register() {
		t.Fatal("not registered with the watcher")
	}
	w.mu.Lock()
	items := append([]string(nil), w.items...)
	w.mu.Unlock()
	if len(items) != 1 || items[0] != tr.name {
		t.Fatalf("watcher got %v", items)
	}
	// the panel's side: read the item and its menu
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	item := wc.Object(tr.name, sniPath)
	var v dbus.Variant
	if err := item.CallWithContext(ctx, "org.freedesktop.DBus.Properties.Get", 0, sniIface, "IconPixmap").Store(&v); err != nil {
		t.Fatal(err)
	}
	if px, ok := v.Value().([][]any); !ok || len(px) != 2 {
		t.Fatalf("icon pixmap %T %v", v.Value(), v.Signature())
	}
	var menuPath dbus.ObjectPath
	if err := item.CallWithContext(ctx, "org.freedesktop.DBus.Properties.Get", 0, sniIface, "Menu").Store(&v); err != nil {
		t.Fatal(err)
	}
	menuPath = v.Value().(dbus.ObjectPath)
	menu := wc.Object(tr.name, menuPath)
	var shown bool
	if err := menu.CallWithContext(ctx, menuIface+".AboutToShow", 0, int32(0)).Store(&shown); err != nil {
		t.Fatal(err)
	}
	select {
	case <-opened:
	case <-time.After(2 * time.Second):
		t.Fatal("AboutToShow did not reach the app")
	}
	var rev uint32
	var layout menuLayout
	if err := menu.CallWithContext(ctx, menuIface+".GetLayout", 0, int32(0), int32(-1), []string{}).Store(&rev, &layout); err != nil {
		t.Fatal(err)
	}
	if len(layout.Children) != 4 {
		t.Fatalf("layout %+v", layout)
	}
	t.Logf("menu revision %d, %d entries; introspect ok", rev, len(layout.Children))
	var xml string
	if err := item.CallWithContext(ctx, "org.freedesktop.DBus.Introspectable.Introspect", 0).Store(&xml); err != nil ||
		!strings.Contains(xml, "IconPixmap") {
		t.Fatalf("introspect: %v %s", err, xml)
	}
	for _, id := range []int32{200, 4, 1} { // 1 is disabled: no action
		if err := menu.CallWithContext(ctx, menuIface+".Event", 0, id, "clicked", dbus.MakeVariant(""), uint32(0)).Err; err != nil {
			t.Fatal(err)
		}
	}
	for _, want := range []int32{200, 4} {
		select {
		case got := <-clicked:
			if got != want && got != 200 && got != 4 {
				t.Fatalf("clicked %d", got)
			}
		case <-time.After(2 * time.Second):
			t.Fatalf("click %d not received", want)
		}
	}
	select {
	case got := <-clicked:
		t.Fatalf("a disabled item acted: %d", got)
	case <-time.After(300 * time.Millisecond):
	}
	// animated icon: NewIcon signals
	if err := wc.AddMatchSignal(dbus.WithMatchInterface(sniIface), dbus.WithMatchMember("NewIcon")); err != nil {
		t.Fatal(err)
	}
	sigs := make(chan *dbus.Signal, 16)
	wc.Signal(sigs)
	for _, s := range []iconState{iconPilot, iconRender, iconOffline} { // three different pictures
		tr.setIcon(trayPixmaps(s, 0))
	}
	tr.setIcon(trayPixmaps(iconOffline, 0)) // the same again: no signal
	got := 0
	for timeout := time.After(2 * time.Second); got < 3; {
		select {
		case <-sigs:
			got++
		case <-timeout:
			t.Fatalf("NewIcon signals: %d", got)
		}
	}

	// keep awake: a fake org.freedesktop.ScreenSaver holds the inhibitor while the job runs
	saver := &fakeSaver{active: map[uint32]string{}}
	if err := wc.Export(saver, "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"); err != nil {
		t.Fatal(err)
	}
	if _, err := wc.RequestName("org.freedesktop.ScreenSaver", 0); err != nil {
		t.Fatal(err)
	}
	stop := keepAwake(os.Getpid())
	saver.mu.Lock()
	n := len(saver.active)
	saver.mu.Unlock()
	stop()
	time.Sleep(200 * time.Millisecond)
	saver.mu.Lock()
	left := len(saver.active)
	saver.mu.Unlock()
	if n != 1 || left != 0 {
		t.Fatalf("inhibitors: %d while running, %d after", n, left)
	}
}

// TestLinuxBackgroundApp: `harness-link background on` in a sandboxed home starts the background app, which keeps the
// agent running (here not paired: it waits), registers its tray icon with the desktop's watcher, and `background off`
// stops it.
func TestLinuxBackgroundApp(t *testing.T) {
	linuxSession(t)
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("XDG_CONFIG_HOME", filepath.Join(home, ".config"))
	t.Setenv("XDG_STATE_HOME", filepath.Join(home, ".local", "state"))
	t.Setenv("HARNESS_LINK_CONFIG_DIR", "")
	t.Setenv("HARNESS_LINK_INSTALL_PATH", "")
	bin := filepath.Join(t.TempDir(), "harness-link")
	build := exec.Command("go", "build", "-o", bin, ".")
	build.Env = append(os.Environ(), "CGO_ENABLED=0")
	if out, err := build.CombinedOutput(); err != nil {
		t.Fatalf("build: %v %s", err, out)
	}
	wc, err := sessionBus()
	if err != nil {
		t.Fatal(err)
	}
	defer wc.Close()
	w := &fakeWatcher{}
	if err := wc.Export(w, "/StatusNotifierWatcher", sniWatcher); err != nil {
		t.Fatal(err)
	}
	if _, err := wc.RequestName(sniWatcher, 0); err != nil {
		t.Fatal(err)
	}
	run := func(args ...string) string {
		out, _ := exec.Command(bin, args...).CombinedOutput()
		return string(out)
	}
	t.Cleanup(func() { run("background", "off") })
	if out := run("background", "on"); !strings.Contains(out, "Background mode on") {
		t.Fatalf("background on: %s", out)
	}
	entry, err := os.ReadFile(filepath.Join(home, ".config", "autostart", "harness-link-background.desktop"))
	if err != nil || !strings.Contains(string(entry), filepath.Join(home, ".local", "bin", "harness-link")+`" menubar`) {
		t.Fatalf("autostart entry: %v %s", err, entry)
	}
	deadline := time.Now().Add(10 * time.Second)
	for {
		w.mu.Lock()
		n := len(w.items)
		w.mu.Unlock()
		status := run("background")
		if n > 0 && strings.Contains(status, "icon in the tray") {
			t.Logf("%s", status)
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("tray not registered: %d items, status %s", n, status)
		}
		time.Sleep(200 * time.Millisecond)
	}
	logPath := filepath.Join(home, ".local", "state", "harness-link", "harness-link.log")
	for deadline = time.Now().Add(5 * time.Second); ; time.Sleep(200 * time.Millisecond) {
		b, _ := os.ReadFile(logPath)
		if strings.Contains(string(b), "started by the menu bar app") && strings.Contains(string(b), "not paired") {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("agent log: %s", b)
		}
	}
	if out := run("background", "off"); !strings.Contains(out, "Background mode off") {
		t.Fatalf("background off: %s", out)
	}
	if out := run("background"); !strings.Contains(out, "Background mode: off") {
		t.Fatalf("status after off: %s", out)
	}
	if b, err := os.ReadFile(filepath.Join(home, ".config", "harness-link", backgroundStateName)); err == nil {
		t.Fatalf("background app still noted: %s", b)
	}
}
