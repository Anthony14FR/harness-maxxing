//go:build linux

package main

// GNOME, KDE and the other Wayland desktops without the wlroots protocols: the desktop portal (xdg-desktop-portal, on
// the session bus). A "remote desktop" session with the screens in it: the desktop asks the person in a window of its
// own, which screens and whether the mouse and keyboard may be used, shows that the screen is shared, and lets them
// stop it there. The pictures then come from PipeWire (pipewire_linux.go), the input goes through the portal.
//
// The answer is remembered when the person ticks it: the portal gives a token, good for one start, kept in the
// configuration folder. A share the person refuses or stops is never asked again by itself: only at the next start of
// Harness Link or with "allow screen".

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"image"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/godbus/dbus/v5"
)

const (
	portalBus     = "org.freedesktop.portal.Desktop"
	portalPath    = dbus.ObjectPath("/org/freedesktop/portal/desktop")
	portalCast    = "org.freedesktop.portal.ScreenCast"
	portalRemote  = "org.freedesktop.portal.RemoteDesktop"
	portalRequest = "org.freedesktop.portal.Request"
	portalSession = "org.freedesktop.portal.Session"

	shareTokenName  = "wayland-share.json"
	portalStreamTTL = 20 * time.Second // a screen nobody looks at is not read
	portalFrameWait = 5 * time.Second
)

// What the person reads in Harness and in the live log (Harness cuts a note after 200 characters).
const (
	noteShareIdle   = "Wayland: Harness Link asks this computer to share its screen when it runs."
	noteShareAsk    = "Accept the screen sharing window open on this computer: choose the screens, allow remote control, tick the option to remember."
	noteShareNo     = "Screen sharing was refused or stopped on this computer. To ask again: type allow screen in Harness Link, or restart it."
	noteShareView   = "The screen is shared without remote control: Harness can look, not act. Restart Harness Link and allow remote control in the window."
	noteShareLocked = "This computer is locked: the screen comes back when it is unlocked."
	noteNoPortal    = "This Wayland desktop cannot share its screen: install xdg-desktop-portal and the portal of the desktop (gnome, kde...), then log in again."
	noteNoRemote    = "This Wayland desktop lets an app see the screen, not use the mouse and keyboard."
)

type portalScreen struct {
	node     uint32
	serial   uint64
	d        wlDisplay
	lw, lh   int       // size in the desktop's own units (0: unknown)
	pw, ph   int       // the same when the share began: the portal refuses a point beyond it
	was      wlOutput  // out when the share began
	out      *wlOutput // the same screen as Wayland tells it, nil: not found
	stream   *pwStream
	lastUsed time.Time
}

type portalEngine struct {
	dir    string
	logf   func(string, ...any)
	change func()

	mu      sync.Mutex
	on      bool // the person's Screen function wants the screen
	asking  bool
	conn    *dbus.Conn
	session dbus.ObjectPath
	screens []*portalScreen
	input   bool
	mutter  bool // GNOME
	kwin    bool // KDE
	note    string
	code    string
	closed  bool        // the desktop said that the session is over
	again   []time.Time // when it was last asked again without the person
	run     int         // counts the sessions: a goroutine of an older one stops
	sweep   *time.Timer
	at      [2]float64 // where the pointer was last put, in the desktop's units
	held    bool       // a button is down
	moved   bool       // the pointer of this session was used
	typed   bool       // its keyboard too
	keys    *layout    // the person's layout, nil: unknown
	keysAt  time.Time
	outs    *wlOutputs // the screens as they are now: the portal gives them as they were when the share began
}

func newPortalEngine(dir string, logf func(string, ...any), change func()) *portalEngine {
	return &portalEngine{dir: dir, logf: logf, change: change, note: noteShareIdle, code: "permission"}
}

func (p *portalEngine) state() wlState {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.follow()
	s := wlState{input: p.input, note: p.note, code: p.code}
	for _, sc := range p.screens {
		s.displays = append(s.displays, sc.d)
	}
	return s
}

