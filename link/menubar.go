// Background mode (Mac and Windows): Harness Link runs without a terminal window, started at login, with an icon in the menu
// bar. `harness-link background on` writes ~/Applications/Harness Link.app (a copy of this program that only shows
// the icon and keeps the agent running) and a LaunchAgent that opens it at login. The app runs the installed copy
// (~/.local/bin/harness-link) as its child: macOS gives the permissions (Accessibility, Screen Recording) to the
// app, which does not change when the agent updates itself, so they are granted once.
package main

import (
	"os"
	"path/filepath"
	"strings"
)

const (
	menubarArg         = "menubar"                 // argument the LaunchAgent gives the app: run the menu bar loop
	backgroundEnv      = "HARNESS_LINK_BACKGROUND" // =1 in the agent started by the app (no terminal)
	exitAlreadyRunning = 5                         // exit code of an agent started by the app that finds the lock taken
)

// isMenubarApp: started with the menubar argument (LaunchAgent), or opened from Finder as Harness Link.app.
func isMenubarApp() bool {
	if !backgroundSupported || os.Getenv(backgroundEnv) == "1" {
		return false
	}
	if len(os.Args) == 2 && os.Args[1] == menubarArg {
		return true
	}
	exe, err := os.Executable()
	return err == nil && (strings.Contains(exe, ".app/Contents/MacOS/") || strings.EqualFold(filepath.Base(exe), trayExeName))
}

// trayExeName is the program of the Windows notification area icon (menubar_windows.go): a copy of harness-link.exe
// marked as a windowed program, so that it opens no console window.
const trayExeName = "Harness Link.exe"

// agentBanner shows the "Claude is driving" banner from the agent itself while it runs (Windows: banner_windows.go;
// the Mac draws it in the menu bar app). It returns what stops it.
var agentBanner = func(dir string) (stop func()) { return func() {} }

// consoleFirstRun is the first start of a downloaded program opened by a double-click (Windows: it offers the
// background mode); done true when it handled the start.
var consoleFirstRun = func() (code int, done bool) { return 0, false }

// cliBackground handles `harness-link background [on|off]`.
func cliBackground(args []string) int {
	if !backgroundSupported {
		cliOutput("Background mode works on a Mac, a Windows PC or Linux (X11) only for now.\n")
		return 1
	}
	what := ""
	if len(args) > 0 {
		what = strings.ToLower(args[0])
	}
	switch what {
	case "":
		cliOutput(backgroundStatus())
		return 0
	case "on":
		if err := installBackground(); err != nil {
			fatal("cannot turn background mode on: " + err.Error())
			return 1
		}
		cliOutput(backgroundOnText)
		return 0
	case "off":
		if err := removeBackground(false); err != nil {
			fatal("cannot turn background mode off: " + err.Error())
			return 1
		}
		cliOutput("Background mode off: Harness Link no longer starts at login, the menu bar icon is gone.\n" +
			"Type harness-link to run it in this terminal.\n")
		return 0
	}
	cliOutput(usage)
	return 2
}

// noteOnline writes (connected) or removes the file the menu bar icon reads: server and version.
func (a *agent) noteOnline(on bool) {
	if a.stateDir == "" {
		return
	}
	p := filepath.Join(a.stateDir, onlineName)
	// offline, or a new connection (the server says again who drives): no banner left from before, even one of an
	// agent killed while Claude drove
	removePilotBanner(a.stateDir)
	if !on {
		_ = os.Remove(p)
		return
	}
	if err := writeFileAtomic(p, []byte(a.cfg.Server+"\n"+version+"\n"), 0o600); err != nil {
		a.logf("cannot note the connection: %v", err)
	}
}
