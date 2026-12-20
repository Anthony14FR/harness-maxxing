package main

// The banner of the menu bar app ("Claude is driving this Mac"): a glowing border around every screen in the accent of
// Harness's look and a pill of text at the top of the main screen, above every window and on every Space, click-through
// and left out of screenshots, shown while Claude drives this Mac, green for a few seconds when its turn ended, with
// one notification at the end. Driven by mbBannerTick on the app's 1 s timer (main thread), from the
// file the agent writes (activity.go pilotBanner, menustate.go bannerView).

import (
	"fmt"
	"math"
	"os/exec"
	"runtime"
	"time"
	"unsafe"

	"github.com/ebitengine/purego/objc"
)

// nsRect / nsSize: NSRect and NSSize (CGFloat = float64 on 64-bit macOS), passed and returned by value via purego.
type nsRect struct{ X, Y, W, H float64 }
type nsSize struct{ W, H float64 }

const (
	bannerH       = pillH // points (bannerdraw.go: the same pill on every system)
	bannerTop     = 10.0  // gap under the menu bar
	nsStatusLevel = 25    // NSStatusWindowLevel: above normal and floating windows
	// NSWindowCollectionBehavior: canJoinAllSpaces | stationary | ignoresCycle | fullScreenAuxiliary
	bannerBehavior = 1 | 16 | 64 | 256
	nsBorderless   = 0
	nsNonactivate  = 1 << 7 // NSWindowStyleMaskNonactivatingPanel: never takes the focus from the person's app
	nsBuffered     = 2      // NSBackingStoreBuffered
	nsSharingNone  = 0      // NSWindowSharingNone: the window is left out of screen captures
	bannerCorner   = 10.0   // rounded corners of the border, close to those of a Mac screen
)

var (
	mbBanner       objc.ID   // the panel (created once, then shown / hidden)
	mbBannerLabel  objc.ID   // its text
	mbBorders      []objc.ID // the border panels, one per screen
	mbBannerLogo   objc.ID   // Harness's logo in the pill, hopping while Harness works
	mbBannerAccent string    // the accent of the logo shown
	mbBannerShown  string    // what is shown (text, colour, screens; "" = hidden)
	mbBannerDone   time.Time // DoneAt of the last notification sent
)

// mbBannerTick shows, updates or hides the banner from the agent's banner file.
func mbBannerTick() {
	b, ok := readPilotBanner(mbDir)
	alive := ok && pidAlive(b.PID) && mbKeeper.running.Load()
	now := time.Now()
	show, done := bannerView(b, ok, alive, now)
	if bannerNotify(b, ok && alive, mbBannerDone, now) {
		mbBannerDone = b.DoneAt
		go func() { // osascript: a notification without asking for a notification permission
			_ = exec.Command("/usr/bin/osascript", "-e", `display notification "`+
				tr("Harness is done on this Mac", "Harness a fini sur ce Mac")+`" with title "Harness Link"`).Run()
		}()
	}
	if !show {
		mbBannerHide()
		return
	}
	text := tr("Harness is driving this Mac: don't touch the mouse or keyboard",
		"Harness pilote ce Mac : ne touche ni à la souris ni au clavier")
	if done {
		text = tr("✓  Harness is done, you can take over", "✓  Harness a fini, tu peux reprendre")
	}
	color := bannerColor(b.Accent)
	if done {
		color = bannerDoneColor
	}
	mbBannerShow(text, done, color, b.Accent)
}

// bannerDoneColor: the border when Claude is done (the pill turns the same green, darker).
var bannerDoneColor = [3]float64{0.2, 0.78, 0.4}

