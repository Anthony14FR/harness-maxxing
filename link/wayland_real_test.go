//go:build wayland && linux

// Real Wayland test (not part of `go test`): run it inside a Wayland session, headless or not. It types into a terminal
// it opens (TERMINAL, default foot) and needs a click helper on desktops with a portal (someone accepts the window).
//
//	go test -tags wayland -run Wayland -v
//	sway:  WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDERER=pixman sway     (apt install sway foot)
//	gnome: gnome-shell --headless --wayland --virtual-monitor 1280x800                 (+ xdg-desktop-portal-gnome)
package main

import (
	"errors"
	"fmt"
	"image"
	"image/png"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func waylandBackendReady(t *testing.T, dir string) *waylandBackend {
	t.Helper()
	if !isWayland() {
		t.Skip("no Wayland session")
	}
	be := newBackend(dir, t.Logf).(*waylandBackend)
	t.Cleanup(be.Close)
	be.Share(true)
	for end := time.Now().Add(90 * time.Second); ; time.Sleep(200 * time.Millisecond) {
		inf := be.Info()
		if inf.Screen != nil {
			return be
		}
		if time.Now().After(end) || (inf.Note != noteShareAsk && inf.Note != "") {
			t.Fatalf("no screen: %+v", inf)
		}
	}
}

func savePNG(t *testing.T, name string, img image.Image) {
	dir := os.Getenv("SHOTS")
	if dir == "" {
		return
	}
	f, err := os.Create(filepath.Join(dir, name))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if err := png.Encode(f, img); err != nil {
		t.Fatal(err)
	}
}

func shotOf(t *testing.T, be backend, name string) image.Image {
	t.Helper()
	start := time.Now()
	img, err := be.Capture()
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("%s: %v in %d ms", name, img.Bounds().Size(), time.Since(start).Milliseconds())
	savePNG(t, name, img)
	return img
}

func TestWaylandReal(t *testing.T) {
	be := waylandBackendReady(t, t.TempDir())
	inf := be.Info()
	t.Logf("engine %T, screens %+v, input %v, note %q", be.eng, inf.Displays, inf.Input, inf.Note)
	shotOf(t, be, "1-desktop.png")

	term := os.Getenv("TERMINAL")
	if term == "" {
		term = "foot"
	}
	out := filepath.Join(t.TempDir(), "typed.txt")
	args := append(strings.Fields(term), "sh", "-c", `stty -icrnl; stty icrnl; IFS= read -r a; printf '%s\n' "$a" > "$0"; IFS= read -r b; printf '%s\n' "$b" >> "$0"; sleep 1000`, out)
	cmd := exec.Command(args[0], args[1:]...)
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cmd.Process.Kill(); cmd.Wait() })
	time.Sleep(4 * time.Second)
	x, y := float64(inf.Screen.W/2), float64(inf.Screen.H/2)
	if err := doInput(be, request{A: "click", X: &x, Y: &y}); err != nil {
		t.Fatal(err)
	}
	text := `Hello, World! 42 {x}[y] ~|\ "q" é à ç € ñ ß 日本語 Привет`
	if v := os.Getenv("TEXT"); v != "" {
		text = v
	}
	time.Sleep(500 * time.Millisecond)
	shotOf(t, be, "1b-clicked.png")
	start := time.Now()
	if err := doInput(be, request{A: "type", Text: text + "\n"}); err != nil {
		t.Fatal(err)
	}
	t.Logf("typed in %d ms", time.Since(start).Milliseconds())
	// a combo and named keys: "abc", two characters left, ctrl+u clears what is before the cursor
	for _, r := range []request{{A: "type", Text: "abcd"}, {A: "key", Keys: "backspace"}, {A: "key", Keys: "ctrl+u"},
		{A: "type", Text: "second"}, {A: "key", Keys: "shift+x"}, {A: "key", Keys: "enter"}} {
		if err := doInput(be, r); err != nil {
			t.Fatal(r, err)
		}
	}
	var got string
	for end := time.Now().Add(10 * time.Second); time.Now().Before(end); time.Sleep(200 * time.Millisecond) {
		b, _ := os.ReadFile(out)
		if got = string(b); strings.Count(got, "\n") == 2 {
			break
		}
	}
	shotOf(t, be, "2-typed.png")
	lines := strings.Split(got, "\n")
	if lines[0] != text {
		t.Errorf("typed %q, got %q", text, lines[0])
	}
	if len(lines) < 2 || (lines[1] != "secondx" && lines[1] != "secondX") {
		t.Errorf("keys gave %q", lines)
	}
	if err := doInput(be, request{A: "scroll", X: &x, Y: &y, DY: 3}); err != nil {
		t.Error(err)
	}
	for i := range 5 {
		start := time.Now()
		if _, err := be.Capture(); err != nil {
			t.Fatal(err)
		}
		t.Logf("capture %d: %d ms", i, time.Since(start).Milliseconds())
	}
}

