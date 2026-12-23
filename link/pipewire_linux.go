//go:build linux

package main

// A PipeWire screen stream, read in pure Go: the native protocol (version 3) over the socket the desktop portal gives
// (portal_linux.go), one node with one input port linked to the screen's node, frames in shared memory. libpipewire is
// not used: a static binary cannot load it, and Harness Link must also start where there is none.
//
// The parts of PipeWire's design used here: a message is 4 words (object id, opcode and size, sequence, number of file
// descriptors) and one struct (spapod_linux.go). The node is announced as version 5 of the client-node interface: the
// server then keeps the scheduling state of the node itself, as for every client older than PipeWire 1.2. The screen
// (the driver) wakes the node through an eventfd at every new picture; the node says it is done in the shared
// activation record and wakes the nodes waiting for it.

import (
	"errors"
	"fmt"
	"image"
	"math"
	"net"
	"os"
	"strconv"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/unix"
)

const (
	pwCore, pwClient, pwNode = 0, 1, 2 // object ids of this connection

	pwInvalid    = 0xffffffff
	pwMark       = 0x484c4e4b // the sequence number of our first sync
	pwMaxBuffers = 64
	pwMaxFrame   = 1 << 30 // bytes of one picture: more is a mistake

	spaObjFormat, spaObjBuffers, spaObjMeta              = 0x40003, 0x40004, 0x40005
	spaParamEnumFormat, spaParamFormat                   = 3, 4
	spaParamBuffers, spaParamMeta                        = 5, 6
	spaFormatType, spaFormatSubtype                      = 1, 2
	spaVideoFormat, spaVideoSize, spaVideoRate           = 0x20001, 0x20003, 0x20004
	spaBuffersCount, spaBuffersBlocks, spaBuffersType    = 1, 2, 6
	spaMetaHeader, spaMetaHeaderSize                     = 1, 32
	spaDataMemPtr, spaDataMemFd, spaDataMemID            = 1, 2, 4
	spaIOBuffers                                         = 1
	spaNeedData, spaHaveData                             = 1, 2
	spaChunkCorrupted, spaHeaderCorrupted                = 1, 2
	pwNotTriggered, pwTriggered, pwAwake, pwFinished     = 0, 1, 2, 3
	pwActSize                                            = 560 // what is read of an activation record
	pwActStatus, pwActFlags, pwActState, pwActTimes      = 0, 4, 8, 32
	pwActPending, pwActServerVersion                     = 16, 544
	spaParamRead, spaParamWrite, spaPortFlags, spaPortPs = 2, 4, 1, 8
)

// pwFormats: the pixel formats asked for, with the byte of red, green and blue in each 4-byte pixel.
var pwFormats = []struct {
	id      uint32
	r, g, b int
}{{8, 2, 1, 0}, {12, 2, 1, 0}, {7, 0, 1, 2}, {11, 0, 1, 2}, {9, 1, 2, 3}, {13, 1, 2, 3}, {10, 3, 2, 1}, {14, 3, 2, 1}}

type pwMem struct {
	file *os.File
	typ  uint32
}

// pwBuffer is one picture's memory: the chunk (offset, size, stride, flags) and the header are in shared memory too.
type pwBuffer struct {
	data   []byte
	chunk  []byte
	header []byte // nil when the screen gives none
}

type pwMap struct{ whole, part []byte }

type pwPeer struct {
	act    []byte
	signal *os.File
}

// pwStream is one open screen stream.
// pwError is a refusal of PipeWire itself: the screen is no longer there, for one.
type pwError string

func (e pwError) Error() string { return "PipeWire: " + string(e) }

type pwStream struct {
	conn *net.UnixConn
	logf func(string, ...any)

	wmu sync.Mutex // writes
	seq uint32

	begin func() error // creates the node; nil once done (control goroutine only)

	mu      sync.Mutex // everything below
	mems    map[uint32]pwMem
	maps    []pwMap // unmapped at the end only: the data goroutine may be reading them
	self    uint32  // our node's id on the server
	act     []byte
	wake    *os.File
	ios     map[uint32][]byte // the buffers io area of each link (mix id)
	peers   map[uint32]pwPeer
	bufs    []pwBuffer
	format  uint32
	w, h    int
	cur     int // the buffer of the latest picture, -1: none
	kept    *image.RGBA
	changed chan struct{} // closed and replaced at each new picture or at the end
	err     error
	closed  bool
}

