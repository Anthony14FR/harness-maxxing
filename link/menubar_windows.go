//go:build windows

package main

// Background mode on Windows (see menubar.go): an icon in the notification area (next to the clock) with the menu of
// the Mac menu bar app - status, activity, Modules, Restart, Open the log, Quit -, the agent kept running as its child
// without any console window, started at login.
//
// How the console program and the icon live together: harness-link.exe is a console program (it runs in the terminal
// that starts it). `harness-link background on` writes %LOCALAPPDATA%\HarnessLink\Harness Link.exe, a copy of it whose
// PE header says "windowed program" (subsystem 2) and without the pairing trailer, and registers it in
// HKCU\...\Run ("Harness Link") with the argument menubar. Windows opens no console for it, at login or when started.
// It runs the installed agent (harness-link.exe, updated by `harness-link update`) as its child with CREATE_NO_WINDOW
// and HARNESS_LINK_BACKGROUND=1, its live log in %LOCALAPPDATA%\HarnessLink\Harness Link.log. The agent draws the
// "Claude is driving" banner itself (banner_windows.go); the icon tells when Claude is done (a notification).

import (
	"bytes"
	"errors"
	"fmt"
	"image"
	"image/color"
	"image/png"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

const backgroundSupported = true

const (
	menubarLock   = "harness-link-menubar.lock" // one icon at a time
	trayClass     = "HarnessLinkTray"
	trayRunValue  = "Harness Link" // the HKCU Run value (not "HarnessLink": older versions' entry, removed at each start)
	trayCallback  = wmApp + 1
	trayTimerTick = 1
	trayTimerAnim = 2
	createNoWin   = 0x08000000 // CREATE_NO_WINDOW
	detachedProc  = 0x00000008 // DETACHED_PROCESS
	newProcGroup  = 0x00000200 // CREATE_NEW_PROCESS_GROUP
)

const backgroundOnText = `Background mode on: Harness Link runs without a terminal window, starts when you sign in to Windows and
shows an icon in the notification area, next to the clock (Restart, Log, Modules, Quit). You can close this window.
If Harness Link still runs in another terminal window, stop it (Ctrl+C): the icon's agent takes over within seconds.
`

// --- install / remove ---

func trayDir() (string, error) {
	base := os.Getenv("LOCALAPPDATA")
	if base == "" {
		return "", errors.New("LOCALAPPDATA is not set")
	}
	return filepath.Join(base, "HarnessLink"), nil
}

func trayExePath() (string, error) {
	d, err := trayDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(d, trayExeName), nil
}

// menubarLogPath is where the icon writes the agent's live log (the lines a terminal would show).
func menubarLogPath() string {
	d, err := trayDir()
	if err != nil {
		return filepath.Join(os.TempDir(), "Harness Link.log")
	}
	return filepath.Join(d, "Harness Link.log")
}

// writeTrayExe writes the windowed copy of this program (no pairing trailer), through a temporary file.
func writeTrayExe(src, dst string) error {
	b, err := os.ReadFile(src)
	if err != nil {
		return err
	}
	b = stripTrailer(b)
	if err := peSetSubsystem(b, 2); err != nil {
		return err
	}
	if old, err := os.ReadFile(dst); err == nil && bytes.Equal(old, b) {
		return nil // the same: left as it is
	}
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	tmp := dst + ".new"
	if err := os.WriteFile(tmp, b, 0o755); err != nil {
		return err
	}
	_ = os.Remove(dst + ".old")
	if _, err := os.Stat(dst); err == nil {
		if err := os.Rename(dst, dst+".old"); err != nil { // a running program can be renamed, not replaced
			_ = os.Remove(tmp)
			return err
		}
	}
	if err := os.Rename(tmp, dst); err != nil {
		_ = os.Rename(dst+".old", dst)
		return err
	}
	_ = os.Remove(dst + ".old") // fails while the old icon still runs: removed next time
	return nil
}

func trayRunCommand(exe string) string { return `"` + exe + `" ` + menubarArg }

// installBackground installs the agent, writes the icon program and its login entry, and starts it.
func installBackground() error {
	if err := ensureInstalled(); err != nil { // the agent the icon runs: %LOCALAPPDATA%\HarnessLink\harness-link.exe
		return fmt.Errorf("install: %w", err)
	}
	self, err := selfPath()
	if err != nil {
		return err
	}
	exe, err := trayExePath()
	if err != nil {
		return err
	}
	stopTray() // an older icon: replaced
	if err := writeTrayExe(self, exe); err != nil {
		return err
	}
	k, _, err := registry.CreateKey(registry.CURRENT_USER, runKey, registry.SET_VALUE)
	if err != nil {
		return err
	}
	err = k.SetStringValue(trayRunValue, trayRunCommand(exe))
	k.Close()
	if err != nil {
		return err
	}
	return startTray(exe)
}

// startTray starts the icon program, detached from this console.
func startTray(exe string) error {
	cmd := exec.Command(exe, menubarArg)
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: detachedProc | newProcGroup}
	if err := cmd.Start(); err != nil {
		return err
	}
	return cmd.Process.Release()
}

