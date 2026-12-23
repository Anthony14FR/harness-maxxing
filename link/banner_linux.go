//go:build linux

package main

// The "Claude is driving this computer" banner on Linux (X11), the Mac's banner_darwin.go: a frame in the accent of
// Harness's look around every screen and a pill of text at the top of the main screen, above the windows,
// click-through (empty input shape, SHAPE extension), green for a few seconds when Claude's turn ended, with one
// desktop notification at the end. Drawn by the agent itself (in a terminal or in background mode) from the banner
// file it writes (activity.go pilotBanner, menustate.go bannerView), on its own X connection.
//
// Left out of Claude's pictures: X11 has no "do not capture this window". Claude's captures (backend_linux.go
// Capture) unmap the banner's windows, wait for what is under them to come back, capture, then map them again
// (bannerOffForCapture): the banner blinks off for the time of one picture (about 60 ms plus the capture: 85 ms for
// 1280x800 under Xvfb), and Claude never sees it. The live view of the person and settle's comparisons capture the
// screen as it is (CaptureRaw), so the banner does not blink 3 times a second while someone watches. Rejected: pasting
// pixels of an older capture over the banner's place (Claude would get stale pixels under the pill and the frame), an
// ARGB window (needs a compositor, and is still captured).

import (
	"context"
	"fmt"
	"image"
	"image/color"
	"image/draw"
	"math"
	"strings"
	"sync"
	"time"

	"github.com/godbus/dbus/v5"
	"github.com/jezek/xgb"
	"github.com/jezek/xgb/shape"
	"github.com/jezek/xgb/xproto"
	"golang.org/x/image/font"
	"golang.org/x/image/font/gofont/gobold"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/math/fixed"
)

const (
	bnFrame = 5  // pixels of the frame around each screen
	bnPillH = 36 // the pill
	bnTop   = 10 // gap above the pill
)

// bnRepaint: the windows under the banner repaint within this after it is unmapped (a variable for the tests).
var bnRepaint = 60 * time.Millisecond

type xBanner struct {
	mu      sync.Mutex
	conn    *xgb.Conn
	root    xproto.Window
	depth   byte
	visual  *xproto.VisualInfo
	bpp     int
	msb     bool
	shapeOK bool
	wins    []xproto.Window // frame strips, then the pill (last)
	pill    xproto.Window
	pix     xproto.Pixmap
	gc      xproto.Gcontext
	pillW   int
	pillX   int // where the pill is (root coordinates)
	pillY   int
	shown   string // what is shown ("" = hidden)
	mapped  bool
	accent  string // the accent's name: the logo's colours
	text    string
	color   [3]float64
	done    bool
	face    font.Face
	raised  time.Time // when the windows were last put above the others
	compose bool      // a compositing manager runs: the windows under the banner come back at once
}

var banner = &xBanner{}

// bannerLogoArea is where the logo of the pill hops (root coordinates) and the pill's colour there: a raw capture
// (settle's comparisons, the live view) paints it still, or the screen would never be still while Harness works.
func bannerLogoArea() (image.Rectangle, color.RGBA) {
	b := banner
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.conn == nil || !b.mapped || b.pill == 0 || b.done {
		return image.Rectangle{}, color.RGBA{}
	}
	_, _, _, logoX, logoS := pillLayout(0, 1)
	bg, _, _ := pillColors(b.color, false)
	c := color.RGBA{uint8(math.Round(bg[0] * 255)), uint8(math.Round(bg[1] * 255)), uint8(math.Round(bg[2] * 255)), 255}
	return image.Rect(b.pillX+logoX, b.pillY+2, b.pillX+logoX+logoS, b.pillY+bnPillH-2), c
}

