package main

import (
	"os"
	"path/filepath"
	"testing"
)

// mkApp makes a bundle with an Info.plist naming the bundle id (as the AppleScript applet's plist does).
func mkApp(t *testing.T, dir, name, id string) string {
	app := filepath.Join(dir, name)
	c := filepath.Join(app, "Contents")
	if err := os.MkdirAll(c, 0o755); err != nil {
		t.Fatal(err)
	}
	plist := "<?xml version=\"1.0\"?>\n<plist><dict>\n\t<key>CFBundleName</key><string>Harness Link</string>\n" +
		"\t<key>CFBundleIdentifier</key>\n\t<string>" + id + "</string>\n</dict></plist>\n"
	if err := os.WriteFile(filepath.Join(c, "Info.plist"), []byte(plist), 0o644); err != nil {
		t.Fatal(err)
	}
	return app
}

// Only a bundle with our id is removed, the process is stopped first, other bundles stay.
func TestRemoveLegacyApps(t *testing.T) {
	d := t.TempDir()
	ours := mkApp(t, d, "ours.app", menubarLabel)
	other := mkApp(t, d, "other.app", "com.example.other")
	var stopped []string
	removed, err := removeLegacyApps([]string{ours, other, filepath.Join(d, "missing.app")},
		func(a string) { stopped = append(stopped, a) })
	if err != nil || len(removed) != 1 || removed[0] != ours || len(stopped) != 1 {
		t.Fatalf("removed %v stopped %v err %v", removed, stopped, err)
	}
	if _, e := os.Stat(ours); e == nil {
		t.Fatal("ours not removed")
	}
	if _, e := os.Stat(other); e != nil {
		t.Fatal("wrong bundle removed")
	}
	if !bundleHasID(other, "com.example.other") || bundleHasID(other, menubarLabel) {
		t.Fatal("bundleHasID")
	}
}

// Only executables inside the legacy bundle match: not the new app, not a command line that names the path, not
// this process nor its parent.
func TestPidsRunningFrom(t *testing.T) {
	app := "/Applications/Harness Link.app"
	ps := "  10 /Applications/Harness Link.app/Contents/MacOS/Harness Link\n" +
		"  11 /Users/m/Applications/Harness Link.app/Contents/MacOS/Harness Link\n" +
		"  12 tail\n" + // comm is only the executable: a tail of the path shows as "tail"
		"  13 /usr/bin/tail /Applications/Harness Link.app/Contents/x\n" +
		"  14 /Applications/Harness Link.app/Contents/MacOS/Harness Link\n" +
		"  15 /Applications/Harness Link.app/Contents/MacOS/Harness Link\n" +
		"  16 /ApplicationsXHarness Link.app/Contents/MacOS/Harness Link\n"
	got := pidsRunningFrom(ps, app, 14, 15)
	if len(got) != 1 || got[0] != 10 {
		t.Fatalf("got %v, want [10]", got)
	}
}
