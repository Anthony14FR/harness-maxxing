package main

// Menu bar icon frames: a 17x12 pixel-art character drawn on a grid, one
// grid per state and frame number. The grids are a 1:1 port of the approved
// JavaScript preview (logo-anime-v5/v7). The PNG is black + alpha so macOS can
// use it as a template image.

import (
	"bytes"
	"image"
	"image/color"
	"image/png"
	"math"
)

type iconState int

const (
	iconIdle iconState = iota
	iconPilot
	iconRender
	iconTranscribe
	iconInstall
	iconPrivate
	iconOffline
	iconError
)

const (
	iconW = 17
	iconH = 12
)

type iconCells [iconH][iconW]uint8

func (g *iconCells) rect(x0, y0, x1, y1 int, v uint8) {
	for y := y0; y <= y1; y++ {
		for x := x0; x <= x1; x++ {
			if y >= 0 && y < iconH && x >= 0 && x < iconW {
				g[y][x] = v
			}
		}
	}
}

func (g *iconCells) flip(x, y int) {
	if y >= 0 && y < iconH && x >= 0 && x < iconW {
		g[y][x] ^= 1
	}
}

// iconEyes and iconLegs mirror the options of the JS perso().
type iconEyes int

const (
	eyesOpen iconEyes = iota
	eyesClosed
	eyesCross
	eyesNone
)

type iconLegs int

const (
	legsStraight iconLegs = iota
	legsA
	legsB
)

func iconCharacter(eyes iconEyes, legs iconLegs) (g iconCells) {
	g.rect(3, 0, 13, 8, 1) // head and body
	g.rect(0, 3, 16, 5, 1) // arms
	switch eyes {
	case eyesOpen:
		g.rect(5, 1, 6, 2, 0)
		g.rect(10, 1, 11, 2, 0)
	case eyesClosed:
		g.rect(5, 2, 6, 2, 0)
		g.rect(10, 2, 11, 2, 0)
	case eyesCross:
		for _, p := range [][2]int{{4, 1}, {6, 1}, {5, 2}, {4, 3}, {6, 3}, {10, 1}, {12, 1}, {11, 2}, {10, 3}, {12, 3}} {
			g[p[1]][p[0]] = 0
		}
	}
	long := map[int]bool{3: true, 6: true, 9: true, 12: true}
	switch legs {
	case legsA:
		long = map[int]bool{3: true, 9: true}
	case legsB:
		long = map[int]bool{6: true, 12: true}
	}
	for _, x := range []int{3, 6, 9, 12} {
		end := 10
		if long[x] {
			end = 11
		}
		g.rect(x, 9, x+1, end, 1)
	}
	return g
}

// iconPrivateCharacter is the hunched character with a hat and sunglasses.
func iconPrivateCharacter(glint bool) (g iconCells) {
	g.rect(5, 0, 11, 1, 1)
	g.rect(1, 2, 15, 2, 1)
	g.rect(3, 3, 13, 9, 1)
	g.rect(0, 6, 16, 7, 1)
	g.rect(4, 4, 6, 5, 0)
	g.rect(10, 4, 12, 5, 0)
	g.rect(7, 4, 9, 4, 0)
	if glint {
		g[4][5] = 1
		g[4][11] = 1
	}
	for _, x := range []int{3, 6, 9, 12} {
		g.rect(x, 10, x+1, 11, 1)
	}
	return g
}

// iconFilm is the scrolling film strip (render).
func iconFilm(t int) (g iconCells) {
	g.rect(0, 1, 15, 10, 1)
	for x := -4; x < iconW+4; x += 4 {
		px := x + t%4
		g.rect(px, 2, px+1, 2, 0)
		g.rect(px, 9, px+1, 9, 0)
	}
	for x := -6; x < iconW+6; x += 6 {
		px := x + t%6
		g.rect(px+1, 4, px+4, 7, 0)
	}
	return g
}