// bannerOffForCapture takes the banner off the screen for one capture; the returned func puts it back.
func bannerOffForCapture() func() {
	b := banner
	b.mu.Lock()
	if b.conn == nil || !b.mapped || len(b.wins) == 0 {
		b.mu.Unlock()
		return func() {}
	}
	for _, w := range b.wins {
		xproto.UnmapWindow(b.conn, w)
	}
	_, _ = xproto.GetInputFocus(b.conn).Reply() // round trip: unmapped before the capture starts
	wait := bnRepaint
	if b.compose {
		wait = 20 * time.Millisecond
	}
	time.Sleep(wait)
	return func() {
		defer b.mu.Unlock()
		if b.conn == nil {
			return
		}
		for _, w := range b.wins {
			xproto.MapWindow(b.conn, w)
		}
		_, _ = xproto.GetInputFocus(b.conn).Reply()
	}
}

// startPilotBanner shows the banner while the banner file says Claude drives (dir: the configuration folder); stop
// ends it.
func startPilotBanner(dir string, be backend, logf func(string, ...any)) (stop func()) {
	_, x11 := be.(*x11Backend)
	if _, wl := be.(*waylandBackend); !x11 && !wl {
		return func() {}
	}
	quit := make(chan struct{})
	done := make(chan struct{})
	go func() {
		defer close(done)
		var notified time.Time
		t := time.NewTicker(80 * time.Millisecond) // the logo hops while Harness works
		defer t.Stop()
		for {
			select {
			case <-quit:
				banner.hide()
				return
			case <-t.C:
			}
			safely(logf, "banner", func() {
				pb, ok := readPilotBanner(dir)
				now := time.Now()
				show, isDone := bannerView(pb, ok, ok && pidAlive(pb.PID), now)
				if bannerNotify(pb, ok, notified, now) {
					notified = pb.DoneAt
					go desktopNotify("Harness Link", tr("Harness is done on this computer", "Harness a fini sur cet ordinateur"))
				}
				if !show || !x11 { // Wayland: nothing can be drawn over the other windows; the notification remains
					banner.hide()
					return
				}
				text := tr("Harness is driving this computer: don't touch the mouse or keyboard",
					"Harness pilote cet ordinateur : ne touche ni à la souris ni au clavier")
				col := bannerColor(pb.Accent)
				if isDone {
					text, col = tr("✓  Harness is done, you can take over", "✓  Harness a fini, tu peux reprendre"), bannerDoneColor
				}
				var ds []display
				if inf := be.Info(); inf.Screen != nil {
					ds = inf.Displays
				}
				if err := banner.show(text, isDone, col, pb.Accent, ds); err != nil {
					logf("banner: %v", err)
				}
			})
		}
	}()
	return func() {
		close(quit)
		<-done
	}
}

// bannerDoneColor: the frame when Claude is done (the Mac's value).
var bannerDoneColor = [3]float64{0.2, 0.78, 0.4}

func (b *xBanner) connect() error {
	if b.conn != nil {
		return nil
	}
	c, err := xgb.NewConn()
	if err != nil {
		return err
	}
	setup := xproto.Setup(c)
	scr := setup.DefaultScreen(c)
	b.conn, b.root, b.depth = c, scr.Root, scr.RootDepth
	b.visual = nil
	for _, d := range scr.AllowedDepths {
		for i, v := range d.Visuals {
			if v.VisualId == scr.RootVisual {
				b.visual = &d.Visuals[i]
			}
		}
	}
	for _, f := range setup.PixmapFormats {
		if f.Depth == b.depth {
			b.bpp = int(f.BitsPerPixel)
		}
	}
	b.msb = setup.ImageByteOrder == xproto.ImageOrderMSBFirst
	b.shapeOK = shape.Init(c) == nil
	if a, err := xproto.InternAtom(c, false, uint16(len("_NET_WM_CM_S0")), "_NET_WM_CM_S0").Reply(); err == nil {
		if o, err := xproto.GetSelectionOwner(c, a.Atom).Reply(); err == nil && o.Owner != 0 {
			b.compose = true
		}
	}
	if b.face == nil {
		if f, err := opentype.Parse(gobold.TTF); err == nil {
			b.face, _ = opentype.NewFace(f, &opentype.FaceOptions{Size: 13, DPI: 96, Hinting: font.HintingFull})
		}
	}
	return nil
}

