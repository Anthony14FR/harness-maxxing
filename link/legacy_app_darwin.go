//go:build darwin

package main

import (
	"os"
	"os/exec"
	"strings"
	"syscall"
)

// removeLegacyMacApps removes the legacy /Applications copy (legacy_app.go), stopping it first when it runs: the
// processes whose executable is inside the bundle (pidsRunningFrom), never this one nor its parent (the new menu
// bar app). It returns one line ("" when nothing was there) for the caller to print or log.
func removeLegacyMacApps() string {
	paths := legacyAppPaths()
	if self, err := selfPath(); err == nil { // started from the legacy copy itself: it cannot delete what it runs from
		for _, p := range paths {
			if strings.HasPrefix(self, strings.TrimRight(p, "/")+"/") && bundleHasID(p, menubarLabel) {
				return "running from the old location " + p + ": it is not removed from here (open the app in ~/Applications)"
			}
		}
	}
	removed, err := removeLegacyApps(paths, func(app string) {
		out, e := exec.Command("/bin/ps", "-axo", "pid=,comm=").Output()
		if e != nil {
			return
		}
		for _, pid := range pidsRunningFrom(string(out), app, os.Getpid(), os.Getppid()) {
			_ = syscall.Kill(pid, syscall.SIGTERM)
		}
	})
	switch {
	case err != nil:
		return "legacy app not removed (" + err.Error() + "): delete /Applications/Harness Link.app by hand"
	case len(removed) > 0:
		return "removed the old app " + strings.Join(removed, ", ")
	}
	return ""
}
