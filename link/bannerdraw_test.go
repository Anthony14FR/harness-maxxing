package main

import (
	"math"
	"testing"
)

func TestBannerRingAlpha(t *testing.T) {
	// at the edge the three rings add up (nearly opaque), then 9-18 pt only the faint ring, beyond nothing
	if a := bannerRingAlpha(0.5, 1); a < 0.99 {
		t.Fatalf("edge %v", a)
	}
	if a := bannerRingAlpha(12, 1); math.Abs(a-0.12) > 1e-9 {
		t.Fatalf("outer ring %v", a)
	}
	if a := bannerRingAlpha(6, 1); math.Abs(a-(1-(1-0.12)*(1-0.3))) > 1e-9 {
		t.Fatalf("two rings %v", a)
	}
	if bannerRingAlpha(19, 1) != 0 || bannerRingAlpha(30, 1.5) != 0 || bannerRingAlpha(25, 1.5) == 0 {
		t.Fatal("scaled width")
	}
}

func TestBannerStrips(t *testing.T) {
	l := bannerStrips(1920, 1080, 1)
	if len(l) != 4 || l[0] != (bannerStrip{0, 0, 1920, 18}) || l[1] != (bannerStrip{0, 1062, 1920, 18}) ||
		l[2] != (bannerStrip{0, 18, 18, 1044}) || l[3] != (bannerStrip{1902, 18, 18, 1044}) {
		t.Fatalf("strips %v", l)
	}
	if bannerStrips(20, 20, 1) != nil {
		t.Fatal("tiny screen")
	}
	pix := make([]byte, 1920*18*4)
	drawBorderStrip(pix, l[0], 1920, 1080, 1, [3]float64{1, 0, 0})
	if pix[3] != 255 || pix[2] != 255 { // corner pixel: red, opaque
		t.Fatalf("corner %v", pix[:4])
	}
	mid := (15*1920 + 960) * 4 // 15.5 px from the edge: only the faint ring
	if pix[mid+3] != byte(math.Round(0.12*255)) || pix[mid+2] > pix[mid+3] {
		t.Fatalf("faint ring %v (premultiplied)", pix[mid:mid+4])
	}
}

func TestPillShapeAndLayout(t *testing.T) {
	if pillSDF(50, 18, 100, 36, 18) >= 0 || pillSDF(0.5, 0.5, 100, 36, 18) <= 0 || math.Abs(pillSDF(50, 0, 100, 36, 18)) > 1e-9 {
		t.Fatal("sdf")
	}
	w, h, tx, lx, ls := pillLayout(200, 1)
	if w != 266 || h != 36 || tx != 48 || lx != 14 || ls != 24 {
		t.Fatalf("layout %d %d %d %d %d", w, h, tx, lx, ls)
	}
	w, _, tx, _, ls = pillLayout(200, 2)
	if w != 332 || tx != 96 || ls != 48 {
		t.Fatalf("2x layout %d %d %d", w, tx, ls)
	}
	pix := make([]byte, w*72*4)
	for i := range pix {
		pix[i] = 30
	}
	finishPill(pix, w, 72, 2, [3]float64{0, 1, 0})
	if pix[3] != 0 { // the corner is outside the rounded shape
		t.Fatalf("corner alpha %d", pix[3])
	}
	c := (36*w + w/2) * 4
	if pix[c+3] != byte(math.Round(0.96*255)) || pix[c] > pix[c+3] {
		t.Fatalf("middle %v", pix[c:c+4])
	}
	top := (1*w + w/2) * 4 // on the border line: the accent (green)
	if pix[top+1] < pix[top] || pix[top+1] < 100 {
		t.Fatalf("border %v", pix[top:top+4])
	}
}

func TestLogoHopAndColors(t *testing.T) {
	if logoHop(0) != 0 || logoHop(160) < pillHop-1e-9 || logoHop(400) != 0 || logoHop(560+160) < pillHop-1e-9 {
		t.Fatal("hop")
	}
	for name, c := range bannerAccents {
		bg, fg, _ := pillColors(c, false)
		if bg != c {
			t.Fatalf("%s: the pill is not the accent", name)
		}
		hi, lo := relLuminance(bg)+0.05, relLuminance(fg)+0.05
		if hi < lo {
			hi, lo = lo, hi
		}
		if hi/lo < 3 {
			t.Fatalf("%s: text contrast %.2f", name, hi/lo)
		}
	}
	for name := range bannerAccents {
		if m := bannerLogo(name, 48); m == nil || m.Bounds().Dx() != 48 || m.Pix[m.PixOffset(24, 24)+3] == 0 {
			t.Fatalf("%s: no logo", name)
		}
	}
	if bannerLogo("nope", 20) == nil {
		t.Fatal("unknown accent: violet logo")
	}
}