// pwOpen takes the socket fd (its own from now on) and links to the screen's node. serial: the node's object serial
// when the portal gives it (0: unknown).
func pwOpen(fd int, node uint32, serial uint64, logf func(string, ...any)) (*pwStream, error) {
	f := os.NewFile(uintptr(fd), "pipewire")
	c, err := net.FileConn(f)
	f.Close()
	if err != nil {
		return nil, err
	}
	uc, ok := c.(*net.UnixConn)
	if !ok {
		c.Close()
		return nil, errors.New("not a PipeWire socket")
	}
	s := &pwStream{conn: uc, logf: logf, mems: map[uint32]pwMem{}, ios: map[uint32][]byte{}, peers: map[uint32]pwPeer{},
		cur: -1, changed: make(chan struct{})}
	props := []string{"node.name", "harness-link", "node.description", "Harness Link", "media.name", "harness-link-screen",
		"media.class", "Stream/Input/Video", "media.type", "Video", "media.category", "Capture", "media.role", "Screen",
		"stream.is-live", "true", "node.want-driver", "true", "node.autoconnect", "true", "node.dont-reconnect", "true",
		"node.target", strconv.Itoa(int(node))}
	if serial != 0 {
		props = append(props, "target.object", strconv.FormatUint(serial, 10))
	}
	s.begin = func() error {
		if err := s.send(pwClient, 2, pStruct(pDict("application.name", "Harness Link", "application.process.binary",
			"harness-link", "application.process.id", strconv.Itoa(os.Getpid())))); err != nil {
			return err
		}
		if err := s.send(pwCore, 6, pStruct(pString("client-node"), pString("PipeWire:Interface:ClientNode"), pInt(5),
			pDict(props...), pInt(pwNode))); err != nil {
			return err
		}
		// the node: one input port, runs in the data loop (flag 1), its properties, no parameters
		info := [][]byte{pInt(1), pInt(0), pLong(1 | 2 | 4), pLong(1), pInt(int32(len(props) / 2))}
		for _, p := range props {
			info = append(info, pString(p))
		}
		info = append(info, pInt(0))
		if err := s.send(pwNode, 2, pStruct(pInt(1|2), pInt(0), pStruct(info...))); err != nil {
			return err
		}
		return s.portUpdate(nil)
	}
	// The portal used this connection before handing it over: answers to its own requests can still come, for objects
	// whose numbers are now ours. The node is created once everything older than this mark has gone by.
	err = s.send(pwCore, 1, pStruct(pInt(3)))
	if err == nil {
		err = s.send(pwCore, 2, pStruct(pInt(0), pInt(pwMark)))
	}
	if err != nil {
		uc.Close()
		return nil, err
	}
	go safely(logf, "pipewire", s.control)
	return s, nil
}

// send writes one message.
func (s *pwStream) send(id, opcode uint32, body []byte) error {
	s.wmu.Lock()
	defer s.wmu.Unlock()
	msg := append(words(id, opcode<<24|uint32(len(body)), s.seq, 0), body...)
	s.seq++
	_ = s.conn.SetWriteDeadline(time.Now().Add(2 * time.Second))
	_, err := s.conn.Write(msg)
	return err
}

