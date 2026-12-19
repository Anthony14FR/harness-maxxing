package main

import (
	"os"
	"path/filepath"
	"sync"
	"syscall"
	"testing"
	"time"
)

func TestBusyPassesExitCode(t *testing.T) {
	cfg := t.TempDir()
	if c := cliBusy(cfg, []string{"--kind", "work", "--label", "boom", "--", "sh", "-c", "exit 3"}); c != 3 {
		t.Fatalf("code %d", c)
	}
	if l, ok := lastError(cfg); !ok || l != "boom" {
		t.Fatalf("lastError %q %v", l, ok)
	}
	if c := cliBusy(cfg, []string{"--kind", "work", "--", "true"}); c != 0 {
		t.Fatalf("code %d", c)
	}
}

func TestBusyRegistersWhileRunning(t *testing.T) {
	cfg := t.TempDir()
	done := make(chan int)
	go func() {
		done <- cliBusy(cfg, []string{"--kind", "render", "--label", "r1", "--", "sh", "-c", "sleep 1"})
	}()
	waitFor(t, func() bool {
		a := listActivities(cfg)
		return len(a) == 1 && a[0].Kind == kindRender && a[0].Label == "r1"
	})
	if c := <-done; c != 0 {
		t.Fatalf("code %d", c)
	}
	if n := len(listActivities(cfg)); n != 0 {
		t.Fatalf("after: %d", n)
	}
}

func TestBusyExclusiveRefusesSecond(t *testing.T) {
	cfg := t.TempDir()
	done := make(chan int)
	go func() {
		done <- cliBusy(cfg, []string{"--exclusive", "--kind", "render", "--label", "first", "--", "sleep", "2"})
	}()
	waitFor(t, func() bool { return len(listActivities(cfg)) == 1 })
	if c := cliBusy(cfg, []string{"--exclusive", "--kind", "render", "--", "sleep", "2"}); c != 75 {
		t.Fatalf("second: %d", c)
	}
	if n := len(listActivities(cfg)); n != 1 {
		t.Fatalf("second left an entry: %d", n)
	}
	if c := <-done; c != 0 {
		t.Fatalf("first: %d", c)
	}
}

func TestBusyExclusiveSimultaneousOnlyOneRuns(t *testing.T) {
	cfg := t.TempDir()
	var wg sync.WaitGroup
	codes := make([]int, 4)
	for i := range codes {
		wg.Add(1)
		go func() {
			defer wg.Done()
			codes[i] = cliBusy(cfg, []string{"--exclusive", "--kind", "render", "--", "sleep", "1"})
		}()
	}
	wg.Wait()
	ok := 0
	for _, c := range codes {
		if c == 0 {
			ok++
		} else if c != 75 {
			t.Fatalf("codes %v", codes)
		}
	}
	if ok != 1 {
		t.Fatalf("want exactly one winner, codes %v", codes)
	}
}

func TestBusyKeepsAwakeForItsLife(t *testing.T) {
	old := keepAwake
	defer func() { keepAwake = old }()
	var gotPID int
	stopped := false
	keepAwake = func(pid int) func() { gotPID = pid; return func() { stopped = true } }
	if c := cliBusy(t.TempDir(), []string{"--kind", "work", "--", "true"}); c != 0 {
		t.Fatalf("code %d", c)
	}
	if gotPID != os.Getpid() || !stopped {
		t.Fatalf("pid %d stopped %v", gotPID, stopped)
	}
}

func TestBusyProgressFile(t *testing.T) {
	old := progressEvery
	progressEvery = 50 * time.Millisecond
	defer func() { progressEvery = old }()
	cfg := t.TempDir()
	pf := filepath.Join(t.TempDir(), "p")
	done := make(chan int)
	go func() {
		done <- cliBusy(cfg, []string{"--kind", "render", "--progress-file", pf, "--", "sh", "-c", "echo 0.5 > " + pf + "; sleep 1"})
	}()
	waitFor(t, func() bool { a := listActivities(cfg); return len(a) == 1 && a[0].Progress == 0.5 })
	<-done
}

func TestBusyForwardsSIGTERM(t *testing.T) {
	cfg := t.TempDir()
	ready := filepath.Join(t.TempDir(), "ready")
	done := make(chan int)
	go func() {
		done <- cliBusy(cfg, []string{"--kind", "work", "--", "sh", "-c", `trap "exit 7" TERM; touch ` + ready + `; sleep 10 & wait`})
	}()
	waitFor(t, func() bool { _, err := os.Stat(ready); return err == nil })
	self, _ := os.FindProcess(os.Getpid())
	if err := self.Signal(syscall.SIGTERM); err != nil {
		t.Fatal(err)
	}
	select {
	case c := <-done:
		if c != 7 {
			t.Fatalf("code %d", c)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("busy did not exit after SIGTERM")
	}
}

func TestBusyBadArgs(t *testing.T) {
	cfg := t.TempDir()
	for _, a := range [][]string{{"--kind", "nope", "--", "true"}, {"--kind", "work"}, {"--bogus"}} {
		if c := cliBusy(cfg, a); c != 2 {
			t.Fatalf("%v: %d", a, c)
		}
	}
}

func waitFor(t *testing.T, f func() bool) {
	t.Helper()
	for i := 0; i < 100; i++ {
		if f() {
			return
		}
		time.Sleep(30 * time.Millisecond)
	}
	t.Fatal("condition not reached")
}

// An I/O error on the lock is not "busy" (audit F7): exit 1, not 75, and the command does not run.
func TestBusyLockErrorIsNotBusy(t *testing.T) {
	cfg := t.TempDir()
	os.WriteFile(filepath.Join(cfg, "activity"), []byte("a file where the folder should be"), 0o600)
	mark := filepath.Join(t.TempDir(), "ran")
	if c := cliBusy(cfg, []string{"--exclusive", "--kind", "render", "--", "touch", mark}); c != 1 {
		t.Fatalf("exit %d, want 1", c)
	}
	if _, err := os.Stat(mark); err == nil {
		t.Fatal("the command ran")
	}
}
