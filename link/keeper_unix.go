//go:build darwin || linux

package main

// The agent kept running as a child process by the background app (the Mac's menu bar app, menubar_darwin.go; the
// Linux tray app, menubar_linux.go): restarted when it stops, its live log written to menubarLogPath.

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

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