// portUpdate announces the port: the formats it takes and, once one is chosen, that format and the memory wanted. No
// size: KDE resizes a virtual screen to the one a reader prefers.
func (s *pwStream) portUpdate(format []byte) error {
	ids := make([][]byte, 0, len(pwFormats)+1)
	ids = append(ids, pID(pwFormats[0].id)) // the default, then every one
	for _, f := range pwFormats {
		ids = append(ids, pID(f.id))
	}
	params := [][]byte{pObject(spaObjFormat, spaParamEnumFormat,
		podProp{spaFormatType, pID(2)}, podProp{spaFormatSubtype, pID(1)}, // video, raw
		podProp{spaVideoFormat, pChoice(choiceEnum, ids...)},
		podProp{spaVideoRate, pChoice(choiceRange, pFrac(30, 1), pFrac(0, 1), pFrac(1000, 1))})}
	formatFlags := int32(spaParamWrite)
	buffers := int32(0)
	if format != nil {
		formatFlags, buffers = spaParamRead|spaParamWrite, spaParamRead
		params = append(params, format,
			pObject(spaObjBuffers, spaParamBuffers,
				podProp{spaBuffersCount, pChoice(choiceRange, pInt(4), pInt(3), pInt(16))},
				podProp{spaBuffersBlocks, pInt(1)},
				podProp{spaBuffersType, pChoice(choiceFlags, pInt(1<<spaDataMemFd|1<<spaDataMemPtr))}),
			pObject(spaObjMeta, spaParamMeta, podProp{1, pID(spaMetaHeader)}, podProp{2, pInt(spaMetaHeaderSize)}))
	}
	msg := [][]byte{pInt(0), pInt(0), pInt(1 | 2), pInt(int32(len(params)))} // input port 0
	msg = append(msg, params...)
	msg = append(msg, pStruct(pLong(spaPortFlags|spaPortPs), pLong(0), pInt(0), pInt(1), pInt(0), pInt(4),
		pID(spaParamEnumFormat), pInt(spaParamRead), pID(spaParamFormat), pInt(formatFlags),
		pID(spaParamBuffers), pInt(buffers), pID(spaParamMeta), pInt(buffers)))
	return s.send(pwNode, 3, pStruct(msg...))
}

// fail ends the stream; the first reason stays.
func (s *pwStream) fail(err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.err == nil {
		s.err = err
	}
	s.signal()
}

// signal wakes who waits for a picture (called with mu held).
func (s *pwStream) signal() {
	close(s.changed)
	s.changed = make(chan struct{})
}

// control reads the messages of the server until the socket closes.
func (s *pwStream) control() {
	defer s.release()
	var buf []byte
	var fds []int
	defer func() {
		for _, fd := range fds {
			syscall.Close(fd)
		}
	}()
	chunk, oob := make([]byte, 64<<10), make([]byte, syscall.CmsgSpace(4*253))
	for {
		n, on, _, _, err := s.conn.ReadMsgUnix(chunk, oob)
		if on > 0 {
			if msgs, e := syscall.ParseSocketControlMessage(oob[:on]); e == nil {
				for _, m := range msgs {
					if l, e := syscall.ParseUnixRights(&m); e == nil {
						for _, fd := range l {
							syscall.CloseOnExec(fd)
							fds = append(fds, fd)
						}
					}
				}
			}
		}
		if err != nil || n == 0 {
			s.fail(errors.New("the screen stream was closed"))
			return
		}
		buf = append(buf, chunk[:n]...)
		for len(buf) >= 16 {
			size := int(le.Uint32(buf[4:]) & 0xffffff)
			nfds := int(le.Uint32(buf[12:]))
			if len(buf) < 16+size {
				break
			}
			if nfds > len(fds) {
				s.logf("pipewire: %d descriptors announced, %d received", nfds, len(fds))
				s.fail(errPod)
				return
			}
			mine := fds[:nfds:nfds]
			fds = fds[nfds:]
			err := s.handle(le.Uint32(buf), le.Uint32(buf[4:])>>24, buf[16:16+size], mine)
			for _, fd := range mine { // those kept were set to -1
				if fd >= 0 {
					syscall.Close(fd)
				}
			}
			if err != nil {
				s.logf("pipewire: object %d, message %d (%d bytes, %d descriptors): %v", le.Uint32(buf), le.Uint32(buf[4:])>>24, size, nfds, err)
				s.fail(err)
				return
			}
			buf = buf[16+size:]
		}
		buf = append([]byte(nil), buf...)
	}
}

