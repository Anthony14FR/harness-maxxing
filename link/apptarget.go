package main

// Private mode and background targets (ideas taken from Freefall, MIT):
//   - private mode: the person picks ONE app on this computer (`harness-link private "Google Chrome"`, or
//     `private Google Chrome` typed in the window of the running app); Claude then sees only that app (screenshots
//     masked outside its windows, element tree of that app only) and acts only in it. Only the person sets it, here:
//     the server can never change it. Saved in private.json next to the pairing. It gates the screen requests only
//     (privateGate): exec, files, pty and the browser relay follow their functions (terminal, browser).
//   - background target: ui_tree / tap_element / set_text / key / type on an app that is not in front (r.App),
//     without moving the pointer nor bringing the app forward (macOS).
//   - settle: wait until the screen changes then stays still (a page loading) instead of a fixed wait.

import (
	"context"
	"crypto/sha1"
	"encoding/json"
	"errors"
	"fmt"
	"image"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const privateName = "private.json"

// privacy is the private mode of this computer: the one app Claude may see and use ("" = off).
type privacy struct {
	mu    sync.Mutex
	dir   string
	app   string
	mtime time.Time
}

func newPrivacy(dir string) *privacy {
	p := &privacy{dir: dir}
	p.app, p.mtime = loadPrivate(dir)
	return p
}

// loadPrivate reads private.json: {"app": "Google Chrome"}; missing or broken = off.
func loadPrivate(dir string) (string, time.Time) {
	path := filepath.Join(dir, privateName)
	st, err := os.Stat(path)
	if err != nil {
		return "", time.Time{}
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return "", st.ModTime()
	}
	var v struct {
		App string `json:"app"`
	}
	if json.Unmarshal(b, &v) != nil {
		return "", st.ModTime()
	}
	return strings.TrimSpace(v.App), st.ModTime()
}

// savePrivate writes the choice ("" removes the file: private mode off).
func savePrivate(dir, app string) error {
	path := filepath.Join(dir, privateName)
	if app == "" {
		if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
			return err
		}
		return nil
	}
	b, _ := json.Marshal(map[string]string{"app": app})
	return writeFileAtomic(path, append(b, '\n'), 0o600)
}

// get is the private app ("" = off); nil-safe.
func (p *privacy) get() string {
	if p == nil {
		return ""
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.app
}

func (p *privacy) set(app string) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if err := savePrivate(p.dir, app); err != nil {
		return err
	}
	p.app = app
	if st, err := os.Stat(filepath.Join(p.dir, privateName)); err == nil {
		p.mtime = st.ModTime()
	} else {
		p.mtime = time.Time{}
	}
	return nil
}

// reload reads the file again when `harness-link private` changed it in another terminal; true when it changed.
func (p *privacy) reload() bool {
	if p == nil {
		return false
	}
	app, mt := loadPrivate(p.dir)
	p.mu.Lock()
	defer p.mu.Unlock()
	if app == p.app && mt.Equal(p.mtime) {
		return false
	}
	changed := app != p.app
	p.app, p.mtime = app, mt
	return changed
}

// privateLine is the state said in the live log and by `harness-link private`.
func privateLine(app string) string {
	if app == "" {
		return "Private mode: off (Claude sees the whole screen). Turn it on with: private <app name>"
	}
	return fmt.Sprintf("Private mode: on - Claude's pictures and clicks are limited to %q (the rest of the screen is masked; "+
		"commands and files of the terminal function are not: deny terminal for that). Turn it off with: private off", app)
}

// parsePrivate turns the words after "private" into an app name ("" = off).
func parsePrivate(words []string) (string, bool) {
	s := strings.Trim(strings.TrimSpace(strings.Join(words, " ")), `"'`)
	switch strings.ToLower(s) {
	case "":
		return "", false
	case "off", "none", "stop", "non", "aucun":
		return "", true
	}
	return s, true
}

// cliPrivate is `harness-link private [<app>|off]` in a terminal (the running app sees it within 2 s).
func cliPrivate(dir string, words []string) int {
	app, ok := parsePrivate(words)
	if !ok {
		cur, _ := loadPrivate(dir)
		cliOutput(privateLine(cur) + "\n")
		if cur != "" {
			cliOutput(privateCheck(cur) + "\n")
		}
		return 0
	}
	if err := savePrivate(dir, app); err != nil {
		cliOutput("Cannot save the choice: " + err.Error())
		return 1
	}
	cliOutput(privateLine(app))
	if app != "" && appPID(app) == 0 {
		cliOutput(fmt.Sprintf("%q is not running: open it, Claude sees nothing until then.%s", app, appsHint()))
	}
	return 0
}

// appsHint names the apps open now, as the private mode expects them.
func appsHint() string {
	if l := runningApps(); len(l) > 0 {
		return " Apps open now: " + strings.Join(l, ", ")
	}
	return ""
}

// typedPrivate is "private ..." typed in the window of the running app.
func (a *agent) typedPrivate(words []string) {
	app, ok := parsePrivate(words)
	if !ok {
		a.say(lInfo, privateLine(a.priv.get()))
		return
	}
	if err := a.priv.set(app); err != nil {
		a.say(lErr, "Cannot save the choice: "+shortErr(err))
		return
	}
	a.privateChanged()
}

func (a *agent) privateChanged() {
	app := a.priv.get()
	if app != "" && appPID(app) == 0 {
		a.say(lWarn, fmt.Sprintf("%q is not running: open it, Claude sees nothing until then.%s", app, appsHint()))
	}
	a.say(lOK, privateLine(app))
}

