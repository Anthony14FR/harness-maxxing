//go:build darwin

package main

// The steps of the first launch of the downloaded app (plan in firstrun.go). It runs on the main thread, before the
// menu bar loop, with no terminal: what goes wrong is shown in an alert and written to the app's log.

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/ebitengine/purego"
	"github.com/ebitengine/purego/objc"
)

const firstRunLock = "harness-link-firstrun.lock" // the app opened twice: one installs, the other quits

// firstRun runs the first launch of a downloaded app when this one holds pairing.json (handled true, with the exit
// code); handled false: a usual start, the caller runs the menu bar.
func firstRun() (code int, handled bool) {
	exe, err := selfPath()
	if err != nil {
		return 0, false
	}
	bundle := appBundleOf(exe)
	if bundle == "" {
		return 0, false
	}
	pairing, perr := readPairingFile(bundle)
	if pairing == nil && perr == nil {
		return 0, false // no pairing.json: the installed app, or a copy started by hand
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return 0, false
	}
	dir, err := configDir()
	if err != nil || ensureDir(dir) != nil {
		return 0, false
	}
	unlock, err := lockInstance(filepath.Join(dir, firstRunLock))
	if err != nil {
		return 0, true // already being installed by the same app opened a moment ago
	}
	defer unlock()
	mbFR = frenchMac()
	logf := firstRunLog()
	st := configState{}
	for _, c := range loadPairings(dir) {
		st.Servers = append(st.Servers, c.Server)
	}
	if perr != nil {
		logf("first run: %v", perr)
		st.PairFailed = "invalid"
	}
	if isTranslocated(bundle) {
		st.Original = translocatedOriginal(bundle)
		logf("first run: translocated, original %q", st.Original)
	}
	// one helper for every exit path (also deferred below): the code never stays on disk after use or failure
	eraseCode := func() {
		// silent: whether a file really stays is checked once, at the very end (below)
		erasePairingCode(bundle, st.Original, isOurApp, removeFile)
	}
	defer func() {
		eraseCode() // idempotent safety net for any return after the code was read
		// log once, and only for a pairing.json still on disk now (the delete-original step may have removed the bundle)
		for _, where := range pairingLeftOver(bundle, st.Original, isOurApp) {
			logf("first run: pairing.json left in the %s", where)
		}
	}()
	var failure error // why the pairing failed, for the alert
	plan := firstRunPlan(exe, home, st, pairing)
	logf("first run of %s: %v", bundle, plan)
	appDone := false
	for i := 0; i < len(plan); i++ {
		var err error
		switch plan[i] {
		case stepPair:
			tr := &Trailer{Server: pairing.Server, Code: pairing.Code}
			ctx, cancel := context.WithTimeout(context.Background(), 3*time.Minute)
			var nc *Config
			nc, err = pairWithRetry(ctx, tr, nil, logf) // the agent tells its capabilities when it connects
			cancel()
			if err == nil {
				if err = usePairing(dir, nc); err == nil {
					logf("first run: paired with %s (device %s)", nc.Server, nc.DeviceID)
					continue
				}
			}
			// refused or unreachable: no new attempt, the code is erased, the reason shown
			logf("first run: pairing with %s failed: %v", pairing.Server, err)
			failure = err
			st.PairFailed = "failed"
			var pe *pairError
			if errors.As(err, &pe) {
				st.PairFailed = pe.Code
			}
			plan, i = firstRunPlan(exe, home, st, pairing), -1
			logf("first run: %v", plan)
			continue
		case stepDeletePairing:
			// the translocated view is read-only: the code is also erased from the original bundle
			eraseCode()
		case stepCopyToApplications, stepSign: // one staged build: copied, signed, then swapped in
			if !appDone {
				appDone = true
				err = installApp(exe, true)
				if err == nil { // the new app is in place: remove the old /Applications copy (same bundle id)
					if msg := removeLegacyMacApps(); msg != "" {
						logf("first run: %s", msg)
					}
				}
			}
		case stepInstallCLI:
			err = installCLIFrom(exe)
		case stepLaunchAgent:
			err = writeLaunchAgent()
		case stepRelaunch:
			err = startLaunchAgent()
		case stepDeleteOriginal:
			if orig := firstRunOriginal(exe, home, st); isOurApp(orig) {
				if e := os.RemoveAll(orig); e != nil {
					logf("first run: cannot delete %s: %v", orig, e)
				}
			}
		case stepShowExpired:
			firstRunAlertFailed(st.PairFailed, failure, pairingServer(pairing))
			return 1, true
		}
		if err != nil {
			logf("first run: %s: %v", plan[i], err)
			// final review (T13 M1): the only way out is a new download, so the alert says so and opens the page
			devices := ""
			if srv := pairingServer(pairing); srv != "" {
				devices = srv + "/settings/devices"
			}
			firstRunAlert(tr("Harness Link could not be installed", "Harness Link n'a pas pu s'installer"),
				shortErr(err)+"\n\n"+tr("Download Harness Link again from Settings > Devices.",
					"Télécharge à nouveau Harness Link depuis Réglages > Devices."),
				tr("Open Settings > Devices", "Ouvrir Réglages > Devices"), devices)
			return 1, true
		}
	}
	logf("first run: done")
	return 0, true
}

