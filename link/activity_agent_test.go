package main

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func kindsOf(cfg string, kind string) []Activity {
	var out []Activity
	for _, a := range listActivities(cfg) {
		if a.Kind == kind {
			out = append(out, a)
		}
	}
	return out
}

func TestExecDeclaresWork(t *testing.T) {
	cfg := t.TempDir()
	var awakePID int
	stopped := make(chan struct{}, 1)
	old := keepAwake
	defer func() { keepAwake = old }()
	keepAwake = func(pid int) func() { awakePID = pid; return func() { stopped <- struct{}{} } }

	a := newAgent(&Config{}, newFakeBackend(), testLog)
	a.stateDir = cfg
	done := make(chan struct{})
	go func() {
		a.runExec(request{Cmd: "sleep 1", Timeout: 10})
		close(done)
	}()
	var got []Activity
	for end := time.Now().Add(800 * time.Millisecond); time.Now().Before(end) && len(got) == 0; time.Sleep(20 * time.Millisecond) {
		got = kindsOf(cfg, kindWork)
	}
	if len(got) != 1 || got[0].Label != "sleep 1" || got[0].PID != os.Getpid() {
		t.Fatalf("work activity while running: %+v", got)
	}
	<-done
	if n := len(kindsOf(cfg, kindWork)); n != 0 {
		t.Fatalf("work activity left after the command: %d", n)
	}
	if awakePID != os.Getpid() {
		t.Fatalf("keepAwake pid = %d", awakePID)
	}
	select {
	case <-stopped:
	default:
		t.Fatal("keepAwake not stopped")
	}
}

func TestShotRefreshesPilot(t *testing.T) {
	cfg := t.TempDir()
	a := newAgent(&Config{}, newFakeBackend(), testLog)
	a.stateDir = cfg
	a.serve(request{T: "shot", ID: []byte(`1`)})
	got := kindsOf(cfg, kindPilot)
	if len(got) != 1 || time.Since(got[0].Started) > 3*time.Second || got[0].PID != os.Getpid() {
		t.Fatalf("pilot activity: %+v", got)
	}
	a.serve(request{T: "shot", ID: []byte(`2`)})
	files, _ := filepath.Glob(filepath.Join(activityDir(cfg), "*-pilot-*.json"))
	if len(files) != 1 {
		t.Fatalf("pilot files = %d, want one reused", len(files))
	}
}

func TestLiveShotNoPilot(t *testing.T) {
	cfg := t.TempDir()
	a := newAgent(&Config{}, newFakeBackend(), testLog)
	a.stateDir = cfg
	a.serve(request{T: "shot", Live: true})
	if n := len(kindsOf(cfg, kindPilot)); n != 0 {
		t.Fatalf("live shot made a pilot activity")
	}
}
