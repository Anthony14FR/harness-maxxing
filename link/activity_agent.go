package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// Activities declared by the agent itself (see activity.go): its own commands, renders and Claude's screen
// actions. Writing them never makes an action fail: errors are only logged.

// declare registers an activity of this process and keeps the Mac awake while it lasts; the returned func ends both.
func (a *agent) declare(kind, label string) (end func()) {
	stopAwake := keepAwake(os.Getpid())
	remove := func() {}
	if a.stateDir != "" {
		var err error
		remove, err = writeActivity(a.stateDir, Activity{Kind: kind, Label: label, PID: os.Getpid(), Started: time.Now(), Progress: -1})
		if err != nil {
			a.logf("cannot declare the activity: %v", err)
		}
	}
	return func() {
		remove()
		stopAwake()
	}
}

// refreshPilot marks "Claude is acting" for a few seconds: one file per agent process, rewritten on every action.
func (a *agent) refreshPilot() {
	if a.stateDir == "" {
		return
	}
	pid := os.Getpid()
	data, err := json.Marshal(Activity{Kind: kindPilot, Label: "Harness", PID: pid, Started: time.Now(), Progress: -1})
	if err == nil {
		err = writeActivityFile(filepath.Join(activityDir(a.stateDir), strconv.Itoa(pid)+"-"+kindPilot+"-0.json"), data)
	}
	if err != nil {
		a.logf("cannot refresh the pilot activity: %v", err)
	}
}

// flagError tells the menu bar that the last job failed.
func (a *agent) flagError(label string) {
	if a.stateDir == "" {
		return
	}
	if err := markError(a.stateDir, label); err != nil {
		a.logf("cannot flag the error: %v", err)
	}
}

// firstRunes is the first n characters of s, newlines shown as spaces.
func firstRunes(s string, n int) string {
	r := []rune(strings.Join(strings.Fields(s), " "))
	if len(r) > n {
		r = r[:n]
	}
	return string(r)
}