// takeFd is the descriptor at index i of a message, owned by the caller.
func takeFd(fds []int, i uint32) (int, bool) {
	if i >= uint32(len(fds)) || fds[i] < 0 {
		return -1, false
	}
	fd := fds[i]
	fds[i] = -1
	return fd, true
}

func (s *pwStream) handle(id, opcode uint32, msg []byte, fds []int) error {
	if s.begin != nil && (id != pwCore || opcode != 2) { // until our mark (pings are answered all the same)
		if f := structFields(msg); id == pwCore && opcode == 1 && f.num() == 0 && f.num() == pwMark {
			begin := s.begin
			s.begin = nil
			return begin()
		}
		return nil
	}
	switch id {
	case pwCore:
		return s.coreEvent(opcode, msg, fds)
	case pwNode:
		return s.nodeEvent(opcode, msg, fds)
	}
	return nil
}

func (s *pwStream) coreEvent(opcode uint32, msg []byte, fds []int) error {
	f := structFields(msg)
	switch opcode {
	case 2: // ping: the server waits for it to go on (a format was set, buffers were given)
		id, seq := f.num(), f.num()
		if f.err != nil {
			return f.err
		}
		return s.send(pwCore, 3, pStruct(pInt(int32(id)), pInt(int32(seq))))
	case 3: // error
		id, _, res, text := f.num(), f.num(), int32(f.num()), f.str()
		s.logf("pipewire: error %d on object %d: %s", res, id, text)
		if id == pwNode || id == pwCore {
			return pwError(text)
		}
	case 5, 8: // the server's id of an object of ours
		if id, global := f.num(), f.num(); f.err == nil && id == pwNode {
			s.mu.Lock()
			s.self = global
			s.mu.Unlock()
		}
	case 6: // add mem
		id, typ, i := f.num(), f.num(), f.num()
		if f.err != nil {
			return f.err
		}
		fd, ok := takeFd(fds, i)
		if !ok {
			return errPod
		}
		s.mu.Lock()
		defer s.mu.Unlock()
		if old, ok := s.mems[id]; ok {
			old.file.Close()
		}
		s.mems[id] = pwMem{os.NewFile(uintptr(fd), "pipewire-mem"), typ}
	case 7: // remove mem
		id := f.num()
		s.mu.Lock()
		defer s.mu.Unlock()
		if m, ok := s.mems[id]; ok {
			m.file.Close()
			delete(s.mems, id)
		}
	}
	return nil
}

// mapMem maps size bytes at offset of the memory id (called with mu held).
func (s *pwStream) mapMem(id, offset, size uint32, prot int) ([]byte, error) {
	m, ok := s.mems[id]
	if !ok {
		return nil, fmt.Errorf("PipeWire: unknown memory %d", id)
	}
	end := int64(offset) + int64(size)
	st, err := m.file.Stat()
	if err != nil {
		return nil, err
	}
	if size == 0 || end > pwMaxFrame || st.Size() < end { // reading past the file's end would kill the process
		return nil, fmt.Errorf("PipeWire: memory %d is too small", id)
	}
	page := uint32(os.Getpagesize())
	start := offset / page * page
	b, err := syscall.Mmap(int(m.file.Fd()), int64(start), int(uint32(end)-start), prot, syscall.MAP_SHARED)
	if err != nil {
		return nil, err
	}
	part := b[offset-start:]
	s.maps = append(s.maps, pwMap{b, part})
	return part, nil
}

const pwRW = syscall.PROT_READ | syscall.PROT_WRITE

