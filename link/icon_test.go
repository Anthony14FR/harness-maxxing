package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"image"
	"image/color"
	"image/png"
	"os"
	"strings"
	"testing"
)

func gridText(g [iconH][iconW]uint8) []string {
	var rows []string
	for _, r := range g {
		var sb strings.Builder
		for _, v := range r {
			sb.WriteByte(".#+"[v])
		}
		rows = append(rows, sb.String())
	}
	return rows
}

func TestIdleGridMatchesReference(t *testing.T) {
	// Hand-written copy of perso() from the approved preview (logo-anime-v5).
	want := []string{
		"...###########...",
		"...##..###..##...",
		"...##..###..##...",
		"#################",
		"#################",
		"#################",
		"...###########...",
		"...###########...",
		"...###########...",
		"...##.##.##.##...",
		"...##.##.##.##...",
		"...##.##.##.##...",
	}
	g, dx, dy, alpha := iconGrid(iconIdle, 1)
	got := gridText(g)
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("row %d: got %s want %s", i, got[i], want[i])
		}
	}
	if dx != 0 || dy != 0 || alpha != 1 {
		t.Errorf("offset/alpha: %d %d %v", dx, dy, alpha)
	}
}

func TestIdleBlinksEvery5s(t *testing.T) {
	base, _, _, _ := iconGrid(iconIdle, 1)
	for i := 1; i < 40; i++ {
		if g, _, _, _ := iconGrid(iconIdle, i); g != base {
			t.Fatalf("frame %d differs", i)
		}
	}
	if g, _, _, _ := iconGrid(iconIdle, 40); g == base {
		t.Fatal("frame 40 should blink")
	}
	if g, _, _, _ := iconGrid(iconIdle, 41); g != base {
		t.Fatal("frame 41 should be open again")
	}
}

func TestOfflineUniformAlpha(t *testing.T) {
	img, err := png.Decode(bytes.NewReader(iconPNG(iconOffline, 0, 2)))
	if err != nil {
		t.Fatal(err)
	}
	n := 0
	b := img.Bounds()
	for y := b.Min.Y; y < b.Max.Y; y++ {
		for x := b.Min.X; x < b.Max.X; x++ {
			_, _, _, a := img.At(x, y).RGBA()
			if a == 0 {
				continue
			}
			n++
			if a>>8 != 102 {
				t.Fatalf("alpha %d at %d,%d", a>>8, x, y)
			}
		}
	}
	if n == 0 {
		t.Fatal("empty icon")
	}
}

func TestPNGSize(t *testing.T) {
	img, err := png.Decode(bytes.NewReader(iconPNG(iconPilot, 0, 2)))
	if err != nil {
		t.Fatal(err)
	}
	if b := img.Bounds(); b.Dx() != 38 || b.Dy() != 28 {
		t.Fatalf("size %dx%d", b.Dx(), b.Dy())
	}
}

func TestRenderHasNoCharacter(t *testing.T) {
	body, _, _, _ := iconGrid(iconIdle, 1)
	for i := 0; i < 16; i++ {
		g, _, _, _ := iconGrid(iconRender, i)
		if g == body {
			t.Fatalf("frame %d is the character", i)
		}
		// the character has solid arms on row 3 across the full width
		if strings.Count(gridText(g)[3], "#") == iconW {
			t.Fatalf("frame %d has full-width arms", i)
		}
	}
}

func TestAnimatedStates(t *testing.T) {
	for s, want := range map[iconState]bool{iconIdle: false, iconOffline: false, iconPilot: true, iconRender: true,
		iconTranscribe: true, iconInstall: true, iconPrivate: true, iconError: true} {
		if iconAnimated(s) != want {
			t.Errorf("state %d animated=%v", s, !want)
		}
	}
}

// TestFramesMatchJS compares 64 frames of every state with the output of the
// JavaScript preview (testdata/icon_reference.json, dumped from logo-anime-v7).
func TestFramesMatchJS(t *testing.T) {
	raw, err := os.ReadFile("testdata/icon_reference.json")
	if err != nil {
		t.Fatal(err)
	}
	var ref map[string][]struct {
		G  []string `json:"g"`
		Dx int      `json:"dx"`
		Dy int      `json:"dy"`
		A  float64  `json:"a"`
	}
	if err := json.Unmarshal(raw, &ref); err != nil {
		t.Fatal(err)
	}
	states := map[string]iconState{"idle": iconIdle, "pilot": iconPilot, "render": iconRender, "transcribe": iconTranscribe,
		"install": iconInstall, "private": iconPrivate, "offline": iconOffline, "error": iconError}
	for name, s := range states {
		frames := ref[name]
		if len(frames) != 64 {
			t.Fatalf("%s: %d reference frames", name, len(frames))
		}
		for i, f := range frames {
			g, dx, dy, a := iconGrid(s, i)
			var rows []string
			for _, r := range g {
				var sb strings.Builder
				for _, v := range r {
					sb.WriteString(fmt.Sprint(v))
				}
				rows = append(rows, sb.String())
			}
			if strings.Join(rows, "/") != strings.Join(f.G, "/") || dx != f.Dx || dy != f.Dy || a != f.A {
				t.Fatalf("%s frame %d differs:\n got %v dy=%d a=%v\nwant %v dy=%d a=%v", name, i, rows, dy, a, f.G, f.Dy, f.A)
			}
		}
	}
}

// TestWriteIconSheet writes a contact sheet of every state when
// ICON_SHEET_OUT names an output file (go test -run TestWriteIconSheet).
func TestWriteIconSheet(t *testing.T) {
	out := os.Getenv("ICON_SHEET_OUT")
	if out == "" {
		t.Skip("set ICON_SHEET_OUT to write the sheet")
	}
	if err := os.WriteFile(out, iconSheet(), 0o644); err != nil {
		t.Fatal(err)
	}
}

// iconSheet lays out 8 frames of each state on a white (top) and dark
// (bottom) row, magnified, for a visual check against the preview.
func iconSheet() []byte {
	const scale, zoom, cols = 2, 4, 8
	states := []iconState{iconIdle, iconPilot, iconRender, iconTranscribe, iconInstall, iconPrivate, iconOffline, iconError}
	cw, ch := (iconW+2)*scale*zoom, (iconH+2)*scale*zoom
	img := image.NewNRGBA(image.Rect(0, 0, cols*cw, len(states)*2*ch))
	for si, s := range states {
		for f := 0; f < cols; f++ {
			frame := f
			if s == iconIdle {
				frame = 1 + 39*(f%2) // open / blink alternate
			}
			if s == iconPrivate {
				frame = f * 2 // reach the glint
			}
			src, _ := png.Decode(bytes.NewReader(iconPNG(s, frame, scale)))
			for k, bg := range []color.NRGBA{{255, 255, 255, 255}, {40, 40, 40, 255}} {
				fg := uint8(0)
				if k == 1 {
					fg = 255
				}
				for y := 0; y < ch; y++ {
					for x := 0; x < cw; x++ {
						_, _, _, a := src.At(x/zoom, y/zoom).RGBA()
						al := float64(a>>8) / 255
						px := color.NRGBA{
							R: uint8(float64(bg.R)*(1-al) + float64(fg)*al),
							G: uint8(float64(bg.G)*(1-al) + float64(fg)*al),
							B: uint8(float64(bg.B)*(1-al) + float64(fg)*al), A: 255}
						img.SetNRGBA(f*cw+x, (si*2+k)*ch+y, px)
					}
				}
			}
		}
	}
	var buf bytes.Buffer
	_ = png.Encode(&buf, img)
	return buf.Bytes()
}
