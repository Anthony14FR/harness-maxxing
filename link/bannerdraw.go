package main

// Pure drawing of the Windows banner (banner_windows.go): the glowing border of each screen and the pill of text, as
// premultiplied BGRA pixels for layered windows. The look is the Mac one (banner_darwin.go): three rings of the accent
// (18, 9 and 3.5 points wide, at 12 %, 30 % and 100 %) and a dark pill with a red dot. No OS call: tested everywhere.

import (
	"bytes"
	"embed"
	"fmt"
	"image"
	"image/png"
	"math"
	"sync"

	xdraw "golang.org/x/image/draw"
)

// bannerRings are the rings of the border, from the screen's edge inwards (width in points, opacity).
var bannerRings = []struct{ width, alpha float64 }{{18, 0.12}, {9, 0.3}, {3.5, 1}}

// bannerBorderWidth is how far the border reaches into the screen, in pixels at this scale.
func bannerBorderWidth(scale float64) int { return int(math.Ceil(18 * scale)) }

// bannerRingAlpha is the opacity of the border d pixels from the screen's edge (the rings drawn over each other).
func bannerRingAlpha(d, scale float64) float64 {
	clear := 1.0
	for _, r := range bannerRings {
		w := r.width * scale
		cover := math.Max(0, math.Min(1, w-d)) // antialiased inner edge of the ring
		clear *= 1 - r.alpha*cover
	}
	return 1 - clear
}

// bannerStrip is one band of the border: x, y, w, h in the pixels of its screen.
type bannerStrip struct{ X, Y, W, H int }

// bannerStrips are the four bands of the border of a screen of w x h pixels (top, bottom, left, right): four thin
// windows instead of one as big as the screen.
func bannerStrips(w, h int, scale float64) []bannerStrip {
	t := bannerBorderWidth(scale)
	if w < 3*t || h < 3*t {
		return nil
	}
	return []bannerStrip{{0, 0, w, t}, {0, h - t, w, t}, {0, t, t, h - 2*t}, {w - t, t, t, h - 2*t}}
}

// premul is a colour (sRGB 0..1) at an opacity, as premultiplied B, G, R, A bytes.
func premul(c [3]float64, a float64) [4]byte {
	a = math.Max(0, math.Min(1, a))
	q := func(v float64) byte { return byte(math.Round(math.Max(0, math.Min(1, v)) * a * 255)) }
	return [4]byte{q(c[2]), q(c[1]), q(c[0]), byte(math.Round(a * 255))}
}

// drawBorderStrip fills pix (BGRA premultiplied, s.W x s.H, top-down) with the border band s of a screen of sw x sh.
func drawBorderStrip(pix []byte, s bannerStrip, sw, sh int, scale float64, color [3]float64) {
	for y := 0; y < s.H; y++ {
		for x := 0; x < s.W; x++ {
			gx, gy := float64(s.X+x)+0.5, float64(s.Y+y)+0.5
			d := math.Min(math.Min(gx, float64(sw)-gx), math.Min(gy, float64(sh)-gy))
			px := premul(color, bannerRingAlpha(d, scale))
			copy(pix[(y*s.W+x)*4:], px[:])
		}
	}
}

// pillSDF is the signed distance from (x, y) to the edge of a w x h rectangle with corners of radius r (negative
// inside).
func pillSDF(x, y, w, h, r float64) float64 {
	r = math.Min(r, math.Min(w, h)/2)
	qx := math.Abs(x-w/2) - (w/2 - r)
	qy := math.Abs(y-h/2) - (h/2 - r)
	out := math.Hypot(math.Max(qx, 0), math.Max(qy, 0))
	return out + math.Min(math.Max(qx, qy), 0) - r
}

// pillLayout is the size of the pill for a text tw pixels wide, at this scale: width, height, the text's left edge,
// and the logo's left edge and size (the logo sits left of the text, as the app's icon).
func pillLayout(tw int, scale float64) (w, h, textX, logoX, logoS int) {
	pad, logo, gap := pillPad*scale, pillLogo*scale, pillLogoGap*scale
	w = int(math.Ceil(float64(tw) + pad + logo + gap + pad + 4*scale))
	h = int(math.Ceil(pillH * scale))
	logoX, logoS = int(math.Round(pad)), int(math.Round(logo))
	textX = int(math.Round(pad + logo + gap))
	return
}