// stopTray asks a running icon to quit (it stops its agent) and waits for its lock.
func stopTray() {
	cls := windows.StringToUTF16Ptr(trayClass)
	for i := 0; i < 5; i++ {
		h, _, _ := pFindWindowW.Call(uintptr(unsafe.Pointer(cls)), 0)
		if h == 0 {
			break
		}
		pPostMessageW.Call(h, wmClose, 0, 0)
		time.Sleep(200 * time.Millisecond)
	}
	dir, err := configDir()
	if err != nil {
		return
	}
	for i := 0; i < 60; i++ {
		unlock, err := lockInstance(filepath.Join(dir, menubarLock))
		if err == nil {
			unlock()
			return
		}
		time.Sleep(100 * time.Millisecond)
	}
}

func trayRunning() bool {
	h, _, _ := pFindWindowW.Call(uintptr(unsafe.Pointer(windows.StringToUTF16Ptr(trayClass))), 0)
	return h != 0
}

// removeBackground stops the icon and removes its login entry; with app, the icon program too (uninstall).
func removeBackground(app bool) error {
	stopTray()
	var errs []error
	if k, err := registry.OpenKey(registry.CURRENT_USER, runKey, registry.SET_VALUE); err == nil {
		if err := k.DeleteValue(trayRunValue); err != nil && !errors.Is(err, registry.ErrNotExist) {
			errs = append(errs, err)
		}
		k.Close()
	}
	if exe, err := trayExePath(); err == nil && app {
		errs = append(errs, removeFile(exe))
		_ = os.Remove(exe + ".old")
	}
	return errors.Join(errs...)
}

func trayRegistered() (string, bool) {
	k, err := registry.OpenKey(registry.CURRENT_USER, runKey, registry.QUERY_VALUE)
	if err != nil {
		return "", false
	}
	defer k.Close()
	v, _, err := k.GetStringValue(trayRunValue)
	return v, err == nil
}

func backgroundStatus() string {
	v, ok := trayRegistered()
	if !ok {
		return "Background mode: off (harness-link background on to turn it on)\n"
	}
	state := "not running"
	if trayRunning() {
		state = "running"
	}
	return "Background mode: on (notification area icon " + state + ")\nstarts at sign-in: " + v + "\nlog: " +
		menubarLogPath() + "\n"
}

// --- first start of the downloaded program (a double-click in Explorer) ---

func init() { consoleFirstRun = winFirstRun }

