//go:build windows

package main

// Windows side of apptarget.go: find a running app by name, mask a capture to one app's windows (private mode), and
// send keys and text to an app in the background.
//
// Background keys: posted to the window that has the keyboard focus inside that app (GetGUIThreadInfo of its thread:
// each thread keeps its own focus even when it is not in front) as WM_KEYDOWN / WM_CHAR / WM_KEYUP. The app in front,
// the pointer and the person's typing are left alone. It works with classic Win32 apps (Notepad, WordPad, most
// installers and dialogs), and usually with Chromium / Electron and WPF apps; Store (UWP / WinUI) apps ignore posted
// keys: for those the error says to use set_text on the ui_tree (UI Automation ValuePattern, no focus taken) or to
// bring the app forward. Shortcuts with ctrl, alt or the Windows key cannot be posted (an app reads those modifiers
// from the real keyboard): refused with the same advice.

import (
	"fmt"
	"image"
	"image/jpeg"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"unicode/utf16"
	"unsafe"

	"golang.org/x/sys/windows"
)

const privateSupported = true

var (
	dwmapi                       = windows.NewLazySystemDLL("dwmapi.dll")
	pGetWindowLongPtrW           = user32.NewProc("GetWindowLongPtrW")
	pGetWindowLongW              = user32.NewProc("GetWindowLongW")
	pGetWindow                   = user32.NewProc("GetWindow")
	pGetLayeredWindowAttributes  = user32.NewProc("GetLayeredWindowAttributes")
	pPostMessageW                = user32.NewProc("PostMessageW")
	pDwmGetWindowAttribute       = dwmapi.NewProc("DwmGetWindowAttribute")
	pQueryFullProcessImageNameW  = windows.NewLazySystemDLL("kernel32.dll").NewProc("QueryFullProcessImageNameW")
	pGetWindowThreadProcessIdRaw = user32.NewProc("GetWindowThreadProcessId")
)

const (
	gwlStyle       = -16
	gwlExStyle     = -20
	wsExTransparnt = 0x20
	wsExToolWindow = 0x80
	wsExLayered    = 0x80000
	wsExNoActivate = 0x08000000
	gwOwner        = 4
	dwmaCloaked    = 14
	dwmaFrame      = 9 // DWMWA_EXTENDED_FRAME_BOUNDS
	lwaAlpha       = 2
)

// topWin is one top-level window on screen (visible, not minimized, not cloaked), front to back.
type topWin struct {
	hwnd    uintptr
	pid     uint32 // the app's process (for a Store app, the one behind ApplicationFrameHost)
	tid     uint32 // the thread of the window (for a Store app, of its CoreWindow)
	content uintptr
	r       utRect
	class   string
	owner   uintptr
	exStyle uintptr
	overlay bool
}

var (
	enumMu   sync.Mutex
	enumList []uintptr
	enumCB   = windows.NewCallback(func(h, _ uintptr) uintptr {
		enumList = append(enumList, h)
		return 1
	})
	childList []uintptr
	childCB   = windows.NewCallback(func(h, _ uintptr) uintptr {
		childList = append(childList, h)
		return 1
	})
)

func windowLong(h uintptr, idx int32) uintptr {
	if pGetWindowLongPtrW.Find() == nil {
		r, _, _ := pGetWindowLongPtrW.Call(h, uintptr(idx))
		return r
	}
	r, _, _ := pGetWindowLongW.Call(h, uintptr(idx))
	return r
}

func className(h uintptr) string {
	var b [256]uint16
	n, _, _ := pGetClassNameW.Call(h, uintptr(unsafe.Pointer(&b[0])), uintptr(len(b)))
	return windows.UTF16ToString(b[:n])
}

func windowPID(h uintptr) (pid, tid uint32) {
	t, _, _ := pGetWindowThreadProcessIdRaw.Call(h, uintptr(unsafe.Pointer(&pid)))
	return pid, uint32(t)
}