// finishPill turns the pixels GDI drew (the background, opaque, the logo and the text over it) into the pill: rounded
// corners, 96 % opacity and a thin edge line. pix is BGRA, w x h, top-down; it is premultiplied on return.
func finishPill(pix []byte, w, h int, scale float64, edge [3]float64) {
	r := float64(h) / 2
	bw := 1.5 * scale
	for y := 0; y < h; y++ {
		for x := 0; x < w; x++ {
			i := (y*w + x) * 4
			px, py := float64(x)+0.5, float64(y)+0.5
			d := pillSDF(px, py, float64(w), float64(h), r)
			cover := math.Max(0, math.Min(1, 0.5-d))
			if cover == 0 {
				pix[i], pix[i+1], pix[i+2], pix[i+3] = 0, 0, 0, 0
				continue
			}
			c := [3]float64{float64(pix[i+2]) / 255, float64(pix[i+1]) / 255, float64(pix[i]) / 255}
			if e := math.Max(0, math.Min(1, d+bw+0.5)); e > 0 { // inside the edge line
				for k := range c {
					c[k] = c[k]*(1-e) + edge[k]*e
				}
			}
			px4 := premul(c, 0.96*cover)
			copy(pix[i:], px4[:])
		}
	}
}

// ---- the pill's look: Harness's accent, its logo that works (shared by Windows, Linux and the Mac) ----

//go:embed bannerlogo/*.png
var bannerLogoFS embed.FS

// bannerLogoPNG is the Harness logo in this accent's colours (web/public/icons/logo-<accent>-128.png), violet when the
// accent is unknown.
func bannerLogoPNG(accent string) []byte {
	if _, ok := bannerAccents[accent]; !ok {
		accent = "violet"
	}
	b, _ := bannerLogoFS.ReadFile("bannerlogo/" + accent + ".png")
	return b
}

var (
	bannerLogoMu    sync.Mutex
	bannerLogoCache = map[string]*image.RGBA{}
)

// bannerLogo is the logo of this accent, s x s pixels, premultiplied RGBA (image.RGBA); nil when it cannot be read.
func bannerLogo(accent string, s int) *image.RGBA {
	key := fmt.Sprint(accent, s)
	bannerLogoMu.Lock()
	defer bannerLogoMu.Unlock()
	if m, ok := bannerLogoCache[key]; ok {
		return m
	}
	src, err := png.Decode(bytes.NewReader(bannerLogoPNG(accent)))
	if err != nil || s <= 0 {
		return nil
	}
	m := image.NewRGBA(image.Rect(0, 0, s, s))
	xdraw.CatmullRom.Scale(m, m.Bounds(), src, src.Bounds(), xdraw.Over, nil)
	bannerLogoCache[key] = m
	return m
}

// Sizes of the pill, in points (times the screen's scale): its height, side margins, the logo and the gap after it.
const (
	pillH       = 36.0
	pillPad     = 14.0
	pillLogo    = 24.0
	pillLogoGap = 10.0
	pillHop     = 3.0 // how high the logo hops while Harness works
)

// logoHop is how many points the logo is lifted at time ms while Harness works: small hops, as if it were busy
// (up and down in 0.32 s, then 0.24 s on the ground).
func logoHop(ms int64) float64 {
	const up, rest = 320, 240
	t := ms % (up + rest)
	if t >= up {
		return 0
	}
	return pillHop * math.Sin(math.Pi*float64(t)/up)
}

// pillColors are the pill's background, text and edge colours: Harness's accent while it works (dark or white text,
// whichever reads better on it), green when it is done.
func pillColors(accent [3]float64, done bool) (bg, fg, edge [3]float64) {
	bg = accent
	if done {
		bg = [3]float64{0.13, 0.55, 0.29}
	}
	fg = [3]float64{1, 1, 1}
	if relLuminance(bg) > 0.42 { // a light accent (clay, amber, green): dark text
		fg = [3]float64{0.1, 0.09, 0.08}
	}
	for i := range edge {
		edge[i] = bg[i] * 0.72
	}
	return
}

// relLuminance is the WCAG relative luminance of an sRGB colour.
func relLuminance(c [3]float64) float64 {
	lin := func(v float64) float64 {
		if v <= 0.04045 {
			return v / 12.92
		}
		return math.Pow((v+0.055)/1.055, 2.4)
	}
	return 0.2126*lin(c[0]) + 0.7152*lin(c[1]) + 0.0722*lin(c[2])
}

// drawLogoOver puts logo (premultiplied RGBA) over pix (straight B, G, R, A bytes, opaque: the pill before
// finishPill) at x, y of a w x h picture.
func drawLogoOver(pix []byte, w, h int, logo *image.RGBA, x, y int) {
	if logo == nil {
		return
	}
	b := logo.Bounds()
	for ly := 0; ly < b.Dy(); ly++ {
		py := y + ly
		if py < 0 || py >= h {
			continue
		}
		for lx := 0; lx < b.Dx(); lx++ {
			px := x + lx
			if px < 0 || px >= w {
				continue
			}
			o := logo.PixOffset(lx, ly)
			a := float64(logo.Pix[o+3]) / 255
			if a == 0 {
				continue
			}
			i := (py*w + px) * 4
			for k, src := range [3]byte{logo.Pix[o+2], logo.Pix[o+1], logo.Pix[o]} { // B, G, R
				pix[i+k] = byte(math.Round(float64(src) + float64(pix[i+k])*(1-a)))
			}
		}
	}
}