// share asks for the screen (nothing when it is shared or being asked), or gives it back.
func (p *portalEngine) share(on bool) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.on = on
	if !on {
		p.end(noteShareIdle)
		return
	}
	p.start()
}

// askAgain opens again a share that ended without the person, a few times at most (called with mu held).
func (p *portalEngine) askAgain() {
	p.again = slices.DeleteFunc(p.again, func(t time.Time) bool { return time.Since(t) > 2*time.Minute })
	if p.on && len(p.again) < 5 {
		p.again = append(p.again, time.Now())
		p.start()
	}
}

// start asks for the screen, unless it is done (called with mu held).
func (p *portalEngine) start() {
	if p.asking || p.session != "" {
		return
	}
	p.asking, p.note = true, noteShareAsk
	p.run++
	run := p.run
	go safely(p.logf, "portal", func() { p.ask(run) })
}

// end closes the session (called with mu held).
func (p *portalEngine) end(note string) {
	p.run++
	p.asking, p.input, p.note, p.code = false, false, note, "permission"
	p.closeStreams()
	p.closed = false
	p.screens, p.session, p.moved, p.typed, p.held = nil, "", false, false, false
	if p.outs != nil {
		p.outs.w.close()
		p.outs = nil
	}
	if p.conn != nil {
		p.conn.Close() // the portal ends the session, and any window still open, with its connection
		p.conn = nil
	}
}

func (p *portalEngine) close() {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.end(noteShareIdle)
}

// refused: what the person said no to (or closed).
var errRefused = errors.New("refused by the person")

// errEnded: the desktop gave up, not the person.
var errEnded = errors.New("the desktop ended the request")

// ask opens a session, waits for the person's answer, then watches the session until it ends.
func (p *portalEngine) ask(run int) {
	err := p.open(run)
	if errors.Is(err, errEnded) { // KDE at the start of the session: its portal is not ready yet
		time.Sleep(3 * time.Second)
		p.mu.Lock()
		if p.run == run && p.conn != nil {
			p.conn.Close()
			p.conn = nil
		}
		p.mu.Unlock()
		err = p.open(run)
	}
	p.mu.Lock()
	if p.run != run { // stopped meanwhile
		p.mu.Unlock()
		return
	}
	p.asking = false
	if err != nil {
		p.logf("portal: %v", err)
		note := noteShareNo
		var oe *opError
		switch {
		case errors.As(err, &oe):
			note = oe.Message
		case !errors.Is(err, errRefused):
			note = "Cannot share this Wayland screen: " + firstRunes(err.Error(), 120)
		}
		p.end(note)
		if oe != nil {
			p.code = oe.Code
		}
	}
	p.mu.Unlock()
	p.change()
}

func portalOpts(kv ...any) map[string]dbus.Variant {
	m := map[string]dbus.Variant{}
	for i := 0; i+1 < len(kv); i += 2 {
		m[kv[i].(string)] = dbus.MakeVariant(kv[i+1])
	}
	return m
}

func portalToken() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return "harness_" + hex.EncodeToString(b)
}

func portalProp(c *dbus.Conn, iface, name string) uint32 {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second) // may start the portal
	defer cancel()
	var v dbus.Variant
	if c.Object(portalBus, portalPath).CallWithContext(ctx, "org.freedesktop.DBus.Properties.Get", 0, iface, name).Store(&v) != nil {
		return 0
	}
	n, _ := v.Value().(uint32)
	return n
}

// portalGone tells whether a signal says that the portal stopped (an update, a crash): its sessions are gone with it.
func portalGone(s *dbus.Signal) bool {
	return s.Name == "org.freedesktop.DBus.NameOwnerChanged" && len(s.Body) == 3 && s.Body[0] == portalBus && s.Body[2] == ""
}