// winFirstRun: the program downloaded from Harness (it carries the pairing code) opened by a double-click, the
// background mode not on yet: it offers it, as the Mac app does by itself. Yes: the program is installed, the icon
// started (its agent pairs with the code), and this window waits for the connection. No: the usual terminal run.
func winFirstRun() (int, bool) {
	if len(os.Args) > 1 || os.Getenv(backgroundEnv) == "1" || !stdinIsTerminal() || !ownConsole() {
		return 0, false
	}
	if _, on := trayRegistered(); on {
		return 0, false
	}
	exe, err := os.Executable()
	if err != nil {
		return 0, false
	}
	tr, err := readTrailer(exe)
	if err != nil || tr == nil {
		return 0, false
	}
	dir, err := configDir()
	if err != nil {
		return 0, false
	}
	if c := findPairing(loadPairings(dir), tr.Server); c != nil && c.PairedCode == tr.Code {
		return 0, false // already paired with this download
	}
	if !askYesDefault("Harness Link can run in the background: no window, an icon next to the clock, started when you " +
		"sign in to Windows. Run it in the background?") {
		return 0, false
	}
	if err := installBackground(); err != nil {
		cliOutput("Cannot turn background mode on (" + err.Error() + "): running in this window instead.\r\n\r\n")
		return 0, false
	}
	cliOutput("Pairing with " + clean(hostOf(tr.Server)) + "...\r\n")
	online := filepath.Join(dir, onlineName)
	for i := 0; i < 40; i++ {
		if _, err := os.Stat(online); err == nil {
			cliOutput("Connected: Harness Maxxing can use this computer. Harness Link runs in the background " +
				"(icon next to the clock); you can close this window and delete the downloaded file.\r\n")
			return 0, true
		}
		time.Sleep(500 * time.Millisecond)
	}
	cliOutput("Not connected yet: open the menu of the Harness Link icon next to the clock (Open the log) to see why.\r\n")
	return 1, true
}

// ownConsole: this program opened its console window itself (a double-click), nobody else uses it.
func ownConsole() bool {
	proc := windows.NewLazySystemDLL("kernel32.dll").NewProc("GetConsoleProcessList")
	var ids [4]uint32
	n, _, _ := proc.Call(uintptr(unsafe.Pointer(&ids[0])), uintptr(len(ids)))
	return n == 1
}

// askYesDefault prints a [Y/n] question; Enter = yes.
func askYesDefault(q string) bool {
	cliOutput(q + " [Y/n] ")
	var b [64]byte
	n, _ := os.Stdin.Read(b[:])
	a := strings.ToLower(strings.TrimSpace(string(b[:n])))
	return a == "" || a == "y" || a == "yes" || a == "o" || a == "oui"
}

// firstRun: nothing on Windows (the icon program never carries a pairing code: winFirstRun does that part).
func firstRun() (int, bool) { return 0, false }

// --- the agent, kept running by the icon ---

type keeper struct {
	mu       sync.Mutex
	cmd      *exec.Cmd
	running  atomic.Bool
	lastCode atomic.Int32 // exit code of the last run (2 not paired, 3 removed)
	quitting atomic.Bool
	kick     chan struct{} // restart now
}

// agentPath is the installed copy (updated by `harness-link update`), else this program.
func agentPath() string {
	if p, err := installPath(); err == nil {
		if _, err := os.Stat(p); err == nil {
			return p
		}
	}
	p, _ := selfPath()
	return p
}

func (k *keeper) loop() {
	fails := 0
	for !k.quitting.Load() {
		start := time.Now()
		code := k.runOnce()
		if k.quitting.Load() {
			return
		}
		k.lastCode.Store(int32(code))
		if time.Since(start) > 30*time.Second {
			fails = 0
		}
		fails++
		wait := time.Duration(1<<min(fails, 4)) * time.Second // 2, 4, 8, 16 s
		if code == 2 || code == 3 {                           // not paired / removed: wait for a new pairing
			wait = time.Minute
		}
		if code == exitAlreadyRunning { // an agent in a terminal holds the lock: try again shortly
			wait = 3 * time.Second
		}
		select {
		case <-k.kick:
			fails = 0
		case <-time.After(wait):
		}
	}
}

