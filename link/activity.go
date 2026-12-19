package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sync/atomic"
	"time"
)

// Activity registry: one small JSON file per running job in <config>/activity. The menu bar app reads it to pick
// its icon and to keep the Mac awake; a file whose process is gone is ignored and deleted.

const (
	kindRender     = "render"
	kindTranscribe = "transcribe"
	kindInstall    = "install"
	kindPilot      = "pilot"
	kindWork       = "work"
)

// pilotFreshness is how long a "pilot" activity stays valid without being refreshed.
const pilotFreshness = 3 * time.Second

const errorFile = "error.json"

type Activity struct {
	Kind     string    `json:"kind"`
	Label    string    `json:"label"`
	PID      int       `json:"pid"`
	Started  time.Time `json:"started"`
	Progress float64   `json:"progress"`     // -1 = unknown
	ID       string    `json:"id,omitempty"` // unique per registration; lets a process tell its own entry from another's
}

var activitySeq atomic.Int64

func activityDir(cfg string) string { return filepath.Join(cfg, "activity") }

// writeActivityFile writes data atomically (config.go's writeFileAtomic), creating the directory first.
func writeActivityFile(path string, data []byte) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	return writeFileAtomic(path, data, 0o600)
}

// writeActivity records a, in <pid>-<kind>-<n>.json (n is a per-process counter, so one process can run several
// jobs of the same kind). The returned func deletes the file.
func writeActivity(cfg string, a Activity) (remove func(), err error) {
	data, err := json.Marshal(a)
	if err != nil {
		return func() {}, err
	}
	path := filepath.Join(activityDir(cfg), fmt.Sprintf("%d-%s-%d.json", a.PID, a.Kind, activitySeq.Add(1)))
	if err := writeActivityFile(path, data); err != nil {
		return func() {}, err
	}
	return func() { os.Remove(path) }, nil
}

// setProgress updates every activity file of this pid and kind.
func setProgress(cfg string, pid int, kind string, p float64) error {
	files, _ := filepath.Glob(filepath.Join(activityDir(cfg), fmt.Sprintf("%d-%s-*.json", pid, kind)))
	var firstErr error
	for _, f := range files {
		var a Activity
		data, err := os.ReadFile(f)
		if err == nil {
			err = json.Unmarshal(data, &a)
		}
		if err == nil {
			a.Progress = p
			if data, err = json.Marshal(a); err == nil {
				err = writeActivityFile(f, data)
			}
		}
		if err != nil && firstErr == nil {
			firstErr = err
		}
	}
	return firstErr
}

// listActivities returns the live activities; files of dead processes (and stale pilot ones) are deleted, and so are
// files written before the last boot (final review M1: after a reboot their PID may belong to another process).
func listActivities(cfg string) []Activity {
	files, _ := filepath.Glob(filepath.Join(activityDir(cfg), "*.json"))
	boot := bootTime()
	var out []Activity
	for _, f := range files {
		if filepath.Base(f) == errorFile || filepath.Base(f) == pilotBannerFile {
			continue
		}
		data, err := os.ReadFile(f)
		if err != nil {
			continue
		}
		var a Activity
		if json.Unmarshal(data, &a) != nil || a.Kind == "" {
			os.Remove(f)
			continue
		}
		if !pidAlive(a.PID) || (a.Kind == kindPilot && time.Since(a.Started) > pilotFreshness) || beforeBoot(boot, a.Started, f) {
			os.Remove(f)
			continue
		}
		out = append(out, a)
	}
	return out
}

// markError flags that the last job failed; the menu bar shows it until clearError.
func markError(cfg string, label string) error {
	data, err := json.Marshal(map[string]any{"label": label, "at": time.Now().UTC().Format(time.RFC3339)})
	if err != nil {
		return err
	}
	return writeActivityFile(filepath.Join(activityDir(cfg), errorFile), data)
}

func lastError(cfg string) (label string, ok bool) {
	data, err := os.ReadFile(filepath.Join(activityDir(cfg), errorFile))
	if err != nil {
		return "", false
	}
	var m struct {
		Label string `json:"label"`
	}
	if json.Unmarshal(data, &m) != nil {
		return "", false
	}
	return m.Label, true
}

func clearError(cfg string) error {
	if err := os.Remove(filepath.Join(activityDir(cfg), errorFile)); err != nil && !os.IsNotExist(err) {
		return err
	}
	return nil
}

// beforeBoot reports whether a job started (or its file was last written) before the last boot: such a file is a
// leftover of before a reboot. An unknown boot time (zero) never says so.
func beforeBoot(boot, started time.Time, file string) bool {
	if boot.IsZero() {
		return false
	}
	if !started.IsZero() && started.Before(boot) {
		return true
	}
	st, err := os.Stat(file)
	return err == nil && st.ModTime().Before(boot)
}

// pilotBannerFile is the banner state of the menu bar app ("Claude is driving this Mac"), written by the agent from the
// server's "state" frames; it is not an activity (listActivities skips it).
const pilotBannerFile = "pilot-banner.json"

// pilotBanner: Claude drives this Mac since Since (agent process PID); DoneAt set = its turn ended at that time.
type pilotBanner struct {
	PID    int       `json:"pid"`
	Since  time.Time `json:"since"`
	DoneAt time.Time `json:"done_at,omitempty"`
	Accent string    `json:"accent,omitempty"` // Harness's accent (menustate.go bannerColor)
}

// writePilotBanner records b atomically in the activity folder.
func writePilotBanner(cfg string, b pilotBanner) error {
	data, err := json.Marshal(b)
	if err != nil {
		return err
	}
	return writeActivityFile(filepath.Join(activityDir(cfg), pilotBannerFile), data)
}

// readPilotBanner returns the banner state; false when there is none (or it is unreadable).
func readPilotBanner(cfg string) (pilotBanner, bool) {
	var b pilotBanner
	data, err := os.ReadFile(filepath.Join(activityDir(cfg), pilotBannerFile))
	if err != nil || json.Unmarshal(data, &b) != nil || b.PID <= 0 {
		return pilotBanner{}, false
	}
	return b, true
}

// removePilotBanner hides the banner (the person took over, or the agent is offline).
func removePilotBanner(cfg string) { _ = os.Remove(filepath.Join(activityDir(cfg), pilotBannerFile)) }