// iconWave is the scrolling sound wave (transcription).
func iconWave(t int) (g iconCells) {
	for x := 0; x < iconW; x += 2 {
		f := float64(x + t)
		// JS Math.round(v) = floor(v + 0.5), with v = 0.5 + 4.5*|sin*cos|
		a := int(math.Floor(0.5 + 4.5*math.Abs(math.Sin(f*0.45)*math.Cos(f*0.17)) + 0.5))
		g.rect(x, 6-a, x, 5+a, 1)
	}
	return g
}

// iconGlitch is the error state: the character with rows shifted at random
// for 6 frames out of 16.
func iconGlitch(t int) iconCells {
	g := iconCharacter(eyesOpen, legsStraight)
	if t%16 >= 6 {
		return g
	}
	r := func(n float64) float64 {
		v := math.Abs(math.Sin(float64(t)*12.9898+n*78.233) * 43758.5453)
		return math.Mod(v, 1)
	}
	for y := 0; y < iconH; y++ {
		if r(float64(y)) < 0.35 {
			d := 1
			if r(float64(y+50)) < 0.5 {
				d = -1
			}
			l := g[y]
			for x := 0; x < iconW; x++ {
				if sx := x - d; sx >= 0 && sx < iconW {
					g[y][x] = l[sx]
				} else {
					g[y][x] = 0
				}
			}
		}
	}
	return g
}

// iconGrid returns the cells of frame t (8 frames per second) of a state,
// the offset in pixels and the opacity of the whole icon. 1 = solid,
// 2 = faded track, 0 = empty.
func iconGrid(s iconState, t int) (g [iconH][iconW]uint8, dx, dy int, alpha float64) {
	alpha = 1
	var c iconCells
	switch s {
	case iconIdle:
		eyes := eyesOpen
		if t%40 == 0 {
			eyes = eyesClosed
		}
		c = iconCharacter(eyes, legsStraight)
	case iconPilot:
		if (t>>1)%2 == 1 {
			c = iconCharacter(eyesOpen, legsA)
		} else {
			c = iconCharacter(eyesOpen, legsB)
			dy = -1
		}
	case iconRender:
		c = iconFilm(t)
	case iconTranscribe:
		c = iconWave(t)
	case iconInstall:
		c = iconCharacter(eyesNone, legsStraight)
		y := t%16 - 4
		for _, p := range [][2]int{{8, y}, {8, y + 1}, {6, y + 2}, {7, y + 2}, {8, y + 2}, {9, y + 2}, {10, y + 2}, {7, y + 3}, {8, y + 3}, {9, y + 3}, {8, y + 4}} {
			c.flip(p[0], p[1])
		}
	case iconPrivate:
		c = iconPrivateCharacter(t%24 < 2)
	case iconOffline:
		c = iconCharacter(eyesCross, legsStraight)
		alpha = 0.4
	case iconError:
		c = iconGlitch(t)
	}
	return c, dx, dy, alpha
}

// iconAnimated tells whether a state needs the fast frame timer. The idle
// blink is driven by the slow timer, the offline icon never changes.
func iconAnimated(s iconState) bool {
	return s != iconOffline && s != iconIdle
}

// iconPNG renders a frame as a black RGBA PNG whose alpha carries the shape:
// (17+2)*scale by (12+2)*scale, one pixel of margin so dx/dy never clip.
func iconPNG(s iconState, t int, scale int) []byte {
	g, dx, dy, alpha := iconGrid(s, t)
	img := image.NewNRGBA(image.Rect(0, 0, (iconW+2)*scale, (iconH+2)*scale))
	for y := 0; y < iconH; y++ {
		for x := 0; x < iconW; x++ {
			v := g[y][x]
			if v == 0 {
				continue
			}
			a := alpha
			if v == 2 {
				a *= 0.25
			}
			c := color.NRGBA{A: uint8(math.Round(a * 255))}
			for j := 0; j < scale; j++ {
				for i := 0; i < scale; i++ {
					img.SetNRGBA((x+1+dx)*scale+i, (y+1+dy)*scale+j, c)
				}
			}
		}
	}
	var buf bytes.Buffer
	_ = png.Encode(&buf, img)
	return buf.Bytes()
}