func (k *keeper) runOnce() int {
	logPath := menubarLogPath()
	_ = os.MkdirAll(filepath.Dir(logPath), 0o755)
	if fi, err := os.Stat(logPath); err == nil && fi.Size() > 1<<20 {
		_ = os.Remove(logPath + ".old")
		_ = os.Rename(logPath, logPath+".old")
	}
	f, err := os.OpenFile(logPath, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		f = nil
	}
	cmd := exec.Command(agentPath())
	cmd.Env = append(os.Environ(), backgroundEnv+"=1", "HARNESS_LINK_NO_LOGO=1", "NO_COLOR=1")
	// no console window; its own (hidden) console and process group, so that it can be asked to stop with Ctrl+Break
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: createNoWin | newProcGroup}
	if f != nil {
		cmd.Stdout, cmd.Stderr = f, f
		fmt.Fprintf(f, "\r\n--- %s: started by the notification area icon ---\r\n", time.Now().Format("2006-01-02 15:04:05"))
		defer f.Close()
	}
	k.mu.Lock()
	err = cmd.Start()
	if err == nil {
		k.cmd = cmd
	}
	k.mu.Unlock()
	if err != nil {
		if f != nil {
			fmt.Fprintf(f, "cannot start %s: %v\r\n", cmd.Path, err)
		}
		return 1
	}
	k.running.Store(true)
	err = cmd.Wait()
	k.running.Store(false)
	k.mu.Lock()
	k.cmd = nil
	k.mu.Unlock()
	if err == nil {
		return 0
	}
	var ee *exec.ExitError
	if errors.As(err, &ee) {
		return ee.ExitCode()
	}
	return 1
}

var (
	pAttachConsole           = kernel32.NewProc("AttachConsole")
	pFreeConsole             = kernel32.NewProc("FreeConsole")
	pSetConsoleCtrlHandler   = kernel32.NewProc("SetConsoleCtrlHandler")
	pGenerateConsoleCtrlEvnt = kernel32.NewProc("GenerateConsoleCtrlEvent")
	consoleMu                sync.Mutex
)

// stop asks the agent to stop (Ctrl+Break on its hidden console: it says goodbye to the server) and kills it after 5 s.
func (k *keeper) stop() {
	k.mu.Lock()
	cmd := k.cmd
	k.mu.Unlock()
	if cmd == nil || cmd.Process == nil {
		return
	}
	consoleMu.Lock()
	pFreeConsole.Call()
	asked := false
	if r, _, _ := pAttachConsole.Call(uintptr(cmd.Process.Pid)); r != 0 {
		pSetConsoleCtrlHandler.Call(0, 1)                                    // this process ignores the event it sends
		r, _, _ = pGenerateConsoleCtrlEvnt.Call(1, uintptr(cmd.Process.Pid)) // CTRL_BREAK_EVENT to its process group
		asked = r != 0
		time.Sleep(50 * time.Millisecond)
		pFreeConsole.Call()
		pSetConsoleCtrlHandler.Call(0, 0)
	}
	consoleMu.Unlock()
	for i := 0; asked && i < 50 && k.running.Load(); i++ {
		time.Sleep(100 * time.Millisecond)
	}
	if k.running.Load() {
		_ = cmd.Process.Kill()
	}
}

// --- the notification area icon ---

type notifyIconData struct {
	Size        uint32
	Wnd         uintptr
	ID          uint32
	Flags       uint32
	CallbackMsg uint32
	Icon        uintptr
	Tip         [128]uint16
	State       uint32
	StateMask   uint32
	Info        [256]uint16
	Version     uint32
	InfoTitle   [64]uint16
	InfoFlags   uint32
	GUID        windows.GUID
	BalloonIcon uintptr
}

const (
	nimAdd     = 0
	nimModify  = 1
	nimDelete  = 2
	nifMessage = 1
	nifIcon    = 2
	nifTip     = 4
	nifInfo    = 0x10
)

var (
	tyKeeper   = &keeper{kick: make(chan struct{}, 1)}
	tyDir      string
	tyWnd      uintptr
	tyIcon     uintptr // the HICON shown
	tyIconKey  string  // what it shows (state, frame, theme)
	tyState    iconState
	tyAnim     bool
	tyStatus   string
	tyVer      string
	tyPriv     string
	tyLines    []string
	tyCustom   image.Image // menubar-icon.png of the config folder: the idle image when present
	tyMenuOpen bool
	tySeenErr  string
	tyModActs  []menuEntry
	tyDoneAt   time.Time // DoneAt of the last notification sent
	tyBlink    time.Time
	tyTaskbar  uintptr // the "TaskbarCreated" message: the icon is added again after Explorer restarts
	tyProc     = windows.NewCallback(trayWndProc)
)

