//go:build linux

package main

// Wayland desktops that let an app take the screen's picture and act as a pointer and a keyboard with the wlroots
// protocols: Sway, Hyprland, river, labwc, Wayfire, niri... No window to accept: like X11, the Screen function of
// Harness Link is the switch. GNOME and KDE do not have them (portal_linux.go).

import (
	"errors"
	"fmt"
	"image"
	"slices"
	"syscall"
	"time"

	"golang.org/x/sys/unix"
)

type wlOutput struct {
	global    uint32 // name in the registry
	id        uint32
	xdg       uint32
	version   uint32
	name      string
	x, y      int // place in the desktop's own units
	lw, lh    int
	mw, mh    int // the mode, in pixels, before the rotation
	transform int
}

// size is the picture's size, once upright.
func (o *wlOutput) size() (int, int) {
	if o.transform%2 == 1 {
		return o.mh, o.mw
	}
	return o.mw, o.mh
}

func (o *wlOutput) scale() float64 {
	if w, _ := o.size(); o.lw > 0 && w > 0 {
		return float64(w) / float64(o.lw)
	}
	return 1
}

// wlOutputs follows the screens of the desktop.
type wlOutputs struct {
	w      *wlConn
	xdgMgr uint32
	outs   []*wlOutput
}

func newWlOutputs(w *wlConn) (*wlOutputs, error) {
	l := &wlOutputs{w: w}
	l.xdgMgr, _ = w.bind("zxdg_output_manager_v1", 2, nil)
	return l, l.update()
}

// update brings the list up to date.
func (l *wlOutputs) update() error {
	w := l.w
	if err := w.sync(); err != nil {
		return err
	}
	if !w.changed {
		return nil
	}
	w.changed = false
	l.outs = slices.DeleteFunc(l.outs, func(o *wlOutput) bool {
		for _, g := range w.globals {
			if g.name == o.global {
				return false
			}
		}
		return true
	})
	for _, g := range w.globals {
		if g.iface != "wl_output" || slices.ContainsFunc(l.outs, func(o *wlOutput) bool { return o.global == g.name }) {
			continue
		}
		o := &wlOutput{global: g.name}
		o.id, o.version = w.bindGlobal(g, 4, func(op uint16, a *wlArgs) {
			switch op {
			case 0: // geometry
				x, y := a.i32(), a.i32()
				a.i32()
				a.i32()
				a.i32()
				a.str()
				a.str()
				o.transform = a.i32() & 7
				if o.xdg == 0 {
					o.x, o.y = x, y
				}
			case 1: // mode
				if flags, mw, mh := a.u32(), a.i32(), a.i32(); flags&1 != 0 {
					o.mw, o.mh = mw, mh
				}
			case 4:
				o.name = a.str()
			}
		})
		if l.xdgMgr != 0 {
			o.xdg = w.newID(func(op uint16, a *wlArgs) {
				switch op {
				case 0:
					o.x, o.y = a.i32(), a.i32()
				case 1:
					o.lw, o.lh = a.i32(), a.i32()
				case 3:
					o.name = a.str()
				}
			})
			w.req(l.xdgMgr, 1, o.xdg, o.id)
		}
		l.outs = append(l.outs, o)
	}
	return w.sync()
}

// wlrEngine is the engine of these desktops. Its caller (waylandBackend) holds a lock.
type wlrEngine struct {
	logf func(string, ...any)
	w    *wlConn
	*wlOutputs

	shm, copier, seat, ptrMgr, kbMgr uint32
	copierV                          uint32

	ptr   uint32          // the virtual pointer
	kb    uint32          // the virtual keyboard
	kbSpr map[rune]uint32 // the characters on the spare keys of the keymap in use
	mods  uint32
	start time.Time
}

// newWlrEngine connects; an error when the desktop lacks what a screenshot needs.
func newWlrEngine(logf func(string, ...any)) (*wlrEngine, error) {
	w, err := wlDial()
	if err != nil {
		return nil, err
	}
	e := &wlrEngine{logf: logf, w: w, start: time.Now()}
	e.copier, e.copierV = w.bind("zwlr_screencopy_manager_v1", 3, nil)
	e.shm, _ = w.bind("wl_shm", 1, nil)
	if e.copier == 0 || e.shm == 0 {
		w.close()
		return nil, errors.New("this desktop has no wlr-screencopy protocol")
	}
	e.seat, _ = w.bind("wl_seat", 1, nil)
	e.ptrMgr, _ = w.bind("zwlr_virtual_pointer_manager_v1", 1, nil)
	e.kbMgr, _ = w.bind("zwp_virtual_keyboard_manager_v1", 1, nil)
	if e.wlOutputs, err = newWlOutputs(w); err != nil {
		w.close()
		return nil, err
	}
	return e, nil
}