func (s *pwStream) nodeEvent(opcode uint32, msg []byte, fds []int) error {
	f := structFields(msg)
	switch opcode {
	case 0: // transport: the wake-up eventfd and the activation record
		ri, _, mem, off, size := f.num(), f.num(), f.num(), f.num(), f.num()
		if f.err != nil {
			return f.err
		}
		fd, ok := takeFd(fds, ri)
		if !ok || size < pwActSize {
			return errPod
		}
		_ = syscall.SetNonblock(fd, true)
		wake := os.NewFile(uintptr(fd), "pipewire-wake")
		s.mu.Lock()
		act, err := s.mapMem(mem, off, size, pwRW)
		if err != nil {
			s.mu.Unlock()
			wake.Close()
			return err
		}
		if s.wake != nil {
			s.wake.Close()
		}
		s.act, s.wake = act, wake
		s.mu.Unlock()
		go safely(s.logf, "pipewire data", func() { s.data(wake, act) })
		return s.send(pwNode, 4, pStruct(pBool(true)))
	case 7: // port param
		_, _, id, _ := f.num(), f.num(), f.num(), f.num()
		if f.err != nil {
			return f.err
		}
		if id != spaParamFormat {
			return nil
		}
		raw := f.b
		p := f.next()
		if p.typ != podObject {
			s.mu.Lock()
			s.keep()
			s.format, s.bufs = 0, nil
			s.mu.Unlock()
			return s.portUpdate(nil)
		}
		pr := p.props()
		format, size := pr[spaVideoFormat].value().u32(0), pr[spaVideoSize].value()
		w, h := size.u32(0), size.u32(1)
		if w == 0 || h == 0 || w > 65535 || h > 65535 {
			return errors.New("PipeWire: a screen without a size")
		}
		s.mu.Lock()
		s.keep()
		s.format, s.w, s.h, s.bufs = format, int(w), int(h), nil
		s.mu.Unlock()
		s.logf("pipewire: screen %dx%d, format %d", w, h, format)
		return s.portUpdate(append([]byte(nil), raw[:min(len(raw), 8+(len(p.body)+7)&^7)]...))
	case 8:
		return s.useBuffers(f)
	case 9: // port io
		_, _, mix, id, mem, off, size := f.num(), f.num(), f.num(), f.num(), f.num(), f.num(), f.num()
		if f.err != nil {
			return f.err
		}
		if id != spaIOBuffers {
			return nil
		}
		s.mu.Lock()
		defer s.mu.Unlock()
		if mem == pwInvalid {
			delete(s.ios, mix)
			return nil
		}
		if size < 8 {
			return errPod
		}
		io, err := s.mapMem(mem, off, size, pwRW)
		if err == nil {
			s.ios[mix] = io
		}
		return err
	case 10: // the activation record of a node to wake when this one is done
		id, fi, mem, off, size := f.num(), f.num(), f.num(), f.num(), f.num()
		if f.err != nil {
			return f.err
		}
		s.mu.Lock()
		defer s.mu.Unlock()
		if old, ok := s.peers[id]; ok && old.signal != nil {
			old.signal.Close()
		}
		delete(s.peers, id)
		if mem == pwInvalid {
			return nil
		}
		fd, ok := takeFd(fds, fi)
		if !ok || size < pwActSize {
			return errPod
		}
		sig := os.NewFile(uintptr(fd), "pipewire-peer")
		if id == s.self { // our own record: never woken by ourselves
			sig.Close()
			return nil
		}
		act, err := s.mapMem(mem, off, size, pwRW)
		if err != nil {
			sig.Close()
			return err
		}
		s.peers[id] = pwPeer{act, sig}
	}
	return nil
}