func trayNID() notifyIconData {
	n := notifyIconData{Wnd: tyWnd, ID: 1}
	n.Size = uint32(unsafe.Sizeof(n))
	return n
}

func copyUTF16(dst []uint16, s string) {
	u := windows.StringToUTF16(s)
	if len(u) > len(dst) {
		u = append(u[:len(dst)-1], 0)
	}
	copy(dst, u)
}

func trayAdd() {
	n := trayNID()
	n.Flags = nifMessage | nifIcon | nifTip
	n.CallbackMsg = trayCallback
	n.Icon = tyIcon
	copyUTF16(n.Tip[:], "Harness Link")
	pShellNotifyIconW.Call(nimAdd, uintptr(unsafe.Pointer(&n)))
}

func trayNotify(title, text string) {
	n := trayNID()
	n.Flags = nifInfo
	copyUTF16(n.InfoTitle[:], title)
	copyUTF16(n.Info[:], text)
	n.InfoFlags = 1 // NIIF_INFO
	pShellNotifyIconW.Call(nimModify, uintptr(unsafe.Pointer(&n)))
}

// lightTaskbar: Windows draws the taskbar light (the icon is then black, else white).
func lightTaskbar() bool {
	k, err := registry.OpenKey(registry.CURRENT_USER, `Software\Microsoft\Windows\CurrentVersion\Themes\Personalize`, registry.QUERY_VALUE)
	if err != nil {
		return false
	}
	defer k.Close()
	v, _, err := k.GetIntegerValue("SystemUsesLightTheme")
	return err == nil && v == 1
}

// hiconFrom makes an icon of a picture (32-bit with alpha).
func hiconFrom(img *image.NRGBA) uintptr {
	w, h := img.Rect.Dx(), img.Rect.Dy()
	d, ok := newDIB(w, h)
	if !ok {
		return 0
	}
	for y := 0; y < h; y++ {
		for x := 0; x < w; x++ {
			c := img.NRGBAAt(x, y)
			i := (y*w + x) * 4
			d.pix[i], d.pix[i+1], d.pix[i+2], d.pix[i+3] = c.B, c.G, c.R, c.A
		}
	}
	pSelectObject.Call(d.dc, d.old) // the bitmap out of the DC before CreateIconIndirect
	mask, _, _ := pCreateBitmap.Call(uintptr(w), uintptr(h), 1, 1, 0)
	info := struct {
		FIcon int32
		X, Y  uint32
		Mask  uintptr
		Color uintptr
	}{FIcon: 1, Mask: mask, Color: d.bmp}
	hi, _, _ := pCreateIconIndirect.Call(uintptr(unsafe.Pointer(&info)))
	pDeleteObject.Call(mask)
	pDeleteObject.Call(d.bmp)
	pDeleteDC.Call(d.dc)
	return hi
}

// traySetIcon shows frame t of a state (or the custom idle image) when it differs from the one shown.
func traySetIcon(s iconState, t int, custom bool) {
	light := lightTaskbar()
	key := fmt.Sprint(s, t, custom, light)
	if key == tyIconKey && tyIcon != 0 {
		return
	}
	size, _, _ := pGetSystemMetrics.Call(49) // SM_CXSMICON
	if int(size) <= 0 {
		size = 16
	}
	c := color.NRGBA{255, 255, 255, 255}
	if light {
		c = color.NRGBA{0, 0, 0, 255}
	}
	var img *image.NRGBA
	if custom && tyCustom != nil {
		img = trayTemplate(tyCustom, int(size), c)
	} else {
		img = trayIconImage(s, t, int(size), c)
	}
	hi := hiconFrom(img)
	if hi == 0 {
		return
	}
	n := trayNID()
	n.Flags = nifIcon
	n.Icon = hi
	pShellNotifyIconW.Call(nimModify, uintptr(unsafe.Pointer(&n)))
	if tyIcon != 0 {
		pDestroyIcon.Call(tyIcon)
	}
	tyIcon, tyIconKey = hi, key
}