func (b *xBanner) drop() {
	if b.conn != nil {
		for _, w := range b.wins {
			xwSkipWindow(w, false)
		}
		b.conn.Close()
	}
	b.conn, b.wins, b.pill, b.pix, b.gc, b.mapped, b.shown = nil, nil, 0, 0, 0, false, ""
}

// pixel packs a colour for the root visual.
func (b *xBanner) pixel(c [3]float64) uint32 {
	v := b.visual
	if v == nil {
		return 0
	}
	ch := func(x float64, m uint32) uint32 {
		s := maskShift(m)
		mx := m >> s
		return uint32(math.Round(math.Max(0, math.Min(1, x))*float64(mx))) << s & m
	}
	return ch(c[0], v.RedMask) | ch(c[1], v.GreenMask) | ch(c[2], v.BlueMask)
}

// newWin makes an override-redirect window (never managed, above the others) that ignores the pointer.
func (b *xBanner) newWin(x, y, w, h int, bg uint32) (xproto.Window, error) {
	id, err := xproto.NewWindowId(b.conn)
	if err != nil {
		return 0, err
	}
	mask := uint32(xproto.CwBackPixel | xproto.CwOverrideRedirect | xproto.CwSaveUnder)
	if err := xproto.CreateWindowChecked(b.conn, b.depth, id, b.root, int16(x), int16(y), uint16(max(1, w)), uint16(max(1, h)), 0,
		xproto.WindowClassInputOutput, b.visual.VisualId, mask, []uint32{bg, 1, 1}).Check(); err != nil {
		return 0, err
	}
	xwSkipWindow(id, true)
	name := "Harness Link banner"
	xproto.ChangeProperty(b.conn, xproto.PropModeReplace, id, xproto.AtomWmName, xproto.AtomString, 8, uint32(len(name)), []byte(name))
	if b.shapeOK { // click-through: an empty input region
		shape.Rectangles(b.conn, shape.SoSet, shape.SkInput, xproto.ClipOrderingUnsorted, id, 0, 0, nil)
	}
	return id, nil
}

// show puts the frame of every screen and the pill on screen (rebuilt only when the text, colour or screens
// changed). The red dot stays still (the Mac's pulses): a still banner never counts as a change for settle.
func (b *xBanner) show(text string, done bool, col [3]float64, accent string, ds []display) error {
	b.mu.Lock()
	defer b.mu.Unlock()
	if len(ds) == 0 { // no X11 screen (no display)
		return nil
	}
	if err := b.connect(); err != nil {
		return err
	}
	if b.visual == nil || (b.bpp != 32 && b.bpp != 24 && b.bpp != 16) {
		return fmt.Errorf("screen format not supported")
	}
	key := fmt.Sprint(text, col, accent, ds)
	if key != b.shown {
		b.destroy()
		b.accent = accent
		if err := b.build(text, done, col, ds); err != nil {
			b.drop()
			return err
		}
		b.shown = key
	} else if !done {
		b.paintPill() // the logo's next step
	}
	if now := time.Now(); now.Sub(b.raised) >= time.Second {
		b.raised = now
		for _, w := range b.wins { // stay above windows raised since
			xproto.ConfigureWindow(b.conn, w, xproto.ConfigWindowStackMode, []uint32{xproto.StackModeAbove})
		}
	}
	if _, err := xproto.GetInputFocus(b.conn).Reply(); err != nil {
		b.drop()
		return err
	}
	return nil
}

