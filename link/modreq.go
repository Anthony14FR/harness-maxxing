package main

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"time"
)

// The menu bar app has no server connection: when the person installs or removes a module from its menu it writes
// <config>/modules/request.json, and the agent (connected) carries it out like a module_install / module_remove
// message, then deletes the file. The person's own action needs neither the Terminal nor the Compute function and
// is allowed in private mode (which only restricts Claude).

const (
	requestName    = "request.json"
	requestMaxAge  = 10 * time.Minute
	requestSkew    = time.Minute // a request dated later than this is refused (clock skew allowance)
	requestEvery   = 2 * time.Second
	requestInstall = "install"
	requestRemove  = "remove"
)

// moduleRequest is the content of request.json.
type moduleRequest struct {
	Action string `json:"action"`
	ID     string `json:"id"`
	At     int64  `json:"at"`
}

// writeModuleRequest writes the request atomically (0600). Only install and remove, for a valid module id.
func writeModuleRequest(cfg, action, id string, now time.Time) error {
	if (action != requestInstall && action != requestRemove) || !moduleIDRe.MatchString(id) {
		return badRequest("bad module request %q %q", action, id)
	}
	b, err := json.Marshal(moduleRequest{Action: action, ID: id, At: now.Unix()})
	if err != nil {
		return err
	}
	if err := os.MkdirAll(modulesRoot(cfg), 0o700); err != nil {
		return err
	}
	return writeFileAtomic(filepath.Join(modulesRoot(cfg), requestName), b, 0o600)
}

// clearModuleRequest deletes request.json.
func clearModuleRequest(cfg string) { _ = os.Remove(filepath.Join(modulesRoot(cfg), requestName)) }

// readModuleRequest returns the pending request. A malformed, invalid or stale one (older than 10 minutes) is
// deleted and ignored, and so is one dated more than requestSkew in the future (final review T9: it would never
// expire and replay on every reconnect).
func readModuleRequest(cfg string, now time.Time) (moduleRequest, bool) {
	b, err := os.ReadFile(filepath.Join(modulesRoot(cfg), requestName))
	if err != nil {
		return moduleRequest{}, false
	}
	var r moduleRequest
	if json.Unmarshal(b, &r) != nil || (r.Action != requestInstall && r.Action != requestRemove) ||
		!moduleIDRe.MatchString(r.ID) || now.Sub(time.Unix(r.At, 0)) > requestMaxAge ||
		time.Unix(r.At, 0).Sub(now) > requestSkew {
		clearModuleRequest(cfg)
		return moduleRequest{}, false
	}
	return r, true
}

// manifestFor finds a module card in the cached server list.
func manifestFor(cfg, id string) (manifest, bool) {
	for _, m := range availableModules(cfg) {
		if m.ID == id {
			return m, true
		}
	}
	return manifest{}, false
}

// serveModuleRequests runs the requests of the menu bar app while the connection lasts (a ticker of 2 s on the
// request file; one at a time, so two clicks never install twice at once).
func (a *agent) serveModuleRequests(ctx context.Context) {
	t := time.NewTicker(requestEvery)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			a.runModuleRequest()
		}
	}
}

// claimModuleRequest reads the pending request and deletes the file at once, before the (long) work starts: a
// request written meanwhile stays in request.json for the next poll, and is not lost.
func claimModuleRequest(cfg string, now time.Time) (moduleRequest, bool) {
	r, ok := readModuleRequest(cfg, now)
	if ok {
		clearModuleRequest(cfg)
	}
	return r, ok
}

// runModuleRequest carries out the pending request, if any (claimed first; a failure shows in the menu bar app and
// the person asks again). The ticker is synchronous, so a request written during the work waits for it to end.
func (a *agent) runModuleRequest() {
	r, ok := claimModuleRequest(a.stateDir, time.Now())
	if !ok {
		return
	}
	if r.Action == requestRemove {
		if err := a.removeModuleNow(r.ID); err != nil {
			a.say(lErr, "Module "+clean(r.ID)+" not removed: "+shortErr(err))
		}
		return
	}
	m, ok := manifestFor(a.stateDir, r.ID)
	if !ok {
		a.flagError("Module " + r.ID)
		a.say(lErr, "Module "+clean(r.ID)+" is not in the server's list")
		return
	}
	_, _ = a.installModuleNow(m)
}