// runMenubar is the icon program: the icon, its menu, the agent kept running. Returns when Quit is chosen.
func runMenubar() int {
	runtime.LockOSThread()
	pFreeConsole.Call() // started from a terminal by hand: it does not keep that window
	dir, err := configDir()
	if err != nil {
		return 1
	}
	_ = ensureDir(dir)
	unlock, err := lockInstance(filepath.Join(dir, menubarLock))
	if err != nil {
		return 0 // already running: nothing to do
	}
	defer unlock()
	setDPIAware()
	tyDir = dir
	if b, err := os.ReadFile(filepath.Join(dir, "menubar-icon.png")); err == nil && len(b) > 0 {
		if img, err := png.Decode(bytes.NewReader(b)); err == nil {
			tyCustom = img
		}
	}
	tyTaskbar, _, _ = pRegisterWindowMessageW.Call(uintptr(unsafe.Pointer(windows.StringToUTF16Ptr("TaskbarCreated"))))
	if err := registerClass(trayClass, tyProc); err != nil {
		return 1
	}
	tyWnd = createWindow(0, trayClass, "Harness Link", 0, 0, 0, 0, 0, 0) // never shown
	if tyWnd == 0 {
		return 1
	}
	traySetIcon(iconOffline, 0, false)
	trayAdd()
	go tyKeeper.loop()
	pSetTimer.Call(tyWnd, trayTimerTick, 1000, 0)
	trayRefresh()
	var m winMsg
	for {
		r, _, _ := pGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) <= 0 {
			break
		}
		pTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
		pDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
	}
	trayQuit()
	return 0
}

func trayQuit() {
	tyKeeper.quitting.Store(true)
	tyKeeper.stop()
	n := trayNID()
	pShellNotifyIconW.Call(nimDelete, uintptr(unsafe.Pointer(&n)))
}

func trayWndProc(hwnd, msg, wp, lp uintptr) uintptr {
	switch {
	case msg == trayCallback:
		switch lp & 0xffff {
		case 0x0202, 0x0205, 0x007b: // WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU
			trayMenu()
		}
		return 0
	case msg == wmTimer:
		if wp == trayTimerAnim {
			trayFrame()
		} else {
			trayRefresh()
		}
		return 0
	case msg == wmClose: // `background off`, `background on` (replaced), uninstall, sign-out
		trayQuit()
		pDestroyWindow.Call(hwnd)
		return 0
	case msg == wmDestroy:
		pPostQuitMessage.Call(0)
		return 0
	case tyTaskbar != 0 && msg == tyTaskbar:
		trayAdd()
		return 0
	}
	r, _, _ := pDefWindowProcW.Call(hwnd, msg, wp, lp)
	return r
}

// trayFrame draws the current frame of an animated state (8 per second, from the wall clock).
func trayFrame() {
	if tyAnim {
		traySetIcon(tyState, int(time.Now().UnixMilli()/125), false)
	}
}

func trayAnimate(on bool) {
	switch {
	case on && !tyAnim:
		pSetTimer.Call(tyWnd, trayTimerAnim, 125, 0)
	case !on && tyAnim:
		pKillTimer.Call(tyWnd, trayTimerAnim)
	}
	tyAnim = on
}

// trayStill shows a state that does not animate: idle (custom icon, or the character blinking every 5 s) or offline.
func trayStill(s iconState) {
	switch {
	case s != iconIdle:
		traySetIcon(s, 0, false)
	case tyCustom != nil:
		traySetIcon(s, 0, true)
	case time.Since(tyBlink) < 5*time.Second:
		traySetIcon(iconIdle, 1, false) // eyes open
	default:
		tyBlink = time.Now()
		traySetIcon(iconIdle, 0, false) // eyes closed, opened again at the next tick (1 s)
	}
}