func (b *xBanner) build(text string, done bool, col [3]float64, ds []display) error {
	px := b.pixel(col)
	for _, d := range ds {
		for _, r := range [][4]int{{d.X, d.Y, d.W, bnFrame}, {d.X, d.Y + d.H - bnFrame, d.W, bnFrame},
			{d.X, d.Y + bnFrame, bnFrame, d.H - 2*bnFrame}, {d.X + d.W - bnFrame, d.Y + bnFrame, bnFrame, d.H - 2*bnFrame}} {
			w, err := b.newWin(r[0], r[1], r[2], r[3], px)
			if err != nil {
				return err
			}
			b.wins = append(b.wins, w)
		}
	}
	main := ds[pickDisplay(ds, -1)]
	b.text, b.color, b.done = text, col, done
	tw := 0
	if b.face != nil {
		tw = font.MeasureString(b.face, b.fit(text)).Ceil()
	}
	pw, _, _, _, _ := pillLayout(tw, 1)
	b.pillW = min(pw, main.W-20)
	b.pillX, b.pillY = main.X+(main.W-b.pillW)/2, main.Y+bnTop+bnFrame
	pill, err := b.newWin(b.pillX, b.pillY, b.pillW, bnPillH, 0)
	if err != nil {
		return err
	}
	b.pill = pill
	b.wins = append(b.wins, pill)
	if b.shapeOK { // rounded ends
		shape.Rectangles(b.conn, shape.SoSet, shape.SkBounding, xproto.ClipOrderingUnsorted, pill, 0, 0, pillShape(b.pillW, bnPillH))
	}
	pix, err := xproto.NewPixmapId(b.conn)
	if err != nil {
		return err
	}
	if err := xproto.CreatePixmapChecked(b.conn, b.depth, pix, xproto.Drawable(pill), uint16(b.pillW), bnPillH).Check(); err != nil {
		return err
	}
	b.pix = pix
	gc, err := xproto.NewGcontextId(b.conn)
	if err != nil {
		return err
	}
	if err := xproto.CreateGCChecked(b.conn, gc, xproto.Drawable(pix), 0, nil).Check(); err != nil {
		return err
	}
	b.gc = gc
	b.paintPill()
	xproto.ChangeWindowAttributes(b.conn, pill, xproto.CwBackPixmap, []uint32{uint32(pix)})
	for _, w := range b.wins {
		xproto.MapWindow(b.conn, w)
	}
	xproto.ClearArea(b.conn, false, pill, 0, 0, 0, 0)
	b.mapped = true
	return nil
}

// fit drops the ✓ when the font has no such glyph.
func (b *xBanner) fit(text string) string {
	if b.face == nil {
		return text
	}
	if _, ok := b.face.GlyphAdvance('✓'); !ok {
		return strings.TrimSpace(strings.TrimPrefix(text, "✓"))
	}
	return text
}

// paintPill draws the pill (the accent, or green when done; Harness's logo, hopping while it works; the text) into its
// background pixmap and shows it.
func (b *xBanner) paintPill() {
	if b.pill == 0 || b.pix == 0 {
		return
	}
	lift := 0.0
	if !b.done {
		lift = logoHop(time.Now().UnixMilli())
	}
	img := renderPill(b.pillW, bnPillH, b.fit(b.text), b.done, b.color, b.accent, lift, b.face)
	b.putImage(xproto.Drawable(b.pix), img)
	xproto.ClearArea(b.conn, false, b.pill, 0, 0, 0, 0)
}

// renderPill is the picture of the pill: the accent (green when done) with a darker edge, the logo lifted by lift
// pixels, the text.
func renderPill(w, h int, text string, done bool, col [3]float64, accent string, lift float64, face font.Face) *image.RGBA {
	img := image.NewRGBA(image.Rect(0, 0, w, h))
	rgb := func(c [3]float64) color.RGBA {
		return color.RGBA{uint8(math.Round(c[0] * 255)), uint8(math.Round(c[1] * 255)), uint8(math.Round(c[2] * 255)), 255}
	}
	bg, fg, edge := pillColors(col, done)
	draw.Draw(img, img.Bounds(), &image.Uniform{rgb(edge)}, image.Point{}, draw.Src)
	draw.Draw(img, image.Rect(2, 2, w-2, h-2), &image.Uniform{rgb(bg)}, image.Point{}, draw.Src)
	_, _, textX, logoX, logoS := pillLayout(0, 1)
	if logo := bannerLogo(accent, logoS); logo != nil {
		y := (h-logoS)/2 - int(math.Round(lift))
		draw.Draw(img, image.Rect(logoX, y, logoX+logoS, y+logoS), logo, image.Point{}, draw.Over)
	}
	if face != nil {
		m := face.Metrics()
		y := (h + m.Ascent.Ceil() - m.Descent.Ceil()) / 2
		d := font.Drawer{Dst: img, Src: &image.Uniform{rgb(fg)}, Face: face, Dot: fixed.P(textX, y)}
		d.DrawString(text)
	}
	return img
}