func (e *wlrEngine) state() wlState {
	if err := e.update(); err != nil {
		return wlState{note: "Lost the connection to the screen.", code: "no_display", lost: true}
	}
	s := wlState{input: e.ptrMgr != 0 && e.kbMgr != 0 && e.seat != 0}
	if !s.input {
		s.note, s.code = "This Wayland desktop has no virtual pointer or keyboard: Harness can see the screen, not use it.", "unsupported"
	}
	best := -1
	for i, o := range e.outs {
		w, h := o.size()
		if w <= 0 || h <= 0 {
			continue
		}
		name := o.name
		if name == "" {
			name = fmt.Sprintf("Screen %d", i+1)
		}
		s.displays = append(s.displays, wlDisplay{display{Name: name, X: o.x, Y: o.y, W: w, H: h}, o.scale(), o.global})
		// no main screen in these desktops: the one at the top left
		if n := len(s.displays) - 1; best < 0 || o.x*o.x+o.y*o.y < s.displays[best].X*s.displays[best].X+s.displays[best].Y*s.displays[best].Y {
			best = n
		}
	}
	if best < 0 {
		return wlState{note: "This computer has no screen on.", code: "no_display"}
	}
	s.displays[best].Main = true
	return s
}

func (e *wlrEngine) out(id uint32) *wlOutput {
	for _, o := range e.outs {
		if o.global == id {
			return o
		}
	}
	return nil
}

func (e *wlrEngine) capture(id uint32) (*image.RGBA, error) {
	o := e.out(id)
	if o == nil {
		return nil, errors.New("this screen is gone")
	}
	w := e.w
	var format, bw, bh, stride, flags uint32
	ready, failed, gotBuffer, sized := false, false, false, false
	frame := w.newID(func(op uint16, a *wlArgs) {
		switch op {
		case 0:
			format, bw, bh, stride = a.u32(), a.u32(), a.u32(), a.u32()
			gotBuffer = true
			sized = sized || e.copierV < 3
		case 1:
			flags = a.u32()
		case 2:
			ready = true
		case 3:
			failed = true
		case 6:
			sized = true
		}
	})
	w.req(e.copier, 0, frame, 0, o.id) // capture_output, without the pointer
	defer w.req(frame, 1)
	if err := w.wait(func() bool { return sized || failed }, wlTimeout); err != nil {
		return nil, err
	}
	size := int64(stride) * int64(bh)
	if failed || !gotBuffer || bw == 0 || bh == 0 || stride < bw*3 || size > 1<<30 {
		return nil, errors.New("the desktop refused the screenshot")
	}
	fd, err := unix.MemfdCreate("harness-link", unix.MFD_CLOEXEC)
	if err != nil {
		return nil, err
	}
	defer syscall.Close(fd)
	if err := syscall.Ftruncate(fd, size); err != nil {
		return nil, err
	}
	mem, err := syscall.Mmap(fd, 0, int(size), syscall.PROT_READ|syscall.PROT_WRITE, syscall.MAP_SHARED)
	if err != nil {
		return nil, err
	}
	defer func() { _ = syscall.Munmap(mem) }()
	pool, buf := w.newID(nil), uint32(0)
	w.reqFd(e.shm, 0, fd, pool, uint32(size))
	buf = w.newID(nil)
	w.req(pool, 0, buf, 0, bw, bh, stride, format)
	w.req(pool, 1)
	defer w.req(buf, 0)
	w.req(frame, 0, buf)
	if err := w.wait(func() bool { return ready || failed }, wlTimeout); err != nil {
		return nil, err
	}
	if failed {
		return nil, errors.New("the desktop refused the screenshot (is it locked?)")
	}
	img := shmImage(mem, format, int(bw), int(bh), int(stride))
	if img == nil {
		return nil, fmt.Errorf("screen format not supported (%#x)", format)
	}
	return upright(img, o.transform, flags&1 != 0), nil
}