func (s *pwStream) useBuffers(f *podFields) error {
	f.num()
	f.num()
	f.num() // direction, port, mix
	flags, n := f.num(), f.num()
	if f.err != nil || n > pwMaxBuffers {
		return errPod
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.keep()
	s.bufs = nil
	if n > 0 && flags&1 != 0 {
		return errors.New("PipeWire: this screen wants its pictures allocated by the reader")
	}
	bufs := make([]pwBuffer, n)
	for i := range bufs {
		mem, off, size, metas := f.num(), f.num(), f.num(), f.num()
		if f.err != nil || metas > 64 {
			return errPod
		}
		area, err := s.mapMem(mem, off, size, pwRW)
		if err != nil {
			return err
		}
		pos := uint64(0)
		for range metas {
			typ, sz := f.num(), f.num()
			if f.err != nil || pos+uint64(sz) > uint64(len(area)) {
				return errPod
			}
			if typ == spaMetaHeader && sz >= 4 {
				bufs[i].header = area[pos : pos+uint64(sz)]
			}
			pos += (uint64(sz) + 7) &^ 7
		}
		datas := f.num()
		if f.err != nil || datas == 0 || datas > 64 || pos+16 > uint64(len(area)) {
			return errPod
		}
		bufs[i].chunk = area[pos : pos+16]
		for j := range datas {
			typ, data, _, mapoff, maxsize := f.num(), f.num(), f.num(), f.num(), f.num()
			if f.err != nil {
				return f.err
			}
			if j > 0 {
				continue
			}
			switch typ {
			case spaDataMemID:
				if m := s.mems[data]; m.typ != spaDataMemFd {
					return errors.New("PipeWire: the screen's pictures are not in shared memory")
				}
				if bufs[i].data, err = s.mapMem(data, mapoff, maxsize, syscall.PROT_READ); err != nil {
					return err
				}
			case spaDataMemPtr:
				if uint64(data)+uint64(maxsize) > uint64(len(area)) {
					return errPod
				}
				bufs[i].data = area[data : uint64(data)+uint64(maxsize)]
			default:
				return errors.New("PipeWire: the screen's pictures are not in shared memory")
			}
		}
	}
	s.bufs = bufs
	return nil
}

func word(b []byte, off int) *uint32 { return (*uint32)(unsafe.Pointer(&b[off])) }

func monotonic() uint64 {
	var ts unix.Timespec
	_ = unix.ClockGettime(unix.CLOCK_MONOTONIC, &ts)
	return uint64(ts.Nano())
}

func putTime(act []byte, i int, t uint64) {
	atomic.StoreUint64((*uint64)(unsafe.Pointer(&act[pwActTimes+8*i])), t)
}

// data runs one cycle at each wake-up: take the new picture, say it is done, wake the nodes waiting for us.
func (s *pwStream) data(wake *os.File, act []byte) {
	var n [8]byte
	for {
		if _, err := wake.Read(n[:]); err != nil {
			return // closed
		}
		s.mu.Lock()
		if s.closed || s.wake != wake {
			s.mu.Unlock()
			return
		}
		s.cycle(act)
		s.mu.Unlock()
	}
}

func (s *pwStream) cycle(act []byte) {
	if !atomic.CompareAndSwapUint32(word(act, pwActStatus), pwTriggered, pwAwake) {
		return
	}
	putTime(act, 1, monotonic())
	atomic.AndUint32(word(act, pwActFlags), ^uint32(2)) // "a sync is pending": nothing to prepare here
	fresh := false
	for _, io := range s.ios {
		status, buf := word(io, 0), word(io, 4)
		if atomic.LoadUint32(status) == spaHaveData {
			if i := atomic.LoadUint32(buf); i < uint32(len(s.bufs)) && s.bufs[i].good() {
				s.cur, s.kept, fresh = int(i), nil, true
			} else {
				s.keep() // the screen takes back the latest picture's memory: copy it before it is drawn over
			}
		}
		atomic.StoreUint32(status, spaNeedData)
	}
	atomic.StoreUint32(word(act, pwActState), spaNeedData|spaHaveData)
	now := monotonic()
	awake := atomic.CompareAndSwapUint32(word(act, pwActStatus), pwAwake, pwFinished)
	putTime(act, 2, now)
	if awake {
		for _, p := range s.peers {
			p.trigger(now)
		}
	}
	if fresh {
		s.signal()
	}
}

// trigger counts us as done for a node waiting for us, and wakes it when we are the last one.
func (p pwPeer) trigger(now uint64) {
	if int32(atomic.AddUint32(word(p.act, pwActPending), math.MaxUint32)) != 0 {
		return
	}
	status := word(p.act, pwActStatus)
	if atomic.LoadUint32(word(p.act, pwActServerVersion)) < 1 { // PipeWire before 1.2
		atomic.StoreUint32(status, pwTriggered)
	} else if !atomic.CompareAndSwapUint32(status, pwNotTriggered, pwTriggered) {
		return
	}
	putTime(p.act, 0, now)
	one := le.AppendUint64(nil, 1)
	_, _ = p.signal.Write(one)
}

// good tells whether the buffer holds a whole picture (the screen also sends empty ones).
func (b *pwBuffer) good() bool {
	if atomic.LoadUint32(word(b.chunk, 4)) == 0 || atomic.LoadUint32(word(b.chunk, 12))&spaChunkCorrupted != 0 {
		return false
	}
	return b.header == nil || atomic.LoadUint32(word(b.header, 0))&spaHeaderCorrupted == 0
}

// keep copies the latest picture out of the shared memory (called with mu held).
func (s *pwStream) keep() {
	if s.cur >= 0 && s.kept == nil {
		s.kept = s.convert(s.cur)
	}
	s.cur = -1
}

// convert reads buffer i as a picture; nil when its memory does not hold the announced size.
func (s *pwStream) convert(i int) *image.RGBA {
	if i >= len(s.bufs) {
		return nil
	}
	b := &s.bufs[i]
	off, stride := int(le.Uint32(b.chunk)), int(int32(le.Uint32(b.chunk[8:])))
	if stride == 0 {
		stride = s.w * 4
	}
	if off < 0 || stride < s.w*4 || off+stride*(s.h-1)+s.w*4 > len(b.data) {
		return nil
	}
	for _, f := range pwFormats {
		if f.id == s.format {
			return rgbaFrom(b.data[off:], s.w, s.h, stride, f.r, f.g, f.b)
		}
	}
	return nil
}

// rgbaFrom copies 4-byte pixels whose red, green and blue are at the bytes r, g, b.
func rgbaFrom(src []byte, w, h, stride, r, g, b int) *image.RGBA {
	img := image.NewRGBA(image.Rect(0, 0, w, h))
	for y := range h {
		in, out := src[y*stride:y*stride+4*w], img.Pix[y*img.Stride:y*img.Stride+4*w]
		for x := 0; x+3 < len(in) && x+3 < len(out); x += 4 {
			px, o := in[x:x+4:x+4], out[x:x+4:x+4]
			o[0], o[1], o[2], o[3] = px[r], px[g], px[b], 255
		}
	}
	return img
}

// Frame is the screen as it is now: its latest picture (a screen sends one at each change), waiting for the first one.
func (s *pwStream) Frame(wait time.Duration) (*image.RGBA, error) {
	timeout := time.After(wait)
	for {
		s.mu.Lock()
		if s.err != nil || s.closed {
			err := s.err
			s.mu.Unlock()
			if err == nil {
				err = errors.New("the screen stream was closed")
			}
			return nil, err
		}
		if s.kept == nil && s.cur >= 0 {
			s.kept = s.convert(s.cur) // much faster than the screen needs to come back to this buffer (3 pictures at least)
			if s.kept == nil {
				s.mu.Unlock()
				return nil, errors.New("the screen sent a picture of an unknown layout")
			}
		}
		img, ch := s.kept, s.changed
		s.mu.Unlock()
		if img != nil {
			return img, nil
		}
		select {
		case <-ch:
		case <-timeout:
			return nil, errors.New("the screen sent no picture")
		}
	}
}

// alive tells whether the stream still runs.
func (s *pwStream) alive() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.err == nil && !s.closed
}

// Close ends the stream; the memory is given back by control, the only goroutine left reading messages.
func (s *pwStream) Close() { s.conn.Close() }

func (s *pwStream) release() {
	s.conn.Close()
	s.mu.Lock()
	defer s.mu.Unlock()
	s.closed = true
	s.signal()
	if s.wake != nil {
		s.wake.Close()
	}
	for _, p := range s.peers {
		p.signal.Close()
	}
	for _, m := range s.mems {
		m.file.Close()
	}
	for _, m := range s.maps {
		_ = syscall.Munmap(m.whole)
	}
	s.maps, s.act, s.bufs, s.cur = nil, nil, nil, -1
	clear(s.ios)
	clear(s.peers)
	clear(s.mems)
}
