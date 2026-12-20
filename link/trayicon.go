package main

// Icon of the Linux tray (menubar_linux.go): the menu bar character of icon.go as StatusNotifierItem pixmaps (ARGB32,
// network byte order, square). Panels are dark or light: the character is white with a dark outline, readable on
// both. Kept free of build tags so it is tested on every platform.

import (
	"bytes"
	"image"
	"image/png"
	"math"
)

// trayPixmap is one square ARGB32 picture (big-endian A, R, G, B per pixel), the StatusNotifierItem's (iiay).
type trayPixmap struct {
	W, H int32
	Data []byte
}

// trayPixmaps is frame t of a state at two sizes (22 and 44 pixels: normal and HiDPI panels).
func trayPixmaps(s iconState, t int) []trayPixmap {
	return []trayPixmap{trayIcon(iconPNG(s, t, 1), 22, true), trayIcon(iconPNG(s, t, 2), 44, true)}
}

// trayIcon centres the PNG src on a size x size square; mono: its alpha is the shape, drawn white with a dark
// outline (else its own colours).
func trayIcon(src []byte, size int, mono bool) trayPixmap {
	out := trayPixmap{W: int32(size), H: int32(size), Data: make([]byte, 4*size*size)}
	img, err := png.Decode(bytes.NewReader(src))
	if err != nil {
		return out
	}
	b := img.Bounds()
	if b.Dx() > size || b.Dy() > size {
		img, b = scaleNearest(img, size), image.Rect(0, 0, min(size, b.Dx()), min(size, b.Dy()))
	}
	ox, oy := (size-b.Dx())/2, (size-b.Dy())/2
	alpha := func(x, y int) float64 {
		if x < 0 || y < 0 || x >= b.Dx() || y >= b.Dy() {
			return 0
		}
		_, _, _, a := img.At(b.Min.X+x, b.Min.Y+y).RGBA()
		return float64(a) / 0xffff
	}
	for y := -1; y <= b.Dy(); y++ {
		for x := -1; x <= b.Dx(); x++ {
			px, py := x+ox, y+oy
			if px < 0 || py < 0 || px >= size || py >= size {
				continue
			}
			a := alpha(x, y)
			var r, g, bl uint8 = 255, 255, 255
			if !mono {
				if a == 0 {
					continue
				}
				cr, cg, cb, ca := img.At(b.Min.X+x, b.Min.Y+y).RGBA()
				r, g, bl = uint8(cr*0xff/ca), uint8(cg*0xff/ca), uint8(cb*0xff/ca)
			} else if a == 0 { // outline: the strongest neighbour, dark and fainter
				n := 0.0
				for _, d := range [][2]int{{-1, 0}, {1, 0}, {0, -1}, {0, 1}} {
					n = math.Max(n, alpha(x+d[0], y+d[1]))
				}
				a, r, g, bl = 0.55*n, 0, 0, 0
			}
			o := 4 * (py*size + px)
			out.Data[o] = uint8(math.Round(a * 255))
			out.Data[o+1], out.Data[o+2], out.Data[o+3] = r, g, bl
		}
	}
	return out
}

// scaleNearest fits img in size x size (nearest pixel; a custom icon bigger than the tray's).
func scaleNearest(img image.Image, size int) image.Image {
	b := img.Bounds()
	k := math.Max(float64(b.Dx()), float64(b.Dy())) / float64(size)
	w, h := max(1, int(float64(b.Dx())/k)), max(1, int(float64(b.Dy())/k))
	out := image.NewNRGBA(image.Rect(0, 0, w, h))
	for y := 0; y < h; y++ {
		for x := 0; x < w; x++ {
			out.Set(x, y, img.At(b.Min.X+int(float64(x)*k), b.Min.Y+int(float64(y)*k)))
		}
	}
	return out
}

// trayCustom is a custom idle icon (menubar-icon.png of the configuration folder) as pixmaps; nil when unreadable.
func trayCustom(data []byte) []trayPixmap {
	if _, err := png.Decode(bytes.NewReader(data)); err != nil {
		return nil
	}
	return []trayPixmap{trayIcon(data, 22, false), trayIcon(data, 44, false)}
}

// pixmapsEqual: the same pictures (the tray is told only of a new icon).
func pixmapsEqual(a, b []trayPixmap) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].W != b[i].W || a[i].H != b[i].H || string(a[i].Data) != string(b[i].Data) {
			return false
		}
	}
	return true
}
