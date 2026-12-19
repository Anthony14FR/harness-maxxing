//go:build darwin

package main

// The Mac menu bar app (see menubar.go): NSStatusItem through the Objective-C runtime (purego/objc, no cgo), the
// agent kept running as a child process, the LaunchAgent that opens the app at login.

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"

	"github.com/ebitengine/purego"
	"github.com/ebitengine/purego/objc"
)

const backgroundSupported = true

const menubarLock = "harness-link-menubar.lock" // one menu bar app at a time

// accessibilityPane (backend.go) names the pane for macOS 27 too; joined into the text at build time
const backgroundOnText = `Background mode on: Harness Link runs without a terminal, starts at login and shows an icon in the
menu bar (Restart, Log, Quit). You can close this terminal window.

The first time, macOS asks again for its permissions, this time for "Harness Link" (not the terminal):
System Settings > Privacy & Security > ` + accessibilityPane + `, Screen & System Audio Recording (and Input Monitoring if
asked): turn "Harness Link" on, then choose Restart in its menu.
If Harness Link still runs in a terminal window, stop it (Ctrl+C): the menu bar app takes over within seconds.
`

// --- install / remove ---

func menubarApp() (string, error) {
	h, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(h, "Applications", "Harness Link.app"), nil
}

func menubarExe(app string) string { return filepath.Join(app, "Contents", "MacOS", "Harness Link") }

func menubarPlist() (string, error) {
	h, err := os.UserHomeDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(h, "Library", "LaunchAgents", menubarLabel+".plist"), nil
}

// menubarLogPath is where the app writes the agent's live log (the lines a terminal would show).
func menubarLogPath() string {
	h, _ := os.UserHomeDir()
	return filepath.Join(h, "Library", "Logs", "Harness Link.log")
}

