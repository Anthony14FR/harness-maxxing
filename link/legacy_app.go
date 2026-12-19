package main

// The old first install (Dec 16) left an AppleScript applet at /Applications/Harness Link.app that kept the bundle id
// of the menu bar app. macOS lists permissions per bundle, so two apps with one id gave several "Harness Link" rows,
// the wrong one got picked and the permissions never matched the app that ran. Uninstall, `background on` and the
// first run of the downloaded app remove it. The check is the bundle id: a bundle with another id is never touched.

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// legacyAppPaths is the one list of places a legacy copy of the menu bar app may be (system-wide Applications).
func legacyAppPaths() []string {
	return []string{"/Applications/Harness Link.app"}
}

// bundleHasID says whether the Info.plist of the bundle p names the bundle identifier id. The plist is read as text
// (the XML plist of the applet; a binary one would not match, which only leaves the bundle alone).
func bundleHasID(p, id string) bool {
	b, err := os.ReadFile(filepath.Join(p, "Contents", "Info.plist"))
	if err != nil {
		return false
	}
	s := string(b)
	i := strings.Index(s, "<key>CFBundleIdentifier</key>")
	if i < 0 {
		return false
	}
	rest := s[i+len("<key>CFBundleIdentifier</key>"):]
	j := strings.Index(rest, "<string>")
	k := strings.Index(rest, "</string>")
	return j >= 0 && k > j && strings.TrimSpace(rest[j+len("<string>"):k]) == id
}

// removeLegacyApps deletes the legacy copies found in paths whose bundle id is menubarLabel, after stop(path) asked
// the app running from it to quit. It returns the paths removed and the first failure (a refused removal is
// reported by the caller, never fatal).
func removeLegacyApps(paths []string, stop func(app string)) (removed []string, err error) {
	for _, p := range paths {
		if !bundleHasID(p, menubarLabel) {
			continue
		}
		if stop != nil {
			stop(p)
		}
		if e := os.RemoveAll(p); e != nil {
			if err == nil {
				err = e
			}
			continue
		}
		removed = append(removed, p)
	}
	return removed, err
}

// pidsRunningFrom reads the output of `ps -axo pid=,comm=` (comm: the full executable path on macOS) and returns the
// pids whose executable lies inside app/Contents/MacOS/, compared as a plain path prefix (no regex, no command-line
// search: a `tail` or an editor that merely names the path does not match, nor the new app in ~/Applications).
// The pids self and parent (this process and the menu bar app that runs it) are never returned.
func pidsRunningFrom(psOut, app string, self, parent int) []int {
	prefix := strings.TrimRight(app, "/") + "/Contents/MacOS/"
	var pids []int
	for _, l := range strings.Split(psOut, "\n") {
		l = strings.TrimSpace(l)
		sp := strings.IndexAny(l, " \t")
		if sp < 0 {
			continue
		}
		pid, err := strconv.Atoi(l[:sp])
		if err != nil || pid == self || pid == parent {
			continue
		}
		if strings.HasPrefix(strings.TrimSpace(l[sp:]), prefix) {
			pids = append(pids, pid)
		}
	}
	return pids
}
