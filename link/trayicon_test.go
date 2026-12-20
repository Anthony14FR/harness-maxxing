package main

import (
	"bytes"
	"image"
	"image/color"
	"image/png"
	"testing"
)

func TestTrayPixmaps(t *testing.T) {
	px := trayPixmaps(iconIdle, 1)
	if len(px) != 2 || px[0].W != 22 || px[0].H != 22 || len(px[0].Data) != 22*22*4 || px[1].W != 44 || len(px[1].Data) != 44*44*4 {
		t.Fatalf("sizes %+v", px)
	}
	white, dark := 0, 0
	for i := 0; i < len(px[1].Data); i += 4 {
		a, r := px[1].Data[i], px[1].Data[i+1]
		switch {
		case a > 200 && r == 255:
			white++
		case a > 0 && r == 0:
			dark++
		}
	}
	if white < 50 || dark < 20 {
		t.Fatalf("white %d, outline %d", white, dark)
	}
	if pixmapsEqual(trayPixmaps(iconPilot, 0), trayPixmaps(iconRender, 0)) {
		t.Fatal("two states look the same")
	}
	// a custom icon keeps its colours and is fitted
	img := image.NewNRGBA(image.Rect(0, 0, 64, 64))
	for y := 0; y < 64; y++ {
		for x := 0; x < 64; x++ {
			img.Set(x, y, color.NRGBA{200, 10, 10, 255})
		}
	}
	var buf bytes.Buffer
	_ = png.Encode(&buf, img)
	c := trayCustom(buf.Bytes())
	if len(c) != 2 || c[0].Data[0] != 255 || c[0].Data[1] != 200 || c[0].Data[2] != 10 {
		t.Fatalf("custom %v", c[0].Data[:4])
	}
	if trayCustom([]byte("not a png")) != nil {
		t.Fatal("broken custom icon")
	}
}
