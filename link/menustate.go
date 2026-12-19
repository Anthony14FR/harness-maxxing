package main

// Pure logic of the Mac menu bar app (menubar_darwin.go): which icon to show, which lines to add to the menu, and
// the icon PNG at its menu bar size. Kept free of objc so it is tested on every platform.

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"hash/crc32"
	"math"
)

// kindPriority: the first kind of this list with a live activity gives the icon (offline and error come first).
var kindPriority = []struct {
	kind  string
	state iconState
}{
	{kindInstall, iconInstall},
	{kindRender, iconRender},
	{kindTranscribe, iconTranscribe},
	{kindPilot, iconPilot},
	{kindWork, iconIdle}, // a plain command has no icon of its own, but is shown in the menu
}

// pickState chooses the icon: offline > error > install > render > transcribe > pilot > private > idle. It also
// returns the activity the menu shows (the oldest of the highest-priority kind), whatever the icon.
func pickState(online, private bool, acts []Activity, errLabel string) (iconState, *Activity) {
	var shown *Activity
	state := iconIdle
	for _, p := range kindPriority {
		for i := range acts {
			if acts[i].Kind == p.kind && (shown == nil || acts[i].Started.Before(shown.Started)) {
				shown = &acts[i]
			}
		}
		if shown != nil {
			state = p.state
			break
		}
	}
	switch {
	case !online:
		return iconOffline, shown
	case errLabel != "":
		return iconError, shown
	case state == iconIdle && private:
		return iconPrivate, shown
	}
	return state, shown
}

// keepsAwake: an activity other than Claude's screen actions runs (its process holds a caffeinate assertion).
func keepsAwake(acts []Activity) bool {
	for _, a := range acts {
		if a.Kind != kindPilot {
			return true
		}
	}
	return false
}

// menuLines are the lines shown under "Connected to...": the failed job, the activity, its progress, the Mac kept
// awake. tr picks the language (the menu bar app's tr).
func menuLines(act *Activity, errLabel string, acts []Activity, tr func(en, fr string) string) []string {
	var lines []string
	if errLabel != "" {
		lines = append(lines, tr("Failed: "+errLabel, "Échec : "+errLabel))
	}
	if act != nil {
		l := act.Label
		switch act.Kind {
		case kindRender:
			lines = append(lines, tr("Rendering: "+l, "Rendu en cours : "+l))
		case kindTranscribe:
			lines = append(lines, tr("Transcribing: "+l, "Transcription en cours : "+l))
		case kindInstall:
			lines = append(lines, tr("Installing: "+l, "Installation en cours : "+l))
		case kindPilot:
			lines = append(lines, tr("Claude is driving this Mac", "Claude pilote ce Mac"))
		default:
			lines = append(lines, tr("Working: "+l, "Travail en cours : "+l))
		}
		if act.Progress >= 0 {
			lines = append(lines, fmt.Sprintf("%d %%", int(math.Round(act.Progress*100))))
		}
	}
	if keepsAwake(acts) {
		lines = append(lines, tr("Keeping the Mac awake", "Mac maintenu éveillé"))
	}
	return lines
}

// iconPNGPoints is frame t of a state at 2x (38x28 pixels) marked 144 dpi, so that NSImage sizes it 19x14 points
// without a setSize: call.
func iconPNGPoints(s iconState, t int) []byte {
	return pngWithDPI(iconPNG(s, t, 2), 144)
}

// pngWithDPI inserts a pHYs chunk right after IHDR (Go's encoder writes none).
func pngWithDPI(data []byte, dpi int) []byte {
	const ihdrEnd = 8 + 4 + 4 + 13 + 4 // signature, IHDR length, type, data, CRC
	if len(data) < ihdrEnd || string(data[12:16]) != "IHDR" {
		return data
	}
	ppm := uint32(math.Round(float64(dpi) / 0.0254))
	body := make([]byte, 4+9)
	copy(body, "pHYs")
	binary.BigEndian.PutUint32(body[4:], ppm)
	binary.BigEndian.PutUint32(body[8:], ppm)
	body[12] = 1 // unit: metre
	var chunk bytes.Buffer
	binary.Write(&chunk, binary.BigEndian, uint32(9))
	chunk.Write(body)
	binary.Write(&chunk, binary.BigEndian, crc32.ChecksumIEEE(body))
	out := make([]byte, 0, len(data)+chunk.Len())
	out = append(out, data[:ihdrEnd]...)
	out = append(out, chunk.Bytes()...)
	return append(out, data[ihdrEnd:]...)
}