// pillShape is the pill's outline (half circles at both ends) as one rectangle per row.
func pillShape(w, h int) []xproto.Rectangle {
	r := float64(h) / 2
	var out []xproto.Rectangle
	for y := 0; y < h; y++ {
		dy := math.Abs(float64(y) + 0.5 - r)
		in := int(math.Ceil(r - math.Sqrt(math.Max(0, r*r-dy*dy))))
		if w-2*in > 0 {
			out = append(out, xproto.Rectangle{X: int16(in), Y: int16(y), Width: uint16(w - 2*in), Height: 1})
		}
	}
	return out
}

// putImage writes img into a drawable of the root's depth, in bands under the request size limit.
func (b *xBanner) putImage(d xproto.Drawable, img *image.RGBA) {
	w, h := img.Bounds().Dx(), img.Bounds().Dy()
	bypp := b.bpp / 8
	stride := (w*bypp + 3) &^ 3
	band := max(1, (200<<10)/stride)
	for y0 := 0; y0 < h; y0 += band {
		bh := min(band, h-y0)
		data := make([]byte, stride*bh)
		for y := 0; y < bh; y++ {
			for x := 0; x < w; x++ {
				o := img.PixOffset(x, y0+y)
				p := b.pixel([3]float64{float64(img.Pix[o]) / 255, float64(img.Pix[o+1]) / 255, float64(img.Pix[o+2]) / 255})
				q := data[y*stride+x*bypp : y*stride+x*bypp+bypp]
				for i := 0; i < bypp; i++ {
					if b.msb {
						q[bypp-1-i] = byte(p >> (8 * i))
					} else {
						q[i] = byte(p >> (8 * i))
					}
				}
			}
		}
		xproto.PutImage(b.conn, xproto.ImageFormatZPixmap, d, b.gc, uint16(w), uint16(bh), 0, int16(y0), 0, b.depth, data)
	}
}

// destroy removes the windows (called with mu held).
func (b *xBanner) destroy() {
	if b.conn == nil {
		return
	}
	for _, w := range b.wins {
		xproto.DestroyWindow(b.conn, w)
		xwSkipWindow(w, false)
	}
	if b.pix != 0 {
		xproto.FreePixmap(b.conn, b.pix)
	}
	if b.gc != 0 {
		xproto.FreeGC(b.conn, b.gc)
	}
	b.wins, b.pill, b.pix, b.gc, b.mapped, b.shown = nil, 0, 0, 0, false, ""
}

func (b *xBanner) hide() {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.shown == "" {
		return
	}
	b.destroy()
	if b.conn != nil {
		_, _ = xproto.GetInputFocus(b.conn).Reply()
	}
}

// bannerWindows is the banner's windows now (tests, diag).
func bannerWindows() []xproto.Window {
	banner.mu.Lock()
	defer banner.mu.Unlock()
	return append([]xproto.Window(nil), banner.wins...)
}

// desktopNotify shows a desktop notification (org.freedesktop.Notifications); nothing when there is no server.
func desktopNotify(title, body string) {
	c, err := sessionBus()
	if err != nil {
		return
	}
	defer c.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_ = c.Object("org.freedesktop.Notifications", "/org/freedesktop/Notifications").CallWithContext(ctx,
		"org.freedesktop.Notifications.Notify", 0, "Harness Link", uint32(0), "", title, body, []string{},
		map[string]dbus.Variant{}, int32(5000)).Err
}
