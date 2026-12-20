//go:build linux

package main

// Background mode on Linux (menubar.go): `harness-link background on` writes an XDG autostart entry
// (~/.config/autostart/harness-link-background.desktop) that starts `harness-link menubar` at login, and starts it
// now. That process keeps the agent running as its child, without a terminal (keeper_unix.go, live log in
// ~/.local/state/harness-link/harness-link.log), and shows a tray icon with the Mac's menu (status, Modules,
// Restart, Open the log, Quit) when the desktop has a StatusNotifierWatcher (tray_linux.go); without one (GNOME
// without the AppIndicator extension, a bare window manager) it runs headless, the same minus the icon, and says so.
// The "Claude is driving" banner is drawn by the agent itself (banner_linux.go), with or without this.

import (
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const backgroundSupported = true

const menubarLock = "harness-link-menubar.lock" // one background app at a time

const backgroundStateName = "background.json" // pid and tray state of the running background app

const backgroundOnText = `Background mode on: Harness Link runs without a terminal and starts at login. Its icon (status,
Modules, Restart, Open the log, Quit) shows in the tray of desktops that have one (KDE, XFCE, Cinnamon, MATE, GNOME
with the AppIndicator extension); without a tray it runs all the same, headless: harness-link background tells which.
You can close this terminal window. If Harness Link still runs in another terminal, stop it (Ctrl+C): the background
app takes over within seconds.
`

// firstRun: the downloaded app exists on the Mac only (firstrun_darwin.go); Linux pairs with the command of
// Settings > Devices.
func firstRun() (int, bool) { return 0, false }

var (
	trFRonce sync.Once
	trFR     bool
)

// tr picks the French text when the session's language is French.
func tr(en, fr string) string {
	trFRonce.Do(func() {
		for _, k := range []string{"LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"} {
			if v := os.Getenv(k); v != "" {
				trFR = strings.HasPrefix(strings.ToLower(v), "fr")
				return
			}
		}
	})
	if trFR {
		return fr
	}
	return en
}

func xdgDir(env, home string) string {
	if v := os.Getenv(env); v != "" && filepath.IsAbs(v) {
		return v
	}
	h, _ := os.UserHomeDir()
	return filepath.Join(h, home)
}

// menubarLogPath is where the background app writes the agent's live log (the lines a terminal would show).
func menubarLogPath() string {
	return filepath.Join(xdgDir("XDG_STATE_HOME", ".local/state"), "harness-link", "harness-link.log")
}

// backgroundDesktop is the autostart entry (not harness-link.desktop: older versions' entry, removed at every start).
func backgroundDesktop() string {
	return filepath.Join(xdgDir("XDG_CONFIG_HOME", ".config"), "autostart", "harness-link-background.desktop")
}

// backgroundEntry is the autostart file that starts exe in background mode.
func backgroundEntry(exe string) string {
	q := strings.NewReplacer(`\`, `\\`, `"`, `\"`, "`", "\\`", "$", `\$`).Replace(exe)
	return "[Desktop Entry]\nType=Application\nName=Harness Link\nComment=Lets Harness use this computer (Harness Maxxing)\n" +
		"Exec=\"" + q + "\" " + menubarArg + "\nTerminal=false\nNoDisplay=true\nX-GNOME-Autostart-enabled=true\n"
}

// installBackground installs the program, writes the autostart entry and starts the background app now (stopping one
// already running, so the new version takes over).
func installBackground() error {
	if err := ensureInstalled(); err != nil {
		return fmt.Errorf("install: %w", err)
	}
	exe := agentPath()
	p := backgroundDesktop()
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		return err
	}
	if err := writeFileAtomic(p, []byte(backgroundEntry(exe)), 0o644); err != nil {
		return err
	}
	stopBackgroundApp()
	cmd := exec.Command(exe, menubarArg)
	cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	if h, err := os.UserHomeDir(); err == nil {
		cmd.Dir = h
	}
	if err := cmd.Start(); err != nil {
		return err
	}
	go cmd.Wait()
	return nil
}

// bgState is background.json: the running background app.
type bgState struct {
	PID  int  `json:"pid"`
	Tray bool `json:"tray"` // its icon is in a tray (false: headless)
}

func readBgState(dir string) (bgState, bool) {
	var s bgState
	b, err := os.ReadFile(filepath.Join(dir, backgroundStateName))
	if err != nil || json.Unmarshal(b, &s) != nil || s.PID <= 0 || !isBackgroundApp(s.PID) {
		return bgState{}, false
	}
	return s, true
}

// isBackgroundApp tells whether pid is a `harness-link menubar` process (never another program that reused the pid).
func isBackgroundApp(pid int) bool {
	b, err := os.ReadFile("/proc/" + strconv.Itoa(pid) + "/cmdline")
	if err != nil {
		return false
	}
	args := strings.Split(strings.TrimRight(string(b), "\x00"), "\x00")
	return len(args) == 2 && args[1] == menubarArg && strings.Contains(filepath.Base(args[0]), "harness-link")
}

// stopBackgroundApp stops the running background app (it stops its agent) and waits for its lock.
func stopBackgroundApp() {
	dir, err := configDir()
	if err != nil {
		return
	}
	if s, ok := readBgState(dir); ok {
		_ = syscall.Kill(s.PID, syscall.SIGTERM)
	}
	for i := 0; i < 80; i++ {
		unlock, err := lockInstance(filepath.Join(dir, menubarLock))
		if err == nil {
			unlock()
			return
		}
		time.Sleep(100 * time.Millisecond)
	}
}

// removeBackground stops the background app and removes its autostart entry (app: nothing else to remove here).
func removeBackground(bool) error {
	stopBackgroundApp()
	return removeFile(backgroundDesktop())
}

func backgroundStatus() string {
	if !fileExists(backgroundDesktop()) {
		return "Background mode: off (harness-link background on to turn it on)\n"
	}
	state := "not running"
	if dir, err := configDir(); err == nil {
		if s, ok := readBgState(dir); ok {
			state = "running, icon in the tray"
			if !s.Tray {
				state = "running headless (this desktop has no tray: org.kde.StatusNotifierWatcher; on GNOME, the AppIndicator extension adds one)"
			}
		}
	}
	return "Background mode: on (" + state + ")\nautostart: " + backgroundDesktop() + "\nlog: " + menubarLogPath() + "\n"
}

func fileExists(p string) bool {
	_, err := os.Stat(p)
	return err == nil
}

// stopOrphanAgents stops agents of an earlier background app that died without them (their parent is not a
// background app any more) and that hold the agent lock. Agents run from a terminal are left alone.
func stopOrphanAgents() {
	ents, err := os.ReadDir("/proc")
	if err != nil {
		return
	}
	me := os.Getpid()
	for _, e := range ents {
		pid, err := strconv.Atoi(e.Name())
		if err != nil || pid == me {
			continue
		}
		env, err := os.ReadFile("/proc/" + e.Name() + "/environ")
		if err != nil || !strings.Contains("\x00"+string(env), "\x00"+backgroundEnv+"=1\x00") {
			continue
		}
		if comm, _ := procName(int32(pid)); !strings.HasPrefix(comm, "harness-link") {
			continue
		}
		if pp := parentPID(pid); pp > 0 && pp != me && isBackgroundApp(pp) {
			continue // the agent of a running background app
		}
		_ = syscall.Kill(pid, syscall.SIGTERM)
	}
}

func parentPID(pid int) int {
	b, err := os.ReadFile("/proc/" + strconv.Itoa(pid) + "/stat")
	if err != nil {
		return 0
	}
	s := string(b)
	i := strings.LastIndexByte(s, ')')
	if i < 0 {
		return 0
	}
	f := strings.Fields(s[i+1:])
	if len(f) < 2 {
		return 0
	}
	n, _ := strconv.Atoi(f[1])
	return n
}

// --- the background app ---

var (
	mbKeeper   = &keeper{kick: make(chan struct{}, 1)}
	mbDir      string
	mbTray     *tray
	mbMu       sync.Mutex
	mbSeenErr  string
	mbMenuOpen time.Time
	mbLastBlnk time.Time
	mbCustom   []trayPixmap
)

// runMenubar is the background app: the agent kept running, the tray icon when there is a tray. Returns on Quit or
// SIGTERM.
func runMenubar() int {
	dir, err := configDir()
	if err != nil {
		return 1
	}
	_ = ensureDir(dir)
	unlock, err := lockInstance(filepath.Join(dir, menubarLock))
	if err != nil {
		return 0 // already running
	}
	defer unlock()
	mbDir = dir
	statePath := filepath.Join(dir, backgroundStateName)
	writeState := func(trayOn bool) {
		b, _ := json.Marshal(bgState{PID: os.Getpid(), Tray: trayOn})
		_ = writeFileAtomic(statePath, b, 0o600)
	}
	writeState(false)
	defer os.Remove(statePath)
	if b, err := os.ReadFile(filepath.Join(dir, "menubar-icon.png")); err == nil && len(b) > 0 {
		mbCustom = trayCustom(b)
	}
	logLine := func(s string) {
		p := menubarLogPath()
		_ = os.MkdirAll(filepath.Dir(p), 0o755)
		if f, err := os.OpenFile(p, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600); err == nil {
			fmt.Fprintf(f, "%s: %s\n", time.Now().Format("2006-01-02 15:04:05"), s)
			f.Close()
		}
	}

	quit := make(chan struct{})
	var quitOnce sync.Once
	stop := func() { quitOnce.Do(func() { close(quit) }) }
	go mbKeeper.loop()
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT, syscall.SIGHUP)
	go func() {
		<-sig
		stop()
	}()

	trayOn := false
	if t, err := newTray("Harness Link", trayPixmaps(iconIdle, 1)); err == nil {
		mbTray = t
		t.onOpen = func() {
			mbMu.Lock()
			mbMenuOpen = time.Now()
			if l, ok := lastError(mbDir); ok { // opening the menu acknowledges the failed job
				mbSeenErr = errText(l)
				_ = clearError(mbDir)
			}
			mbMu.Unlock()
			mbRefresh(stop)
		}
		defer t.close()
	} else {
		logLine("no tray icon: " + err.Error())
	}
	frame := time.NewTicker(125 * time.Millisecond)
	defer frame.Stop()
	tick, lastWatch := 0, time.Time{}
	for {
		select {
		case <-quit:
			mbKeeper.quitting.Store(true)
			mbKeeper.stop()
			return 0
		case <-frame.C:
		}
		tick++
		if mbTray != nil && time.Since(lastWatch) > 3*time.Second { // a watcher may come (the panel started late) or change
			lastWatch = time.Now()
			was := mbTray.registered()
			on := mbTray.register()
			if on != trayOn || mbTray.registered() != was {
				trayOn = on
				writeState(on)
				if on {
					logLine("tray icon registered")
				} else {
					logLine("no tray (org.kde.StatusNotifierWatcher): running headless")
				}
			}
		}
		if mbTray == nil {
			continue
		}
		if tick%8 == 0 {
			mbRefresh(stop)
		} else if s := mbStateNow(); iconAnimated(s) {
			mbTray.setIcon(trayPixmaps(s, int(time.Now().UnixMilli()/125)))
		}
	}
}

