//go:build windows

package main

// The banner on Windows ("Claude is driving this PC"), as on the Mac (banner_darwin.go): a glowing border in the accent
// of Harness's look around every screen and a pill of text at the top of the main screen, above every window,
// click-through, never focused, left out of Claude's screenshots, green for a moment when Claude's turn ended.
//
// It is drawn by the agent itself, on a thread of its own (the Mac draws it in the menu bar app): it then shows whether
// Harness Link runs in a terminal or in the background, and the agent can hide it around its own captures when Windows
// cannot leave it out (before Windows 10 2004, SetWindowDisplayAffinity has no WDA_EXCLUDEFROMCAPTURE). State: the
// banner file the agent writes from the server's "state" frames (activity.go pilotBanner, menustate.go bannerView).
// HARNESS_LINK_NO_BANNER=1 turns it off; HARNESS_LINK_BANNER_HIDE=1 forces the hide-around-captures way (checks).

import (
	"fmt"
	"math"
	"os"
	"runtime"
	"sync"
	"sync/atomic"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

const bannerClass = "HarnessLinkBanner"

// captureHide, when set, hides the banner for one capture (backend_windows.go Capture) and returns what shows it again.
var captureHide atomic.Pointer[func() func()]

// winBannerDoneColor: the border when Claude is done (banner_darwin.go bannerDoneColor).
var winBannerDoneColor = [3]float64{0.2, 0.78, 0.4}

type winBanner struct {
	dir      string
	tid      uint32
	mu       sync.Mutex // wins, read by captureHide from the capture's thread
	wins     []uintptr  // the border bands and the pill
	pill     uintptr
	shown    string // what the border shows (text, colour, screens); "" = hidden
	pillKey  string
	font     uintptr
	noExcl   bool // Windows cannot leave the banner out of captures: hidden around each one
	lastTop  time.Time
	lastRead time.Time
	state    struct {
		show, done bool
		accent     string
	}
}

func init() { agentBanner = startAgentBanner }

// startAgentBanner runs the banner of this agent until the returned func is called.
func startAgentBanner(dir string) (stop func()) {
	if os.Getenv("HARNESS_LINK_NO_BANNER") == "1" || dir == "" {
		return func() {}
	}
	b := &winBanner{dir: dir, noExcl: os.Getenv("HARNESS_LINK_BANNER_HIDE") == "1"}
	ready := make(chan bool, 1)
	go b.run(ready, nil)
	if !<-ready {
		return func() {}
	}
	return b.stop
}

func (b *winBanner) stop() { pPostThreadMessageW.Call(uintptr(b.tid), wmQuit, 0, 0) }

// run is the banner's thread: its windows and its message loop. force, when set, replaces the banner file (diag).
func (b *winBanner) run(ready chan<- bool, force func() (show, done bool, accent string)) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	b.tid = currentThreadID()
	if err := registerClass(bannerClass, 0); err != nil {
		ready <- false
		return
	}
	timer, _, _ := pSetTimer.Call(0, 0, 40, 0) // 25 a second: the logo hops; also creates the thread's message queue
	ready <- true
	defer pKillTimer.Call(0, timer)
	defer b.hide()
	var m winMsg
	for {
		r, _, _ := pGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) <= 0 {
			return
		}
		if m.Message == wmTimer && m.Hwnd == 0 {
			b.tick(force)
			continue
		}
		pTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
		pDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
	}
}

// tick shows, updates or hides the banner (25 times a second: the logo hops; the file is read 4 times a second).
func (b *winBanner) tick(force func() (show, done bool, accent string)) {
	now := time.Now()
	if force != nil {
		b.state.show, b.state.done, b.state.accent = force()
	} else if now.Sub(b.lastRead) >= 250*time.Millisecond {
		b.lastRead = now
		bn, ok := readPilotBanner(b.dir)
		alive := ok && pidAlive(bn.PID)
		b.state.show, b.state.done = bannerView(bn, ok, alive, now)
		b.state.accent = bn.Accent
	}
	if !b.state.show {
		b.hide()
		return
	}
	done := b.state.done
	text := trw("Harness is driving this PC: don't touch the mouse or keyboard",
		"Harness pilote ce PC : ne touche ni à la souris ni au clavier")
	color := bannerColor(b.state.accent)
	if done {
		text = trw("✓  Harness is done, you can take over", "✓  Harness a fini, tu peux reprendre")
		color = winBannerDoneColor
	}
	mons := monitors()
	key := fmt.Sprint(text, color, mons)
	if key != b.shown {
		b.hide()
		b.showBorders(mons, color)
		b.shown = key
	}
	b.drawPill(mons, text, done, color, b.state.accent, now)
	if now.Sub(b.lastTop) > 2*time.Second { // another topmost window may have come over it
		b.lastTop = now
		b.mu.Lock()
		for _, hw := range b.wins {
			pSetWindowPos.Call(hw, hwndTopmost, 0, 0, 0, 0, swpNoMove|swpNoSize|swpNoAct)
		}
		b.mu.Unlock()
	}
}

// newBannerWindow is a layered, topmost, click-through window that never takes the focus nor shows in the taskbar
// or in Alt+Tab, left out of screen captures.
func (b *winBanner) newBannerWindow() uintptr {
	const ex = wsExLayered | wsExTransparnt | wsExNoActivate | wsExToolWindow | wsExTopmost
	hw := createWindow(ex, bannerClass, "Harness Link", wsPopup, 0, 0, 1, 1, 0)
	if hw == 0 {
		return 0
	}
	if r, _, _ := pSetWindowDisplayAffinity.Call(hw, wdaExcludeFC); r == 0 || b.noExcl {
		b.noExcl = true
		f := b.hideForCapture
		captureHide.Store(&f)
	}
	b.mu.Lock()
	b.wins = append(b.wins, hw)
	b.mu.Unlock()
	return hw
}