// windowFrame is the visible frame of a window (without the invisible resize border of Windows 10 and later).
func windowFrame(h uintptr) (utRect, bool) {
	var r winRect
	if pDwmGetWindowAttribute.Find() == nil {
		if hr, _, _ := pDwmGetWindowAttribute.Call(h, dwmaFrame, uintptr(unsafe.Pointer(&r)), unsafe.Sizeof(r)); hr == 0 && r.Right > r.Left {
			return utRect{float64(r.Left), float64(r.Top), float64(r.Right - r.Left), float64(r.Bottom - r.Top)}, true
		}
	}
	if ok, _, _ := pGetWindowRect.Call(h, uintptr(unsafe.Pointer(&r))); ok == 0 || r.Right <= r.Left || r.Bottom <= r.Top {
		return utRect{}, false
	}
	return utRect{float64(r.Left), float64(r.Top), float64(r.Right - r.Left), float64(r.Bottom - r.Top)}, true
}

func cloaked(h uintptr) bool {
	if pDwmGetWindowAttribute.Find() != nil {
		return false
	}
	var v uint32
	hr, _, _ := pDwmGetWindowAttribute.Call(h, dwmaCloaked, uintptr(unsafe.Pointer(&v)), 4)
	return hr == 0 && v != 0
}

// childWindows lists every window inside h.
func childWindows(h uintptr) []uintptr {
	enumMu.Lock()
	defer enumMu.Unlock()
	childList = nil
	windows.EnumChildWindows(windows.HWND(h), childCB, nil)
	l := childList
	childList = nil
	return l
}

// storeContent is the CoreWindow inside an ApplicationFrameWindow (a Store app): its process is the app's.
func storeContent(h uintptr) uintptr {
	for _, c := range childWindows(h) {
		if className(c) == "Windows.UI.Core.CoreWindow" {
			return c
		}
	}
	return 0
}

// topWindows lists the top-level windows on screen, front to back.
func topWindows() []topWin {
	enumMu.Lock()
	enumList = nil
	_ = windows.EnumWindows(enumCB, nil)
	hs := enumList
	enumList = nil
	enumMu.Unlock()
	self := uint32(os.Getpid())
	var out []topWin
	for _, h := range hs {
		if !windows.IsWindowVisible(windows.HWND(h)) {
			continue
		}
		if ic, _, _ := pIsIconic.Call(h); ic != 0 || cloaked(h) {
			continue
		}
		r, ok := windowFrame(h)
		if !ok {
			continue
		}
		w := topWin{hwnd: h, r: r, class: className(h)}
		w.pid, w.tid = windowPID(h)
		w.exStyle = windowLong(h, gwlExStyle)
		w.owner, _, _ = pGetWindow.Call(h, gwOwner)
		if w.class == "ApplicationFrameWindow" {
			if c := storeContent(h); c != 0 {
				w.content = c
				w.pid, w.tid = windowPID(c)
			}
		}
		w.overlay = w.pid == self || (w.exStyle&wsExTransparnt != 0 && w.exStyle&wsExLayered != 0)
		if !w.overlay && w.exStyle&wsExLayered != 0 {
			var key uint32
			var alpha byte
			var flags uint32
			if ok, _, _ := pGetLayeredWindowAttributes.Call(h, uintptr(unsafe.Pointer(&key)), uintptr(unsafe.Pointer(&alpha)),
				uintptr(unsafe.Pointer(&flags))); ok != 0 && flags&lwaAlpha != 0 && alpha == 0 {
				w.overlay = true
			}
		}
		out = append(out, w)
	}
	return out
}

func maskWins(l []topWin) []wmWin {
	out := make([]wmWin, 0, len(l))
	for _, w := range l {
		out = append(out, wmWin{pid: w.pid, r: w.r, overlay: w.overlay})
	}
	return out
}

// ---- processes ----

var (
	descMu    sync.Mutex
	descCache = map[string]string{}
)

func processExe(pid uint32) string {
	h, err := windows.OpenProcess(windows.PROCESS_QUERY_LIMITED_INFORMATION, false, pid)
	if err != nil {
		return ""
	}
	defer windows.CloseHandle(h)
	var b [1024]uint16
	n := uint32(len(b))
	if r, _, _ := pQueryFullProcessImageNameW.Call(uintptr(h), 0, uintptr(unsafe.Pointer(&b[0])), uintptr(unsafe.Pointer(&n))); r == 0 {
		return ""
	}
	return windows.UTF16ToString(b[:n])
}