var (
	mbStateMu sync.Mutex
	mbState   iconState
)

func mbStateNow() iconState {
	mbStateMu.Lock()
	defer mbStateMu.Unlock()
	return mbState
}

// errText is the label of a failed job ("?" when it had none).
func errText(label string) string {
	if label == "" {
		return "?"
	}
	return label
}

// mbRefresh rebuilds the menu and the icon from the connection, the failed job, the activities and private mode.
func mbRefresh(quit func()) {
	t := mbTray
	if t == nil {
		return
	}
	server, ver := "", version
	if b, err := os.ReadFile(filepath.Join(mbDir, onlineName)); err == nil && mbKeeper.running.Load() {
		lines := strings.Split(strings.TrimSpace(string(b)), "\n")
		server = lines[0]
		if len(lines) > 1 && lines[1] != "" {
			ver = lines[1]
		}
	}
	var status string
	switch {
	case server != "":
		status = tr("Connected to ", "Connecté à ") + hostOf(server)
	case mbKeeper.running.Load():
		status = tr("Connecting...", "Connexion...")
	case mbKeeper.lastCode.Load() == 2 || mbKeeper.lastCode.Load() == 3:
		status = tr("Not paired: add this computer in Harness", "Non appairé : ajoute cet ordinateur dans Harness")
	default:
		status = tr("Stopped, restarting...", "Arrêté, relance...")
	}
	priv, _ := loadPrivate(mbDir)
	acts := listActivities(mbDir)
	errLabel := ""
	if l, ok := lastError(mbDir); ok {
		errLabel = errText(l)
	}
	state, act := pickState(server != "", priv != "", acts, errLabel)
	mbMu.Lock()
	shownErr := errLabel
	if shownErr == "" && time.Since(mbMenuOpen) < 30*time.Second {
		shownErr = mbSeenErr
	}
	mbMu.Unlock()
	lines := menuLines(act, shownErr, acts, tr)
	for i := range lines {
		lines[i] = strings.ReplaceAll(strings.ReplaceAll(lines[i], "this Mac", "this computer"), "ce Mac", "cet ordinateur")
		lines[i] = strings.ReplaceAll(strings.ReplaceAll(lines[i], "the Mac", "the computer"), "Mac maintenu", "Ordinateur maintenu")
	}
	items := []trayItem{{ID: 1, Label: "Harness Link " + ver, Disabled: true}, {ID: 2, Label: status, Disabled: true}}
	for i, l := range lines {
		items = append(items, trayItem{ID: int32(3 + i), Label: l, Disabled: true})
	}
	if priv != "" {
		items = append(items, trayItem{ID: 9, Label: tr("Private mode: ", "Mode privé : ") + priv, Disabled: true})
	}
	items = append(items, trayItem{ID: 20, Sep: true}, trayItem{ID: 21, Label: "Modules", Children: mbModules()},
		trayItem{ID: 22, Label: tr("Restart", "Redémarrer"), OnClick: mbRestart},
		trayItem{ID: 23, Label: tr("Open the log", "Ouvrir le journal"), OnClick: func() {
			c := exec.Command("xdg-open", menubarLogPath())
			if c.Start() == nil {
				go c.Wait()
			}
		}},
		trayItem{ID: 24, Sep: true},
		trayItem{ID: 25, Label: tr("Quit Harness Link", "Quitter Harness Link"), OnClick: quit})
	t.setMenu(items)
	t.setTooltip("Harness Link: " + status)
	mbStateMu.Lock()
	mbState = state
	mbStateMu.Unlock()
	switch {
	case iconAnimated(state):
		t.setIcon(trayPixmaps(state, int(time.Now().UnixMilli()/125)))
	case state == iconIdle && mbCustom != nil:
		t.setIcon(mbCustom)
	case state == iconIdle && time.Since(mbLastBlnk) >= 5*time.Second: // the character blinks every 5 s
		mbLastBlnk = time.Now()
		t.setIcon(trayPixmaps(iconIdle, 0))
		time.AfterFunc(150*time.Millisecond, func() {
			if mbStateNow() == iconIdle {
				t.setIcon(trayPixmaps(iconIdle, 1))
			}
		})
	case state != iconIdle:
		t.setIcon(trayPixmaps(state, 0))
	}
}