// showBorders draws the border of every screen (four bands each).
func (b *winBanner) showBorders(mons []display, color [3]float64) {
	scale := systemScale()
	for _, m := range mons {
		for _, s := range bannerStrips(m.W, m.H, scale) {
			d, ok := newDIB(s.W, s.H)
			if !ok {
				continue
			}
			drawBorderStrip(d.pix, s, m.W, m.H, scale, color)
			if hw := b.newBannerWindow(); hw != 0 && putLayered(hw, d, m.X+s.X, m.Y+s.Y) {
				pShowWindow.Call(hw, swShowNoAct)
			}
			d.free()
		}
	}
}

// workArea is the part of the main screen without the taskbar.
func workArea(mons []display) winRect {
	var r winRect
	if ok, _, _ := pSystemParametersInfoW.Call(0x0030, 0, uintptr(unsafe.Pointer(&r)), 0); ok != 0 && r.Right > r.Left { // SPI_GETWORKAREA
		return r
	}
	for _, m := range mons {
		if m.Main {
			return winRect{int32(m.X), int32(m.Y), int32(m.X + m.W), int32(m.Y + m.H)}
		}
	}
	return winRect{0, 0, 1024, 768}
}

// drawPill draws the pill of text at the top of the main screen: Harness's logo (it hops while Harness works) and the
// text, on the accent (again at each tick while it works).
func (b *winBanner) drawPill(mons []display, text string, done bool, color [3]float64, accent string, now time.Time) {
	key := fmt.Sprint(text, color, done)
	if done && key == b.pillKey {
		return // still
	}
	b.pillKey = key
	scale := systemScale()
	if b.font == 0 {
		face := windows.StringToUTF16Ptr("Segoe UI")
		b.font, _, _ = pCreateFontW.Call(uintptr(int32(-13*scale-0.5)), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 4, 0, // ANTIALIASED_QUALITY
			uintptr(unsafe.Pointer(face)))
	}
	u := windows.StringToUTF16(text)
	u = u[:len(u)-1]
	probe, ok := newDIB(1, 1)
	if !ok {
		return
	}
	old, _, _ := pSelectObject.Call(probe.dc, b.font)
	var sz struct{ CX, CY int32 }
	pGetTextExtentPoint32W.Call(probe.dc, uintptr(unsafe.Pointer(&u[0])), uintptr(len(u)), uintptr(unsafe.Pointer(&sz)))
	pSelectObject.Call(probe.dc, old)
	probe.free()
	w, h, textX, logoX, logoS := pillLayout(int(sz.CX), scale)
	d, ok := newDIB(w, h)
	if !ok {
		return
	}
	defer d.free()
	bg, fg, edge := pillColors(color, done)
	px := premul(bg, 1)
	for i := 0; i+3 < len(d.pix); i += 4 {
		copy(d.pix[i:], px[:])
	}
	old, _, _ = pSelectObject.Call(d.dc, b.font)
	pSetBkMode.Call(d.dc, 1) // TRANSPARENT
	q := func(v float64) uintptr { return uintptr(math.Round(v * 255)) }
	pSetTextColor.Call(d.dc, q(fg[0])|q(fg[1])<<8|q(fg[2])<<16) // COLORREF 0x00BBGGRR
	pTextOutW.Call(d.dc, uintptr(textX), uintptr((h-int(sz.CY))/2), uintptr(unsafe.Pointer(&u[0])), uintptr(len(u)))
	pSelectObject.Call(d.dc, old)
	pGdiFlush.Call() // GDI is done with the pixels before they are changed by hand
	lift := 0.0
	if !done {
		lift = logoHop(now.UnixMilli()) * scale
	}
	drawLogoOver(d.pix, w, h, bannerLogo(accent, logoS), logoX, (h-logoS)/2-int(math.Round(lift)))
	finishPill(d.pix, w, h, scale, edge)
	wa := workArea(mons)
	x := int(wa.Left) + (int(wa.Right-wa.Left)-w)/2
	y := int(wa.Top) + int(10*scale)
	first := b.pill == 0
	if first {
		if b.pill = b.newBannerWindow(); b.pill == 0 {
			return
		}
	}
	if putLayered(b.pill, d, x, y) && first {
		pShowWindow.Call(b.pill, swShowNoAct)
	}
}

// hide takes the banner off screen (its windows are made again when it shows).
func (b *winBanner) hide() {
	b.mu.Lock()
	l := b.wins
	b.wins = nil
	b.mu.Unlock()
	for _, hw := range l {
		pDestroyWindow.Call(hw)
	}
	b.pill, b.shown, b.pillKey = 0, "", ""
}

// hideForCapture hides the banner for one capture, from the capture's thread; the returned func shows it again.
func (b *winBanner) hideForCapture() func() {
	b.mu.Lock()
	l := append([]uintptr(nil), b.wins...)
	b.mu.Unlock()
	if len(l) == 0 {
		return func() {}
	}
	const noZ = 0x0004
	for _, hw := range l {
		pSetWindowPos.Call(hw, 0, 0, 0, 0, 0, swpHide|swpNoMove|swpNoSize|swpNoAct|noZ)
	}
	pDwmFlush.Call() // the screen without them is composed before the capture
	return func() {
		for _, hw := range l {
			pSetWindowPos.Call(hw, 0, 0, 0, 0, 0, swpShow|swpNoMove|swpNoSize|swpNoAct|noZ)
		}
	}
}
