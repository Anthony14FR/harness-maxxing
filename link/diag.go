//go:build !windows

package main

// `harness-link diag ...`: hidden checks of the screen functions on this computer, without a server (for the people
// who port and test Harness Link; not in the usage text). Generic: each command uses the cross-platform interfaces
// (backend, treeBackend, appPID, maskToApp, postToApp, keepAwake, startPilotBanner), so every system answers with what
// it has.
//
//	diag tree [APP]               the element tree (of the active window's app, or of APP in the background)
//	diag tap APP NAME             press the first element of APP's tree whose text or description is NAME
//	diag settext APP NAME TEXT    put TEXT into the first field of APP's tree named NAME
//	diag type APP TEXT            type TEXT into APP in the background
//	diag key APP KEYS             press KEYS ("ctrl+a backspace") in APP in the background
//	diag apps                     the apps with a window, the one in front
//	diag mask APP OUT.png         a capture with only APP's windows (private mode)
//	diag shot OUT.png             a capture as Claude gets it
//	diag banner [SECONDS]         show the "Claude is driving" banner (then "done"), check it is not in a capture
//	diag awake [SECONDS]          keep the computer awake that long

import (
	"encoding/json"
	"fmt"
	"image"
	"image/png"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const diagUsage = `harness-link diag tree [APP] | tap APP NAME | settext APP NAME TEXT | type APP TEXT | key APP KEYS |
  apps | mask APP OUT.png | shot OUT.png | banner [SECONDS] | awake [SECONDS]   (add --json to tree for the raw nodes)
`

func cliDiag(args []string) int {
	if len(args) == 0 {
		cliOutput(diagUsage)
		return 2
	}
	be := newBackend(os.TempDir(), func(f string, a ...any) {
		if os.Getenv("HL_DEBUG") != "" {
			fmt.Fprintf(os.Stderr, f+"\n", a...)
		}
	})
	defer be.Close()
	fail := func(err error) int {
		cliOutput("error: " + err.Error() + "\n")
		return 1
	}
	inf := be.Info()
	sw, sh := 0.0, 0.0
	if inf.Screen != nil {
		sw, sh = float64(inf.Screen.W), float64(inf.Screen.H)
	}
	tb, hasTree := be.(treeBackend)
	treeOf := func(app string) ([]map[string]any, error) {
		if !hasTree {
			return nil, fmt.Errorf("no element tree on this system")
		}
		if app == "" {
			return tb.Tree(sw, sh)
		}
		return tb.TreeOf(app, sw, sh)
	}
	find := func(nodes []map[string]any, name string, edit bool) (string, bool) {
		want := strings.ToLower(name)
		for pass := 0; pass < 2; pass++ {
			for _, n := range nodes {
				if edit && n["edit"] != true {
					continue
				}
				t, _ := n["text"].(string)
				d, _ := n["desc"].(string)
				t, d = strings.ToLower(t), strings.ToLower(d)
				if (pass == 0 && (t == want || d == want)) || (pass == 1 && (strings.Contains(t, want) || strings.Contains(d, want))) {
					id, _ := n["id"].(string)
					return id, true
				}
			}
		}
		return "", false
	}
	switch args[0] {
	case "tree":
		jsonOut := false
		var rest []string
		for _, a := range args[1:] {
			if a == "--json" {
				jsonOut = true
			} else {
				rest = append(rest, a)
			}
		}
		start := time.Now()
		nodes, err := treeOf(strings.Join(rest, " "))
		if err != nil {
			return fail(err)
		}
		if jsonOut {
			b, _ := json.MarshalIndent(nodes, "", " ")
			cliOutput(string(b) + "\n")
			return 0
		}
		cliOutput(diagTreeText(nodes) + fmt.Sprintf("(%d elements in %d ms, screenshot space %gx%g)\n", len(nodes),
			time.Since(start).Milliseconds(), sw, sh))
	case "tap", "settext":
		if (args[0] == "tap" && len(args) != 3) || (args[0] == "settext" && len(args) != 4) {
			cliOutput(diagUsage)
			return 2
		}
		nodes, err := treeOf(args[1])
		if err != nil {
			return fail(err)
		}
		id, ok := find(nodes, args[2], args[0] == "settext")
		if !ok {
			return fail(fmt.Errorf("no element %q in the tree of %s", args[2], args[1]))
		}
		if args[0] == "tap" {
			err = tb.TapNode(id)
		} else {
			err = tb.SetText(id, args[3])
		}
		if err != nil {
			return fail(err)
		}
		cliOutput("ok: " + id + "\n")
	case "type", "key":
		if len(args) < 3 {
			cliOutput(diagUsage)
			return 2
		}
		pid := appPID(args[1])
		if pid == 0 {
			return fail(fmt.Errorf("%s is not running", args[1]))
		}
		r := request{T: "input", A: args[0], App: args[1]}
		if args[0] == "type" {
			r.Text = strings.Join(args[2:], " ")
		} else {
			r.Keys = strings.Join(args[2:], " ")
		}
		if err := postToApp(pid, func() error { return doInput(be, r) }); err != nil {
			return fail(err)
		}
		cliOutput(fmt.Sprintf("ok: sent to process %d\n", pid))
	case "apps":
		cliOutput(fmt.Sprintf("in front: process %d\napps: %s\n", frontAppPID(), strings.Join(runningApps(), ", ")))
	case "shot", "mask":
		if (args[0] == "shot" && len(args) != 2) || (args[0] == "mask" && len(args) != 3) {
			cliOutput(diagUsage)
			return 2
		}
		img, err := be.Capture()
		if err != nil {
			return fail(err)
		}
		out := args[1]
		if args[0] == "mask" {
			pid := appPID(args[1])
			if pid == 0 {
				return fail(fmt.Errorf("%s is not running", args[1]))
			}
			if img, err = maskToApp(be, img, pid); err != nil {
				return fail(err)
			}
			out = args[2]
		}
		if err := diagPNG(out, img); err != nil {
			return fail(err)
		}
		cliOutput("saved " + out + "\n")
	case "banner":
		secs := diagSeconds(args, 5)
		dir, err := os.MkdirTemp("", "hl-diag-banner")
		if err != nil {
			return fail(err)
		}
		defer os.RemoveAll(dir)
		_ = os.MkdirAll(activityDir(dir), 0o700)
		if err := writePilotBanner(dir, pilotBanner{PID: os.Getpid(), Since: time.Now(), Accent: "violet"}); err != nil {
			return fail(err)
		}
		stop := startPilotBanner(dir, be, func(string, ...any) {})
		time.Sleep(time.Second)
		if inf.Screen != nil {
			start := time.Now()
			img, err := be.Capture()
			if err == nil {
				c := img.At(img.Bounds().Min.X+inf.Screen.W/2, img.Bounds().Min.Y+1)
				r, g, b, _ := c.RGBA()
				cliOutput(fmt.Sprintf("capture while shown: %d ms, top edge pixel %d,%d,%d (the frame is violet 194,90,244: absent if different)\n",
					time.Since(start).Milliseconds(), r>>8, g>>8, b>>8))
			}
		}
		time.Sleep(time.Duration(max(0, secs-1)) * time.Second)
		pb, _ := readPilotBanner(dir)
		pb.DoneAt = time.Now()
		_ = writePilotBanner(dir, pb)
		time.Sleep(bannerDoneShow + time.Second)
		stop()
		cliOutput("banner shown, then done\n")
	case "awake":
		secs := diagSeconds(args, 10)
		stop := keepAwake(os.Getpid())
		cliOutput(fmt.Sprintf("keeping this computer awake for %d s\n", secs))
		time.Sleep(time.Duration(secs) * time.Second)
		stop()
		cliOutput("released\n")
	default:
		cliOutput(diagUsage)
		return 2
	}
	return 0
}

func diagSeconds(args []string, def int) int {
	if len(args) > 1 {
		if n, err := strconv.Atoi(args[1]); err == nil && n > 0 {
			return n
		}
	}
	return def
}

func diagPNG(path string, img image.Image) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	f, err := os.Create(path)
	if err != nil {
		return err
	}
	if err := png.Encode(f, img); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}

// diagTreeText prints a tree as the server shows it to Claude (devices/tools.py _tree_text).
func diagTreeText(nodes []map[string]any) string {
	var sb strings.Builder
	for _, n := range nodes {
		fmt.Fprintf(&sb, "[%v] %v", n["id"], n["role"])
		if t, _ := n["text"].(string); t != "" {
			fmt.Fprintf(&sb, " %q", t)
		}
		if d, _ := n["desc"].(string); d != "" {
			fmt.Fprintf(&sb, " (%s)", d)
		}
		if b, ok := n["b"].([]int); ok && len(b) == 4 {
			fmt.Fprintf(&sb, " @%d,%d,%d,%d", b[0], b[1], b[2], b[3])
		}
		for _, f := range []string{"click", "edit", "focus"} {
			if n[f] == true {
				sb.WriteString(" " + f)
			}
		}
		sb.WriteString("\n")
	}
	return sb.String()
}
