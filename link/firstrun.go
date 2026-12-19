package main

// First launch of the Mac app downloaded from Harness (Settings > Devices > Download Harness Link for Mac): the zip
// holds Harness Link.app with Contents/Resources/pairing.json ({"server", "code"}, a one-time 15-minute code). Opened
// from Downloads, the app pairs with that server, installs itself in ~/Applications (signed with the local
// certificate, like `background on`), installs ~/.local/bin/harness-link, starts the LaunchAgent and quits; the copy
// in ~/Applications then runs the menu bar. This file holds the plan (pure, tested on every OS); the steps run in
// firstrun_darwin.go.

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
)

const pairingFileName = "pairing.json" // in Contents/Resources of the downloaded app

// pairingFile is Contents/Resources/pairing.json. Code is a secret: never logged, never copied to ~/Applications.
type pairingFile struct {
	Server string `json:"server"`
	Code   string `json:"code"`
}

// configState is what the plan needs to know about this Mac.
type configState struct {
	Servers    []string // the Harness Maxxing this Mac is paired with (servers.json and config.json)
	Original   string   // the bundle the person opened, when the app runs translocated ("" unknown: never deleted)
	PairFailed string   // the pairing was tried and refused (pair error code, or why it failed): show it, stop
}

// firstRunStep is one step of the first launch, run in the order of the plan.
type firstRunStep string

const (
	stepPair               firstRunStep = "pair"               // exchange the code for a pairing (no retry on a refusal)
	stepDeletePairing      firstRunStep = "deletePairing"      // remove pairing.json from the opened app (if writable)
	stepCopyToApplications firstRunStep = "copyToApplications" // build ~/Applications/Harness Link.app from this program
	stepSign               firstRunStep = "sign"               // sign that bundle with the local certificate (staged)
	stepInstallCLI         firstRunStep = "installCLI"         // ~/.local/bin/harness-link = this program (atomic)
	stepLaunchAgent        firstRunStep = "launchAgent"        // write the LaunchAgent that opens the app at login
	stepRelaunch           firstRunStep = "relaunch"           // replace a running menu bar app, start the installed one
	stepDeleteOriginal     firstRunStep = "deleteOriginal"     // remove the downloaded app (its original path only)
	stepShowExpired        firstRunStep = "showExpired"        // tell why the pairing failed, link to Settings > Devices
)

// appBundleOf returns the .app bundle that holds exe (…/X.app/Contents/MacOS/exe), "" when exe is not in one.
func appBundleOf(exe string) string {
	macos := filepath.Dir(exe)
	contents := filepath.Dir(macos)
	bundle := filepath.Dir(contents)
	if filepath.Base(macos) != "MacOS" || filepath.Base(contents) != "Contents" || !strings.HasSuffix(bundle, ".app") {
		return ""
	}
	return bundle
}

// installedAppPath is where the app is installed for the user home (menubarApp on the Mac).
func installedAppPath(home string) string {
	return filepath.Join(home, "Applications", "Harness Link.app")
}

// isTranslocated says whether the bundle runs from an App Translocation mount (a quarantined app opened where it
// was downloaded: macOS runs it from a random read-only folder).
func isTranslocated(bundle string) bool {
	return strings.Contains(bundle, "/AppTranslocation/")
}

// firstRunOriginal is the downloaded bundle to delete once installed: the bundle exe runs from, or, translocated,
// the original path macOS gave (cfg.Original); "" when unknown or when it is the installed app.
func firstRunOriginal(exe, home string, cfg configState) string {
	bundle := appBundleOf(exe)
	if bundle == "" {
		return ""
	}
	orig := bundle
	if isTranslocated(bundle) {
		orig = cfg.Original
	}
	if orig == "" || !strings.HasSuffix(orig, ".app") || samePath(orig, installedAppPath(home)) {
		return ""
	}
	return orig
}