// trayRefresh updates the status lines, the icon and the tooltip (as mbRefresh of the Mac), and tells when Claude is
// done.
func trayRefresh() {
	server, ver := "", version
	if b, err := os.ReadFile(filepath.Join(tyDir, onlineName)); err == nil && tyKeeper.running.Load() {
		lines := strings.Split(strings.TrimSpace(string(b)), "\n")
		server = strings.TrimSpace(lines[0])
		if len(lines) > 1 && strings.TrimSpace(lines[1]) != "" {
			ver = strings.TrimSpace(lines[1])
		}
	}
	switch {
	case server != "":
		tyStatus = trw("Connected to ", "Connecté à ") + hostOf(server)
	case tyKeeper.running.Load():
		tyStatus = trw("Connecting...", "Connexion...")
	case tyKeeper.lastCode.Load() == 2 || tyKeeper.lastCode.Load() == 3:
		tyStatus = trw("Not paired: add this computer in Harness", "Non appairé : ajoute cet ordinateur dans Harness")
	default:
		tyStatus = trw("Stopped, restarting...", "Arrêté, relance...")
	}
	tyVer = "Harness Link " + ver
	tyPriv, _ = loadPrivate(tyDir)
	acts := listActivities(tyDir)
	errLabel := ""
	if l, ok := lastError(tyDir); ok {
		errLabel = errText(l)
	}
	state, act := pickState(server != "", tyPriv != "", acts, errLabel)
	shownErr := errLabel
	if shownErr == "" && tyMenuOpen {
		shownErr = tySeenErr
	}
	tyLines = menuLines(act, shownErr, acts, trw)
	for i, l := range tyLines { // the menu says "PC", not "Mac"
		tyLines[i] = strings.NewReplacer("this Mac", "this PC", "ce Mac", "ce PC", "the Mac", "the PC", "Mac maintenu",
			"PC maintenu").Replace(l)
	}
	tyState = state
	trayAnimate(iconAnimated(state))
	if tyAnim {
		trayFrame()
	} else {
		trayStill(state)
	}
	n := trayNID()
	n.Flags = nifTip
	copyUTF16(n.Tip[:], "Harness Link - "+tyStatus)
	pShellNotifyIconW.Call(nimModify, uintptr(unsafe.Pointer(&n)))
	// Claude is done: one notification
	b, ok := readPilotBanner(tyDir)
	alive := ok && pidAlive(b.PID) && tyKeeper.running.Load()
	if bannerNotify(b, alive, tyDoneAt, time.Now()) {
		tyDoneAt = b.DoneAt
		trayNotify("Harness Link", trw("Harness is done on this PC", "Harness a fini sur ce PC"))
	}
}

// errText is the label of a failed job ("?" when it had none).
func errText(label string) string {
	if label == "" {
		return "?"
	}
	return label
}

const (
	mfString    = 0x0
	mfGrayed    = 0x1
	mfPopup     = 0x10
	mfSeparator = 0x800
	cmdRestart  = 2
	cmdLog      = 3
	cmdQuit     = 4
	cmdModule   = 1000
)

func appendMenu(m uintptr, flags, id uintptr, text string) {
	var p uintptr
	if text != "" {
		p = uintptr(unsafe.Pointer(windows.StringToUTF16Ptr(strings.ReplaceAll(text, "&", "&&"))))
	}
	pAppendMenuW.Call(m, flags, id, p)
}