// mbBannerShow puts the pill (logo and text) and the border of every screen on screen: Harness's accent while it
// drives, green when done. Both are click-through and left out of screenshots (Claude does not see them).
func mbBannerShow(text string, done bool, color [3]float64, accent string) {
	if mbBanner == 0 {
		mbBannerCreate()
	}
	screens := cls("NSScreen").Send(sel("screens"))
	n := 0
	if screens != 0 {
		n = objc.Send[int](screens, sel("count"))
	}
	if n == 0 {
		return
	}
	frames := make([]nsRect, n)
	for i := range frames {
		frames[i] = objc.Send[nsRect](screens.Send(sel("objectAtIndex:"), i), sel("frame"))
	}
	key := fmt.Sprint(text, color, accent, frames) // redrawn only when the text, the colour or the screens changed
	if key == mbBannerShown {
		return
	}
	mbBannerLabel.Send(sel("setStringValue:"), nsstr(text))
	fit := objc.Send[nsSize](mbBannerLabel, sel("fittingSize"))
	pw, _, textX, logoX, logoS := pillLayout(int(math.Ceil(fit.W)), 1)
	w := float64(pw)
	vf := objc.Send[nsRect](screens.Send(sel("objectAtIndex:"), 0), sel("visibleFrame")) // the menu bar screen
	mbBanner.Send(sel("setFrame:display:"), nsRect{vf.X + (vf.W-w)/2, vf.Y + vf.H - bannerH - bannerTop, w, bannerH}, true)
	// the label is exactly as wide as its text, placed by hand: no NSTextAlignment (its centre value differs between
	// Intel and Apple Silicon Macs)
	mbBannerLabel.Send(sel("setFrame:"), nsRect{float64(textX), (bannerH - fit.H) / 2, fit.W, fit.H})
	bg, fg, edge := pillColors(color, done)
	mbBannerLabel.Send(sel("setTextColor:"), cls("NSColor").Send(sel("colorWithSRGBRed:green:blue:alpha:"), fg[0], fg[1], fg[2], 1.0))
	mbBannerLogo.Send(sel("setFrame:"), nsRect{float64(logoX), (bannerH - float64(logoS)) / 2, float64(logoS), float64(logoS)})
	if accent != mbBannerAccent {
		if img := mbImage(bannerLogoPNG(accent)); img != 0 {
			mbBannerLogo.Send(sel("setContents:"), img) // the layer retains it
		}
		mbBannerAccent = accent
	}
	mbBannerLogo.Send(sel("removeAnimationForKey:"), nsstr("hop"))
	if !done { // it hops while Harness works, rests when done
		mbBannerLogo.Send(sel("addAnimation:forKey:"), mbHop(), nsstr("hop"))
	}
	layer := mbBanner.Send(sel("contentView")).Send(sel("layer"))
	layer.Send(sel("setBackgroundColor:"), cgColor(bg, 0.96))
	layer.Send(sel("setBorderColor:"), cgColor(edge, 1))
	layer.Send(sel("setBorderWidth:"), 1.5)
	mbBordersOff()
	for _, f := range frames {
		mbBorders = append(mbBorders, mbBorderMake(f, color))
	}
	mbBanner.Send(sel("orderFrontRegardless"))
	mbBannerShown = key
}

// mbBannerHide takes the pill and the borders off screen.
func mbBannerHide() {
	if mbBanner != 0 && mbBannerShown != "" {
		mbBanner.Send(sel("orderOut:"), objc.ID(0))
	}
	mbBordersOff()
	mbBannerShown = ""
}

// mbBordersOff closes the border panels.
func mbBordersOff() {
	for _, p := range mbBorders {
		p.Send(sel("orderOut:"), objc.ID(0))
		p.Send(sel("release"))
	}
	mbBorders = nil
}

// cgColor: an sRGB colour as a CGColor (owned by the autoreleased NSColor, set at once on a layer that retains it).
func cgColor(c [3]float64, alpha float64) objc.ID {
	return cls("NSColor").Send(sel("colorWithSRGBRed:green:blue:alpha:"), c[0], c[1], c[2], alpha).Send(sel("CGColor"))
}

// mbPanel: a borderless, non-activating, click-through panel above the windows, on every Space, never captured.
func mbPanel(frame nsRect) objc.ID {
	p := cls("NSPanel").Send(sel("alloc")).Send(sel("initWithContentRect:styleMask:backing:defer:"),
		frame, nsBorderless|nsNonactivate, nsBuffered, false)
	p.Send(sel("setLevel:"), nsStatusLevel)
	p.Send(sel("setCollectionBehavior:"), bannerBehavior)
	p.Send(sel("setIgnoresMouseEvents:"), true) // clicks go through to the windows under it
	p.Send(sel("setOpaque:"), false)
	p.Send(sel("setBackgroundColor:"), cls("NSColor").Send(sel("clearColor")))
	p.Send(sel("setReleasedWhenClosed:"), false)
	p.Send(sel("setHidesOnDeactivate:"), false)
	p.Send(sel("setSharingType:"), nsSharingNone) // left out of screenshots: Claude's view stays clean
	p.Send(sel("contentView")).Send(sel("setWantsLayer:"), true)
	return p
}