// fileDescription is the FileDescription of a program's version information ("Google Chrome"), cached.
func fileDescription(exe string) string {
	if exe == "" {
		return ""
	}
	descMu.Lock()
	defer descMu.Unlock()
	if d, ok := descCache[exe]; ok {
		return d
	}
	d := ""
	if n, err := windows.GetFileVersionInfoSize(exe, nil); err == nil && n > 0 && n < 8<<20 {
		buf := make([]byte, n)
		if windows.GetFileVersionInfo(exe, 0, n, unsafe.Pointer(&buf[0])) == nil {
			var tr *[2]uint16
			var l uint32
			langs := []string{}
			if windows.VerQueryValue(unsafe.Pointer(&buf[0]), `\VarFileInfo\Translation`, unsafe.Pointer(&tr), &l) == nil && l >= 4 && tr != nil {
				langs = append(langs, fmt.Sprintf("%04x%04x", tr[0], tr[1]))
			}
			langs = append(langs, "040904b0", "040904e4", "000004b0")
			for _, lang := range langs {
				var p *uint16
				if windows.VerQueryValue(unsafe.Pointer(&buf[0]), `\StringFileInfo\`+lang+`\FileDescription`, unsafe.Pointer(&p), &l) == nil && p != nil && l > 0 {
					d = strings.TrimSpace(windows.UTF16ToString(unsafe.Slice(p, l)))
					if d != "" {
						break
					}
				}
			}
		}
	}
	descCache[exe] = d
	return d
}

// appNamePID is the name of the app of a process, as the person says it.
func appNamePID(pid uint32) string {
	exe := processExe(pid)
	return wmAppName(exe, fileDescription(exe))
}

// shellWindow: the desktop and the taskbar, never "an app".
func shellWindow(class string) bool {
	switch class {
	case "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd":
		return true
	}
	return false
}

// appPID is the process of a running app named name ("Google Chrome", "chrome", "notepad.exe"); 0 = not running. Of
// several processes, the one with the window nearest the front.
func appPID(name string) int32 {
	if strings.TrimSpace(name) == "" {
		return 0
	}
	seen := map[uint32]bool{}
	for _, w := range topWindows() {
		if w.overlay || shellWindow(w.class) || seen[w.pid] {
			continue
		}
		seen[w.pid] = true
		exe := processExe(w.pid)
		if wmMatches(name, exe, fileDescription(exe)) {
			return int32(w.pid)
		}
	}
	// the title of one of its windows ("Calculatrice", a document's name): what the person sees on screen
	for _, w := range topWindows() {
		if !w.overlay && !shellWindow(w.class) && normSpaces(windowTitle(w.hwnd)) != "" &&
			strings.EqualFold(normSpaces(windowTitle(w.hwnd)), normSpaces(name)) {
			return int32(w.pid)
		}
	}
	// a process without a window on screen (minimized to the notification area): by its program's name
	snap, err := windows.CreateToolhelp32Snapshot(windows.TH32CS_SNAPPROCESS, 0)
	if err != nil {
		return 0
	}
	defer windows.CloseHandle(snap)
	var e windows.ProcessEntry32
	e.Size = uint32(unsafe.Sizeof(e))
	for err := windows.Process32First(snap, &e); err == nil; err = windows.Process32Next(snap, &e) {
		if e.ProcessID != uint32(os.Getpid()) && wmMatches(name, windows.UTF16ToString(e.ExeFile[:]), "") {
			return int32(e.ProcessID)
		}
	}
	return 0
}

// frontWindow is the foreground window (0: none) and its app's process.
func frontWindow() (uintptr, uint32) {
	h, _, _ := pGetForegroundWindow.Call()
	if h == 0 {
		return 0, 0
	}
	pid, _ := windowPID(h)
	if className(h) == "ApplicationFrameWindow" {
		if c := storeContent(h); c != 0 {
			pid, _ = windowPID(c)
		}
	}
	return h, pid
}

// frontAppPID is the app in front (0 = unknown).
func frontAppPID() int32 {
	_, pid := frontWindow()
	return int32(pid)
}

// screenSpaceWin is the chosen screen in desktop pixels.
func screenSpaceWin(be backend) (utRect, bool) {
	wb, ok := be.(*winBackend)
	if !ok {
		return utRect{}, false
	}
	l, i, ok := wb.screen()
	if !ok {
		return utRect{}, false
	}
	return utRect{float64(l[i].X), float64(l[i].Y), float64(l[i].W), float64(l[i].H)}, true
}

// maskToApp keeps only what the app pid shows on screen (winmask.go wmMask).
func maskToApp(be backend, img image.Image, pid int32) (image.Image, error) {
	scr, ok := screenSpaceWin(be)
	if !ok {
		scr = utRect{}
	}
	return wmMask(img, maskWins(topWindows()), uint32(pid), scr), nil
}

// pointInApp tells whether the point x, y (in a capture of sw x sh) falls on a window of the app pid, the topmost
// window there.
func pointInApp(be backend, x, y, sw, sh float64, pid int32) bool {
	scr, ok := screenSpaceWin(be)
	if !ok {
		return false
	}
	if sw <= 0 {
		sw = scr.W
	}
	if sh <= 0 {
		sh = scr.H
	}
	return wmPointIn(maskWins(topWindows()), uint32(pid), scr, x, y, sw, sh)
}

// runningApps is the names of the apps with a window on screen (to tell the person what name to give).
func runningApps() []string {
	seen := map[string]bool{}
	pids := map[uint32]bool{}
	var out []string
	for _, w := range topWindows() {
		if w.overlay || shellWindow(w.class) || w.exStyle&wsExToolWindow != 0 || pids[w.pid] {
			continue
		}
		pids[w.pid] = true
		n := appNamePID(w.pid)
		if n != "" && !seen[strings.ToLower(n)] {
			seen[strings.ToLower(n)] = true
			out = append(out, n)
		}
	}
	return out
}

// appWindows are the windows of the app pid on screen, front to back.
func appWindows(pid uint32) []topWin {
	var out []topWin
	for _, w := range topWindows() {
		if w.pid == pid && !w.overlay {
			out = append(out, w)
		}
	}
	return out
}

// mainWindow is the window of the app pid nearest the front that is not a popup of another one (0: none).
func mainWindow(pid uint32) (topWin, bool) {
	l := appWindows(pid)
	for _, w := range l {
		if w.owner == 0 && w.exStyle&wsExToolWindow == 0 {
			return w, true
		}
	}
	if len(l) > 0 {
		return l[0], true
	}
	return topWin{}, false
}

// privateCheck says what the private mode finds now (`harness-link private` without a name): the app's process,
// its windows on screen, and a masked capture saved for the person to look at.
func privateCheck(app string) string {
	pid := appPID(app)
	if pid == 0 {
		return fmt.Sprintf("%q is not running.%s", app, appsHint())
	}
	n := len(appWindows(uint32(pid)))
	msg := fmt.Sprintf("%q: process %d, %d window(s) on screen.", app, pid, n)
	be := newBackend(os.TempDir(), func(string, ...any) {})
	img, err := be.Capture()
	if err != nil {
		return msg + " Capture failed: " + err.Error()
	}
	m, _ := maskToApp(be, img, pid)
	path := filepath.Join(os.TempDir(), "harness-link-private.jpg")
	if f, err := os.Create(path); err == nil {
		_ = jpeg.Encode(f, m, &jpeg.Options{Quality: 60})
		f.Close()
		msg += " What Claude sees: " + path
	}
	return msg
}

// ---- keys for an app in the background ----

var (
	postMu   sync.Mutex
	postPid  int32           // != 0: the keys go to this app only (background), not to the app in front
	postMods map[string]bool // modifiers held during a background combo
)

// postToApp runs f (keys, text) with its keys posted to the app pid only.
func postToApp(pid int32, f func() error) error {
	if _, ok := mainWindow(uint32(pid)); !ok {
		return &opError{"not_found", "this app shows no window: open it (open_app) first"}
	}
	postMu.Lock()
	postPid, postMods = pid, map[string]bool{}
	postMu.Unlock()
	defer func() {
		postMu.Lock()
		postPid, postMods = 0, nil
		postMu.Unlock()
	}()
	return f()
}

// postTarget is the app the keys go to (0 = the system, as a person's keyboard).
func postTarget() int32 {
	postMu.Lock()
	defer postMu.Unlock()
	return postPid
}

const (
	wmKeyDown = 0x0100
	wmKeyUp   = 0x0101
	wmChar    = 0x0102
)

var errStoreBackground = &opError{"unsupported", "this app (a Store app) does not take keys in the background: use " +
	"set_text on its ui_tree (app = its name), or open it in front (open_app) and type without app"}

// bgFocus is the window of the app pid that has its keyboard focus (its thread's focus, kept in the background).
func bgFocus(pid uint32) (uintptr, error) {
	w, ok := mainWindow(pid)
	if !ok {
		return 0, &opError{"not_found", "this app shows no window: open it (open_app) first"}
	}
	if w.content != 0 || w.class == "Windows.UI.Core.CoreWindow" {
		return 0, errStoreBackground
	}
	gi := windows.GUIThreadInfo{}
	gi.Size = uint32(unsafe.Sizeof(gi))
	if windows.GetGUIThreadInfo(w.tid, &gi) == nil && gi.Focus != 0 {
		return uintptr(gi.Focus), nil
	}
	return w.hwnd, nil
}

func post(h uintptr, msg uint32, wp, lp uintptr) error {
	if r, _, err := pPostMessageW.Call(h, uintptr(msg), wp, lp); r == 0 {
		return &opError{"failed", "the app refused the keys: " + err.Error()}
	}
	return nil
}

// keyLParam is the lParam of WM_KEYDOWN / WM_KEYUP: repeat 1, scan code, extended key, previous state and transition.
func keyLParam(vk uint16, down bool) uintptr {
	scan, _, _ := pMapVirtualKeyW.Call(uintptr(vk), 0)
	lp := uintptr(1) | (scan&0xff)<<16
	if winExtended[vk] {
		lp |= 1 << 24
	}
	if !down {
		lp |= 1<<30 | 1<<31
	}
	return lp
}

var bgModifier = map[string]bool{"ctrl": true, "alt": true, "cmd": true, "shift": true}

// bgKey presses or releases one key in the background app.
func bgKey(pid int32, name string, down bool) error {
	if bgModifier[name] {
		postMu.Lock()
		if postMods != nil {
			postMods[name] = down
		}
		postMu.Unlock()
		return nil // a modifier alone is never posted: it only says a combo is wanted
	}
	postMu.Lock()
	var held []string
	for m, on := range postMods {
		if on {
			held = append(held, m)
		}
	}
	postMu.Unlock()
	if len(held) > 0 {
		if !down {
			return nil
		}
		return &opError{"unsupported", "shortcuts (" + strings.Join(held, "+") + "+" + name + ") cannot reach an app in the " +
			"background on Windows: open it in front (open_app), then send the keys without app"}
	}
	h, err := bgFocus(uint32(pid))
	if err != nil {
		return err
	}
	if vk, ok := vkFor(name); ok {
		msg := uint32(wmKeyDown)
		if !down {
			msg = wmKeyUp
		}
		return post(h, msg, uintptr(vk), keyLParam(vk, down))
	}
	r := []rune(name)
	if len(r) != 1 {
		return badRequest("unknown key %q", name)
	}
	if !down {
		return nil
	}
	for _, u := range utf16.Encode(r) {
		if err := post(h, wmChar, uintptr(u), 1); err != nil {
			return err
		}
	}
	return nil
}

// bgText types text in the background app (WM_CHAR, one per UTF-16 unit; Enter and Tab as keys).
func bgText(pid int32, s string) error {
	h, err := bgFocus(uint32(pid))
	if err != nil {
		return err
	}
	for _, r := range s {
		switch r {
		case '\r':
			continue
		case '\n', '\t':
			vk := uint16(0x0D)
			if r == '\t' {
				vk = 0x09
			}
			// the app's own message loop (TranslateMessage) makes the character of the key
			if err := post(h, wmKeyDown, uintptr(vk), keyLParam(vk, true)); err != nil {
				return err
			}
			_ = post(h, wmKeyUp, uintptr(vk), keyLParam(vk, false))
			continue
		}
		for _, u := range utf16.Encode([]rune{r}) {
			if err := post(h, wmChar, uintptr(u), 1); err != nil {
				return err
			}
		}
	}
	return nil
}