// pairingServer is the server of pairing.json, "" when it could not be read.
func pairingServer(p *pairingFile) string {
	if p == nil {
		return ""
	}
	return p.Server
}

// installCLIFrom replaces ~/.local/bin/harness-link with src (written beside it, then renamed: an agent running
// the old one keeps it until it restarts).
func installCLIFrom(src string) error {
	target, err := installPath()
	if err != nil {
		return err
	}
	if samePath(src, target) {
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return err
	}
	if err := copyExe(src, target); err != nil {
		return err
	}
	_ = exec.Command("/usr/bin/xattr", "-d", "com.apple.quarantine", target).Run() // none expected
	return nil
}

// isOurApp says whether p is a Harness Link app bundle (its Info.plist names our bundle id): the only kind of
// folder the first launch deletes.
func isOurApp(p string) bool {
	if p == "" || !strings.HasSuffix(p, ".app") {
		return false
	}
	b, err := os.ReadFile(filepath.Join(p, "Contents", "Info.plist"))
	return err == nil && strings.Contains(string(b), "<string>"+menubarLabel+"</string>")
}

// firstRunLog appends to the app's log (~/Library/Logs/Harness Link.log). The pairing code is never written.
func firstRunLog() func(string, ...any) {
	p := menubarLogPath()
	_ = os.MkdirAll(filepath.Dir(p), 0o755)
	return func(f string, a ...any) {
		fh, err := os.OpenFile(p, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
		if err != nil {
			return
		}
		defer fh.Close()
		fmt.Fprintf(fh, "%s %s\n", time.Now().Format("2006-01-02 15:04:05"), fmt.Sprintf(f, a...))
	}
}

// firstRunAlertFailed tells why the pairing failed: a used or expired code (download again), or another reason.
// Its button opens Settings > Devices of the server.
func firstRunAlertFailed(code string, err error, server string) {
	devices := ""
	if server != "" {
		devices = server + "/settings/devices"
	}
	button := tr("Open Settings > Devices", "Ouvrir Réglages > Devices")
	switch {
	case code == "expired" || code == "bad_code":
		firstRunAlert(tr("Code expired, download it again", "Code expiré, télécharge-la à nouveau"),
			tr("This download could pair this Mac only once, within 15 minutes. Download Harness Link again from Settings > Devices.",
				"Ce téléchargement ne pouvait associer ce Mac qu'une fois, dans les 15 minutes. Télécharge à nouveau Harness Link depuis Réglages > Devices."),
			button, devices)
	case code == "invalid":
		firstRunAlert(tr("This download is damaged, download it again", "Ce téléchargement est abîmé, télécharge-le à nouveau"),
			tr("Download Harness Link again from Settings > Devices.", "Télécharge à nouveau Harness Link depuis Réglages > Devices."),
			button, devices)
	default:
		why := ""
		if err != nil {
			why = shortErr(err)
		}
		firstRunAlert(tr("Harness Link could not pair this Mac", "Harness Link n'a pas pu associer ce Mac"),
			why+"\n\n"+tr("Download Harness Link again from Settings > Devices.", "Télécharge à nouveau Harness Link depuis Réglages > Devices."),
			button, devices)
	}
}

// firstRunAlert shows a modal alert (main thread) with OK and, when url is set, a first button that opens it.
func firstRunAlert(title, text, button, url string) {
	if _, err := purego.Dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", purego.RTLD_NOW|purego.RTLD_GLOBAL); err != nil {
		return
	}
	app := cls("NSApplication").Send(sel("sharedApplication"))
	app.Send(sel("setActivationPolicy:"), 1) // accessory, as the menu bar app (LSUIElement)
	app.Send(sel("activateIgnoringOtherApps:"), true)
	a := cls("NSAlert").Send(sel("new"))
	a.Send(sel("setMessageText:"), nsstr(title))
	a.Send(sel("setInformativeText:"), nsstr(text))
	if url != "" {
		a.Send(sel("addButtonWithTitle:"), nsstr(button))
	}
	a.Send(sel("addButtonWithTitle:"), nsstr("OK"))
	r := objc.Send[int](a, sel("runModal"))
	if url != "" && r == 1000 { // NSAlertFirstButtonReturn
		_ = exec.Command("/usr/bin/open", url).Run()
	}
}