// shmImage reads a picture in one of the formats of wl_shm; nil when it is not one of these.
func shmImage(mem []byte, format uint32, w, h, stride int) *image.RGBA {
	bytes3 := func(r, b int) *image.RGBA {
		img := image.NewRGBA(image.Rect(0, 0, w, h))
		for y := range h {
			for x := range w {
				p, o := mem[y*stride+3*x:], img.Pix[y*img.Stride+4*x:]
				o[0], o[1], o[2], o[3] = p[r], p[1], p[b], 255
			}
		}
		return img
	}
	bits10 := func(rs, bs uint) *image.RGBA {
		img := image.NewRGBA(image.Rect(0, 0, w, h))
		for y := range h {
			for x := range w {
				v, o := le.Uint32(mem[y*stride+4*x:]), img.Pix[y*img.Stride+4*x:]
				o[0], o[1], o[2], o[3] = uint8(v>>rs>>2), uint8(v>>10>>2), uint8(v>>bs>>2), 255
			}
		}
		return img
	}
	if format != 0x34324742 && format != 0x34324752 && stride < 4*w {
		return nil
	}
	switch format {
	case 0, 1: // ARGB8888, XRGB8888 (little-endian: blue first)
		return rgbaFrom(mem, w, h, stride, 2, 1, 0)
	case 0x34324241, 0x34324258: // ABGR8888, XBGR8888
		return rgbaFrom(mem, w, h, stride, 0, 1, 2)
	case 0x34324152, 0x34325852: // RGBA8888, RGBX8888
		return rgbaFrom(mem, w, h, stride, 3, 2, 1)
	case 0x34324142, 0x34325842: // BGRA8888, BGRX8888
		return rgbaFrom(mem, w, h, stride, 1, 2, 3)
	case 0x34324742: // BGR888: red first in memory
		return bytes3(0, 2)
	case 0x34324752: // RGB888
		return bytes3(2, 0)
	case 0x30335258, 0x30335241: // XRGB2101010, ARGB2101010
		return bits10(20, 0)
	case 0x30334258, 0x30334241: // XBGR2101010, ABGR2101010
		return bits10(0, 20)
	}
	return nil
}

// upright turns the picture of a rotated screen (a wl_output transform: quarter turns, + 4 when mirrored) the way the
// person sees it. inverted: the lines come bottom first.
func upright(src *image.RGBA, transform int, inverted bool) *image.RGBA {
	if transform == 0 && !inverted {
		return src
	}
	w, h := src.Rect.Dx(), src.Rect.Dy()
	dw, dh := w, h
	if transform%2 == 1 {
		dw, dh = h, w
	}
	dst := image.NewRGBA(image.Rect(0, 0, dw, dh))
	for y := range dh {
		for x := range dw {
			u := x
			if transform >= 4 {
				u = dw - 1 - x
			}
			var sx, sy int
			switch transform % 4 {
			case 0:
				sx, sy = u, y
			case 1:
				sx, sy = y, h-1-u
			case 2:
				sx, sy = w-1-u, h-1-y
			case 3:
				sx, sy = w-1-y, u
			}
			if inverted {
				sy = h - 1 - sy
			}
			copy(dst.Pix[y*dst.Stride+4*x:][:4], src.Pix[sy*src.Stride+4*sx:][:4])
		}
	}
	return dst
}

func (e *wlrEngine) ms() uint32 { return uint32(time.Since(e.start).Milliseconds()) }

// pointer is the virtual pointer. Not tied to a screen (version 2 can): desktops then turn its coordinates with a
// rotated screen, some only.
func (e *wlrEngine) pointer() uint32 {
	if e.ptr == 0 {
		e.ptr = e.w.newID(nil)
		e.w.req(e.ptrMgr, 0, e.seat, e.ptr)
	}
	return e.ptr
}

func (e *wlrEngine) move(id uint32, x, y int) error {
	o := e.out(id)
	if o == nil {
		return errors.New("this screen is gone")
	}
	px, py, w, h := wholeDesktop(e.outs, o, x, y)
	p := e.pointer()
	e.w.req(p, 1, e.ms(), px, py, w, h)
	e.w.req(p, 4)
	return e.w.sync()
}

// wholeDesktop is a pixel of the screen o in the space of all the screens together, in sixteenths of the desktop's own
// units (a screen at scale 2 has two pixels in each), and the size of that space.
func wholeDesktop(outs []*wlOutput, o *wlOutput, x, y int) (px, py, w, h uint32) {
	pw, ph := o.size()
	if o.lw <= 0 || o.lh <= 0 { // the desktop does not say its units: one screen
		return uint32(x), uint32(y), uint32(pw), uint32(ph)
	}
	left, top, right, bottom := o.x, o.y, o.x+o.lw, o.y+o.lh
	for _, q := range outs {
		if q.lw > 0 && q.lh > 0 {
			left, top, right, bottom = min(left, q.x), min(top, q.y), max(right, q.x+q.lw), max(bottom, q.y+q.lh)
		}
	}
	return uint32((o.x-left)*16 + (2*x+1)*o.lw*8/pw), uint32((o.y-top)*16 + (2*y+1)*o.lh*8/ph), // the middle of the pixel
		uint32(right-left) * 16, uint32(bottom-top) * 16
}

func (e *wlrEngine) button(code uint32, down bool) error {
	p := e.pointer()
	e.w.req(p, 2, e.ms(), code, flag(down))
	e.w.req(p, 4)
	return e.w.sync()
}

