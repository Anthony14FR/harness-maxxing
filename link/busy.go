package main

import (
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// exitBusy is the exit code of `busy --exclusive` when another job of the same kind is running (EX_TEMPFAIL). An
// error while taking the lock (the activity folder cannot be written) is not "busy": it exits with 1 (audit F7), so a
// script reports it instead of waiting or falling back as if a job were running.
const exitBusy = 75

// progressEvery is how often the --progress-file is read (a variable so tests can speed it up).
var progressEvery = 2 * time.Second

const busyUsage = "Usage: harness-link busy --kind render|transcribe|install|work [--label TEXT] [--exclusive] [--progress-file FILE] -- COMMAND [ARGS...]\n"

// cliBusy runs `harness-link busy ...`: it registers an activity, keeps the Mac awake, runs the command with this
// process's stdio, forwards SIGINT/SIGTERM to it and returns its exit code.
func cliBusy(cfg string, args []string) int {
	kind, label, progressFile, exclusive := "", "", "", false
	i := 0
parse:
	for ; i < len(args); i++ {
		switch a := args[i]; a {
		case "--":
			i++
			break parse
		case "--exclusive":
			exclusive = true
		case "--kind", "--label", "--progress-file":
			if i+1 >= len(args) {
				cliOutput(busyUsage)
				return 2
			}
			i++
			switch a {
			case "--kind":
				kind = args[i]
			case "--label":
				label = args[i]
			default:
				progressFile = args[i]
			}
		default:
			cliOutput(busyUsage)
			return 2
		}
	}
	cmdArgs := args[i:]
	switch kind {
	case kindRender, kindTranscribe, kindInstall, kindWork:
	default:
		cliOutput(busyUsage)
		return 2
	}
	if len(cmdArgs) == 0 {
		cliOutput(busyUsage)
		return 2
	}
	if label == "" {
		label = cmdArgs[0]
	}

	pid := os.Getpid()
	now := time.Now().UTC()
	id := fmt.Sprintf("%d-%d", pid, now.UnixNano())
	if exclusive {
		// The per-kind lock file (O_EXCL, so creation is atomic) is the commit point: of two jobs started at the
		// same instant exactly one gets it. A lock whose holder died is stale and taken over; that takeover is the
		// only (crash-only) window where two jobs could both win. Nothing is registered before the lock is held,
		// so a losing job never leaves a transient entry that a winner could mistake for a rival.
		release, holder, ok, lerr := lockKind(cfg, kind, pid, label)
		if lerr != nil {
			cliOutput("Harness Link: cannot take the " + kind + " lock: " + lerr.Error() + "\n")
			return 1
		}
		if !ok {
			cliOutput(fmt.Sprintf("another %s is running: %s\n", kind, holder))
			return exitBusy
		}
		defer release() // deferred first, so it runs after the activity is removed
		// Also refuse when the agent or another tool registered a job of that kind without the lock.
		for _, o := range listActivities(cfg) {
			if o.Kind == kind {
				cliOutput(fmt.Sprintf("another %s is running: %s\n", kind, o.Label))
				return exitBusy
			}
		}
	}
	remove, err := writeActivity(cfg, Activity{Kind: kind, Label: label, PID: pid, Started: now, Progress: -1, ID: id})
	if err != nil {
		cliOutput("Harness Link: cannot record the activity: " + err.Error() + "\n")
		return 1
	}
	defer remove()

	cmd := exec.Command(cmdArgs[0], cmdArgs[1:]...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	sigs := make(chan os.Signal, 4)
	signal.Notify(sigs, syscall.SIGINT, syscall.SIGTERM)
	defer signal.Stop(sigs)
	if err := cmd.Start(); err != nil {
		cliOutput("Harness Link: cannot run " + cmdArgs[0] + ": " + err.Error() + "\n")
		markError(cfg, label)
		return 127
	}
	stopAwake := keepAwake(pid)
	defer stopAwake()

	readProgress := func() {
		if progressFile == "" {
			return
		}
		if b, err := os.ReadFile(progressFile); err == nil {
			if p, err := strconv.ParseFloat(strings.TrimSpace(string(b)), 64); err == nil && p >= 0 && p <= 1 {
				setProgress(cfg, pid, kind, p)
			}
		}
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	tick := time.NewTicker(progressEvery)
	defer tick.Stop()
	for {
		select {
		case s := <-sigs:
			cmd.Process.Signal(s)
		case <-tick.C:
			readProgress()
		case err := <-done:
			readProgress()
			code := 0
			if err != nil {
				code = 1
				if ee, ok := err.(*exec.ExitError); ok {
					code = ee.ExitCode()
					if code < 0 { // killed by a signal
						code = 128 + 9
						if ws, ok := ee.Sys().(syscall.WaitStatus); ok && ws.Signaled() {
							code = 128 + int(ws.Signal())
						}
					}
				}
			}
			if code != 0 {
				markError(cfg, label)
			}
			return code
		}
	}
}

// lockKind takes <config>/activity/lock-<kind>; when it is held by a live process it returns that holder's label.
// err is an I/O failure (not "busy"). A lock written before the last boot is stale whatever its PID (final review M1).
func lockKind(cfg, kind string, pid int, label string) (release func(), holder string, ok bool, err error) {
	path := filepath.Join(activityDir(cfg), "lock-"+kind)
	if err := os.MkdirAll(activityDir(cfg), 0o700); err != nil {
		return nil, "", false, err
	}
	body := fmt.Sprintf("%d\n%s", pid, label)
	boot := bootTime()
	for try := 0; try < 3; try++ {
		f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
		if err == nil {
			f.WriteString(body)
			f.Close()
			return func() { os.Remove(path) }, "", true, nil
		}
		if !os.IsExist(err) {
			return nil, "", false, err // not a holder: the folder cannot be written
		}
		data, rerr := os.ReadFile(path)
		if rerr != nil {
			continue // released meanwhile
		}
		first, rest, _ := strings.Cut(string(data), "\n")
		if hp, _ := strconv.Atoi(first); hp > 0 && pidAlive(hp) && !beforeBoot(boot, time.Time{}, path) {
			return nil, rest, false, nil
		}
		if first == "" { // being written by a live holder: not stale yet
			time.Sleep(20 * time.Millisecond)
			continue
		}
		os.Remove(path) // holder is dead (or from before the last boot)
	}
	return nil, "another job", false, nil
}