// portalCall is one request to the portal and its answer, which comes later as a signal (the person takes the time they
// want). args come before the options.
func portalCall(c *dbus.Conn, signals <-chan *dbus.Signal, method string, opts map[string]dbus.Variant, args ...any) (map[string]dbus.Variant, error) {
	token := portalToken()
	opts["handle_token"] = dbus.MakeVariant(token)
	want := dbus.ObjectPath("/org/freedesktop/portal/desktop/request/" +
		strings.ReplaceAll(strings.TrimPrefix(c.Names()[0], ":"), ".", "_") + "/" + token)
	var handle dbus.ObjectPath
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	if err := c.Object(portalBus, portalPath).CallWithContext(ctx, method, 0, append(args, opts)...).Store(&handle); err != nil {
		return nil, err
	}
	for {
		s, ok := <-signals
		if !ok {
			return nil, errors.New("the session bus was closed")
		}
		if s.Name == portalSession+".Closed" {
			return nil, errRefused
		}
		if portalGone(s) {
			return nil, errors.New("the desktop portal stopped")
		}
		if s.Name != portalRequest+".Response" || (s.Path != want && s.Path != handle) || len(s.Body) < 2 {
			continue
		}
		code, _ := s.Body[0].(uint32)
		res, _ := s.Body[1].(map[string]dbus.Variant)
		switch code {
		case 0:
			return res, nil
		case 1:
			return nil, errRefused
		}
		return nil, fmt.Errorf("%w (%s)", errEnded, method[strings.LastIndex(method, ".")+1:])
	}
}

func (p *portalEngine) open(run int) error {
	c, err := sessionBus()
	if err != nil {
		return err
	}
	signals := make(chan *dbus.Signal, 32)
	c.Signal(signals)
	p.mu.Lock()
	if p.run != run {
		p.mu.Unlock()
		c.Close()
		return errRefused
	}
	p.conn = c // from here end() closes it, which also ends a wait for the person
	p.mu.Unlock()
	for _, m := range [][]dbus.MatchOption{
		{dbus.WithMatchInterface(portalRequest), dbus.WithMatchMember("Response")},
		{dbus.WithMatchInterface(portalSession), dbus.WithMatchMember("Closed")},
		{dbus.WithMatchInterface("org.freedesktop.DBus"), dbus.WithMatchMember("NameOwnerChanged"), dbus.WithMatchArg(0, portalBus)},
	} {
		if err := c.AddMatchSignal(m...); err != nil {
			return err
		}
	}
	if portalProp(c, portalCast, "version") == 0 {
		return &opError{"unsupported", noteNoPortal}
	}
	remoteV := portalProp(c, portalRemote, "version")
	remote := remoteV > 0 && portalProp(c, portalRemote, "AvailableDeviceTypes")&3 == 3
	iface := portalCast
	if remote {
		iface = portalRemote
	}
	res, err := portalCall(c, signals, iface+".CreateSession", portalOpts("session_handle_token", portalToken()))
	if err != nil {
		return err
	}
	var session dbus.ObjectPath
	switch v := res["session_handle"].Value().(type) { // a string, by a mistake of the portal kept for compatibility
	case string:
		session = dbus.ObjectPath(v)
	case dbus.ObjectPath:
		session = v
	}
	if !session.IsValid() {
		return errors.New("the portal gave no session")
	}
	cast := portalOpts("types", uint32(1), "multiple", true) // whole screens, as many as the person wants
	if portalProp(c, portalCast, "AvailableCursorModes")&1 != 0 {
		cast["cursor_mode"] = dbus.MakeVariant(uint32(1)) // without the pointer, as on the other systems
	}
	// remember the answer: with the devices when there are some (version 2), else with the screens (version 4)
	remember := cast
	if remote {
		devices := portalOpts("types", uint32(3)) // keyboard, pointer
		if remoteV >= 2 {
			remember = devices
		}
		if remoteV >= 2 {
			p.addToken(remember)
		}
		if _, err := portalCall(c, signals, portalRemote+".SelectDevices", devices, session); err != nil {
			return err
		}
	} else if portalProp(c, portalCast, "version") >= 4 {
		p.addToken(remember)
	}
	if _, err := portalCall(c, signals, portalCast+".SelectSources", cast, session); err != nil {
		return err
	}
	res, err = portalCall(c, signals, iface+".Start", portalOpts(), session, "")
	if err != nil {
		return err
	}
	token, _ := res["restore_token"].Value().(string)
	p.saveToken(token)
	screens := portalScreens(res["streams"].Value())
	if len(screens) == 0 {
		return errors.New("no screen was chosen")
	}
	devices, _ := res["devices"].Value().(uint32)

	// the first picture of each screen: its size in pixels, and the proof that it can be read
	for _, s := range screens {
		s.stream, err = p.openStream(c, session, s)
		if err != nil {
			return err
		}
		img, err := s.stream.Frame(portalFrameWait)
		if err != nil {
			for _, s := range screens {
				if s.stream != nil {
					s.stream.Close()
				}
			}
			return err
		}
		s.sized(img)
		s.lastUsed = time.Now()
	}
	owned := func(name string) (yes bool) {
		_ = c.BusObject().Call("org.freedesktop.DBus.NameHasOwner", 0, name).Store(&yes)
		return yes
	}
	mutter, kwin := owned("org.gnome.Mutter.RemoteDesktop"), owned("org.kde.KWin")
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.run != run {
		for _, s := range screens {
			s.stream.Close()
		}
		return errRefused
	}
	p.session, p.screens, p.input, p.mutter, p.kwin = session, screens, remote && devices&3 == 3, mutter, kwin
	p.note, p.code = "", ""
	if w, err := wlDial(); err == nil {
		if p.outs, err = newWlOutputs(w); err != nil {
			w.close()
			p.outs = nil
		} else {
			matchOutputs(screens, p.outs.outs)
		}
	}
	if !p.input {
		p.note, p.code = noteShareView, "permission"
		if !remote {
			p.note, p.code = noteNoRemote, "unsupported"
		}
	}
	p.sweepLater()
	go safely(p.logf, "portal session", func() { p.watch(run, signals) })
	return nil
}

