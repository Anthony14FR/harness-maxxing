package main

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestModuleRequestRoundTrip(t *testing.T) {
	cfg := t.TempDir()
	now := time.Unix(1_800_000_000, 0)
	if err := writeModuleRequest(cfg, "install", "montage", now); err != nil {
		t.Fatal(err)
	}
	p := filepath.Join(modulesRoot(cfg), requestName)
	if st, err := os.Stat(p); err != nil || st.Mode().Perm() != 0o600 {
		t.Fatalf("request file: %v %v", st, err)
	}
	r, ok := readModuleRequest(cfg, now.Add(time.Minute))
	if !ok || r.Action != "install" || r.ID != "montage" {
		t.Fatalf("read %+v %v", r, ok)
	}
	clearModuleRequest(cfg)
	if _, ok := readModuleRequest(cfg, now); ok {
		t.Fatal("request still there after clear")
	}
}

func TestModuleRequestRefusals(t *testing.T) {
	cfg := t.TempDir()
	now := time.Unix(1_800_000_000, 0)
	if writeModuleRequest(cfg, "explode", "montage", now) == nil || writeModuleRequest(cfg, "install", "../x", now) == nil {
		t.Fatal("bad action or id accepted")
	}
	_ = writeModuleRequest(cfg, "remove", "montage", now)
	if _, ok := readModuleRequest(cfg, now.Add(11*time.Minute)); ok {
		t.Fatal("a request older than 10 minutes must be ignored")
	}
	if _, err := os.Stat(filepath.Join(modulesRoot(cfg), requestName)); !os.IsNotExist(err) {
		t.Fatal("a stale request must be deleted")
	}
	// garbage is dropped
	_ = os.WriteFile(filepath.Join(modulesRoot(cfg), requestName), []byte("{nope"), 0o600)
	if _, ok := readModuleRequest(cfg, now); ok {
		t.Fatal("garbage accepted")
	}
	if _, err := os.Stat(filepath.Join(modulesRoot(cfg), requestName)); !os.IsNotExist(err) {
		t.Fatal("garbage request must be deleted")
	}
}

func TestManifestForRequest(t *testing.T) {
	cfg := t.TempDir()
	_ = os.MkdirAll(modulesRoot(cfg), 0o700)
	_ = os.WriteFile(filepath.Join(modulesRoot(cfg), availableName), []byte(`{"modules":[{"id":"montage","version":"1.0"}]}`), 0o600)
	if m, ok := manifestFor(cfg, "montage"); !ok || m.Version != "1.0" {
		t.Fatalf("%+v %v", m, ok)
	}
	if _, ok := manifestFor(cfg, "nope"); ok {
		t.Fatal("unknown id found")
	}
}

func TestRequestWrittenDuringRunIsKept(t *testing.T) {
	cfg := t.TempDir()
	now := time.Unix(1_800_000_000, 0)
	_ = writeModuleRequest(cfg, "install", "a", now)
	a, ok := claimModuleRequest(cfg, now)
	if !ok || a.ID != "a" {
		t.Fatalf("claim A: %+v %v", a, ok)
	}
	// A is running; the person asks for B
	_ = writeModuleRequest(cfg, "remove", "b", now.Add(time.Minute))
	// A ends: nothing deletes B
	b, ok := claimModuleRequest(cfg, now.Add(2*time.Minute))
	if !ok || b.ID != "b" || b.Action != "remove" {
		t.Fatalf("B lost or wrong: %+v %v", b, ok)
	}
	if _, ok := claimModuleRequest(cfg, now.Add(2*time.Minute)); ok {
		t.Fatal("B claimed twice")
	}
}

// A request dated in the future (clock moved, forged file) is deleted, not kept for ever (final review T9).
func TestModuleRequestFromTheFutureExpires(t *testing.T) {
	cfg := t.TempDir()
	now := time.Unix(1_800_000_000, 0)
	if err := writeModuleRequest(cfg, "install", "montage", now.Add(2*time.Hour)); err != nil {
		t.Fatal(err)
	}
	if _, ok := readModuleRequest(cfg, now); ok {
		t.Fatal("future request accepted")
	}
	if _, err := os.Stat(filepath.Join(modulesRoot(cfg), requestName)); err == nil {
		t.Fatal("future request kept")
	}
	// a few seconds of clock skew are fine
	writeModuleRequest(cfg, "install", "montage", now.Add(10*time.Second))
	if _, ok := readModuleRequest(cfg, now); !ok {
		t.Fatal("small skew refused")
	}
}
