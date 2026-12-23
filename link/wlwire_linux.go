//go:build linux

package main

// A small Wayland client: the wire protocol only (object id, size and opcode, arguments, file descriptors beside),
// without a window. Used by wlroots_linux.go. Not safe for several goroutines: its user holds a lock. Nothing runs in
// the background: events are read when an answer is waited for.

import (
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"syscall"
	"time"
)

const wlTimeout = 3 * time.Second

var errNoWayland = errors.New("no Wayland display (WAYLAND_DISPLAY is not set)")

// wlArgs reads the arguments of an event; a mistake gives zeros and sets bad.
type wlArgs struct {
	b   []byte
	bad bool
}

func (a *wlArgs) u32() uint32 {
	if len(a.b) < 4 {
		a.bad = true
		return 0
	}
	v := le.Uint32(a.b)
	a.b = a.b[4:]
	return v
}

func (a *wlArgs) i32() int { return int(int32(a.u32())) }

func (a *wlArgs) str() string {
	n := uint64(a.u32())
	pad := (n + 3) &^ 3
	if n == 0 || pad > uint64(len(a.b)) {
		a.bad = a.bad || n != 0
		return ""
	}
	s := string(a.b[:n-1])
	a.b = a.b[pad:]
	return s
}

type wlGlobal struct {
	name, version uint32
	iface         string
}

type wlConn struct {
	c       *net.UnixConn
	buf     []byte
	next    uint32
	free    []uint32 // ids the compositor gave back
	on      map[uint32]func(op uint16, a *wlArgs)
	globals []wlGlobal
	changed bool // the list of globals changed since the last look
	reg     uint32
	fds     []int // the descriptors received with the events being read; closed after them
	err     error
}

// wlSocket is the path of the compositor's socket.
func wlSocket() (string, error) {
	name := os.Getenv("WAYLAND_DISPLAY")
	if name == "" {
		return "", errNoWayland
	}
	if filepath.IsAbs(name) {
		return name, nil
	}
	dir := os.Getenv("XDG_RUNTIME_DIR")
	if dir == "" {
		return "", errors.New("XDG_RUNTIME_DIR is not set")
	}
	return filepath.Join(dir, name), nil
}

func wlDial() (*wlConn, error) {
	path, err := wlSocket()
	if err != nil {
		return nil, err
	}
	c, err := net.DialTimeout("unix", path, wlTimeout)
	if err != nil {
		return nil, err
	}
	w := &wlConn{c: c.(*net.UnixConn), next: 2, on: map[uint32]func(uint16, *wlArgs){}}
	w.on[1] = func(op uint16, a *wlArgs) {
		switch op {
		case 0:
			obj, code := a.u32(), a.u32()
			w.err = fmt.Errorf("Wayland error %d on object %d: %s", code, obj, a.str())
		case 1:
			id := a.u32()
			delete(w.on, id)
			w.free = append(w.free, id)
		}
	}
	w.reg = w.newID(func(op uint16, a *wlArgs) {
		w.changed = true
		switch op {
		case 0:
			g := wlGlobal{name: a.u32(), iface: a.str()}
			g.version = a.u32()
			w.globals = append(w.globals, g)
		case 1:
			name := a.u32()
			for i, g := range w.globals {
				if g.name == name {
					w.globals = append(w.globals[:i:i], w.globals[i+1:]...)
					break
				}
			}
		}
	})
	w.req(1, 1, w.reg) // wl_display.get_registry
	if err := w.sync(); err != nil {
		w.close()
		return nil, err
	}
	return w, nil
}

func (w *wlConn) close() { w.c.Close() }

// newID is a free object id, with what to do with the events of that object (nil: ignored).
func (w *wlConn) newID(on func(op uint16, a *wlArgs)) uint32 {
	var id uint32
	if n := len(w.free); n > 0 {
		id, w.free = w.free[n-1], w.free[:n-1]
	} else {
		id = w.next
		w.next++
	}
	if on != nil {
		w.on[id] = on
	}
	return id
}