// trayMenu shows the menu at the pointer and runs the chosen item. Opening it acknowledges the failed job (as on the
// Mac), whose line stays listed while the menu is open.
func trayMenu() {
	tyMenuOpen = true
	if l, ok := lastError(tyDir); ok {
		tySeenErr = errText(l)
		_ = clearError(tyDir)
	}
	trayRefresh()
	tyModActs = moduleMenu(installedModules(tyDir), availableModules(tyDir), runtime.GOOS+"/"+runtime.GOARCH, trw)
	m, _, _ := pCreatePopupMenu.Call()
	appendMenu(m, mfGrayed, 0, tyVer)
	appendMenu(m, mfGrayed, 0, tyStatus)
	for _, l := range tyLines {
		appendMenu(m, mfGrayed, 0, l)
	}
	if tyPriv != "" {
		appendMenu(m, mfGrayed, 0, trw("Private mode: ", "Mode privé : ")+tyPriv)
	}
	appendMenu(m, mfSeparator, 0, "")
	sub, _, _ := pCreatePopupMenu.Call()
	for i, e := range tyModActs {
		if e.Action == "" {
			appendMenu(sub, mfGrayed, 0, e.Label)
			continue
		}
		inner, _, _ := pCreatePopupMenu.Call()
		appendMenu(inner, mfString, uintptr(cmdModule+i), e.ActionLabel)
		appendMenu(sub, mfPopup, inner, e.Label)
	}
	appendMenu(m, mfPopup, sub, trw("Modules", "Modules"))
	appendMenu(m, mfString, cmdRestart, trw("Restart", "Redémarrer"))
	appendMenu(m, mfString, cmdLog, trw("Open the log", "Ouvrir le journal"))
	appendMenu(m, mfSeparator, 0, "")
	appendMenu(m, mfString, cmdQuit, trw("Quit Harness Link", "Quitter Harness Link"))
	var p struct{ X, Y int32 }
	pGetCursorPos.Call(uintptr(unsafe.Pointer(&p)))
	pSetForegroundWindow.Call(tyWnd)                                                                    // else the menu does not close when clicking elsewhere
	cmd, _, _ := pTrackPopupMenu.Call(m, 0x0100|0x0002|0x0020, uintptr(p.X), uintptr(p.Y), 0, tyWnd, 0) // RETURNCMD, RIGHTBUTTON, BOTTOMALIGN
	pPostMessageW.Call(tyWnd, wmNull, 0, 0)
	pDestroyMenu.Call(m) // and its submenus
	tyMenuOpen, tySeenErr = false, ""
	switch {
	case cmd == cmdRestart:
		go func() {
			tyKeeper.stop() // the keeper's loop starts it again at once
			select {
			case tyKeeper.kick <- struct{}{}:
			default:
			}
		}()
	case cmd == cmdLog:
		_ = exec.Command("notepad.exe", menubarLogPath()).Start()
	case cmd == cmdQuit:
		trayQuit()
		os.Exit(0)
	case cmd >= cmdModule && int(cmd-cmdModule) < len(tyModActs):
		trayModuleAction(int(cmd - cmdModule))
	}
	trayRefresh()
}

// trayModuleAction asks for confirmation, then writes the request the agent carries out (modreq.go).
func trayModuleAction(i int) {
	e := tyModActs[i]
	name, size, desc := e.ID, "", ""
	for _, m := range availableModules(tyDir) {
		if m.ID == e.ID {
			if m.Name != "" {
				name = m.Name
			}
			size, desc = sizeLabel(m.SizeMB, trw), m.Description
		}
	}
	var title, info string
	if e.Action == requestRemove {
		title = trw("Uninstall "+name+"?", "Désinstaller "+name+" ?")
		info = trw("Harness will no longer be able to use it on this PC.", "Harness ne pourra plus l'utiliser sur ce PC.")
		if size != "" {
			info = trw("Frees about "+size+". ", "Libère environ "+size+". ") + info
		}
	} else {
		title = trw("Install "+name+"?", "Installer "+name+" ?")
		info = desc
		if size != "" {
			if info != "" {
				info += "\n"
			}
			info += trw("Download of about "+size+".", "Téléchargement d'environ "+size+".")
		}
	}
	text := title
	if info != "" {
		text += "\n\n" + info
	}
	const mbOKCancel, mbQuestion, mbSetForeground = 0x1, 0x20, 0x10000
	r, _, _ := pMessageBoxW.Call(tyWnd, uintptr(unsafe.Pointer(windows.StringToUTF16Ptr(text))),
		uintptr(unsafe.Pointer(windows.StringToUTF16Ptr("Harness Link"))), mbOKCancel|mbQuestion|mbSetForeground)
	if r != 1 { // IDOK
		return
	}
	if err := writeModuleRequest(tyDir, e.Action, e.ID, time.Now()); err != nil {
		_ = markError(tyDir, "Module "+e.ID)
	}
}