// TestWaylandDisplays: every screen, for a comparison with the desktop's own screenshot tool.
func TestWaylandDisplays(t *testing.T) {
	be := waylandBackendReady(t, t.TempDir())
	for i, d := range be.Info().Displays {
		be.SetDisplay(i)
		img := shotOf(t, be, "display-"+d.Name+".png")
		if img.Bounds().Dx() != d.W || img.Bounds().Dy() != d.H {
			t.Errorf("%+v: picture %v", d, img.Bounds())
		}
	}
}

// TestWaylandPointer: clicks, a drag and the wheel land where they should on every screen, as told by a full-screen
// foot that reports its mouse events in pixels.
func TestWaylandPointer(t *testing.T) {
	be := waylandBackendReady(t, t.TempDir())
	if c := os.Getenv("MEANWHILE"); c != "" { // a command that changes the screens during the share
		if b, err := exec.Command("sh", "-c", c).CombinedOutput(); err != nil {
			t.Fatalf("%v: %s", err, b)
		}
		for range 15 { // KDE: shared again
			time.Sleep(200 * time.Millisecond)
			be.Info()
		}
		for i := range be.Info().Displays {
			be.SetDisplay(i)
			shotOf(t, be, "meanwhile.png")
		}
		t.Logf("now %+v scale %v", be.Info().Displays, be.Info().Screen.Scale)
	}
	for i, d := range be.Info().Displays {
		be.SetDisplay(i)
		cx, cy := float64(d.W/2), float64(d.H/2)
		if err := doInput(be, request{A: "click", X: &cx, Y: &cy}); err != nil { // the next window opens on this screen
			t.Fatal(err)
		}
		out := filepath.Join(t.TempDir(), "mouse.txt")
		cmd := exec.Command("foot", "-o", "key-bindings.fullscreen=F11", "sh", "-c", `stty raw -echo; printf '\033[?1002h\033[?1016h'; exec cat > "$0"`, out)
		if err := cmd.Start(); err != nil {
			t.Fatal(err)
		}
		time.Sleep(4 * time.Second)
		for range i { // GNOME opens it on the main screen
			if strings.Contains(os.Getenv("XDG_CURRENT_DESKTOP"), "GNOME") {
				_ = doInput(be, request{A: "key", Keys: "cmd+shift+right"})
				time.Sleep(time.Second)
			}
		}
		_ = doInput(be, request{A: "key", Keys: "f11"}) // full screen
		time.Sleep(2 * time.Second)
		x1, y1, x2, y2 := float64(d.W/5), float64(d.H/4), float64(d.W*4/5), float64(d.H*3/4)
		for _, r := range []request{{A: "click", X: &x1, Y: &y1}, {A: "click", X: &x2, Y: &y2, Button: "right"},
			{A: "drag", X: &x2, Y: &y1, X2: &x1, Y2: &y2}, {A: "scroll", X: &cx, Y: &cy, DY: 2}, {A: "scroll", DY: -1}} {
			if err := doInput(be, r); err != nil {
				t.Fatal(err)
			}
			time.Sleep(200 * time.Millisecond)
		}
		shotOf(t, be, "pointer-"+d.Name+".png")
		b, _ := os.ReadFile(out)
		cmd.Process.Kill()
		cmd.Wait()
		time.Sleep(time.Second)
		var ev [][4]int // button, x, y, pressed
		for _, s := range strings.Split(string(b), "\x1b[<") {
			var e [4]int
			var c rune
			if n, _ := fmt.Sscanf(s, "%d;%d;%d%c", &e[0], &e[1], &e[2], &c); n == 4 {
				if c == 'M' {
					e[3] = 1
				}
				ev = append(ev, e)
			}
		}
		near := func(e [4]int, button int, x, y float64, down int) bool {
			margin := 3 // more on a scaled screen: foot counts from the first line of its text
			if be.Info().Screen.Scale != 1 {
				margin = 12
			}
			return e[0] == button && e[3] == down && max(e[1]-int(x), int(x)-e[1]) <= margin && max(e[2]-int(y), int(y)-e[2]) <= margin
		}
		if len(ev) < 10 {
			t.Errorf("%s: events %v", d.Name, ev)
			continue
		}
		wheel := map[int]int{} // foot sends 3 events a notch, one more or less when it counts a distance (KDE)
		up := 0
		for i, e := range ev {
			if e[0] >= 64 && near(e, e[0], cx, cy, 1) {
				wheel[e[0]]++
			} else if e[0] == 0 && e[3] == 0 {
				up = i // the end of the drag
			}
		}
		if !near(ev[0], 0, x1, y1, 1) || !near(ev[1], 0, x1, y1, 0) || !near(ev[2], 2, x2, y2, 1) || !near(ev[3], 2, x2, y2, 0) ||
			!near(ev[4], 0, x2, y1, 1) || !near(ev[up], 0, x1, y2, 0) || wheel[65] < 4 || wheel[65] > 7 || wheel[64] < 1 || wheel[64] > 4 {
			t.Errorf("%s %dx%d: wanted %g,%g %g,%g wheel at %g,%g, got %v ... %v wheel %v", d.Name, d.W, d.H, x1, y1, x2, y2, cx, cy, ev[:5], ev[up], wheel)
		} else {
			t.Logf("%s: clicks, drag and wheel at the right pixels (%d events)", d.Name, len(ev))
		}
	}
}

