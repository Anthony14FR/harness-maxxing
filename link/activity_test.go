package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestActivitiesRoundTrip(t *testing.T) {
	cfg := t.TempDir()
	a := Activity{Kind: kindRender, Label: "pub-polar", PID: os.Getpid(), Started: time.Now().UTC().Truncate(time.Second), Progress: -1}
	remove, err := writeActivity(cfg, a)
	if err != nil {
		t.Fatal(err)
	}
	got := listActivities(cfg)
	if len(got) != 1 || got[0].Label != "pub-polar" || got[0].Kind != kindRender || got[0].Progress != -1 || !got[0].Started.Equal(a.Started) {
		t.Fatalf("round trip: %+v", got)
	}
	// two activities of the same kind in one process do not collide
	remove2, _ := writeActivity(cfg, Activity{Kind: kindRender, Label: "two", PID: os.Getpid(), Started: time.Now(), Progress: -1})
	if n := len(listActivities(cfg)); n != 2 {
		t.Fatalf("want 2, got %d", n)
	}
	if err := setProgress(cfg, os.Getpid(), kindRender, 0.5); err != nil {
		t.Fatal(err)
	}
	for _, x := range listActivities(cfg) {
		if x.Progress != 0.5 {
			t.Fatalf("progress not set: %+v", x)
		}
	}
	remove2()
	remove()
	if n := len(listActivities(cfg)); n != 0 {
		t.Fatalf("after remove: %d", n)
	}
}

func TestActivitiesDropDeadPID(t *testing.T) {
	cfg := t.TempDir()
	c := exec.Command("sleep", "0")
	if err := c.Run(); err != nil {
		t.Skip("sleep unavailable")
	}
	if _, err := writeActivity(cfg, Activity{Kind: kindRender, Label: "dead", PID: c.Process.Pid, Started: time.Now(), Progress: -1}); err != nil {
		t.Fatal(err)
	}
	if got := listActivities(cfg); len(got) != 0 {
		t.Fatalf("dead PID listed: %+v", got)
	}
	files, _ := filepath.Glob(filepath.Join(activityDir(cfg), "*.json"))
	if len(files) != 0 {
		t.Fatalf("stale file kept: %v", files)
	}
}

func TestPilotExpires(t *testing.T) {
	cfg := t.TempDir()
	writeActivity(cfg, Activity{Kind: kindPilot, PID: os.Getpid(), Started: time.Now().Add(-4 * time.Second), Progress: -1})
	if got := listActivities(cfg); len(got) != 0 {
		t.Fatalf("stale pilot listed: %+v", got)
	}
	writeActivity(cfg, Activity{Kind: kindPilot, PID: os.Getpid(), Started: time.Now(), Progress: -1})
	if got := listActivities(cfg); len(got) != 1 {
		t.Fatalf("fresh pilot missing: %+v", got)
	}
}

func TestErrorMarker(t *testing.T) {
	cfg := t.TempDir()
	if _, ok := lastError(cfg); ok {
		t.Fatal("unexpected error marker")
	}
	if err := markError(cfg, "pub-polar"); err != nil {
		t.Fatal(err)
	}
	if l, ok := lastError(cfg); !ok || l != "pub-polar" {
		t.Fatalf("got %q %v", l, ok)
	}
	// the marker is not an activity
	if got := listActivities(cfg); len(got) != 0 {
		t.Fatalf("error.json listed: %+v", got)
	}
	if err := clearError(cfg); err != nil {
		t.Fatal(err)
	}
	if _, ok := lastError(cfg); ok {
		t.Fatal("marker not cleared")
	}
}