// firstRunPlan lists the steps of the first launch of the app exe (nil: not a first launch, the menu bar starts as
// usual). pairing is the content of pairing.json (nil: none in the bundle). After a refused pairing (cfg.PairFailed)
// only the code is erased and the reason shown: no new attempt, nothing installed. Already paired with the same
// server: the app is updated, the code is not used. Paired with other servers: they stay, this one is added.
func firstRunPlan(exe, home string, cfg configState, pairing *pairingFile) []firstRunStep {
	bundle := appBundleOf(exe)
	if bundle == "" || (pairing == nil && cfg.PairFailed == "") {
		return nil
	}
	if cfg.PairFailed != "" {
		return []firstRunStep{stepDeletePairing, stepShowExpired}
	}
	var plan []firstRunStep
	paired := false
	for _, s := range cfg.Servers {
		if sameServer(s, pairing.Server) {
			paired = true
			break
		}
	}
	if !paired {
		plan = append(plan, stepPair)
	}
	plan = append(plan, stepDeletePairing)
	inApplications := samePath(bundle, installedAppPath(home))
	if !inApplications {
		plan = append(plan, stepCopyToApplications)
	}
	plan = append(plan, stepSign, stepInstallCLI, stepLaunchAgent, stepRelaunch)
	if !inApplications && firstRunOriginal(exe, home, cfg) != "" {
		plan = append(plan, stepDeleteOriginal)
	}
	return plan
}

// readPairingFile reads Contents/Resources/pairing.json of bundle: (nil, nil) when there is none. Errors never
// quote the file (it holds the code).
func readPairingFile(bundle string) (*pairingFile, error) {
	b, err := os.ReadFile(filepath.Join(bundle, "Contents", "Resources", pairingFileName))
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, errors.New("pairing.json cannot be read")
	}
	var p pairingFile
	if json.Unmarshal(b, &p) != nil {
		return nil, errors.New("pairing.json is not valid JSON")
	}
	srv, err := validateServer(p.Server)
	if err != nil {
		return nil, errors.New("pairing.json: " + err.Error())
	}
	p.Server, p.Code = srv, strings.TrimSpace(p.Code)
	if p.Code == "" || len(p.Code) > 128 {
		return nil, errors.New("pairing.json has no valid pairing code")
	}
	return &p, nil
}

// erasePairingCode deletes Contents/Resources/pairing.json (the one-time code, a secret) from the running bundle and,
// when the app runs translocated, from the original bundle too (the translocated view is a read-only mount: the file
// would stay in Downloads). The original is only touched when it is known and ours (isOurs, the Info.plist check).
// A missing file is fine; failures are returned by path kind, never quoting the file or the code. One helper for
// every exit path of the first run.
func erasePairingCode(bundle, original string, isOurs func(string) bool, remove func(string) error) []string {
	var left []string
	paths := []struct{ label, bundle string }{{"downloaded app", bundle}}
	if original != "" && original != bundle && isOurs(original) {
		paths = append(paths, struct{ label, bundle string }{"original app", original})
	}
	for _, p := range paths {
		err := remove(filepath.Join(p.bundle, "Contents", "Resources", pairingFileName))
		if err != nil && !errors.Is(err, os.ErrNotExist) {
			left = append(left, p.label)
		}
	}
	return left
}

// pairingLeftOver lists, by path kind, the bundles that still hold pairing.json (the same bundles erasePairingCode
// touches). Called once at the end of the first run: a file that a failed erase left in a bundle which the
// delete-original step then removed is not "left" any more, so the log only reports what really stays on disk.
func pairingLeftOver(bundle, original string, isOurs func(string) bool) []string {
	var left []string
	if _, err := os.Stat(filepath.Join(bundle, "Contents", "Resources", pairingFileName)); err == nil {
		left = append(left, "downloaded app")
	}
	if original != "" && original != bundle && isOurs(original) {
		if _, err := os.Stat(filepath.Join(original, "Contents", "Resources", pairingFileName)); err == nil {
			left = append(left, "original app")
		}
	}
	return left
}
