package main

import (
	"bytes"
	"encoding/binary"
	"image"
	"image/color"
	"testing"
)

func TestTrayIconImage(t *testing.T) {
	c := color.NRGBA{255, 255, 255, 255}
	for _, size := range []int{16, 20, 24, 32} {
		img := trayIconImage(iconIdle, 1, size, c)
		if img.Rect.Dx() != size || img.Rect.Dy() != size {
			t.Fatalf("size %d", size)
		}
		var ink float64
		for i := 3; i < len(img.Pix); i += 4 {
			ink += float64(img.Pix[i])
		}
		if ink == 0 {
			t.Fatalf("size %d: empty icon", size)
		}
		// the 19x14 grid is centred: the top and bottom rows of a square stay empty
		for x := 0; x < size; x++ {
			if img.NRGBAAt(x, 0).A != 0 || img.NRGBAAt(x, size-1).A != 0 {
				t.Fatalf("size %d: not centred", size)
			}
		}
	}
	// offline is faded, frames of an animated state differ
	a, b := trayIconImage(iconOffline, 0, 32, c), trayIconImage(iconIdle, 1, 32, c)
	if maxAlpha(a) >= maxAlpha(b) {
		t.Fatal("offline not faded")
	}
	if bytes.Equal(trayIconImage(iconPilot, 0, 32, c).Pix, trayIconImage(iconPilot, 2, 32, c).Pix) {
		t.Fatal("pilot does not move")
	}
	// template: only the opacity of a custom image counts
	src := image.NewNRGBA(image.Rect(0, 0, 4, 4))
	src.SetNRGBA(1, 1, color.NRGBA{0, 0, 0, 255})
	tm := trayTemplate(src, 16, color.NRGBA{255, 0, 0, 255})
	if p := tm.NRGBAAt(5, 5); p.R != 255 || p.A != 255 {
		t.Fatalf("template %v", p)
	}
}

func maxAlpha(img *image.NRGBA) uint8 {
	var m uint8
	for i := 3; i < len(img.Pix); i += 4 {
		m = max(m, img.Pix[i])
	}
	return m
}

// fakePE is the start of a 64-bit Windows program: DOS header, PE signature, file header, optional header.
func fakePE(sub uint16) []byte {
	b := make([]byte, 0x200)
	copy(b, "MZ")
	binary.LittleEndian.PutUint32(b[0x3c:], 0x80)
	copy(b[0x80:], "PE\x00\x00")
	opt := 0x80 + 4 + 20
	binary.LittleEndian.PutUint16(b[opt:], 0x20b)
	binary.LittleEndian.PutUint16(b[opt+68:], sub)
	return b
}

func TestPESetSubsystem(t *testing.T) {
	b := fakePE(3)
	if err := peSetSubsystem(b, 2); err != nil {
		t.Fatal(err)
	}
	if binary.LittleEndian.Uint16(b[0x80+24+68:]) != 2 {
		t.Fatal("subsystem not changed")
	}
	for _, bad := range [][]byte{nil, []byte("hello world"), append([]byte("MZ"), make([]byte, 100)...)} {
		if peSetSubsystem(bad, 2) == nil {
			t.Fatalf("accepted %q", bad)
		}
	}
}

func TestStripTrailer(t *testing.T) {
	prog := fakePE(3)
	j := []byte(`{"server":"https://h.example.com","code":"ABC-123"}`)
	with := binary.BigEndian.AppendUint32(append(append([]byte{}, prog...), j...), uint32(len(j)))
	with = append(with, trailerMagic...)
	if got := stripTrailer(with); !bytes.Equal(got, prog) {
		t.Fatalf("not stripped: %d bytes, want %d", len(got), len(prog))
	}
	if got := stripTrailer(prog); !bytes.Equal(got, prog) {
		t.Fatal("no trailer: unchanged")
	}
	broken := append(append([]byte{}, prog...), []byte("xx\x00\x00\x00\x02"+trailerMagic)...)
	if got := stripTrailer(broken); !bytes.Equal(got, broken) {
		t.Fatal("a broken trailer is left as it is")
	}
}
