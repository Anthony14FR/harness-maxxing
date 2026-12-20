package main

// Pure helpers of the Windows notification area app (menubar_windows.go): the icon frames drawn at the size Windows
// asks for, in white on a dark taskbar or black on a light one, and the copy of the program marked as a windowed
// program (no console window). No OS call: tested on every platform.

import (
	"bytes"
	"encoding/binary"
	"errors"
	"image"
	"image/color"
	"math"
)

// trayIconImage draws frame t of a state (icon.go iconGrid) in a size x size square, in colour c, antialiased.
func trayIconImage(s iconState, t, size int, c color.NRGBA) *image.NRGBA {
	g, dx, dy, alpha := iconGrid(s, t)
	return trayGridImage(func(x, y int) float64 {
		x, y = x-1-dx, y-1-dy // the grid sits in a 1-cell margin, moved by dx, dy
		if x < 0 || y < 0 || x >= iconW || y >= iconH {
			return 0
		}
		switch g[y][x] {
		case 1:
			return alpha
		case 2:
			return alpha * 0.25
		}
		return 0
	}, iconW+2, iconH+2, size, c)
}

// trayGridImage draws a gw x gh grid of cell opacities (cell(x, y)) centred in a size x size square, 4 x 4 samples
// per pixel.
func trayGridImage(cell func(x, y int) float64, gw, gh, size int, c color.NRGBA) *image.NRGBA {
	img := image.NewNRGBA(image.Rect(0, 0, size, size))
	if size <= 0 {
		return img
	}
	k := float64(size) / float64(max(gw, gh)) // pixels per cell
	ox, oy := (float64(size)-k*float64(gw))/2, (float64(size)-k*float64(gh))/2
	const n = 4
	for py := 0; py < size; py++ {
		for px := 0; px < size; px++ {
			sum := 0.0
			for sy := 0; sy < n; sy++ {
				for sx := 0; sx < n; sx++ {
					fx := (float64(px) + (float64(sx)+0.5)/n - ox) / k
					fy := (float64(py) + (float64(sy)+0.5)/n - oy) / k
					if fx < 0 || fy < 0 {
						continue
					}
					sum += cell(int(fx), int(fy))
				}
			}
			if a := sum / (n * n); a > 0 {
				img.SetNRGBA(px, py, color.NRGBA{c.R, c.G, c.B, uint8(math.Round(a * float64(c.A)))})
			}
		}
	}
	return img
}

// trayTemplate turns a custom icon (menubar-icon.png: black and alpha, a Mac template image) into the colour c at
// size x size: only its opacity is used, as macOS does.
func trayTemplate(src image.Image, size int, c color.NRGBA) *image.NRGBA {
	b := src.Bounds()
	if b.Empty() {
		return image.NewNRGBA(image.Rect(0, 0, size, size))
	}
	return trayGridImage(func(x, y int) float64 {
		if x >= b.Dx() || y >= b.Dy() {
			return 0
		}
		_, _, _, a := src.At(b.Min.X+x, b.Min.Y+y).RGBA()
		return float64(a) / 0xffff
	}, b.Dx(), b.Dy(), size, c)
}

// peSetSubsystem changes the subsystem of a Windows program (2 = windowed, 3 = console) in its PE header.
func peSetSubsystem(b []byte, sub uint16) error {
	if len(b) < 0x40 || b[0] != 'M' || b[1] != 'Z' {
		return errors.New("not a Windows program")
	}
	off := int(binary.LittleEndian.Uint32(b[0x3c:]))
	if off < 0 || off+4+20+70 > len(b) || !bytes.Equal(b[off:off+4], []byte("PE\x00\x00")) {
		return errors.New("not a Windows program (no PE header)")
	}
	opt := off + 4 + 20
	switch binary.LittleEndian.Uint16(b[opt:]) {
	case 0x10b, 0x20b: // PE32, PE32+: Subsystem is at offset 68 of the optional header in both
	default:
		return errors.New("unknown PE optional header")
	}
	binary.LittleEndian.PutUint16(b[opt+68:], sub)
	return nil
}

// stripTrailer removes the pairing trailer (config.go) from a program's bytes: the copy made for the notification
// area icon never carries the pairing code.
func stripTrailer(b []byte) []byte {
	if !bytes.HasSuffix(b, []byte(trailerMagic)) || len(b) < len(trailerMagic)+4 {
		return b
	}
	end := len(b) - len(trailerMagic)
	n := int(binary.BigEndian.Uint32(b[end-4 : end]))
	if n <= 0 || n > maxTrailerLen || n > end-4 {
		return b
	}
	if _, err := parseTrailer(b[end-4-n:]); err != nil {
		return b
	}
	return b[:end-4-n]
}
