package main

import (
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

const frHome = "/Users/test"

var frPairing = &pairingFile{Server: "https://h.example.com", Code: "ABCD-1234"}

func frExe(bundle string) string { return filepath.Join(bundle, "Contents", "MacOS", "Harness Link") }

func TestFirstRunFromDownloads(t *testing.T) {
	exe := frExe(frHome + "/Downloads/Harness Link.app")
	got := firstRunPlan(exe, frHome, configState{}, frPairing)
	want := []firstRunStep{stepPair, stepDeletePairing, stepCopyToApplications, stepSign, stepInstallCLI,
		stepLaunchAgent, stepRelaunch, stepDeleteOriginal}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("plan = %v, want %v", got, want)
	}
	if o := firstRunOriginal(exe, frHome, configState{}); o != frHome+"/Downloads/Harness Link.app" {
		t.Fatalf("original = %q", o)
	}
}

func TestFirstRunAlreadyPairedKeepsPairing(t *testing.T) {
	exe := frExe(frHome + "/Downloads/Harness Link.app")
	st := configState{Servers: []string{"https://H.example.com/"}} // same server, other case and a slash
	got := firstRunPlan(exe, frHome, st, frPairing)
	if hasStep(got, stepPair) {
		t.Fatalf("already paired: no new pairing expected, plan %v", got)
	}
	for _, s := range []firstRunStep{stepDeletePairing, stepCopyToApplications, stepSign, stepLaunchAgent, stepRelaunch} {
		if !hasStep(got, s) {
			t.Fatalf("plan %v lacks %s (the app is still updated)", got, s)
		}
	}
}

func TestFirstRunPairedWithAnotherServerAddsIt(t *testing.T) {
	exe := frExe(frHome + "/Downloads/Harness Link.app")
	st := configState{Servers: []string{"https://other.example.com"}}
	got := firstRunPlan(exe, frHome, st, frPairing)
	if !hasStep(got, stepPair) || !hasStep(got, stepDeletePairing) {
		t.Fatalf("another server: this one is added, plan %v", got)
	}
}

func TestFirstRunExpiredCode(t *testing.T) {
	exe := frExe(frHome + "/Downloads/Harness Link.app")
	for _, code := range []string{"expired", "bad_code"} {
		got := firstRunPlan(exe, frHome, configState{PairFailed: code}, frPairing)
		want := []firstRunStep{stepDeletePairing, stepShowExpired}
		if !reflect.DeepEqual(got, want) {
			t.Fatalf("%s: plan = %v, want %v (no new attempt, nothing installed)", code, got, want)
		}
	}
}

func TestFirstRunFromApplicationsSkipsCopy(t *testing.T) {
	exe := frExe(frHome + "/Applications/Harness Link.app")
	got := firstRunPlan(exe, frHome, configState{}, frPairing)
	want := []firstRunStep{stepPair, stepDeletePairing, stepSign, stepInstallCLI, stepLaunchAgent, stepRelaunch}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("plan = %v, want %v", got, want)
	}
	// without pairing.json the installed app just starts (the LaunchAgent, a click in Finder)
	if p := firstRunPlan(exe, frHome, configState{}, nil); p != nil {
		t.Fatalf("no pairing.json: normal start expected, plan %v", p)
	}
}

func TestFirstRunTranslocated(t *testing.T) {
	bundle := "/private/var/folders/ab/xyz/T/AppTranslocation/0F3A-11/d/Harness Link.app"
	exe := frExe(bundle)
	got := firstRunPlan(exe, frHome, configState{}, frPairing)
	if !hasStep(got, stepCopyToApplications) || hasStep(got, stepDeleteOriginal) {
		t.Fatalf("translocated, original unknown: copy but never delete a guessed path, plan %v", got)
	}
	st := configState{Original: frHome + "/Downloads/Harness Link.app"}
	got = firstRunPlan(exe, frHome, st, frPairing)
	if !hasStep(got, stepDeleteOriginal) || firstRunOriginal(exe, frHome, st) != st.Original {
		t.Fatalf("translocated, original known: deleted, plan %v", got)
	}
	// an "original" that is the installed app is never deleted
	st = configState{Original: frHome + "/Applications/Harness Link.app"}
	if got = firstRunPlan(exe, frHome, st, frPairing); hasStep(got, stepDeleteOriginal) {
		t.Fatalf("the installed app given as original: kept, plan %v", got)
	}
}

func TestFirstRunNotABundle(t *testing.T) {
	if p := firstRunPlan("/usr/local/bin/harness-link", frHome, configState{}, frPairing); p != nil {
		t.Fatalf("outside an app bundle: no first run, plan %v", p)
	}
}