// req sends a request whose arguments are 32-bit words.
func (w *wlConn) req(obj uint32, op uint16, args ...uint32) { w.send(obj, op, words(args...), -1) }

func (w *wlConn) reqFd(obj uint32, op uint16, fd int, args ...uint32) {
	w.send(obj, op, words(args...), fd)
}

func (w *wlConn) send(obj uint32, op uint16, body []byte, fd int) {
	if w.err != nil {
		return
	}
	msg := append(words(obj, uint32(8+len(body))<<16|uint32(op)), body...)
	var oob []byte
	if fd >= 0 {
		oob = syscall.UnixRights(fd)
	}
	_ = w.c.SetWriteDeadline(time.Now().Add(wlTimeout))
	if _, _, err := w.c.WriteMsgUnix(msg, oob, nil); err != nil {
		w.err = err
	}
}

// bind takes a global, at most at version; 0 when the compositor does not have it.
func (w *wlConn) bind(iface string, version uint32, on func(op uint16, a *wlArgs)) (id, got uint32) {
	for _, g := range w.globals {
		if g.iface == iface {
			return w.bindGlobal(g, version, on)
		}
	}
	return 0, 0
}

func (w *wlConn) bindGlobal(g wlGlobal, version uint32, on func(op uint16, a *wlArgs)) (id, got uint32) {
	got = min(version, g.version)
	id = w.newID(on)
	name := append([]byte(g.iface), 0)
	body := words(g.name, uint32(len(name)))
	body = append(body, name...)
	for len(body)%4 != 0 {
		body = append(body, 0)
	}
	w.send(w.reg, 0, append(body, words(got, id)...), -1)
	return id, got
}

// wait reads events until done() or the timeout.
func (w *wlConn) wait(done func() bool, timeout time.Duration) error {
	_ = w.c.SetReadDeadline(time.Now().Add(timeout))
	chunk, oob := make([]byte, 16<<10), make([]byte, syscall.CmsgSpace(4*28))
	for {
		for w.err == nil && len(w.buf) >= 8 {
			size := int(le.Uint32(w.buf[4:]) >> 16)
			if size < 8 {
				w.err = errors.New("bad Wayland message")
				break
			}
			if len(w.buf) < size {
				break
			}
			id, op, a := le.Uint32(w.buf), uint16(le.Uint32(w.buf[4:])), &wlArgs{b: w.buf[8:size]}
			w.buf = w.buf[size:]
			if on := w.on[id]; on != nil {
				on(op, a)
				if a.bad && w.err == nil {
					w.err = errors.New("bad Wayland message")
				}
			}
		}
		if len(w.buf) == 0 || w.err != nil {
			for _, fd := range w.fds {
				syscall.Close(fd)
			}
			w.fds = nil
		}
		if w.err != nil {
			return w.err
		}
		if done() {
			return nil
		}
		n, on, _, _, err := w.c.ReadMsgUnix(chunk, oob)
		if on > 0 {
			if msgs, e := syscall.ParseSocketControlMessage(oob[:on]); e == nil {
				for _, m := range msgs {
					if l, e := syscall.ParseUnixRights(&m); e == nil {
						w.fds = append(w.fds, l...)
					}
				}
			}
		}
		if err == nil && n == 0 {
			err = errors.New("the Wayland connection was closed")
		}
		if err != nil {
			var ne net.Error
			if errors.As(err, &ne) && ne.Timeout() {
				return errors.New("the desktop did not answer")
			}
			w.err = err
			return err
		}
		w.buf = append(w.buf, chunk[:n]...)
	}
}

// sync waits until the compositor has handled everything sent.
func (w *wlConn) sync() error {
	done := false
	cb := w.newID(func(uint16, *wlArgs) { done = true })
	w.req(1, 0, cb) // wl_display.sync
	return w.wait(func() bool { return done }, wlTimeout)
}
