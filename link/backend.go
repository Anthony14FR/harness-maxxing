package main

import (
	"image"
	"slices"
	"time"
)

const (
	capScreen = "screen"
	capInput  = "input"
	capApps   = "apps"
	capRelay  = "relay"
)

type screenInfo struct {
	W, H  int     // full resolution of the capture, in pixels
	Scale float64 // pixels per point of the system (1 = no scaling, 2 = Retina / 200 %)
}

// display is one screen of the computer, in the pixels of the system's global desktop.
type display struct {
	Name       string
	X, Y, W, H int
	Main       bool
}

// pickDisplay is the index to use among n screens for the wanted one (-1 or out of range: the main one).
func pickDisplay(l []display, want int) int {
	if want >= 0 && want < len(l) {
		return want
	}
	for i, d := range l {
		if d.Main {
			return i
		}
	}
	return 0
}

// displayAt is the index of the screen holding the point (x, y) of the screens' space, -1 if none does.
func displayAt(l []display, x, y int) int {
	for i, d := range l {
		if x >= d.X && x < d.X+d.W && y >= d.Y && y < d.Y+d.H {
			return i
		}
	}
	return -1
}

// backendInfo is what the hello frame reports; it is re-read before every request.
type backendInfo struct {
	Screen   *screenInfo
	Displays []display // every screen (one or more); Screen is Displays[Display]
	Display  int
	Input    bool
	Apps     bool
	Tree     bool   // the element tree (macOS, with Accessibility; Linux X11, with the AT-SPI accessibility bus)
	Note     string // why something is missing, shown to the user in Harness
	Code     string // error code of the requests that cannot run (permission, unsupported, no_display)
}

func (i backendInfo) has(c string) bool {
	switch c {
	case capScreen:
		return i.Screen != nil
	case capInput:
		return i.Input && i.Screen != nil
	case capApps:
		return i.Apps
	}
	return false
}

func (i backendInfo) capsList() []string {
	l := []string{}
	for _, c := range []string{capScreen, capInput, capApps} {
		if i.has(c) {
			l = append(l, c)
		}
	}
	if i.Tree && i.Screen != nil {
		l = append(l, "tree")
	}
	// a browser exit needs no screen nor permission; the functions of protocol v3 neither (functions.go)
	// settle (the `act` tool), modules (the `module` tool) and banner (the "Claude is driving" state fields) come with
	// 0.4.0: the server refuses those tools on a Link that does not announce them (devices/tools.py); autoupdate: an
	// update the owner asks for installs at once in Control mode with the Terminal on (tunnel.go autoUpdateOK)
	if privateSupported && i.Screen != nil { // `app` (an app not in front) and private mode: Mac, Windows, Linux X11, not Wayland (apptarget_*.go)
		l = append(l, "bgapp", "bgfront") // bgfront: says when a named app is in fact in front (protocol.go)
	}
	return append(l, capRelay, "exec", "files", "pty", "compute", "bundles", "fm", "local", "update", "follow",
		"settle", "modules", "banner", "autoupdate")
}

// backend is the OS side: screen, input and apps. Coordinates are screen pixels (the capture's full size);
// key names are the normalized ones of keys.go. It never starts anything but a listed app.
type backend interface {
	Info() backendInfo
	Capture() (image.Image, error) // valid until the next Capture (Windows reuses its buffer)
	Move(x, y int) error
	Button(button string, down bool, clicks int) error // clicks: 1, or 2 for the second click of a double click
	Scroll(dx, dy int) error                           // wheel notches, dy > 0 = down, dx > 0 = right
	Key(name string, down bool) error
	Text(s string) error
	Apps() ([]app, error)
	Launch(a app) error
	// SetDisplay chooses the screen Claude sees and uses (index in Info().Displays; -1 = the main one).
	SetDisplay(i int)
	// Focus is the screen of the active window, else of the pointer (index in Info().Displays; -1 = unknown).
	Focus() int
	Close()
}

// treeRead is how a tree is read. sample: only to compare it with the next one (settle), its elements are released at
// once and the ids of the latest ui_tree stay valid (tap_element after a wait_change); budget: at most this long for
// the walk (0: the backend's own budget).
type treeRead struct {
	sample bool
	budget time.Duration
}

// walk is the budget of the walk: the backend's own, or less when the caller has less time left.
func (o treeRead) walk(own time.Duration) time.Duration {
	if o.budget > 0 && o.budget < own {
		return o.budget
	}
	return own
}

// treeSampler reads a named app's tree to compare it (settle), without replacing the tree Claude was given.
type treeSampler interface {
	TreeSample(app string, budget time.Duration) ([]map[string]any, error)
}

// treeBackend is a backend that reads the elements of the screen and acts on them (macOS: ax_darwin.go; Linux:
// ax_linux.go).
type treeBackend interface {
	Tree(sw, sh float64) ([]map[string]any, error)               // frames in the space sw x sh of the latest screenshot
	TreeOf(app string, sw, sh float64) ([]map[string]any, error) // a named app's, in front or not (apptarget.go)
	TapNode(id string) error
	SetText(id, text string) error
}

// sharer is a backend whose screen the person lends in a window of their desktop (Linux Wayland, wayland_linux.go).
type sharer interface {
	Share(on bool) // ask the person for the screen (nothing when it is already lent), or give it back
	// OnShareChange: f is called, from another goroutine, when the screen comes or goes
	OnShareChange(f func())
}

func sortApps(l []app) []app {
	slices.SortFunc(l, func(a, b app) int {
		if c := compareFold(a.Name, b.Name); c != 0 {
			return c
		}
		return compareFold(a.ID, b.ID)
	})
	return slices.CompactFunc(l, func(a, b app) bool { return a.ID == b.ID })
}

// accessibilityPane is how the macOS permission pane "Accessibility" is named to the user. On macOS 27 and later
// System Settings shows it as "Device Control & Data Access";
// the exact English label is not confirmed, hence both names. One place for every user-facing text.
const accessibilityPane = "Accessibility (on macOS 27 and later: Device Control and Data Access)"

// rawCapturer is a backend whose Capture leaves out what it draws over the screen itself (Linux: the "Claude is
// driving" banner, unmapped for the time of a capture) and that can also capture the screen as the person sees it,
// without that work: the live view and settle's comparisons, never Claude's pictures.
type rawCapturer interface {
	CaptureRaw() (image.Image, error)
}

// captureRaw is the screen as the person sees it when the backend can, else its plain capture.
func captureRaw(be backend) (image.Image, error) {
	if rc, ok := be.(rawCapturer); ok {
		return rc.CaptureRaw()
	}
	return be.Capture()
}

// rawView is a backend whose Capture is captureRaw (the live view).
type rawView struct{ backend }

func (v rawView) Capture() (image.Image, error) { return captureRaw(v.backend) }