func (e *wlrEngine) scroll(dx, dy int) error {
	p := e.pointer()
	notch := func(axis uint32, n int) {
		step := int32(1)
		if n < 0 {
			step, n = -1, -n
		}
		for range n {
			e.w.req(p, 5, 0)                                              // from a wheel
			e.w.req(p, 7, e.ms(), axis, uint32(step*15<<8), uint32(step)) // 15 units a notch, as a mouse
			e.w.req(p, 4)
			_ = e.w.sync()
			time.Sleep(8 * time.Millisecond)
		}
	}
	notch(0, dy)
	notch(1, dx)
	return e.w.sync()
}

// keymap makes sure these characters are on the keyboard: it is created with the first key, and its keymap replaced
// when a character is missing.
func (e *wlrEngine) keymap(need []rune) error {
	missing := e.kb == 0
	for _, r := range need {
		if _, ok := e.kbSpr[r]; !ok {
			missing = true
		}
	}
	if !missing {
		return nil
	}
	if e.kb == 0 {
		e.kb = e.w.newID(nil)
		e.w.req(e.kbMgr, 0, e.seat, e.kb)
	}
	if e.kbSpr == nil || len(e.kbSpr)+len(need) > len(wlSpare) {
		e.kbSpr = map[rune]uint32{}
	}
	for _, r := range need {
		if _, ok := e.kbSpr[r]; !ok {
			e.kbSpr[r] = wlSpare[len(e.kbSpr)]
		}
	}
	text := append([]byte(wlKeymap(e.kbSpr)), 0)
	fd, err := unix.MemfdCreate("harness-link-keymap", unix.MFD_CLOEXEC)
	if err != nil {
		return err
	}
	defer syscall.Close(fd)
	if _, err := syscall.Write(fd, text); err != nil {
		return err
	}
	e.w.reqFd(e.kb, 0, fd, 1, uint32(len(text)))
	e.setMods(e.mods)
	if err := e.w.sync(); err != nil {
		return err
	}
	time.Sleep(20 * time.Millisecond) // the app in front reads the new keymap
	return nil
}

func (e *wlrEngine) setMods(m uint32) { e.w.req(e.kb, 2, m, 0, 0, 0) }

func (e *wlrEngine) press(k wlKey, down bool) {
	if k.shift && down {
		e.setMods(e.mods | 1)
	}
	e.w.req(e.kb, 1, e.ms(), k.code, flag(down))
	if k.shift && !down {
		e.setMods(e.mods)
	}
}

func (e *wlrEngine) key(name string, down bool) error {
	code, ok := wlNamed[name]
	k := wlKey{code: code}
	if !ok {
		r := []rune(name)
		if len(r) != 1 {
			return badRequest("unknown key %q", name)
		}
		if k, ok = wlUS[r[0]]; !ok {
			if err := e.keymap(r); err != nil {
				return err
			}
			k = wlKey{code: e.kbSpr[r[0]]}
		}
	}
	if err := e.keymap(nil); err != nil {
		return err
	}
	e.press(k, down)
	if m := wlMods[name]; m != 0 {
		if down {
			e.mods |= m
		} else {
			e.mods &^= m
		}
		e.setMods(e.mods)
	}
	return e.w.sync()
}

func (e *wlrEngine) text(s string) error {
	rs := []rune(s)
	for len(rs) > 0 {
		// as many characters as the spare keys can hold at once
		var need []rune
		n := 0
		for ; n < len(rs); n++ {
			r := rs[n]
			if _, us := wlUS[r]; us || r == '\n' || r == '\r' || r == '\t' || slices.Contains(need, r) {
				continue
			}
			if len(need) == len(wlSpare) {
				break
			}
			need = append(need, r)
		}
		if err := e.keymap(need); err != nil {
			return err
		}
		for _, r := range rs[:n] {
			var k wlKey
			switch r {
			case '\r':
				continue
			case '\n':
				k.code = wlNamed["enter"]
			case '\t':
				k.code = wlNamed["tab"]
			default:
				var ok bool
				if k, ok = wlUS[r]; !ok {
					k.code = e.kbSpr[r]
				}
			}
			e.press(k, true)
			e.press(k, false)
			if err := e.w.sync(); err != nil {
				return err
			}
			time.Sleep(3 * time.Millisecond)
		}
		rs = rs[n:]
	}
	return nil
}

func (e *wlrEngine) share(bool) {} // nothing to ask here

func (e *wlrEngine) close() { e.w.close() } // the desktop releases the pointer, the keyboard and their keys

func flag(on bool) uint32 {
	if on {
		return 1
	}
	return 0
}