func TestReadPairingFile(t *testing.T) {
	bundle := filepath.Join(t.TempDir(), "Harness Link.app")
	res := filepath.Join(bundle, "Contents", "Resources")
	if p, err := readPairingFile(bundle); p != nil || err != nil {
		t.Fatalf("missing file: (nil, nil) expected, got %v %v", p, err)
	}
	if err := os.MkdirAll(res, 0o755); err != nil {
		t.Fatal(err)
	}
	write := func(s string) {
		if err := os.WriteFile(filepath.Join(res, pairingFileName), []byte(s), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	write(`{"server":"https://h.example.com/","code":"SECRET-42"}`)
	p, err := readPairingFile(bundle)
	if err != nil || p == nil || p.Server != "https://h.example.com" || p.Code != "SECRET-42" {
		t.Fatalf("got %+v %v", p, err)
	}
	for _, bad := range []string{`{"server":"http://h.example.com","code":"SECRET-42"}`, `{"server":"https://h","code":""}`, `nope SECRET-42`} {
		write(bad)
		p, err := readPairingFile(bundle)
		if p != nil || err == nil {
			t.Fatalf("%s: refused expected, got %+v", bad, p)
		}
		if strings.Contains(err.Error(), "SECRET-42") {
			t.Fatalf("the error shows the code: %v", err)
		}
	}
}

func hasStep(plan []firstRunStep, s firstRunStep) bool {
	for _, x := range plan {
		if x == s {
			return true
		}
	}
	return false
}

// writePairing makes <dir>/Harness Link.app with a pairing.json and (when ours) an Info.plist naming our bundle.
func writePairing(t *testing.T, dir string, _ bool) string {
	t.Helper()
	app := filepath.Join(dir, "Harness Link.app")
	res := filepath.Join(app, "Contents", "Resources")
	if err := os.MkdirAll(res, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(res, pairingFileName), []byte(`{"server":"x","code":"SECRET"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	return app
}

func pairingExists(app string) bool {
	_, err := os.Stat(filepath.Join(app, "Contents", "Resources", pairingFileName))
	return err == nil
}

// The translocated copy and the original in Downloads both lose the code.
func TestErasePairingCodeBothBundles(t *testing.T) {
	a, b := writePairing(t, t.TempDir(), true), writePairing(t, t.TempDir(), true)
	left := erasePairingCode(a, b, func(string) bool { return true }, os.Remove)
	if len(left) != 0 || pairingExists(a) || pairingExists(b) {
		t.Fatalf("left %v, still there: %v %v", left, pairingExists(a), pairingExists(b))
	}
	// second call: files already gone, not an error
	if left := erasePairingCode(a, b, func(string) bool { return true }, os.Remove); len(left) != 0 {
		t.Fatalf("not-exist reported: %v", left)
	}
}

// An original that is not ours, or unknown, is never touched.
func TestErasePairingCodeSkipsForeignOriginal(t *testing.T) {
	a, b := writePairing(t, t.TempDir(), false), writePairing(t, t.TempDir(), false)
	erasePairingCode(a, b, func(string) bool { return false }, os.Remove)
	if pairingExists(a) || !pairingExists(b) {
		t.Fatalf("foreign original touched: %v %v", pairingExists(a), pairingExists(b))
	}
	erasePairingCode(a, "", func(string) bool { t.Fatal("asked about an empty original"); return true }, os.Remove)
}

// A read-only translocated copy fails, the original is still erased, and the report never holds the code.
func TestErasePairingCodeReadOnlyBundle(t *testing.T) {
	a, b := writePairing(t, t.TempDir(), true), writePairing(t, t.TempDir(), true)
	remove := func(p string) error {
		if strings.HasPrefix(p, a) {
			return os.ErrPermission
		}
		return os.Remove(p)
	}
	left := erasePairingCode(a, b, func(string) bool { return true }, remove)
	if !reflect.DeepEqual(left, []string{"downloaded app"}) || pairingExists(b) || !pairingExists(a) {
		t.Fatalf("left %v", left)
	}
	if strings.Contains(strings.Join(left, " "), "SECRET") {
		t.Fatal("code leaked")
	}
}

// pairingLeftOver reports only the bundles that still hold pairing.json (after a delete-original it reports none).
func TestPairingLeftOver(t *testing.T) {
	dir := t.TempDir()
	mk := func(name string) string {
		b := filepath.Join(dir, name)
		r := filepath.Join(b, "Contents", "Resources")
		if err := os.MkdirAll(r, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(r, pairingFileName), []byte("{}"), 0o600); err != nil {
			t.Fatal(err)
		}
		return b
	}
	a, o := mk("a.app"), mk("o.app")
	yes := func(string) bool { return true }
	if left := pairingLeftOver(a, o, yes); len(left) != 2 {
		t.Fatalf("want 2 left, got %v", left)
	}
	os.RemoveAll(o) // the original is deleted by the delete-original step
	if left := pairingLeftOver(a, o, yes); len(left) != 1 || left[0] != "downloaded app" {
		t.Fatalf("want only the downloaded app, got %v", left)
	}
}
