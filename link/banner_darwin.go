package main

// The banner of the menu bar app ("Claude is driving this Mac"): a glowing border around every screen in the accent of
// Harness's look and a pill of text at the top of the main screen, above every window and on every Space, click-through
// and left out of screenshots, shown while Claude drives this Mac, green for a few seconds when its turn ended, with
// one notification at the end. Driven by mbBannerTick on the app's 1 s timer (main thread), from the
// file the agent writes (activity.go pilotBanner, menustate.go bannerView).

import (
	"fmt"
	"os/exec"
	"time"

	"github.com/ebitengine/purego/objc"
)

// nsRect / nsSize: NSRect and NSSize (CGFloat = float64 on 64-bit macOS), passed and returned by value via purego.
type nsRect struct{ X, Y, W, H float64 }
type nsSize struct{ W, H float64 }

const (
	bannerH       = 36.0 // points
	bannerPadX    = 22.0 // text margin on each side
	bannerTop     = 10.0 // gap under the menu bar
	nsStatusLevel = 25   // NSStatusWindowLevel: above normal and floating windows
	// NSWindowCollectionBehavior: canJoinAllSpaces | stationary | ignoresCycle | fullScreenAuxiliary
	bannerBehavior = 1 | 16 | 64 | 256
	nsBorderless   = 0
	nsNonactivate  = 1 << 7 // NSWindowStyleMaskNonactivatingPanel: never takes the focus from the person's app
	nsBuffered     = 2      // NSBackingStoreBuffered
	nsSharingNone  = 0      // NSWindowSharingNone: the window is left out of screen captures
	bannerCorner   = 10.0   // rounded corners of the border, close to those of a Mac screen
	bannerDot      = 10.0   // the "recording" dot of the pill
	bannerDotGap   = 9.0    // between the dot and the text
)

var (
	mbBanner         objc.ID   // the panel (created once, then shown / hidden)
	mbBannerLabel    objc.ID   // its text
	mbBorders        []objc.ID // the border panels, one per screen
	mbBannerDotLayer objc.ID   // the pulsing red dot of the pill
	mbBannerShown    string    // what is shown (text, colour, screens; "" = hidden)
	mbBannerDone     time.Time // DoneAt of the last notification sent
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
				tr("Claude is done on this Mac", "Claude a fini sur ce Mac")+`" with title "Harness Link"`).Run()
		}()
	}
	if !show {
		mbBannerHide()
		return
	}
	text := tr("Claude is driving this Mac: don't touch the mouse or keyboard",
		"Claude pilote ce Mac : ne touche ni à la souris ni au clavier")
	if done {
		text = tr("✓  Claude is done, you can take over", "✓  Claude a fini, tu peux reprendre")
	}
	color := bannerColor(b.Accent)
	if done {
		color = bannerDoneColor
	}
	mbBannerShow(text, done, color)
}

// bannerDoneColor: the border when Claude is done (the pill turns the same green, darker).
var bannerDoneColor = [3]float64{0.2, 0.78, 0.4}

// mbBannerShow puts the pill (text) and the border of every screen on screen: dark pill and Harness's accent while
// Claude drives, green when done. Both are click-through and left out of screenshots (Claude does not see them).
func mbBannerShow(text string, done bool, color [3]float64) {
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
	key := fmt.Sprint(text, color, frames) // redrawn only when the text, the colour or the screens changed
	if key == mbBannerShown {
		return
	}
	mbBannerLabel.Send(sel("setStringValue:"), nsstr(text))
	fit := objc.Send[nsSize](mbBannerLabel, sel("fittingSize"))
	lead := 0.0 // room for the blinking dot while Claude drives (none when done: the text starts with ✓)
	if !done {
		lead = bannerDot + bannerDotGap
	}
	w := fit.W + 2*bannerPadX + lead
	vf := objc.Send[nsRect](screens.Send(sel("objectAtIndex:"), 0), sel("visibleFrame")) // the menu bar screen
	mbBanner.Send(sel("setFrame:display:"), nsRect{vf.X + (vf.W-w)/2, vf.Y + vf.H - bannerH - bannerTop, w, bannerH}, true)
	// the label is exactly as wide as its text, placed by hand: no NSTextAlignment (its centre value differs between
	// Intel and Apple Silicon Macs, final review M1)
	mbBannerLabel.Send(sel("setFrame:"), nsRect{bannerPadX + lead, (bannerH - fit.H) / 2, fit.W, fit.H})
	mbBannerDotLayer.Send(sel("setHidden:"), done)
	bg := [3]float64{0.11, 0.11, 0.13}
	if done {
		bg = [3]float64{0.13, 0.55, 0.29}
	}
	layer := mbBanner.Send(sel("contentView")).Send(sel("layer"))
	layer.Send(sel("setBackgroundColor:"), cgColor(bg, 0.94))
	layer.Send(sel("setBorderColor:"), cgColor(color, 1))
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
	// the "recording" dot: red, pulsing (opacity 1 -> 0.25 and back, forever), left of the text
	d := cls("CALayer").Send(sel("layer"))
	d.Send(sel("setFrame:"), nsRect{bannerPadX, (bannerH - bannerDot) / 2, bannerDot, bannerDot})
	d.Send(sel("setCornerRadius:"), bannerDot/2)
	d.Send(sel("setBackgroundColor:"), cgColor([3]float64{1, 0.23, 0.19}, 1))
	pulse := cls("CABasicAnimation").Send(sel("animationWithKeyPath:"), nsstr("opacity"))
	pulse.Send(sel("setFromValue:"), cls("NSNumber").Send(sel("numberWithDouble:"), 1.0))
	pulse.Send(sel("setToValue:"), cls("NSNumber").Send(sel("numberWithDouble:"), 0.25))
	pulse.Send(sel("setDuration:"), 0.8)
	pulse.Send(sel("setAutoreverses:"), true)
	pulse.Send(sel("setRepeatCount:"), float32(1e9)) // repeatCount is a float
	d.Send(sel("addAnimation:forKey:"), pulse, nsstr("pulse"))
	cv.Send(sel("layer")).Send(sel("addSublayer:"), d)
	mbBanner, mbBannerLabel, mbBannerDotLayer = p, l, d
}