// translocatedOriginal asks the Security framework for the original path of a translocated bundle
// (SecTranslocateCreateOriginalPathForURL); "" when it cannot say: then nothing is deleted.
func translocatedOriginal(bundle string) (orig string) {
	defer func() { // a missing symbol panics in RegisterLibFunc: no original, never a crash
		if recover() != nil {
			orig = ""
		}
	}()
	cf, err := purego.Dlopen("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", purego.RTLD_NOW|purego.RTLD_GLOBAL)
	if err != nil {
		return ""
	}
	sec, err := purego.Dlopen("/System/Library/Frameworks/Security.framework/Security", purego.RTLD_NOW|purego.RTLD_GLOBAL)
	if err != nil {
		return ""
	}
	var (
		urlCreate     func(alloc uintptr, buf *byte, n int, isDir bool) uintptr
		urlGetPath    func(url uintptr, resolve bool, buf *byte, n int) bool
		release       func(uintptr)
		isTransloc    func(url uintptr, out *bool, cferr uintptr) bool
		createOrigURL func(url uintptr, cferr uintptr) uintptr
	)
	purego.RegisterLibFunc(&urlCreate, cf, "CFURLCreateFromFileSystemRepresentation")
	purego.RegisterLibFunc(&urlGetPath, cf, "CFURLGetFileSystemRepresentation")
	purego.RegisterLibFunc(&release, cf, "CFRelease")
	purego.RegisterLibFunc(&isTransloc, sec, "SecTranslocateIsTranslocatedURL")
	purego.RegisterLibFunc(&createOrigURL, sec, "SecTranslocateCreateOriginalPathForURL")
	p := []byte(bundle)
	u := urlCreate(0, &p[0], len(p), true)
	if u == 0 {
		return ""
	}
	defer release(u)
	var yes bool
	if !isTransloc(u, &yes, 0) || !yes {
		return ""
	}
	o := createOrigURL(u, 0)
	if o == 0 {
		return ""
	}
	defer release(o)
	buf := make([]byte, 4096)
	if !urlGetPath(o, true, &buf[0], len(buf)) {
		return ""
	}
	n := 0
	for n < len(buf) && buf[n] != 0 {
		n++
	}
	orig = string(buf[:n])
	if !filepath.IsAbs(orig) || isTranslocated(orig) {
		return ""
	}
	return filepath.Clean(orig)
}
