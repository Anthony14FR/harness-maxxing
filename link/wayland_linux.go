//go:build linux

package main

// Linux, Wayland session. An app cannot read the screen nor send input by itself there: it goes through one of two
// engines, whichever the desktop has:
//   - wlrEngine (wlroots_linux.go): Sway, Hyprland, river, labwc... give the screen, a pointer and a keyboard directly;
//   - portalEngine (portal_linux.go): GNOME, KDE and the others ask the person, once, in a window of the desktop.
//
// Not available on Wayland, whatever the desktop: where the windows are. So no private mode (nothing could be masked),
// no input to an app in the background, no element tree, and the screen of the active window is unknown.

import (
	"errors"
	"image"
	"os"
	"sync"
	"time"
)

func isWayland() bool {
	return os.Getenv("WAYLAND_DISPLAY") != "" || os.Getenv("XDG_SESSION_TYPE") == "wayland"
}

// wlDisplay is a screen of an engine: its size in pixels of the picture, its place in the desktop's own units.
type wlDisplay struct {
	display
	scale float64
	id    uint32
}

type wlState struct {
	displays []wlDisplay
	input    bool
	note     string
	code     string
	lost     bool // the connection is dead: start again with a new engine
}

// wlEngine is a way to use a Wayland desktop. x, y are pixels of the picture of the screen id.
type wlEngine interface {
	state() wlState
	capture(id uint32) (*image.RGBA, error)
	move(id uint32, x, y int) error
	button(code uint32, down bool) error // Linux button codes
	scroll(dx, dy int) error
	key(name string, down bool) error
	text(s string) error
	share(on bool) // ask the person for the screen, or give it back
	close()
}

type waylandBackend struct {
	dir  string
	logf func(string, ...any)

	mu      sync.Mutex
	eng     wlEngine
	want    int
	cur     wlDisplay
	info    backendInfo
	infoAt  time.Time
	sharing bool
	change  func()
}

// engine is the engine of this desktop, chosen at the first use (called with mu held).
func (b *waylandBackend) engine() wlEngine {
	if b.eng == nil {
		e, err := newWlrEngine(b.logf)
		if err == nil {
			b.eng = e
		} else {
			b.logf("wayland: %v: using the desktop portal", err)
			b.eng = newPortalEngine(b.dir, b.logf, b.changed)
		}
		if b.sharing {
			b.eng.share(true)
		}
	}
	return b.eng
}

// changed is called by the engine, from its own goroutine.
func (b *waylandBackend) changed() {
	b.mu.Lock()
	b.infoAt = time.Time{}
	f := b.change
	b.mu.Unlock()
	if f != nil {
		f()
	}
}

func (b *waylandBackend) OnShareChange(f func()) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.change = f
}

func (b *waylandBackend) Share(on bool) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.sharing, b.infoAt = on, time.Time{}
	b.engine().share(on)
}

func (b *waylandBackend) Close() {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.eng != nil {
		b.eng.close()
		b.eng = nil
	}
}

func (b *waylandBackend) Info() backendInfo {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.infoLocked()
}

func (b *waylandBackend) infoLocked() backendInfo {
	if time.Since(b.infoAt) < 2*time.Second {
		return b.info
	}
	s := b.engine().state()
	if s.lost { // the desktop restarted: once more
		b.eng.close()
		b.eng = nil
		s = b.engine().state()
	}
	inf := backendInfo{Apps: true, Note: s.note, Code: s.code}
	if len(s.displays) > 0 {
		for _, d := range s.displays {
			inf.Displays = append(inf.Displays, d.display)
		}
		inf.Display = pickDisplay(inf.Displays, b.want)
		b.cur = s.displays[inf.Display]
		inf.Screen = &screenInfo{W: b.cur.W, H: b.cur.H, Scale: b.cur.scale}
		inf.Input = s.input
	}
	b.info, b.infoAt = inf, time.Now()
	return inf
}

func (b *waylandBackend) SetDisplay(i int) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.want, b.infoAt = i, time.Time{}
}

// Focus: a Wayland app cannot know which window is active; the screen in use stays.
func (b *waylandBackend) Focus() int { return -1 }

func (b *waylandBackend) Capture() (image.Image, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	inf := b.infoLocked()
	if inf.Screen == nil {
		return nil, &opError{inf.Code, inf.Note}
	}
	img, err := b.eng.capture(b.cur.id)
	if errors.Is(err, errScreenGone) { // shared again without a window, most often
		for end := time.Now().Add(3 * time.Second); err != nil && time.Now().Before(end); {
			time.Sleep(200 * time.Millisecond)
			b.infoAt = time.Time{}
			if b.infoLocked().Screen != nil {
				img, err = b.eng.capture(b.cur.id)
			}
		}
	}
	if err != nil {
		b.infoAt = time.Time{}
		return nil, failed("screen capture failed", err)
	}
	return img, nil
}

func failed(what string, err error) error {
	var oe *opError
	if err == nil || errors.As(err, &oe) {
		return err
	}
	return &opError{"failed", what + ": " + err.Error()}
}

// act runs one input on the engine.
func (b *waylandBackend) act(f func(e wlEngine) error) error {
	b.mu.Lock()
	defer b.mu.Unlock()
	if inf := b.infoLocked(); !inf.has(capInput) {
		return &opError{inf.Code, inf.Note}
	}
	err := f(b.eng)
	if err != nil {
		b.infoAt = time.Time{}
	}
	return failed("input failed", err)
}

func (b *waylandBackend) Move(x, y int) error {
	return b.act(func(e wlEngine) error { return e.move(b.cur.id, x, y) })
}

func (b *waylandBackend) Button(button string, down bool, _ int) error {
	code := map[string]uint32{"left": 0x110, "right": 0x111, "middle": 0x112}[button]
	if code == 0 {
		return badRequest("unknown button %q", button)
	}
	return b.act(func(e wlEngine) error { return e.button(code, down) })
}

func (b *waylandBackend) Scroll(dx, dy int) error {
	return b.act(func(e wlEngine) error { return e.scroll(dx, dy) })
}

func (b *waylandBackend) Key(name string, down bool) error {
	return b.act(func(e wlEngine) error { return e.key(name, down) })
}

func (b *waylandBackend) Text(s string) error {
	return b.act(func(e wlEngine) error { return e.text(s) })
}

func (b *waylandBackend) Apps() ([]app, error) { return desktopApps(xdgAppDirs()), nil }

func (b *waylandBackend) Launch(a app) error { return launchDesktopApp(a) }