// matchApp tells whether name (an app id or name of the request) is the private app.
func matchApp(name, private string) bool {
	n, p := strings.ToLower(strings.TrimSpace(name)), strings.ToLower(private)
	if n == "" {
		return false
	}
	n = strings.TrimSuffix(strings.TrimSuffix(n, "/"), ".app")
	return n == p || strings.HasSuffix(n, "/"+p) || strings.HasSuffix(n, "/"+p+".app")
}

// privateGate applies the private mode to one request before it runs: only the chosen app is seen and used. The
// server cannot get around it (it is checked here, on the computer).
func (a *agent) privateGate(r *request) error {
	app := a.priv.get()
	if app == "" {
		return nil
	}
	refuse := func(why string) error {
		return &opError{"private", fmt.Sprintf("private mode on this computer: Claude's screen actions are limited to %q (%s); "+
			"the person turns it off in Harness Link (private off)", app, why)}
	}
	switch r.T {
	case "open":
		if !matchApp(r.App, app) {
			return refuse("not another app")
		}
	case "tree", "settle":
		r.App = app // its elements only, even when it is not in front
	case "tap_node", "set_text":
		r.App = app // ids of the latest tree, which is of that app
	case "input":
		pid := appPID(app)
		if pid == 0 {
			return refuse("it is not running")
		}
		if r.App != "" && matchApp(r.App, app) && (r.A == "key" || r.A == "type") {
			return nil // keys sent to it in the background
		}
		if frontAppPID() != pid {
			return refuse("it is not the app in front: open it first")
		}
		if r.A == "key" || r.A == "type" {
			return nil
		}
		for _, p := range [][2]*float64{{r.X, r.Y}, {r.X2, r.Y2}} {
			if p[0] == nil || p[1] == nil {
				continue
			}
			if !pointInApp(a.be, *p[0], *p[1], r.SW, r.SH, pid) {
				return refuse("this point is outside its windows")
			}
		}
	}
	return nil
}

// shotMask is applied to every capture sent to the server (Claude's screenshots and the live view): the private
// mode masks everything outside the private app's windows (black).
func (a *agent) shotMask(img image.Image) (image.Image, error) {
	app := a.priv.get()
	if app == "" {
		return img, nil
	}
	pid := appPID(app)
	if pid == 0 {
		return blank(img.Bounds()), nil // the app is not running: nothing to show
	}
	return maskToApp(a.be, img, pid)
}

func blank(b image.Rectangle) image.Image {
	return image.NewRGBA(b) // zero = black, transparent: encoded as black in JPEG
}

// ---- settle: wait until the screen changes, then stays still ----

const (
	settleMaxMS   = 10000
	settleStillMS = 600 // unchanged this long after a change: done
	settleEvery   = 200 * time.Millisecond
)

// settle waits until what Claude sees changes and then stops changing (or ms passes). With a target app (background
// or private mode) and an element tree, the tree of that app is compared; otherwise a small copy of the screen.
func (a *agent) settle(ctx context.Context, r request) (map[string]any, error) {
	ms := r.MS
	if ms <= 0 {
		ms = 5000
	}
	ms = min(ms, settleMaxMS)
	sig := func() (string, error) {
		if tb, ok := a.be.(treeBackend); ok && a.be.Info().Tree {
			if r.App != "" {
				nodes, err := tb.TreeOf(r.App, 1000, 1000)
				if err != nil {
					return "", err
				}
				b, _ := json.Marshal(nodes)
				return fmt.Sprintf("%x", sha1.Sum(b)), nil
			}
		}
		img, err := a.be.Capture()
		if err != nil {
			return "", err
		}
		return thumbSig(img), nil
	}
	start := time.Now()
	first, err := sig()
	if err != nil {
		return nil, err
	}
	last, changed, stillSince := first, false, time.Now()
	for time.Since(start) < time.Duration(ms)*time.Millisecond {
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(settleEvery):
		}
		s, err := sig()
		if err != nil {
			return nil, err
		}
		if s != last {
			changed, last, stillSince = true, s, time.Now()
			continue
		}
		if changed && time.Since(stillSince) >= settleStillMS*time.Millisecond {
			break
		}
	}
	return map[string]any{"changed": changed, "ms": int(time.Since(start) / time.Millisecond)}, nil
}

// thumbSig is a small grey copy of the screen (32 x 20 cells, 16 levels each): a blinking cursor or a clock
// second does not count as a change, a page that loads does.
func thumbSig(img image.Image) string {
	b := img.Bounds()
	const gw, gh = 32, 20
	var sb strings.Builder
	for gy := 0; gy < gh; gy++ {
		for gx := 0; gx < gw; gx++ {
			var sum, n uint32
			x0, y0 := b.Min.X+gx*b.Dx()/gw, b.Min.Y+gy*b.Dy()/gh
			x1, y1 := b.Min.X+(gx+1)*b.Dx()/gw, b.Min.Y+(gy+1)*b.Dy()/gh
			sx, sy := max(1, (x1-x0)/8), max(1, (y1-y0)/8)
			for y := y0; y < y1; y += sy {
				for x := x0; x < x1; x += sx {
					cr, cg, cb, _ := img.At(x, y).RGBA()
					sum += (cr + cg + cb) / 3 >> 8
					n++
				}
			}
			if n > 0 {
				sb.WriteByte("0123456789abcdef"[(sum/n)>>4])
			}
		}
	}
	return sb.String()
}