func launchAgentPlist(exe string) string {
	var b bytes.Buffer
	_ = xmlEscape(&b, exe)
	return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>` + menubarLabel + `</string>
	<key>ProgramArguments</key><array><string>` + b.String() + `</string><string>` + menubarArg + `</string></array>
	<key>RunAtLoad</key><true/>
	<key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
	<key>LimitLoadToSessionType</key><string>Aqua</string>
	<key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
`
}

func xmlEscape(b *bytes.Buffer, s string) error {
	r := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;", "'", "&apos;")
	_, err := b.WriteString(r.Replace(s))
	return err
}

// installBackground writes the app (unless the same revision is there: its permissions stay), the LaunchAgent,
// and starts it.
func installBackground() error {
	if err := ensureInstalled(); err != nil { // the agent the app runs: ~/.local/bin/harness-link
		return fmt.Errorf("install: %w", err)
	}
	self, err := selfPath()
	if err != nil {
		return err
	}
	if err := installApp(self, false); err != nil {
		return err
	}
	if msg := removeLegacyMacApps(); msg != "" { // the new app is in place: the old /Applications copy goes
		cliOutput("Harness Link: " + msg + "\n")
	}
	if err := writeLaunchAgent(); err != nil {
		return err
	}
	return startLaunchAgent()
}

// installApp writes ~/Applications/Harness Link.app with src as its program, through a staged, signed bundle
// swapped in only once complete (replaceBundle). From `background on` (fromDownload false) the app is rewritten
// only when its revision changed, and signed with a new certificate only when there was no app. From the first
// launch of a downloaded app (fromDownload true) it is always rewritten (an update), without the quarantine
// attribute, and a new certificate is made only when the existing app is not signed with the local one (an app
// signed with it keeps its identity, so its permissions, or nothing changes).
func installApp(src string, fromDownload bool) error {
	app, err := menubarApp()
	if err != nil {
		return err
	}
	exe := menubarExe(app)
	info := filepath.Join(app, "Contents", "Info.plist")
	if old, err := os.ReadFile(info); !fromDownload && err == nil && string(old) == infoPlist && fileExists(exe) {
		return nil
	}
	build := func(dir string) error {
		staged := menubarExe(dir)
		if err := os.MkdirAll(filepath.Dir(staged), 0o755); err != nil {
			return err
		}
		if err := copyExe(src, staged); err != nil {
			return err
		}
		if err := os.Chmod(staged, 0o755); err != nil {
			return err
		}
		if err := os.WriteFile(filepath.Join(dir, "Contents", "Info.plist"), []byte(infoPlist), 0o644); err != nil {
			return err
		}
		if fromDownload { // new files carry no quarantine; this only makes sure (no attribute: an error, ignored)
			_ = exec.Command("/usr/bin/xattr", "-dr", "com.apple.quarantine", dir).Run()
		}
		return nil
	}
	sign := func(dir string) error { // evaluated after replaceBundle restored an app left in .old by a crash
		_, statErr := os.Stat(app)
		first := statErr != nil
		if fromDownload && !first {
			first = verifySigned(app, true) != nil // the downloaded bundle opened in place, or an ad hoc one
		}
		return signApp(dir, first)
	}
	return replaceBundle(app, build, sign)
}

// writeLaunchAgent writes the LaunchAgent that opens the installed app at login.
func writeLaunchAgent() error {
	app, err := menubarApp()
	if err != nil {
		return err
	}
	plist, err := menubarPlist()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(plist), 0o755); err != nil {
		return err
	}
	return os.WriteFile(plist, []byte(launchAgentPlist(menubarExe(app))), 0o644)
}

// startLaunchAgent replaces a running menu bar app (launchd job or opened by hand: it stops its agent too) and
// starts the LaunchAgent, which opens the installed app now.
func startLaunchAgent() error {
	plist, err := menubarPlist()
	if err != nil {
		return err
	}
	domain := "gui/" + strconv.Itoa(os.Getuid())
	_ = exec.Command("/bin/launchctl", "bootout", domain+"/"+menubarLabel).Run() // an older one: replaced
	stopOtherMenubars()
	if out, err := exec.Command("/bin/launchctl", "bootstrap", domain, plist).CombinedOutput(); err != nil {
		return fmt.Errorf("launchctl bootstrap: %s", strings.TrimSpace(string(out)))
	}
	return nil
}

// signingName is the self-signed certificate the app is signed with: its designated requirement (identifier +
// certificate) stays the same from one revision to the next, so macOS keeps the permissions given to the app.
const signingName = "Harness Link Local Signing"

// signApp signs the staged bundle with the local certificate (created on first use) and verifies it. Ad hoc
// signing is only a fallback for a first install: it changes the identity of the app, so for an existing app a
// failure is returned instead (the permissions would be lost).
func signApp(app string, firstInstall bool) error {
	var cause error
	if kc, err := signingKeychain(firstInstall); err != nil {
		cause = fmt.Errorf("local signing certificate: %w", err)
	} else if out, err := exec.Command("/usr/bin/codesign", "--force", "--sign", signingName, "--keychain", kc,
		"--identifier", menubarLabel, app).CombinedOutput(); err != nil {
		cause = fmt.Errorf("codesign with the local certificate: %s", strings.TrimSpace(string(out)))
	} else {
		cause = verifySigned(app, true)
	}
	if cause == nil {
		return nil
	}
	if !firstInstall {
		return cause
	}
	cliOutput("note: " + cause.Error() + "; signing ad hoc\n")
	if out, err := exec.Command("/usr/bin/codesign", "--force", "--sign", "-", "--identifier", menubarLabel, app).CombinedOutput(); err != nil {
		return fmt.Errorf("codesign: %s", strings.TrimSpace(string(out)))
	}
	return verifySigned(app, false)
}

// verifySigned checks the signature of the bundle with codesign --verify --strict. With byCert it also requires
// the identity: the identifier of the app and the local signing certificate as leaf, so an ad hoc or other
// signature (which would lose the permissions) is rejected.
func verifySigned(app string, byCert bool) error {
	args := []string{"--verify", "--strict"}
	if byCert {
		args = append(args, "-R=identifier \""+menubarLabel+"\" and certificate leaf[subject.CN] = \""+signingName+"\"")
	}
	if out, err := exec.Command("/usr/bin/codesign", append(args, app)...).CombinedOutput(); err != nil {
		return fmt.Errorf("codesign verify: %s", strings.TrimSpace(string(out)))
	}
	return nil
}

// signingKeychain returns a keychain of the config folder that holds the signing certificate, created the first
// time (create only; never when an app already exists): a keychain of its own (not the login one), so that neither the creation nor codesign asks for a password.
// Its password only protects this local signing key; it is kept next to it (0600).
func signingKeychain(create bool) (string, error) {
	dir, err := configDir()
	if err != nil {
		return "", err
	}
	kc := filepath.Join(dir, "signing.keychain-db")
	pwFile := filepath.Join(dir, "signing.keychain-pass")
	if pw, err := os.ReadFile(pwFile); err == nil && fileExists(kc) {
		if exec.Command("/usr/bin/security", "unlock-keychain", "-p", strings.TrimSpace(string(pw)), kc).Run() == nil &&
			exec.Command("/usr/bin/security", "find-certificate", "-c", signingName, kc).Run() == nil {
			return kc, nil
		}
	}
	if !create { // an app exists: a new certificate would change its identity and lose its permissions
		return "", errors.New("the signing certificate cannot be used")
	}
	// (re)create: random password, self-signed code signing certificate (20 years), imported for codesign only
	_ = exec.Command("/usr/bin/security", "delete-keychain", kc).Run()
	_ = os.Remove(kc)
	tmp, err := os.MkdirTemp("", "hl-sign")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(tmp)
	// audit F4: a random password (crypto/rand, 192 bits), no longer the time and the PID that another process of the
	// user could guess; it is still kept next to the keychain in 0600 (codesign needs it unlocked)
	pw, err := randomKeychainPassword()
	if err != nil {
		return "", err
	}
	cnf := "[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=" + signingName +
		"\n[ext]\nbasicConstraints=critical,CA:false\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=critical,codeSigning\n"
	if err := os.WriteFile(filepath.Join(tmp, "c.cnf"), []byte(cnf), 0o600); err != nil {
		return "", err
	}
	steps := [][]string{
		{"/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "k.pem", "-out", "c.pem",
			"-days", "7300", "-config", "c.cnf"},
		{"/usr/bin/openssl", "pkcs12", "-export", "-inkey", "k.pem", "-in", "c.pem", "-out", "c.p12",
			"-passout", "pass:" + pw, "-name", signingName},
		{"/usr/bin/security", "create-keychain", "-p", pw, kc},
		{"/usr/bin/security", "set-keychain-settings", kc}, // no automatic lock
		{"/usr/bin/security", "unlock-keychain", "-p", pw, kc},
		{"/usr/bin/security", "import", "c.p12", "-k", kc, "-P", pw, "-T", "/usr/bin/codesign"},
	}
	for _, st := range steps {
		c := exec.Command(st[0], st[1:]...)
		c.Dir = tmp
		if out, err := c.CombinedOutput(); err != nil {
			return "", fmt.Errorf("%s %s: %s", filepath.Base(st[0]), st[1], strings.TrimSpace(string(out)))
		}
	}
	_ = os.Chmod(kc, 0o600)
	if err := os.WriteFile(pwFile, []byte(pw), 0o600); err != nil {
		return "", err
	}
	return kc, nil
}

// stopOrphanAgents stops harness-link agents left without a parent (started detached, outside the app) that hold
// the agent lock, so that the app's own agent can start. Agents run from a terminal have a parent: left alone.
func stopOrphanAgents() {
	out, err := exec.Command("/bin/ps", "-axo", "pid=,ppid=,comm=").Output()
	if err != nil {
		return
	}
	me := os.Getpid()
	for _, l := range strings.Split(string(out), "\n") {
		f := strings.Fields(l)
		if len(f) < 3 || f[1] != "1" || filepath.Base(strings.Join(f[2:], " ")) != "harness-link" {
			continue
		}
		if pid, err := strconv.Atoi(f[0]); err == nil && pid != me {
			_ = syscall.Kill(pid, syscall.SIGTERM)
		}
	}
}

// stopOtherMenubars stops a menu bar app opened by hand (Finder), which launchd does not know, and waits for its
// lock: the app started by launchd would otherwise find it taken and quit.
// This process is spared: the first launch of a downloaded app, which runs this, is a "Harness Link" too.
func stopOtherMenubars() {
	if out, err := exec.Command("/usr/bin/pgrep", "-x", "Harness Link").Output(); err == nil {
		for _, f := range strings.Fields(string(out)) {
			if pid, err := strconv.Atoi(f); err == nil && pid != os.Getpid() {
				_ = syscall.Kill(pid, syscall.SIGTERM)
			}
		}
	}
	dir, err := configDir()
	if err != nil {
		return
	}
	for i := 0; i < 50; i++ {
		unlock, err := lockInstance(filepath.Join(dir, menubarLock))
		if err == nil {
			unlock()
			return
		}
		time.Sleep(100 * time.Millisecond)
	}
}

// removeBackground stops the app and removes its login entry; with app, the app too (uninstall).
func removeBackground(app bool) error {
	_ = exec.Command("/bin/launchctl", "bootout", "gui/"+strconv.Itoa(os.Getuid())+"/"+menubarLabel).Run()
	var errs []error
	if p, err := menubarPlist(); err == nil {
		errs = append(errs, removeFile(p))
	}
	if a, err := menubarApp(); err == nil && app {
		errs = append(errs, os.RemoveAll(a))
	}
	return errors.Join(errs...)
}

func backgroundStatus() string {
	plist, _ := menubarPlist()
	if !fileExists(plist) {
		return "Background mode: off (harness-link background on to turn it on)\n"
	}
	state := "not running"
	if out, err := exec.Command("/bin/launchctl", "print", "gui/"+strconv.Itoa(os.Getuid())+"/"+menubarLabel).Output(); err == nil {
		for _, l := range strings.Split(string(out), "\n") {
			if l = strings.TrimSpace(l); strings.HasPrefix(l, "state = ") {
				state = strings.TrimPrefix(l, "state = ")
				break
			}
		}
	}
	app, _ := menubarApp()
	return "Background mode: on (menu bar app " + state + ")\napp: " + app + "\nlog: " + menubarLogPath() + "\n"
}

func fileExists(p string) bool {
	_, err := os.Stat(p)
	return err == nil
}

// --- the agent, kept running by the app ---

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
	if p, err := installPath(); err == nil && fileExists(p) {
		return p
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
		if code == exitAlreadyRunning { // an orphan agent holds the lock: stop it, try again shortly
			stopOrphanAgents()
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
		_ = os.Rename(logPath, logPath+".old")
	}
	f, err := os.OpenFile(logPath, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		f = nil
	}
	cmd := exec.Command(agentPath())
	cmd.Env = append(os.Environ(), backgroundEnv+"=1", "HARNESS_LINK_NO_LOGO=1", "NO_COLOR=1")
	if f != nil {
		cmd.Stdout, cmd.Stderr = f, f
		fmt.Fprintf(f, "\n--- %s: started by the menu bar app ---\n", time.Now().Format("2006-01-02 15:04:05"))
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
			fmt.Fprintf(f, "cannot start %s: %v\n", cmd.Path, err)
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

// stop asks the agent to stop (SIGTERM) and kills it after 5 s.
func (k *keeper) stop() {
	k.mu.Lock()
	cmd := k.cmd
	k.mu.Unlock()
	if cmd == nil || cmd.Process == nil {
		return
	}
	_ = cmd.Process.Signal(syscall.SIGTERM)
	for i := 0; i < 50 && k.running.Load(); i++ {
		time.Sleep(100 * time.Millisecond)
	}
	if k.running.Load() {
		_ = cmd.Process.Kill()
	}
}

// --- the menu bar ---

var (
	mbKeeper = &keeper{kick: make(chan struct{}, 1)}
	mbDir    string
	mbFR     bool
	mbItem   objc.ID // NSStatusItem
	mbStatus objc.ID // NSMenuItem lines updated by the timer
	mbPriv   objc.ID
	mbVer    objc.ID
	mbLines  []objc.ID // activity lines under the status (failed job, activity, progress, Mac awake), hidden when unused

	mbTarget    objc.ID   // HLMenuTarget: actions and timers
	mbState     iconState // icon state of the last refresh
	mbFast      objc.ID   // 125 ms frame timer, only while mbState is animated
	mbCustom    []byte    // menubar-icon.png of the config folder: the idle image when present
	mbShown     []byte    // PNG currently in the menu bar: the image is replaced only when it changes
	mbLastBlink time.Time
	mbMenuOpen  bool
	mbSeenErr   string      // failed job cleared when the menu opened, still listed until it closes
	mbModItem   objc.ID     // the "Modules" item, whose submenu is rebuilt each time the menu opens
	mbModActs   []menuEntry // entries of that submenu, found again from the tag of the clicked item
)

func sel(s string) objc.SEL { return objc.RegisterName(s) }

func cls(s string) objc.ID { return objc.ID(objc.GetClass(s)) }

func nsstr(s string) objc.ID { return cls("NSString").Send(sel("stringWithUTF8String:"), s) }

// tr picks the French text when macOS is in French.
func tr(en, fr string) string {
	if mbFR {
		return fr
	}
	return en
}

func frenchMac() bool {
	out, err := exec.Command("/usr/bin/defaults", "read", "-g", "AppleLanguages").Output()
	if err != nil {
		return false
	}
	for _, l := range strings.Split(string(out), "\n") { // first language of the list
		l = strings.Trim(strings.TrimSpace(l), `",`)
		if l == "(" || l == "" {
			continue
		}
		return strings.HasPrefix(l, "fr")
	}
	return false
}

