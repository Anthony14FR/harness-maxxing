//go:build windows

package main

// `harness-link diag ...`: hidden checks of the Windows features on a real PC, without pairing:
//
//	diag apps                      the apps with a window, their process, the app in front
//	diag tree [--wait S] [APP]     the element tree (JSON) of the window in front (after S seconds, 3 by default:
//	                               time to click the app) or of APP, in front or not
//	diag tap APP TEXT              taps the first element of APP's tree whose text or description holds TEXT
//	diag settext APP TEXT VALUE    puts VALUE into the first editable element of APP holding TEXT ("" = the first one)
//	diag keys APP TEXT             types TEXT into APP in the background (posted keys)
//	diag banner [S] [OUT.png]      shows the banner S seconds (5; green the last 2), captures the screen meanwhile into
//	                               OUT.png (the banner must not be on it)
//	diag mask APP OUT.png          the screenshot masked to APP (private mode)
//	diag awake [S]                 keeps the PC awake S seconds (60): check with powercfg /requests
//	diag icon OUT.png              the notification area icon frames, enlarged

import (
	"encoding/json"
	"fmt"
	"image"
	"image/color"
	"image/draw"
	"image/png"
	"os"
	"strconv"
	"strings"
	"time"
)

func cliDiag(args []string) int {
	if len(args) == 0 {
		cliOutput("usage: harness-link diag apps | tree [--wait S] [APP] | tap APP TEXT | settext APP TEXT VALUE | " +
			"keys APP TEXT | banner [S] [OUT.png] | mask APP OUT.png | awake [S] | icon OUT.png\n")
		return 2
	}
	be := newBackend(os.TempDir(), func(f string, a ...any) { fmt.Fprintf(os.Stderr, f+"\n", a...) }).(*winBackend)
	fail := func(err error) int {
		cliOutput("error: " + err.Error() + "\n")
		return 1
	}
	switch args[0] {
	case "apps":
		h, pid := frontWindow()
		cliOutput(fmt.Sprintf("in front: window %#x, process %d (%s)\n", h, pid, appNamePID(pid)))
		for _, n := range runningApps() {
			cliOutput(fmt.Sprintf("  %-40s process %d\n", n, appPID(n)))
		}
		cliOutput(fmt.Sprintf("UI Automation: %v\n", uiaAvailable()))
		return 0
	case "pid": // which top window answers a name (appPID), each one shown
		name := strings.Join(args[1:], " ")
		cliOutput(fmt.Sprintf("appPID(%q) = %d\n", name, appPID(name)))
		for _, w := range topWindows() {
			exe := processExe(w.pid)
			cliOutput(fmt.Sprintf("  pid %d class %q overlay %v shell %v exe %q desc %q match %v\n", w.pid, w.class, w.overlay,
				shellWindow(w.class), exe, fileDescription(exe), wmMatches(name, exe, fileDescription(exe))))
		}
		return 0
	case "tree":
		wait := 3.0
		rest := args[1:]
		if len(rest) >= 2 && rest[0] == "--wait" {
			wait, _ = strconv.ParseFloat(rest[1], 64)
			rest = rest[2:]
		}
		var nodes []map[string]any
		var err error
		start := time.Now()
		if len(rest) > 0 {
			nodes, err = be.TreeOf(strings.Join(rest, " "), 0, 0)
		} else {
			cliOutput(fmt.Sprintf("click the app to read within %g s...\n", wait))
			time.Sleep(time.Duration(wait * float64(time.Second)))
			start = time.Now()
			nodes, err = be.Tree(0, 0)
		}
		if err != nil {
			return fail(err)
		}
		b, _ := json.MarshalIndent(nodes, "", "  ")
		cliOutput(string(b) + "\n")
		cliOutput(fmt.Sprintf("%d elements in %d ms\n", len(nodes), time.Since(start).Milliseconds()))
		return 0
	case "tap", "settext":
		if len(args) < 3 || (args[0] == "settext" && len(args) < 4) {
			return fail(fmt.Errorf("usage: diag tap APP TEXT | diag settext APP TEXT VALUE"))
		}
		nodes, err := be.TreeOf(args[1], 0, 0)
		if err != nil {
			return fail(err)
		}
		want := strings.ToLower(args[2])
		for _, n := range nodes {
			text, _ := n["text"].(string)
			desc, _ := n["desc"].(string)
			if !strings.Contains(strings.ToLower(text+" "+desc), want) {
				continue
			}
			if args[0] == "settext" && n["edit"] != true {
				continue
			}
			id, _ := n["id"].(string)
			b, _ := json.Marshal(n)
			cliOutput("element: " + string(b) + "\n")
			if args[0] == "tap" {
				err = be.TapNode(id)
			} else {
				err = be.SetText(id, args[3])
			}
			if err != nil {
				return fail(err)
			}
			cliOutput("done\n")
			return 0
		}
		return fail(fmt.Errorf("no element of %q holds %q", args[1], args[2]))
	case "keys":
		if len(args) < 3 {
			return fail(fmt.Errorf("usage: diag keys APP TEXT"))
		}
		pid := appPID(args[1])
		if pid == 0 {
			return fail(fmt.Errorf("%q is not running", args[1]))
		}
		if err := postToApp(pid, func() error { return be.Text(strings.Join(args[2:], " ")) }); err != nil {
			return fail(err)
		}
		cliOutput("done\n")
		return 0
	case "banner":
		secs := 5.0
		if len(args) > 1 {
			secs, _ = strconv.ParseFloat(args[1], 64)
		}
		start := time.Now()
		b := &winBanner{noExcl: os.Getenv("HARNESS_LINK_BANNER_HIDE") == "1"}
		ready := make(chan bool, 1)
		go b.run(ready, func() (bool, bool, string) {
			left := secs - time.Since(start).Seconds()
			return left > 0, left < 2, "violet"
		})
		if !<-ready {
			return fail(fmt.Errorf("the banner cannot start"))
		}
		time.Sleep(time.Duration(secs/2*float64(time.Second)) + 300*time.Millisecond)
		if len(args) > 2 {
			img, err := be.Capture()
			if err != nil {
				return fail(err)
			}
			if err := savePNG(args[2], img); err != nil {
				return fail(err)
			}
			cliOutput("capture while the banner shows: " + args[2] + " (the banner must not be on it)\n")
		}
		time.Sleep(time.Until(start.Add(time.Duration(secs * float64(time.Second)))))
		b.stop()
		way := "left out of captures by Windows (WDA_EXCLUDEFROMCAPTURE)"
		if b.noExcl {
			way = "hidden around each capture (this Windows cannot leave it out)"
		}
		cliOutput("banner: " + way + "\n")
		return 0
	case "mask":
		if len(args) < 3 {
			return fail(fmt.Errorf("usage: diag mask APP OUT.png"))
		}
		pid := appPID(args[1])
		if pid == 0 {
			return fail(fmt.Errorf("%q is not running", args[1]))
		}
		img, err := be.Capture()
		if err != nil {
			return fail(err)
		}
		m, _ := maskToApp(be, img, pid)
		if err := savePNG(args[2], m); err != nil {
			return fail(err)
		}
		cliOutput(fmt.Sprintf("%q (process %d, %d windows): %s\n", args[1], pid, len(appWindows(uint32(pid))), args[2]))
		return 0
	case "awake":
		secs := 60.0
		if len(args) > 1 {
			secs, _ = strconv.ParseFloat(args[1], 64)
		}
		stop := keepAwake(os.Getpid())
		cliOutput(fmt.Sprintf("keeping this PC awake for %g s: run powercfg /requests in an administrator terminal (SYSTEM: harness-link.exe)\n", secs))
		time.Sleep(time.Duration(secs * float64(time.Second)))
		stop()
		cliOutput("done\n")
		return 0
	case "icon":
		if len(args) < 2 {
			return fail(fmt.Errorf("usage: diag icon OUT.png"))
		}
		states := []iconState{iconIdle, iconPilot, iconRender, iconTranscribe, iconInstall, iconPrivate, iconOffline, iconError}
		const size, frames, zoom = 32, 8, 4
		out := image.NewNRGBA(image.Rect(0, 0, frames*size*zoom, len(states)*size*zoom))
		draw.Draw(out, out.Rect, image.NewUniform(color.NRGBA{40, 40, 48, 255}), image.Point{}, draw.Src)
		for r, s := range states {
			for f := 0; f < frames; f++ {
				ic := trayIconImage(s, f*2, size, color.NRGBA{255, 255, 255, 255})
				for y := 0; y < size*zoom; y++ {
					for x := 0; x < size*zoom; x++ {
						c := ic.NRGBAAt(x/zoom, y/zoom)
						if c.A > 0 {
							out.Set(f*size*zoom+x, r*size*zoom+y, c)
						}
					}
				}
			}
		}
		if err := savePNG(args[1], out); err != nil {
			return fail(err)
		}
		cliOutput(args[1] + "\n")
		return 0
	}
	cliOutput("unknown diag " + args[0] + "\n")
	return 2
}

func savePNG(path string, img image.Image) error {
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