// portalScreens reads the streams of the answer: a(ua{sv}).
func portalScreens(v any) []*portalScreen {
	list, _ := v.([][]any)
	var out []*portalScreen
	for _, it := range list {
		if len(it) < 2 {
			continue
		}
		node, ok := it[0].(uint32)
		props, _ := it[1].(map[string]dbus.Variant)
		if !ok {
			continue
		}
		s := &portalScreen{node: node}
		s.d.id = node
		s.d.X, s.d.Y, _ = variantPair(props["position"])
		s.lw, s.lh, _ = variantPair(props["size"])
		s.pw, s.ph = s.lw, s.lh
		s.serial, _ = props["pipewire-serial"].Value().(uint64)
		out = append(out, s)
	}
	slices.SortStableFunc(out, func(a, b *portalScreen) int {
		if a.d.X != b.d.X {
			return a.d.X - b.d.X
		}
		return a.d.Y - b.d.Y
	})
	main := 0
	for i, s := range out {
		s.d.Name = fmt.Sprintf("Screen %d", i+1)
		if s.d.X == 0 && s.d.Y == 0 {
			main = i
		}
	}
	if len(out) > 0 {
		out[main].d.Main = true
	}
	return out
}

// matchOutputs finds the Wayland output of each screen: same place and same size, else the only one.
func matchOutputs(screens []*portalScreen, outs []*wlOutput) {
	for _, s := range screens {
		for _, o := range outs {
			if o.x == s.d.X && o.y == s.d.Y && o.lw == s.lw && o.lh == s.lh || len(outs) == 1 && len(screens) == 1 {
				s.out, s.was = o, *o
				break
			}
		}
	}
}