// mbModules is the Modules submenu: one line per module, with its single action (install / uninstall).
func mbModules() []trayItem {
	entries := moduleMenu(installedModules(mbDir), availableModules(mbDir), runtime.GOOS+"/"+runtime.GOARCH, tr)
	var out []trayItem
	for i, e := range entries {
		it := trayItem{ID: int32(100 + i), Label: e.Label, Disabled: e.Action == ""}
		if e.Action != "" {
			e := e
			it.Children = []trayItem{{ID: int32(200 + i), Label: e.ActionLabel, OnClick: func() { mbModuleAction(e) }}}
		}
		out = append(out, it)
	}
	return out
}

// mbModuleAction asks for confirmation (zenity or kdialog when installed; the click on Install… / Uninstall… itself
// otherwise), then writes the request the agent carries out.
func mbModuleAction(e menuEntry) {
	name, size, desc := e.ID, "", ""
	for _, m := range availableModules(mbDir) {
		if m.ID == e.ID {
			if m.Name != "" {
				name = m.Name
			}
			size, desc = sizeLabel(m.SizeMB, tr), m.Description
		}
	}
	var title, info string
	if e.Action == requestRemove {
		title = tr("Uninstall "+name+"?", "Désinstaller "+name+" ?")
		info = tr("Harness will no longer be able to use it on this computer.", "Harness ne pourra plus l'utiliser sur cet ordinateur.")
		if size != "" {
			info = tr("Frees about "+size+". ", "Libère environ "+size+". ") + info
		}
	} else {
		title = tr("Install "+name+"?", "Installer "+name+" ?")
		info = desc
		if size != "" {
			if info != "" {
				info += "\n"
			}
			info += tr("Download of about "+size+".", "Téléchargement d'environ "+size+".")
		}
	}
	if !confirmDialog(title, info) {
		return
	}
	if err := writeModuleRequest(mbDir, e.Action, e.ID, time.Now()); err != nil {
		_ = markError(mbDir, "Module "+e.ID)
	}
}

// confirmDialog asks yes / no with zenity or kdialog; true when neither is installed (the menu click was the choice).
func confirmDialog(title, text string) bool {
	msg := title
	if text != "" {
		msg += "\n\n" + text
	}
	if p, err := exec.LookPath("zenity"); err == nil {
		return exec.Command(p, "--question", "--title=Harness Link", "--text="+msg).Run() == nil
	}
	if p, err := exec.LookPath("kdialog"); err == nil {
		return exec.Command(p, "--title", "Harness Link", "--yesno", msg).Run() == nil
	}
	return true
}

// mbRestart restarts the agent (the background app stays).
func mbRestart() {
	mbKeeper.stop()
	select {
	case mbKeeper.kick <- struct{}{}:
	default:
	}
}