// mbBorderMake: the glowing border of one screen (a solid line and two fainter, wider ones inside it).
func mbBorderMake(f nsRect, color [3]float64) objc.ID {
	p := mbPanel(f)
	p.Send(sel("setHasShadow:"), false)
	root := p.Send(sel("contentView")).Send(sel("layer"))
	for _, ring := range []struct{ width, alpha float64 }{{18, 0.12}, {9, 0.3}, {3.5, 1}} {
		l := cls("CALayer").Send(sel("layer"))
		l.Send(sel("setFrame:"), nsRect{0, 0, f.W, f.H})
		l.Send(sel("setBorderWidth:"), ring.width)
		l.Send(sel("setBorderColor:"), cgColor(color, ring.alpha))
		l.Send(sel("setCornerRadius:"), bannerCorner)
		root.Send(sel("addSublayer:"), l)
	}
	p.Send(sel("orderFrontRegardless"))
	return p
}

// mbBannerCreate builds the pill and its label once.
func mbBannerCreate() {
	p := mbPanel(nsRect{0, 0, 400, bannerH})
	p.Send(sel("setHasShadow:"), true)
	cv := p.Send(sel("contentView"))
	cv.Send(sel("layer")).Send(sel("setCornerRadius:"), bannerH/2)
	cv.Send(sel("layer")).Send(sel("setMasksToBounds:"), true)
	l := cls("NSTextField").Send(sel("labelWithString:"), nsstr(""))
	l.Send(sel("setFont:"), cls("NSFont").Send(sel("boldSystemFontOfSize:"), 13.0))
	l.Send(sel("setTextColor:"), cls("NSColor").Send(sel("whiteColor")))
	cv.Send(sel("addSubview:"), l)
	// Harness's logo, left of the text (its image and its hop: mbBannerShow)
	d := cls("CALayer").Send(sel("layer"))
	d.Send(sel("setContentsGravity:"), nsstr("resizeAspect"))
	cv.Send(sel("layer")).Send(sel("addSublayer:"), d)
	mbBanner, mbBannerLabel, mbBannerLogo = p, l, d
}

// mbImage is a PNG as an NSImage (autoreleased; 0 when it cannot be read).
func mbImage(data []byte) objc.ID {
	if len(data) == 0 {
		return 0
	}
	nsdata := cls("NSData").Send(sel("dataWithBytes:length:"), unsafe.Pointer(&data[0]), len(data))
	runtime.KeepAlive(data)
	img := cls("NSImage").Send(sel("alloc")).Send(sel("initWithData:"), nsdata)
	if img != 0 {
		img.Send(sel("autorelease"))
	}
	return img
}

// mbHop is the logo's hop while Harness works (logoHop of the other systems): up pillHop points and down in 0.32 s,
// then 0.24 s on the ground, forever.
func mbHop() objc.ID {
	num := func(v float64) objc.ID { return cls("NSNumber").Send(sel("numberWithDouble:"), v) }
	up := cls("CAKeyframeAnimation").Send(sel("animationWithKeyPath:"), nsstr("transform.translation.y"))
	vals := cls("NSMutableArray").Send(sel("array"))
	times := cls("NSMutableArray").Send(sel("array"))
	const up_, all = 0.32, 0.56
	for i := 0; i <= 8; i++ { // a half sine, then the rest
		t := float64(i) / 8 * up_
		vals.Send(sel("addObject:"), num(logoHop(int64(t*1000))))
		times.Send(sel("addObject:"), num(t/all))
	}
	vals.Send(sel("addObject:"), num(0))
	times.Send(sel("addObject:"), num(1))
	up.Send(sel("setValues:"), vals)
	up.Send(sel("setKeyTimes:"), times)
	up.Send(sel("setDuration:"), all)
	up.Send(sel("setRepeatCount:"), float32(1e9)) // repeatCount is a float
	return up
}