func menuItem(title, action string, target objc.ID, key string) objc.ID {
	it := cls("NSMenuItem").Send(sel("alloc")).Send(sel("initWithTitle:action:keyEquivalent:"),
		nsstr(title), objc.SEL(0), nsstr(key))
	if action != "" {
		it.Send(sel("setAction:"), sel(action))
		it.Send(sel("setTarget:"), target)
	} else {
		it.Send(sel("setEnabled:"), false)
	}
	return it
}

// runMenubar is the app: the icon, its menu, the agent kept running. Returns when Quit is chosen.
func runMenubar() int {
	dir, err := configDir()
	if err != nil {
		return 1
	}
	_ = ensureDir(dir)
	unlock, err := lockInstance(filepath.Join(dir, menubarLock))
	if err != nil {
		return 0 // already running (opened twice): nothing to do
	}
	defer unlock()
	mbDir = dir
	mbFR = frenchMac()
	if _, err := purego.Dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", purego.RTLD_NOW|purego.RTLD_GLOBAL); err != nil {
		return 1
	}

	targetClass, err := objc.RegisterClass("HLMenuTarget", objc.GetClass("NSObject"), nil, nil, []objc.MethodDef{
		{Cmd: sel("restart:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) { go mbRestart() }},
		{Cmd: sel("openLog:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) {
			_ = exec.Command("/usr/bin/open", "-a", "Console", menubarLogPath()).Start()
		}},
		{Cmd: sel("quit:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) {
			mbKeeper.quitting.Store(true)
			mbKeeper.stop()
			os.Exit(0) // exit 0: launchd does not reopen the app before the next login
		}},
		// A click on "Install..." / "Uninstall..." of the Modules submenu: confirm, then ask the agent.
		{Cmd: sel("moduleAction:"), Fn: func(_ objc.ID, _ objc.SEL, sender objc.ID) {
			mbModuleAction(int(sender.Send(sel("tag"))))
		}},
		{Cmd: sel("tick:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) { mbRefresh() }},
		{Cmd: sel("frame:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) { mbFrame() }},
		{Cmd: sel("blinkEnd:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) {
			if mbState == iconIdle && mbFast == 0 && mbCustom == nil {
				mbSetIcon(iconPNGPoints(iconIdle, 1))
			}
		}},
		// NSMenuDelegate: opening the menu acknowledges the failed job (the icon stops glitching), whose line
		// stays listed until the menu closes.
		{Cmd: sel("menuWillOpen:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) {
			mbMenuOpen = true
			mbFillModules()
			if l, ok := lastError(mbDir); ok {
				mbSeenErr = errText(l)
				_ = clearError(mbDir)
			}
			mbRefresh()
		}},
		{Cmd: sel("menuDidClose:"), Fn: func(_ objc.ID, _ objc.SEL, _ objc.ID) {
			mbMenuOpen = false
			mbSeenErr = ""
		}},
	})
	if err != nil {
		return 1
	}
	target := objc.ID(targetClass).Send(sel("new"))
	mbTarget = target

	app := cls("NSApplication").Send(sel("sharedApplication"))
	app.Send(sel("setActivationPolicy:"), 1) // accessory: no Dock icon, no menu bar of its own

	mbItem = cls("NSStatusBar").Send(sel("systemStatusBar")).Send(sel("statusItemWithLength:"), float64(-1))
	mbItem.Send(sel("retain"))
	if b, err := os.ReadFile(filepath.Join(dir, "menubar-icon.png")); err == nil && len(b) > 0 {
		mbCustom = b
	}

	menu := cls("NSMenu").Send(sel("alloc")).Send(sel("initWithTitle:"), nsstr("Harness Link"))
	menu.Send(sel("setAutoenablesItems:"), false)
	mbVer = menuItem("Harness Link", "", 0, "")
	mbStatus = menuItem(tr("Starting...", "Démarrage..."), "", 0, "")
	mbPriv = menuItem("", "", 0, "")
	mbPriv.Send(sel("setHidden:"), true)
	items := []objc.ID{mbVer, mbStatus}
	for i := 0; i < 4; i++ {
		it := menuItem("", "", 0, "")
		it.Send(sel("setHidden:"), true)
		mbLines = append(mbLines, it)
		items = append(items, it)
	}
	mbModItem = menuItem(tr("Modules", "Modules"), "", 0, "")
	mbModItem.Send(sel("setEnabled:"), true)
	for _, it := range append(items,
		mbPriv,
		cls("NSMenuItem").Send(sel("separatorItem")),
		mbModItem,
		menuItem(tr("Restart", "Redémarrer"), "restart:", target, ""),
		menuItem(tr("Open the log", "Ouvrir le journal"), "openLog:", target, ""),
		cls("NSMenuItem").Send(sel("separatorItem")),
		menuItem(tr("Quit Harness Link", "Quitter Harness Link"), "quit:", target, "q"),
	) {
		menu.Send(sel("addItem:"), it)
	}
	menu.Send(sel("setDelegate:"), target) // weak reference: target is never released
	mbItem.Send(sel("setMenu:"), menu)

	go mbKeeper.loop()
	go func() { // launchctl bootout, pkill: stop the agent too, so that it does not keep running alone
		sig := make(chan os.Signal, 1)
		signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT, syscall.SIGHUP)
		<-sig
		mbKeeper.quitting.Store(true)
		mbKeeper.stop()
		os.Exit(0)
	}()
	timer := cls("NSTimer").Send(sel("timerWithTimeInterval:target:selector:userInfo:repeats:"),
		float64(1), target, sel("tick:"), objc.ID(0), true) // 1 s: also paces the idle blink
	cls("NSRunLoop").Send(sel("mainRunLoop")).Send(sel("addTimer:forMode:"), timer, nsstr("kCFRunLoopCommonModes")) // value of NSRunLoopCommonModes: also while the menu is open
	mbFillModules()
	mbRefresh()
	app.Send(sel("run"))
	return 0
}

// mbSetIcon shows a PNG (black + alpha, 144 dpi) as the template image of the menu bar item, only when it differs
// from the one shown. On the main thread.
func mbSetIcon(data []byte) {
	if len(data) == 0 || bytes.Equal(data, mbShown) {
		return
	}
	button := mbItem.Send(sel("button"))
	nsdata := cls("NSData").Send(sel("dataWithBytes:length:"), unsafe.Pointer(&data[0]), len(data))
	runtime.KeepAlive(data)
	img := cls("NSImage").Send(sel("alloc")).Send(sel("initWithData:"), nsdata)
	if img == 0 {
		if mbShown == nil {
			button.Send(sel("setTitle:"), nsstr("HL"))
		}
		return
	}
	img.Send(sel("setTemplate:"), true)
	button.Send(sel("setImage:"), img) // the button retains it
	img.Send(sel("release"))
	if mbShown == nil {
		button.Send(sel("setTitle:"), nsstr(""))
	}
	mbShown = data
}

// mbFrame draws the current frame of an animated state (8 per second, from the wall clock).
func mbFrame() {
	if mbFast == 0 {
		return
	}
	mbSetIcon(iconPNGPoints(mbState, int(time.Now().UnixMilli()/125)))
}

// mbAnimate starts or stops the 125 ms frame timer: no timer, so no work, while the icon is still.
func mbAnimate(on bool) {
	switch {
	case on && mbFast == 0:
		mbFast = cls("NSTimer").Send(sel("timerWithTimeInterval:target:selector:userInfo:repeats:"),
			float64(0.125), mbTarget, sel("frame:"), objc.ID(0), true)
		mbFast.Send(sel("retain"))
		cls("NSRunLoop").Send(sel("mainRunLoop")).Send(sel("addTimer:forMode:"), mbFast, nsstr("kCFRunLoopCommonModes"))
	case !on && mbFast != 0:
		mbFast.Send(sel("invalidate"))
		mbFast.Send(sel("release"))
		mbFast = 0
	}
}

// mbStillIcon shows a state that does not animate: idle (custom icon, or the character blinking every 5 s) or
// offline.
func mbStillIcon(s iconState) {
	if s != iconIdle {
		mbSetIcon(iconPNGPoints(s, 0))
		return
	}
	if mbCustom != nil {
		mbSetIcon(mbCustom)
		return
	}
	if time.Since(mbLastBlink) < 5*time.Second {
		mbSetIcon(iconPNGPoints(iconIdle, 1)) // eyes open
		return
	}
	mbLastBlink = time.Now()
	mbSetIcon(iconPNGPoints(iconIdle, 0)) // eyes closed, reopened by blinkEnd: in 150 ms
	t := cls("NSTimer").Send(sel("timerWithTimeInterval:target:selector:userInfo:repeats:"),
		float64(0.15), mbTarget, sel("blinkEnd:"), objc.ID(0), false)
	cls("NSRunLoop").Send(sel("mainRunLoop")).Send(sel("addTimer:forMode:"), t, nsstr("kCFRunLoopCommonModes"))
}

// errText is the label of a failed job ("?" when it had none).
func errText(label string) string {
	if label == "" {
		return "?"
	}
	return label
}

// mbRestart restarts the whole app (not only the agent): macOS applies a new Screen Recording permission only to a
// process started after it. A detached shell starts it again through launchd (else open) once this one has quit.
func mbRestart() {
	mbKeeper.quitting.Store(true)
	mbKeeper.stop()
	app, err := menubarApp()
	if err == nil {
		job := "gui/" + strconv.Itoa(os.Getuid()) + "/" + menubarLabel
		cmd := exec.Command("/bin/sh", "-c", `sleep 1; /bin/launchctl kickstart "$1" 2>/dev/null || /usr/bin/open "$2"`,
			"sh", job, app)
		cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
		if cmd.Start() == nil {
			os.Exit(0)
		}
	}
	// no relaunch possible: restart the agent only
	mbKeeper.quitting.Store(false)
	go mbKeeper.loop()
}

// mbRefresh updates the status lines and the icon (state from the connection, the failed job, the activities and
// private mode; the frame timer runs only for animated states); on the main thread (timer, menu delegate).
func mbRefresh() {
	mbBannerTick() // the "Claude is driving this Mac" banner (banner_darwin.go)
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
	mbStatus.Send(sel("setTitle:"), nsstr(status))
	mbVer.Send(sel("setTitle:"), nsstr("Harness Link "+ver))
	priv, _ := loadPrivate(mbDir)
	if priv != "" {
		mbPriv.Send(sel("setTitle:"), nsstr(tr("Private mode: ", "Mode privé : ")+priv))
		mbPriv.Send(sel("setHidden:"), false)
	} else {
		mbPriv.Send(sel("setHidden:"), true)
	}

	acts := listActivities(mbDir)
	errLabel := ""
	if l, ok := lastError(mbDir); ok {
		errLabel = errText(l)
	}
	state, act := pickState(server != "", priv != "", acts, errLabel)
	shownErr := errLabel
	if shownErr == "" && mbMenuOpen {
		shownErr = mbSeenErr
	}
	lines := menuLines(act, shownErr, acts, tr)
	for i, it := range mbLines {
		if i < len(lines) {
			it.Send(sel("setTitle:"), nsstr(lines[i]))
			it.Send(sel("setHidden:"), false)
		} else {
			it.Send(sel("setHidden:"), true)
		}
	}
	mbState = state
	mbAnimate(iconAnimated(state))
	if mbFast != 0 {
		mbFrame()
	} else {
		mbStillIcon(state)
	}
}

// mbFillModules rebuilds the Modules submenu from the installed list and the server's cached list; on the main
// thread (when the menu opens). One line per module, with a submenu holding its single action.
func mbFillModules() {
	entries := moduleMenu(installedModules(mbDir), availableModules(mbDir), runtime.GOOS+"/"+runtime.GOARCH, tr)
	mbModActs = entries
	sub := cls("NSMenu").Send(sel("alloc")).Send(sel("initWithTitle:"), nsstr("Modules"))
	sub.Send(sel("setAutoenablesItems:"), false)
	for i, e := range entries {
		it := menuItem(e.Label, "", 0, "")
		if e.Action != "" {
			it.Send(sel("setEnabled:"), true)
			inner := cls("NSMenu").Send(sel("alloc")).Send(sel("initWithTitle:"), nsstr(e.Label))
			inner.Send(sel("setAutoenablesItems:"), false)
			act := menuItem(e.ActionLabel, "moduleAction:", mbTarget, "")
			act.Send(sel("setTag:"), i)
			inner.Send(sel("addItem:"), act)
			it.Send(sel("setSubmenu:"), inner)
			inner.Send(sel("release"))
			act.Send(sel("release"))
		}
		sub.Send(sel("addItem:"), it)
		it.Send(sel("release"))
	}
	mbModItem.Send(sel("setSubmenu:"), sub) // the item retains it
	sub.Send(sel("release"))
}

// mbModuleAction asks for confirmation (NSAlert, two buttons), then writes the request the agent carries out.
func mbModuleAction(i int) {
	if i < 0 || i >= len(mbModActs) {
		return
	}
	e := mbModActs[i]
	name, size, desc := e.ID, "", ""
	for _, m := range availableModules(mbDir) {
		if m.ID == e.ID {
			if m.Name != "" {
				name = m.Name
			}
			size, desc = sizeLabel(m.SizeMB, tr), m.Description
		}
	}
	var title, info, button string
	if e.Action == requestRemove {
		title = tr("Uninstall "+name+"?", "Désinstaller "+name+" ?")
		info = tr("Claude will no longer be able to use it on this Mac.", "Claude ne pourra plus l'utiliser sur ce Mac.")
		if size != "" {
			info = tr("Frees about "+size+". ", "Libère environ "+size+". ") + info
		}
		button = tr("Uninstall", "Désinstaller")
	} else {
		title = tr("Install "+name+"?", "Installer "+name+" ?")
		info = desc
		if size != "" {
			if info != "" {
				info += "\n"
			}
			info += tr("Download of about "+size+".", "Téléchargement d'environ "+size+".")
		}
		button = tr("Install", "Installer")
	}
	app := cls("NSApplication").Send(sel("sharedApplication"))
	app.Send(sel("activateIgnoringOtherApps:"), true) // an accessory app is not frontmost by itself
	alert := cls("NSAlert").Send(sel("alloc")).Send(sel("init"))
	alert.Send(sel("setMessageText:"), nsstr(title))
	alert.Send(sel("setInformativeText:"), nsstr(info))
	alert.Send(sel("addButtonWithTitle:"), nsstr(button))
	alert.Send(sel("addButtonWithTitle:"), nsstr(tr("Cancel", "Annuler")))
	ok := int(alert.Send(sel("runModal"))) == 1000 // NSAlertFirstButtonReturn
	alert.Send(sel("release"))
	if !ok {
		return
	}
	if err := writeModuleRequest(mbDir, e.Action, e.ID, time.Now()); err != nil {
		_ = markError(mbDir, "Module "+e.ID) // the failed-job line of the menu
	}
}

// randomKeychainPassword is 24 random bytes in hex (never starts with "-", nothing security or openssl reads specially).
func randomKeychainPassword() (string, error) {
	b := make([]byte, 24)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	return hex.EncodeToString(b), nil
}