// follow brings the place and the size of the screens up to date: the person may change the resolution, the scale or the
// layout of their screens during the share (the pictures follow by themselves). Called with mu held.
func (p *portalEngine) follow() {
	if p.outs == nil || p.outs.update() != nil {
		return
	}
	for _, s := range p.screens {
		o := s.out
		if o == nil || o.lw <= 0 || o.lh <= 0 {
			continue
		}
		w := s.was
		if !slices.Contains(p.outs.outs, o) || p.mutter && (o.mw != w.mw || o.mh != w.mh || o.lw != w.lw || o.lh != w.lh || o.transform != w.transform) {
			p.logf("portal: %s changed: sharing again", s.d.Name)
			p.renew()
			return
		}
		s.d.X, s.d.Y, s.lw, s.lh = o.x, o.y, o.lw, o.lh
		s.d.scale = float64(s.d.W) / float64(s.lw)
	}
}

func variantPair(v dbus.Variant) (x, y int, ok bool) {
	l, _ := v.Value().([]any)
	if len(l) != 2 {
		return 0, 0, false
	}
	a, ok1 := l[0].(int32)
	b, ok2 := l[1].(int32)
	return int(a), int(b), ok1 && ok2
}

// sized notes the size of the screen's pictures; true when it changed.
func (s *portalScreen) sized(img *image.RGBA) bool {
	w, h := img.Rect.Dx(), img.Rect.Dy()
	if s.lw <= 0 || s.lh <= 0 {
		s.lw, s.lh, s.pw, s.ph = w, h, w, h
	}
	if s.d.W == w && s.d.H == h {
		return false
	}
	s.d.W, s.d.H, s.d.scale = w, h, float64(w)/float64(s.lw)
	return true
}

func (p *portalEngine) openStream(c *dbus.Conn, session dbus.ObjectPath, s *portalScreen) (*pwStream, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	var fd dbus.UnixFD
	if err := c.Object(portalBus, portalPath).CallWithContext(ctx, portalCast+".OpenPipeWireRemote", 0, session,
		map[string]dbus.Variant{}).Store(&fd); err != nil {
		return nil, err
	}
	return pwOpen(int(fd), s.node, s.serial, p.logf)
}

// watch follows the session until it ends: the person stopped it, or the desktop did (a locked screen, a portal updated).
func (p *portalEngine) watch(run int, signals <-chan *dbus.Signal) {
	gone := false
	for s := range signals {
		p.mu.Lock()
		if p.run != run {
			p.mu.Unlock()
			return
		}
		gone = portalGone(s)
		p.closed = p.closed || s.Name == portalSession+".Closed" && s.Path == p.session
		over := gone || p.closed
		p.mu.Unlock()
		if over {
			break
		}
	}
	time.Sleep(time.Second) // a lock says so a little after it closed the session
	locked := sessionLocked()
	p.mu.Lock()
	if p.run != run {
		p.mu.Unlock()
		return
	}
	p.logf("portal: the session was closed (locked: %v, portal stopped: %v)", locked, gone)
	note := noteShareNo
	if locked {
		note = noteShareLocked
	}
	p.end(note)
	run = p.run
	if gone && !locked {
		p.askAgain()
	}
	p.mu.Unlock()
	p.change()
	if locked {
		p.afterUnlock(run)
	}
}

// afterUnlock goes on with the share once the person is back (no window when they let it be remembered).
func (p *portalEngine) afterUnlock(run int) {
	for {
		time.Sleep(3 * time.Second)
		p.mu.Lock()
		over := p.run != run || !p.on // turned off, or asked again meanwhile
		p.mu.Unlock()
		if over {
			return
		}
		if !sessionLocked() {
			p.share(true)
			return
		}
	}
}

// sessionLocked tells whether the desktop is locked, false when it does not say.
func sessionLocked() bool {
	c, err := sessionBus()
	if err != nil {
		return false
	}
	defer c.Close()
	for _, d := range [][2]string{{"org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"},
		{"org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"}} {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		var on bool
		err := c.Object(d[0], dbus.ObjectPath(d[1])).CallWithContext(ctx, d[0]+".GetActive", dbus.FlagNoAutoStart).Store(&on)
		cancel()
		if err == nil {
			return on
		}
	}
	return false
}

// ---- the remembered answer ----

type shareToken struct {
	Token string `json:"token"`
}