// TestWaylandEntry: TEXT typed in a GTK entry (zenity prints it); REFUSED=1: it must be refused, with nothing typed.
func TestWaylandEntry(t *testing.T) {
	be := waylandBackendReady(t, t.TempDir())
	text := os.Getenv("TEXT")
	var out strings.Builder
	cmd := exec.Command("zenity", "--entry")
	if v := os.Getenv("ENTRY"); v != "" {
		cmd = exec.Command("sh", "-c", v)
	}
	cmd.Stdout = &out
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	time.Sleep(4 * time.Second)
	if k := os.Getenv("PREKEYS"); k != "" {
		if err := doInput(be, request{A: "key", Keys: k}); err != nil {
			t.Fatal(err)
		}
		time.Sleep(2500 * time.Millisecond)
	}
	err := doInput(be, request{A: "type", Text: text})
	t.Logf("type: %v", err)
	shotOf(t, be, "entry.png")
	if e := doInput(be, request{A: "key", Keys: "enter"}); e != nil {
		t.Fatal(e)
	}
	cmd.Wait()
	got := strings.TrimSuffix(out.String(), "\n")
	switch refused := os.Getenv("REFUSED") != ""; {
	case refused && (err == nil || got != ""):
		t.Errorf("not refused: %v, got %q", err, got)
	case !refused && (err != nil || got != text):
		t.Errorf("typed %q, got %q", text, got)
	}
}

// TestWaylandReopen: a portal stream closed after a while (portalStreamTTL) and opened again, many times: no failure, no
// descriptor nor memory map left behind.
func TestWaylandReopen(t *testing.T) {
	be := waylandBackendReady(t, t.TempDir())
	p, ok := be.eng.(*portalEngine)
	if !ok {
		t.Skip("no portal here")
	}
	count := func() (fds, maps int) {
		l, _ := os.ReadDir("/proc/self/fd")
		b, _ := os.ReadFile("/proc/self/maps")
		return len(l), strings.Count(string(b), "memfd")
	}
	n := len(be.Info().Displays)
	var fds0, maps0, bad int
	var slowest time.Duration
	for i := range 100 {
		p.mu.Lock()
		for _, s := range p.screens {
			if s.stream != nil {
				s.stream.Close()
				s.stream = nil
			}
		}
		p.mu.Unlock()
		be.SetDisplay(i % n)
		start := time.Now()
		if _, err := be.Capture(); err != nil {
			t.Errorf("%d: %v", i, err)
			bad++
		}
		slowest = max(slowest, time.Since(start))
		if i == 10 {
			time.Sleep(300 * time.Millisecond)
			fds0, maps0 = count()
		}
	}
	time.Sleep(300 * time.Millisecond)
	fds, maps := count()
	t.Logf("%d failures, slowest %v, descriptors %d -> %d, maps %d -> %d", bad, slowest, fds0, fds, maps0, maps)
	if fds > fds0+4 || maps > maps0+4 {
		t.Error("something is left behind")
	}
}

