package main

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// stageFixture returns an app path inside a temp "Applications" folder.
func stageFixture(t *testing.T) (dir, app string) {
	t.Helper()
	dir = t.TempDir()
	return dir, filepath.Join(dir, "Harness Link.app")
}

// writeApp creates a fake bundle with the given content.
func writeApp(t *testing.T, app, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Join(app, "Contents"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(app, "Contents", "x"), []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

// readApp returns the content of the fake bundle.
func readApp(t *testing.T, app string) string {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(app, "Contents", "x"))
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

// buildNew is a build func writing the "new" content.
func buildNew(d string) error {
	if err := os.MkdirAll(filepath.Join(d, "Contents"), 0o755); err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(d, "Contents", "x"), []byte("new"), 0o644)
}

// noSign is a sign func that always succeeds.
func noSign(string) error { return nil }

// assertNoLeftovers checks that neither staging folder remains.
func assertNoLeftovers(t *testing.T, dir string) {
	t.Helper()
	for _, n := range []string{".Harness Link.app.new", ".Harness Link.app.old"} {
		if _, err := os.Stat(filepath.Join(dir, n)); err == nil {
			t.Errorf("%s left behind", n)
		}
	}
}

func TestReplaceBundleSuccess(t *testing.T) {
	dir, app := stageFixture(t)
	writeApp(t, app, "old")
	if err := replaceBundle(app, buildNew, noSign); err != nil {
		t.Fatal(err)
	}
	if got := readApp(t, app); got != "new" {
		t.Fatalf("app content %q", got)
	}
	assertNoLeftovers(t, dir)
}

func TestReplaceBundleSignFailsKeepsOld(t *testing.T) {
	dir, app := stageFixture(t)
	writeApp(t, app, "old")
	err := replaceBundle(app, buildNew, func(string) error { return errors.New("boom") })
	if err == nil || !strings.Contains(err.Error(), "Terminal") || !strings.Contains(err.Error(), "harness-link background on") {
		t.Fatalf("error %v", err)
	}
	if got := readApp(t, app); got != "old" {
		t.Fatalf("old app changed: %q", got)
	}
	assertNoLeftovers(t, dir)
}

func TestReplaceBundleFirstInstall(t *testing.T) {
	dir, app := stageFixture(t)
	if err := replaceBundle(app, buildNew, noSign); err != nil {
		t.Fatal(err)
	}
	if got := readApp(t, app); got != "new" {
		t.Fatalf("app content %q", got)
	}
	assertNoLeftovers(t, dir)
}

func TestReplaceBundleCleansLeftovers(t *testing.T) {
	dir, app := stageFixture(t)
	writeApp(t, app, "old")
	writeApp(t, filepath.Join(dir, ".Harness Link.app.new"), "stale-new")
	writeApp(t, filepath.Join(dir, ".Harness Link.app.old"), "stale-old")
	if err := replaceBundle(app, buildNew, noSign); err != nil {
		t.Fatal(err)
	}
	if got := readApp(t, app); got != "new" {
		t.Fatalf("app content %q", got)
	}
	assertNoLeftovers(t, dir)
}

func TestReplaceBundleBuildFailsKeepsOld(t *testing.T) {
	dir, app := stageFixture(t)
	writeApp(t, app, "old")
	if err := replaceBundle(app, func(string) error { return errors.New("nope") }, noSign); err == nil {
		t.Fatal("expected error")
	}
	if got := readApp(t, app); got != "old" {
		t.Fatalf("old app changed: %q", got)
	}
	assertNoLeftovers(t, dir)
}

func TestReplaceBundleRecoversOldAfterCrash(t *testing.T) {
	dir, app := stageFixture(t)
	writeApp(t, filepath.Join(dir, ".Harness Link.app.old"), "old")
	err := replaceBundle(app, buildNew, func(string) error { return errors.New("boom") })
	if err == nil {
		t.Fatal("expected sign error")
	}
	if got := readApp(t, app); got != "old" {
		t.Fatalf("old app not restored: %q", got)
	}
	assertNoLeftovers(t, dir)
}