// keeps tells whether this engine may remember (the checks of `harness-link diag` work in the temporary folder).
func (p *portalEngine) keeps() bool { return p.dir != "" && p.dir != os.TempDir() }

func (p *portalEngine) addToken(opts map[string]dbus.Variant) {
	if !p.keeps() {
		return
	}
	opts["persist_mode"] = dbus.MakeVariant(uint32(2)) // until the person takes it back
	var t shareToken
	if b, err := os.ReadFile(filepath.Join(p.dir, shareTokenName)); err == nil && json.Unmarshal(b, &t) == nil && t.Token != "" {
		opts["restore_token"] = dbus.MakeVariant(t.Token)
	}
}

func (p *portalEngine) saveToken(token string) {
	if !p.keeps() {
		return
	}
	path := filepath.Join(p.dir, shareTokenName)
	if token == "" { // not remembered: the old one was good for one start only
		_ = os.Remove(path)
		return
	}
	b, _ := json.Marshal(shareToken{token})
	if err := writeFileAtomic(path, append(b, '\n'), 0o600); err != nil {
		p.logf("portal: the answer cannot be remembered: %v", err)
	}
}

// ---- pictures ----

func (p *portalEngine) screen(id uint32) *portalScreen {
	for _, s := range p.screens {
		if s.node == id {
			return s
		}
	}
	return nil
}

func (p *portalEngine) capture(id uint32) (*image.RGBA, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	s := p.screen(id)
	if s == nil {
		return nil, errScreenGone
	}
	if s.stream == nil || !s.stream.alive() {
		if s.stream != nil {
			s.stream.Close()
		}
		var err error
		if s.stream, err = p.openStream(p.conn, p.session, s); err != nil {
			s.stream = nil
			return nil, p.lose(s, err)
		}
	}
	img, err := s.stream.Frame(portalFrameWait)
	if err != nil {
		s.stream.Close()
		s.stream = nil
		return nil, p.lose(s, err)
	}
	s.lastUsed = time.Now()
	p.sweepLater()
	if s.sized(img) {
		go p.change()
	}
	return img, nil
}

var errScreenGone = errors.New("the screens of this computer changed: take a new screenshot")

// lose says what an error of a stream means: PipeWire refusing it means that the screen is gone. Called with mu held.
func (p *portalEngine) lose(s *portalScreen, err error) error {
	var pe pwError
	if !errors.As(err, &pe) {
		return err
	}
	p.logf("portal: %s: %v", s.d.Name, err)
	p.renew()
	return errScreenGone
}

// renew shares again after a change of the screens (unplugged, another resolution or scale): GNOME ends the pictures
// without a word then. No window when the answer is remembered. Not when the person just stopped the share: the desktop
// says it a moment after the pictures end, hence the wait. Called with mu held.
func (p *portalEngine) renew() {
	p.closeStreams()
	p.screens, p.input, p.note, p.code = nil, false, noteShareNo, "permission"
	run := p.run
	go safely(p.logf, "portal", func() {
		time.Sleep(700 * time.Millisecond)
		locked := sessionLocked()
		p.mu.Lock()
		if p.run != run || p.closed {
			p.mu.Unlock()
			return
		}
		if locked {
			p.end(noteShareLocked)
		} else {
			p.end(noteShareNo)
			p.askAgain()
		}
		run := p.run
		p.mu.Unlock()
		p.change()
		if locked {
			p.afterUnlock(run)
		}
	})
}

func (p *portalEngine) closeStreams() {
	for _, s := range p.screens {
		if s.stream != nil {
			s.stream.Close()
		}
	}
}

// sweepLater closes the streams nobody used for a while (called with mu held).
func (p *portalEngine) sweepLater() {
	if p.sweep != nil {
		p.sweep.Stop()
	}
	p.sweep = time.AfterFunc(portalStreamTTL, func() {
		p.mu.Lock()
		defer p.mu.Unlock()
		again := false
		for _, s := range p.screens {
			if s.stream == nil {
				continue
			}
			if time.Since(s.lastUsed) >= portalStreamTTL-time.Second {
				s.stream.Close()
				s.stream = nil
			} else {
				again = true
			}
		}
		if again {
			p.sweepLater()
		}
	})
}