// TestWaylandShare: what the person does with the share. PERSON=refuse: they say no; PERSON=stop: they stop it (or the
// screen is locked); PERSON=remember: the second start must not ask.
func TestWaylandShare(t *testing.T) {
	dir := t.TempDir()
	be := newBackend(dir, t.Logf).(*waylandBackend)
	t.Cleanup(be.Close)
	be.Share(true)
	noteIs := func(want string, within time.Duration) {
		t.Helper()
		var got string
		for end := time.Now().Add(within); time.Now().Before(end); time.Sleep(200 * time.Millisecond) {
			if got = be.Info().Note; got == want {
				return
			}
			if os.Getenv("PERSON") == "stop" && got == "" { // someone watches meanwhile
				_, _ = be.Capture()
			}
		}
		t.Fatalf("note %q, wanted %q", got, want)
	}
	noteIs(noteShareAsk, 5*time.Second)
	stop := func() { // STOPAT="x,y": the desktop's own stop button
		t.Helper()
		var x, y int
		if _, err := fmt.Sscanf(os.Getenv("STOPAT"), "%d,%d", &x, &y); err == nil {
			if err := errors.Join(be.Move(x, y), be.Button("left", true, 1), be.Button("left", false, 1)); err != nil {
				t.Fatal(err)
			}
		}
	}
	switch os.Getenv("PERSON") {
	case "refuse":
		noteIs(noteShareNo, 40*time.Second)
	case "view":
		noteIs(noteShareView, 40*time.Second)
		shotOf(t, be, "view.png")
		if err := doInput(be, request{A: "type", Text: "x"}); err == nil {
			t.Error("typed without the remote control")
		}
		return
	case "stop":
		noteIs("", 40*time.Second)
		time.Sleep(time.Second)
		stop()
		time.Sleep(time.Second)
		if img, err := be.Capture(); err == nil {
			savePNG(t, "stop.png", img)
		}
		noteIs(noteShareNo, 40*time.Second)
	case "away": // OUT and BACK: commands that lock the screen (or stop the portal), then the contrary
		noteIs("", 40*time.Second)
		if b, err := exec.Command("sh", "-c", os.Getenv("OUT")).CombinedOutput(); err != nil {
			t.Fatalf("%v: %s", err, b)
		}
		stop()
		time.Sleep(4 * time.Second)
		t.Logf("away: %q", be.Info().Note)
		shot := "none"
		if img, err := be.Capture(); err == nil {
			shot = "some"
			savePNG(t, "away.png", img)
		}
		t.Logf("picture meanwhile: %s", shot)
		if b, err := exec.Command("sh", "-c", os.Getenv("BACK")).CombinedOutput(); err != nil {
			t.Fatalf("%v: %s", err, b)
		}
		noteIs("", 20*time.Second)
		shotOf(t, be, "back.png")
		return
	case "remember":
		noteIs("", 40*time.Second)
		for i := range 3 {
			be.Share(false)
			if inf := be.Info(); inf.Screen != nil || inf.Note != noteShareIdle {
				t.Fatalf("still shared: %+v", inf)
			}
			start := time.Now()
			be.Share(true)
			time.Sleep(50 * time.Millisecond)
			noteIs("", 8*time.Second)
			shotOf(t, be, fmt.Sprintf("again-%d.png", i))
			t.Logf("shared again without a window in %d ms", time.Since(start).Milliseconds())
		}
		return
	}
	if _, err := be.Capture(); err == nil {
		t.Error("a picture after the person said no")
	}
	if err := be.Move(5, 5); err == nil {
		t.Error("the pointer moved after the person said no")
	}
	time.Sleep(6 * time.Second)
	noteIs(noteShareNo, time.Second) // and it is not asked again by itself
	t.Log("not asked again")
}

// TestWaylandBinary runs the real binary (BIN) against the fake server: asked for its screen, it says so, then works.
func TestWaylandBinary(t *testing.T) {
	bin := os.Getenv("BIN")
	if bin == "" {
		t.Skip("BIN is not set")
	}
	fs := newFakeServer(t)
	cmd := exec.Command(bin, "pair", fs.URL, "GOOD")
	cmd.Env = append(os.Environ(), "HARNESS_LINK_CONFIG_DIR="+t.TempDir(), "HARNESS_LINK_NO_INSTALL=1")
	cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cmd.Process.Kill(); cmd.Wait() })
	c := fs.next(t)
	start := time.Now()
	var h map[string]any
	for h == nil || h["screen"] == nil {
		if h = c.recv(t); time.Since(start) > 60*time.Second {
			t.Fatal("no screen")
		}
		t.Logf("%.1f s: %v caps %v screen %v note %v", time.Since(start).Seconds(), h["t"], h["caps"], h["screen"], h["note"])
	}
	c.send(t, map[string]any{"t": "access", "ok": true, "mode": "control"})
	call := func(req map[string]any) map[string]any { return c.call(t, req) }
	if m := call(map[string]any{"t": "shot", "max_w": 640}); m["t"] != "ok" || m["w"] != 640.0 {
		t.Fatalf("shot %v %v %v", m["t"], m["code"], m["message"])
	}
	for _, r := range []map[string]any{{"t": "input", "a": "click", "x": 100, "y": 50, "sw": 640, "sh": 400}, {"t": "input", "a": "type", "text": "ok"},
		{"t": "apps"}} {
		if m := call(r); m["t"] != "ok" {
			t.Errorf("%v: %v", r["a"], m)
		}
	}
	m := call(map[string]any{"t": "tree"})
	t.Logf("tree: %v %v", m["code"], m["message"])
}