// ---- input ----

// notify calls an input method of the portal: session, options, then args.
func (p *portalEngine) notify(method string, opts map[string]dbus.Variant, args ...any) error {
	p.mu.Lock()
	c, session := p.conn, p.session
	p.mu.Unlock()
	if c == nil || session == "" {
		return &opError{"permission", noteShareNo}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	return c.Object(portalBus, portalPath).CallWithContext(ctx, portalRemote+"."+method, 0,
		append([]any{session, opts}, args...)...).Err
}

func (p *portalEngine) move(id uint32, x, y int) error {
	p.mu.Lock()
	first := !p.moved
	p.moved = true
	p.mu.Unlock()
	if first { // the desktop creates the pointer at the first event, and may lose it: a click would land elsewhere
		if err := p.moveTo(id, x, y); err != nil {
			return err
		}
		time.Sleep(200 * time.Millisecond)
	}
	return p.moveTo(id, x, y)
}

func (p *portalEngine) moveTo(id uint32, x, y int) error {
	p.mu.Lock()
	p.follow()
	s := p.screen(id)
	if s != nil && s.stream != nil && !s.stream.alive() {
		p.renew()
		s = nil
	}
	if s == nil {
		p.mu.Unlock()
		return errScreenGone // not a click at the place of another thing
	}
	fx, fy := portalPoint(s, x, y)
	from, held := p.at, p.held
	p.at = [2]float64{float64(s.d.X) + fx, float64(s.d.Y) + fy}
	to, k := p.at, 1.0
	if p.mutter {
		k = s.d.scale // Mutter reads the pixels of the picture
	}
	ax, ay := min(fx*k, float64(s.pw)-0.5), min(fy*k, float64(s.ph)-0.5)
	p.mu.Unlock()
	// The portal refuses a point beyond the size of the screen (in the desktop's units, as it was when the share began), so
	// that only a part of the screen can be reached at once when GNOME scales it. The rest of the way is a relative move
	// (nothing accelerates it), and the whole way while a button is held: no jump in a drag.
	dx, dy := fx-ax/k, fy-ay/k
	direct := dx < 1e-6 && dy < 1e-6
	if held && !direct {
		return p.notify("NotifyPointerMotion", portalOpts(), to[0]-from[0], to[1]-from[1])
	}
	if err := p.notify("NotifyPointerMotionAbsolute", portalOpts(), id, ax, ay); err != nil || direct {
		return err
	}
	return p.notify("NotifyPointerMotion", portalOpts(), dx, dy)
}

// portalPoint is a pixel of the picture in the units of the portal, the screen's own (at scale 2, half as many): the
// middle of the pixel.
func portalPoint(s *portalScreen, x, y int) (float64, float64) {
	if s.d.W <= 0 || s.d.H <= 0 || s.lw <= 0 || s.lh <= 0 {
		return float64(x), float64(y)
	}
	return (float64(x) + 0.5) * float64(s.lw) / float64(s.d.W), (float64(y) + 0.5) * float64(s.lh) / float64(s.d.H)
}

func (p *portalEngine) button(code uint32, down bool) error {
	p.mu.Lock()
	p.held = down
	p.mu.Unlock()
	return p.notify("NotifyPointerButton", portalOpts(), int32(code), flag(down))
}

func (p *portalEngine) scroll(dx, dy int) error {
	notch := int32(1)
	p.mu.Lock()
	if p.kwin {
		notch = 15 // KDE's portal takes the steps for a distance: a notch of a real wheel is 15
	}
	p.mu.Unlock()
	for axis, n := range []int{dy, dx} { // 0: vertical, 1: horizontal
		step := notch
		if n < 0 {
			step, n = -notch, -n
		}
		for range n {
			if err := p.notify("NotifyPointerAxisDiscrete", portalOpts(), uint32(axis), step); err != nil {
				return err
			}
			time.Sleep(8 * time.Millisecond)
		}
	}
	return nil
}

func (p *portalEngine) keysym(ks int32, down bool) error {
	return p.notify("NotifyKeyboardKeysym", portalOpts(), ks, flag(down))
}

// layout is the person's layout, read again after a while (they may switch it).
func (p *portalEngine) layout() *layout {
	p.mu.Lock()
	keys, fresh, first := p.keys, time.Since(p.keysAt) < 2*time.Second, !p.typed
	p.typed = true
	p.mu.Unlock()
	wake := func() {
		_ = p.keysym(0xffe1, true) // Shift
		_ = p.keysym(0xffe1, false)
		time.Sleep(300 * time.Millisecond)
	}
	if first { // KDE loses the very first key of a session
		wake()
	}
	if !fresh {
		keys = currentLayout(p.logf, wake)
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	p.keys, p.keysAt = keys, time.Now()
	return keys
}

func (p *portalEngine) key(name string, down bool) error {
	ks, ok := keyNameKeysym(name)
	if !ok {
		return badRequest("unknown key %q", name)
	}
	l := p.layout() // also wakes the keyboard of a computer that has none
	if r := []rune(name); len(r) == 1 && l != nil {
		k, ok := l.chars[r[0]]
		if !ok {
			return notOnKeyboard(r)
		}
		return p.keysym(int32(k.ks), down)
	}
	return p.keysym(int32(ks), down)
}

func notOnKeyboard(l []rune) error {
	s := make([]string, 0, 12)
	for _, r := range l[:min(len(l), 12)] {
		s = append(s, string(r))
	}
	return &opError{"unsupported", "nothing was typed: this computer's keyboard layout has no key for " + strings.Join(s, " ") +
		" (a limit of its Wayland desktop). Write it without them, or paste: wl-copy with the Terminal function, then ctrl+v."}
}

// press types one key of the layout. The desktop presses Shift or AltGr itself, not both (level 3).
func (p *portalEngine) press(k layoutKey) error {
	held := []int32{}
	if k.level == 3 {
		held = []int32{0xffe1, 0xfe03} // Shift, AltGr
	}
	var err error
	for _, m := range held {
		err = errors.Join(err, p.keysym(m, true))
	}
	if err == nil {
		err = p.keysym(int32(k.ks), true)
		err = errors.Join(err, p.keysym(int32(k.ks), false))
	}
	for _, m := range held {
		err = errors.Join(err, p.keysym(m, false))
	}
	time.Sleep(3 * time.Millisecond)
	return err
}

func (p *portalEngine) text(s string) error {
	l := p.layout()
	var missing []rune
	var bus *dbus.Conn
	var field atspiRef
	if l != nil {
		if missing = l.missing(s); len(missing) > 0 {
			if c, err := a11yBus(); err == nil {
				bus, field = c, atActiveField(c)
			}
			if field.null() {
				return notOnKeyboard(missing)
			}
		}
	}
	rs := []rune(s)
	for i := 0; i < len(rs); i++ {
		var err error
		switch r := rs[i]; {
		case r == '\r':
		case r == '\n':
			err = p.press(layoutKey{ks: 0xff0d})
		case r == '\t':
			err = p.press(layoutKey{ks: 0xff09})
		case l == nil:
			err = p.press(layoutKey{ks: uint32(runeKeysym(r))})
		case slices.Contains(missing, r): // with the ones that follow, straight into the field
			n := i + 1
			for n < len(rs) && slices.Contains(missing, rs[n]) {
				n++
			}
			time.Sleep(60 * time.Millisecond) // the keys before it have arrived
			if !atInsert(bus, field, string(rs[i:n]), true) {
				return &opError{"failed", fmt.Sprintf("the field refused %q: only what comes before it was typed", string(rs[i:n]))}
			}
			i = n - 1
		default:
			for _, k := range l.keysFor(r) {
				if err = p.press(k); err != nil {
					break
				}
			}
		}
		if err != nil {
			return err
		}
	}
	return nil
}
