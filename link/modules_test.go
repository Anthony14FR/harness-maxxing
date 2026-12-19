package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// tarEntry is one entry of a test archive.
type tarEntry struct {
	name, body, link string
	typ              byte
	mode             int64
}

// makeTarGz builds a gzip tar of the entries.
func makeTarGz(t *testing.T, es []tarEntry) []byte {
	t.Helper()
	var buf bytes.Buffer
	gz := gzip.NewWriter(&buf)
	tw := tar.NewWriter(gz)
	for _, e := range es {
		typ := e.typ
		if typ == 0 {
			typ = tar.TypeReg
		}
		mode := e.mode
		if mode == 0 {
			mode = 0o644
		}
		h := &tar.Header{Name: e.name, Typeflag: typ, Mode: mode, Linkname: e.link}
		if typ == tar.TypeReg {
			h.Size = int64(len(e.body))
		}
		if err := tw.WriteHeader(h); err != nil {
			t.Fatal(err)
		}
		if typ == tar.TypeReg {
			tw.Write([]byte(e.body))
		}
	}
	tw.Close()
	gz.Close()
	return buf.Bytes()
}

func shaHex(b []byte) string { s := sha256.Sum256(b); return hex.EncodeToString(s[:]) }

// moduleServer serves files by name and checks the device token.
func moduleServer(t *testing.T, files map[string][]byte) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer tok" {
			http.Error(w, `{"detail":{"message":"no"}}`, 401)
			return
		}
		if r.URL.Path == "/api/devices/modules" {
			w.Write([]byte(`{"modules":[{"id":"demo","version":"1","files":[]}]}`))
			return
		}
		name := r.URL.Path[strings.LastIndex(r.URL.Path, "/")+1:]
		b, ok := files[name]
		if !ok {
			http.Error(w, `{"detail":{"message":"unknown module file"}}`, 404)
			return
		}
		w.Write(b)
	}))
	t.Cleanup(srv.Close)
	return srv
}

// demoManifest is a module with one archive, one chmod and a verify.
func demoManifest(arc []byte) manifest {
	return manifest{ID: "demo", Version: "1.0", Platforms: []string{runtime.GOOS + "/" + runtime.GOARCH},
		Caps:  []string{"render"},
		Files: []moduleFile{{Name: "pack.tar.gz", SHA256: shaHex(arc), Size: int64(len(arc))}},
		Steps: []moduleStep{{Op: "unpack", File: "pack.tar.gz", To: "app"}, {Op: "chmod", Path: "app/run.sh", Mode: "755"},
			{Op: "write_file", Path: "x", Content: "hi"}},
		Verify:   []string{"app/check.sh"}, // a file of the module, run without a shell (audit E1)
		Commands: map[string]string{"run": "app/run.sh"}}
}

func goodArchive(t *testing.T) []byte {
	return makeTarGz(t, []tarEntry{{name: "run.sh", body: "#!/bin/sh\n"}, {name: "sub/", typ: tar.TypeDir}, {name: "sub/a", body: "a"},
		{name: "check.sh", body: "#!/bin/sh\ntest -f x\n", mode: 0o755}, {name: "fail.sh", body: "#!/bin/sh\nexit 3\n", mode: 0o755}})
}

func TestInstallHappyPath(t *testing.T) {
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	var last float64
	inst, err := installModule(t.Context(), cfg, srv.URL, "tok", demoManifest(arc), func(p float64) { last = p })
	if err != nil {
		t.Fatal(err)
	}
	p, ok := modulePath(cfg, "demo")
	if !ok || p != inst.Path || p != filepath.Join(cfg, "modules", "demo", "1.0") {
		t.Fatalf("modulePath %q %v", p, ok)
	}
	for _, f := range []string{"app/run.sh", "app/sub/a", "x"} {
		if _, err := os.Stat(filepath.Join(p, f)); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := os.Stat(filepath.Join(p, downloadDirName)); err == nil {
		t.Fatal("download folder not removed")
	}
	if st, _ := os.Stat(filepath.Join(p, "app/run.sh")); st.Mode()&0o111 == 0 {
		t.Fatal("chmod not applied")
	}
	if last != 1 {
		t.Fatalf("progress ended at %v", last)
	}
	if l := installedModules(cfg); len(l) != 1 || l[0].Commands["run"] != "app/run.sh" || l[0].Caps[0] != "render" {
		t.Fatalf("state %+v", l)
	}
}

func TestInstallBadHashLeavesNothing(t *testing.T) {
	cfg := t.TempDir()
	arc := goodArchive(t)
	other := append([]byte(nil), arc...)
	other[len(other)-1] ^= 0xff
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": other})
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", demoManifest(arc), nil); err == nil {
		t.Fatal("a wrong file was accepted")
	}
	if _, err := os.Stat(filepath.Join(cfg, "modules", "demo")); err == nil {
		t.Fatal("partial folder left")
	}
	if len(installedModules(cfg)) != 0 {
		t.Fatal("module recorded")
	}
}

func TestInstallVerifyFailureLeavesNothing(t *testing.T) {
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	m := demoManifest(arc)
	m.Verify = []string{"app/fail.sh"}
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", m, nil); err == nil {
		t.Fatal("verify failure accepted")
	}
	if _, err := os.Stat(filepath.Join(cfg, "modules", "demo")); err == nil || len(installedModules(cfg)) != 0 {
		t.Fatal("leftovers")
	}
}

func TestInstallRefusesOtherPlatform(t *testing.T) {
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	m := demoManifest(arc)
	m.Platforms = []string{"plan9/mips"}
	_, err := installModule(t.Context(), cfg, srv.URL, "tok", m, nil)
	if err == nil || !strings.Contains(err.Error(), "plan9/mips") || !strings.Contains(err.Error(), runtime.GOOS) {
		t.Fatalf("err = %v", err)
	}
	if _, serr := os.Stat(filepath.Join(cfg, "modules", "demo")); serr == nil {
		t.Fatal("folder created")
	}
}

func TestUnpackRejectsEscapes(t *testing.T) {
	cases := map[string][]tarEntry{
		"dotdot":        {{name: "../x", body: "x"}},
		"nested dotdot": {{name: "a/../../x", body: "x"}},
		"absolute":      {{name: "/tmp/abs-escape-test", body: "x"}},
		"abs symlink":   {{name: "l", typ: tar.TypeSymlink, link: "/etc"}},
		"up symlink":    {{name: "l", typ: tar.TypeSymlink, link: "../../.."}},
		"hardlink out":  {{name: "h", typ: tar.TypeLink, link: "../../etc/passwd"}},
		"hardlink abs":  {{name: "h", typ: tar.TypeLink, link: "/etc/passwd"}},
		"device":        {{name: "d", typ: tar.TypeChar}},
		"fifo":          {{name: "f", typ: tar.TypeFifo}},
		"through link":  {{name: "l", typ: tar.TypeSymlink, link: "."}, {name: "l/../../../y", body: "x"}},
	}
	for name, es := range cases {
		t.Run(name, func(t *testing.T) {
			root := t.TempDir()
			dst := filepath.Join(root, "mod", "app")
			os.MkdirAll(dst, 0o755)
			arc := filepath.Join(root, "a.tar.gz")
			os.WriteFile(arc, makeTarGz(t, es), 0o600)
			if err := unpackArchive(arc, dst, filepath.Join(root, "mod")); err == nil {
				t.Fatal("accepted")
			}
			for _, p := range []string{filepath.Join(root, "x"), filepath.Join(root, "y"), "/tmp/abs-escape-test"} {
				if _, err := os.Lstat(p); err == nil {
					t.Fatalf("%s was written", p)
				}
			}
		})
	}
}

func TestUnpackKeepsInsideLinks(t *testing.T) {
	root := t.TempDir()
	dst := filepath.Join(root, "app")
	os.MkdirAll(dst, 0o755)
	arc := filepath.Join(root, "a.tar.gz")
	os.WriteFile(arc, makeTarGz(t, []tarEntry{{name: "bin/tool", body: "t"}, {name: "bin/alias", typ: tar.TypeSymlink, link: "tool"},
		{name: "hard", typ: tar.TypeLink, link: "bin/tool"}}), 0o600)
	if err := unpackArchive(arc, dst, root); err != nil {
		t.Fatal(err)
	}
	if b, err := os.ReadFile(filepath.Join(dst, "bin/alias")); err != nil || string(b) != "t" {
		t.Fatalf("alias: %v %q", err, b)
	}
	if b, err := os.ReadFile(filepath.Join(dst, "hard")); err != nil || string(b) != "t" {
		t.Fatalf("hard link: %v", err)
	}
}

func TestStepRejectsEscape(t *testing.T) {
	root := t.TempDir()
	os.MkdirAll(filepath.Join(root, "d"), 0o755)
	for _, s := range []moduleStep{
		{Op: "symlink", Target: "../../etc", Link: "l"},
		{Op: "symlink", Target: "/etc", Link: "l"},
		{Op: "symlink", Target: "d", Link: "../l"},
		{Op: "chmod", Path: "../x", Mode: "755"},
		{Op: "write_file", Path: "/etc/x", Content: "x"},
		{Op: "write_file", Path: "a/../../x", Content: "x"},
	} {
		if _, err := runStep(root, root, s); err == nil {
			t.Errorf("step %+v accepted", s)
		}
	}
	// a link inside the module folder that points out must not be written through
	os.Symlink("/etc", filepath.Join(root, "out"))
	if _, err := runStep(root, root, moduleStep{Op: "write_file", Path: "out/x", Content: "x"}); err == nil {
		t.Error("wrote through a link that leaves the folder")
	}
	// and the manifest itself is refused before any step
	m := manifest{ID: "demo", Version: "1", Steps: []moduleStep{{Op: "symlink", Target: "d", Link: "/etc/x"}}}
	if err := validateManifest(&m); err == nil {
		t.Error("absolute link accepted by validateManifest")
	}
	m.Steps = []moduleStep{{Op: "run", Path: "x"}}
	if err := validateManifest(&m); err == nil {
		t.Error("unknown op accepted")
	}
}

func TestSymlinkUnderHome(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	m := demoManifest(arc)
	m.Steps = append(m.Steps, moduleStep{Op: "symlink", Target: "app/run.sh", Link: "~/harness-demo-run"}, moduleStep{Op: "symlink", Target: "app/sub", Link: "sublink"})
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", m, nil); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(home, "harness-demo-run")
	if dest, err := os.Readlink(link); err != nil || !strings.HasSuffix(dest, "app/run.sh") {
		t.Fatalf("home link %q %v", dest, err)
	}
	if _, err := os.Stat(filepath.Join(cfg, "modules", "demo", "1.0", "sublink", "a")); err != nil {
		t.Fatal(err)
	}
	if err := removeModule(cfg, "demo"); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Lstat(link); err == nil {
		t.Fatal("home link left after remove")
	}
}

func TestRemoveFreesFolder(t *testing.T) {
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", demoManifest(arc), nil); err != nil {
		t.Fatal(err)
	}
	if err := removeModule(cfg, "demo"); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(cfg, "modules", "demo")); err == nil {
		t.Fatal("folder left")
	}
	if _, ok := modulePath(cfg, "demo"); ok || len(installedModules(cfg)) != 0 {
		t.Fatal("still installed")
	}
	if err := removeModule(cfg, "demo"); err == nil {
		t.Fatal("second remove succeeded")
	}
	if err := removeModule(cfg, "../x"); err == nil {
		t.Fatal("bad id accepted")
	}
}

// writeAvailable caches a manifest list like the one the agent fetches.
func writeAvailable(t *testing.T, cfg string, ms ...manifest) {
	t.Helper()
	os.MkdirAll(filepath.Join(cfg, "modules"), 0o700)
	b, _ := json.Marshal(map[string]any{"modules": ms})
	os.WriteFile(filepath.Join(cfg, "modules", availableName), b, 0o600)
}

func TestAdoptChecksHashes(t *testing.T) {
	cfg := t.TempDir()
	m := manifest{ID: "demo", Version: "2", Files: []moduleFile{{Name: "a.bin", SHA256: shaHex([]byte("AAA")), Size: 3}}, Commands: map[string]string{"go": "a.bin"}}
	writeAvailable(t, cfg, m)
	src := filepath.Join(t.TempDir(), "old")
	os.MkdirAll(src, 0o755)
	os.WriteFile(filepath.Join(src, "a.bin"), []byte("AAB"), 0o644)
	if _, err := adoptModule(cfg, "demo", src); err == nil {
		t.Fatal("modified file adopted")
	}
	if b, err := os.ReadFile(filepath.Join(src, "a.bin")); err != nil || string(b) != "AAB" {
		t.Fatal("original folder touched")
	}
	os.WriteFile(filepath.Join(src, "a.bin"), []byte("AAA"), 0o644)
	inst, err := adoptModule(cfg, "demo", src)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(src); err == nil {
		t.Fatal("source not moved")
	}
	if p, ok := modulePath(cfg, "demo"); !ok || p != inst.Path || p != filepath.Join(cfg, "modules", "demo", "2") {
		t.Fatalf("path %q", p)
	}
	if _, err := adoptModule(cfg, "nope", src); err == nil {
		t.Fatal("unknown module adopted")
	}
}

func TestFetchModuleListCaches(t *testing.T) {
	cfg := t.TempDir()
	srv := moduleServer(t, nil)
	if err := fetchModuleList(t.Context(), &Config{Server: srv.URL, Token: "tok"}, cfg); err != nil {
		t.Fatal(err)
	}
	if l := availableModules(cfg); len(l) != 1 || l[0].ID != "demo" {
		t.Fatalf("cache %+v", l)
	}
	if st, _ := os.Stat(filepath.Join(cfg, "modules", availableName)); st.Mode().Perm() != 0o600 {
		t.Fatalf("mode %v", st.Mode())
	}
	if err := fetchModuleList(t.Context(), &Config{Server: srv.URL, Token: "bad"}, cfg); err == nil {
		t.Fatal("401 accepted")
	}
}

func TestModuleNeedsTerminal(t *testing.T) {
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	mj, _ := json.Marshal(demoManifest(arc))
	a := newAgent(&Config{Server: srv.URL, Token: "tok"}, newFakeBackend(), func(string, ...any) {})
	a.stateDir = cfg
	a.fn = newFunctions(t.TempDir(), srv.URL)
	a.priv = newPrivacy(t.TempDir())
	a.fn.set([]string{"terminal", "compute"}, false)
	install := request{T: "module_install", ID: json.RawMessage(`1`), Manifest: mj}
	if _, err := a.serveModule(install); err == nil || err.(*opError).Code != "off" {
		t.Fatalf("both off: %v", err)
	}
	if _, err := a.serveModule(request{T: "module_remove", Module: "demo"}); err == nil || err.(*opError).Code != "off" {
		t.Fatalf("remove while off: %v", err)
	}
	if _, err := a.serveModule(request{T: "module_list"}); err != nil {
		t.Fatalf("list must always work: %v", err)
	}
	// Compute alone no longer allows a server install or removal (audit E1): the verify program runs code
	a.fn.set([]string{"compute"}, true)
	if _, err := a.serveModule(install); err == nil || err.(*opError).Code != "off" {
		t.Fatalf("compute only: %v", err)
	}
	if _, err := a.serveModule(request{T: "module_remove", Module: "demo"}); err == nil || err.(*opError).Code != "off" {
		t.Fatalf("remove with compute only: %v", err)
	}
	a.fn.set([]string{"terminal"}, true)
	res, err := a.serveModule(install)
	if err != nil {
		t.Fatal(err)
	}
	if d := res["module"].(map[string]any); d["id"] != "demo" || d["path"] == "" {
		t.Fatalf("reply %+v", res)
	}
	// private mode refuses
	if err := a.priv.set("Google Chrome"); err != nil {
		t.Fatal(err)
	}
	if _, err := a.serveModule(request{T: "module_remove", Module: "demo"}); err == nil || err.(*opError).Code != "private" {
		t.Fatalf("private: %v", err)
	}
	a.priv.set("")
	res, err = a.serveModule(request{T: "module_list"})
	if err != nil || len(res["modules"].([]map[string]any)) != 1 {
		t.Fatalf("list %v %v", res, err)
	}
	if _, err := a.serveModule(request{T: "module_remove", Module: "demo"}); err != nil {
		t.Fatal(err)
	}
}

func TestHelloListsModules(t *testing.T) {
	cfg := t.TempDir()
	a := newAgent(&Config{}, newFakeBackend(), func(string, ...any) {})
	a.stateDir = cfg
	if l, ok := a.hello()["modules"].([]map[string]any); !ok || len(l) != 0 {
		t.Fatalf("empty: %#v", a.hello()["modules"])
	}
	saveInstalled(cfg, []installed{{ID: "demo", Version: "1", Caps: []string{"render"}, Path: "/x"}})
	b, _ := json.Marshal(a.hello()["modules"])
	if string(b) != `[{"caps":["render"],"id":"demo","version":"1"}]` {
		t.Fatalf("hello.modules = %s", b)
	}
}

func TestFailedReinstallKeepsOldVersion(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	m := demoManifest(arc)
	m.Steps = append(m.Steps, moduleStep{Op: "symlink", Target: "app/run.sh", Link: "~/harness-demo-run"})
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", m, nil); err != nil {
		t.Fatal(err)
	}
	stateBefore, _ := os.ReadFile(filepath.Join(cfg, "modules", installedName))
	m.Verify = []string{"app/fail.sh"} // the same version fails its check
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", m, nil); err == nil {
		t.Fatal("failing re-install accepted")
	}
	root := filepath.Join(cfg, "modules", "demo", "1.0")
	for _, f := range []string{"app/run.sh", "app/sub/a", "x"} {
		if _, err := os.Stat(filepath.Join(root, f)); err != nil {
			t.Fatalf("old module lost %s: %v", f, err)
		}
	}
	if dest, err := os.Readlink(filepath.Join(home, "harness-demo-run")); err != nil || dest != filepath.Join(root, "app/run.sh") {
		t.Fatalf("home link %q %v", dest, err)
	}
	if after, _ := os.ReadFile(filepath.Join(cfg, "modules", installedName)); string(after) != string(stateBefore) {
		t.Fatal("state changed")
	}
	if _, ok := modulePath(cfg, "demo"); !ok {
		t.Fatal("module no longer installed")
	}
	if es, _ := os.ReadDir(filepath.Join(cfg, "modules", "demo")); len(es) != 1 {
		t.Fatalf("leftovers: %v", es)
	}
}

func TestReinstallReplacesWithoutLeftovers(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	cfg := t.TempDir()
	arc := goodArchive(t)
	srv := moduleServer(t, map[string][]byte{"pack.tar.gz": arc})
	m := demoManifest(arc)
	m.Steps = append(m.Steps, moduleStep{Op: "symlink", Target: "app/run.sh", Link: "~/harness-demo-run"})
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", m, nil); err != nil {
		t.Fatal(err)
	}
	root := filepath.Join(cfg, "modules", "demo", "1.0")
	os.WriteFile(filepath.Join(root, "stale"), []byte("old"), 0o644)
	if _, err := installModule(t.Context(), cfg, srv.URL, "tok", m, nil); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(root, "stale")); err == nil {
		t.Fatal("old content kept")
	}
	if es, _ := os.ReadDir(filepath.Join(cfg, "modules", "demo")); len(es) != 1 || es[0].Name() != "1.0" {
		t.Fatalf("leftovers: %v", es)
	}
	// the home link points into the final folder, never into the staging one
	dest, err := os.Readlink(filepath.Join(home, "harness-demo-run"))
	if err != nil || dest != filepath.Join(root, "app/run.sh") || strings.Contains(dest, ".new") {
		t.Fatalf("home link %q %v", dest, err)
	}
	if _, err := os.Stat(dest); err != nil {
		t.Fatal(err)
	}
	if l := installedModules(cfg); len(l) != 1 || l[0].Path != root || len(l[0].Links) != 1 {
		t.Fatalf("state %+v", l)
	}
}

// Audit E1/F5: the verify command and the links are confined, on the device too (the server's check is not trusted).
func TestValidateConfinesVerifyAndLinks(t *testing.T) {
	base := func() manifest {
		return manifest{ID: "demo", Version: "1", Steps: []moduleStep{{Op: "write_file", Path: "w.sh", Content: "#!/bin/sh\n"}}}
	}
	for _, v := range [][]string{
		{"/bin/sh", "-c", "id"},       // absolute: a program of the system
		{"sh", "-c", "id"},            // bare name: looked up in the PATH
		{"rendu_mac.sh"},              // bare name too (older Links look it up in the PATH)
		{"../../bin/sh", "-c", "id"},  // leaves the module folder
		{"./w.sh"},                    // written by write_file (no SHA-256 covers it)
		{"w.sh/../w.sh"},              // same file, other spelling
		{"./x", "a\x00b"},             // NUL in an argument
		append([]string{"./x"}, make([]string, maxVerifyArgs)...),
	} {
		m := base()
		m.Verify = v
		if err := validateManifest(&m); err == nil {
			t.Errorf("verify %q accepted", v)
		}
	}
	m := base()
	m.Verify = []string{"./rendu_mac.sh", "etat"}
	if err := validateManifest(&m); err != nil {
		t.Errorf("module file refused: %v", err)
	}
	for _, l := range []string{"~/Library/LaunchAgents/x.plist", "~/bin/x", "~/.zshrc", "~/harness-", "~/harness-a/b",
		"~/harness-../x", "~/../harness-x", "~harness-x", "/tmp/harness-x"} {
		m := manifest{ID: "demo", Version: "1", Steps: []moduleStep{{Op: "symlink", Target: ".", Link: l}}}
		if err := validateManifest(&m); err == nil {
			t.Errorf("link %q accepted", l)
		}
		if _, err := makeLink(t.TempDir(), "/final", moduleStep{Op: "symlink", Target: ".", Link: l}); err == nil {
			t.Errorf("makeLink %q accepted", l)
		}
	}
	m = manifest{ID: "demo", Version: "1", Steps: []moduleStep{{Op: "symlink", Target: ".", Link: "~/harness-rendus"}}}
	if err := validateManifest(&m); err != nil {
		t.Errorf("~/harness-rendus refused: %v", err)
	}
}

// The Montage card of the workspace stays valid under the new rules (when it is on this machine).
func TestMontageCardStillValid(t *testing.T) {
	b, err := os.ReadFile("/root/maxxing/link-modules/montage.json")
	if err != nil {
		t.Skip("no Montage card here")
	}
	var m manifest
	if err := json.Unmarshal(b, &m); err != nil {
		t.Fatal(err)
	}
	if err := validateManifest(&m); err != nil {
		t.Fatalf("montage.json: %v", err)
	}
}

// A verify reached through a symlink step to a written file is refused at run time; a verify whose child keeps the
// output open does not hold the install forever (WaitDelay); a group/other-writable mode is masked.
func TestVerifyRuntimeConfinement(t *testing.T) {
	root := t.TempDir()
	os.WriteFile(filepath.Join(root, "w.sh"), []byte("#!/bin/sh\nexit 0\n"), 0o755)
	os.Symlink("w.sh", filepath.Join(root, "alias.sh"))
	if err := runVerify(t.Context(), root, []string{"./alias.sh"}, []string{filepath.Join(evalOr(root), "w.sh")}); err == nil {
		t.Fatal("verify through a link to a written file accepted")
	}
	os.Symlink("/bin/sh", filepath.Join(root, "sh"))
	if err := runVerify(t.Context(), root, []string{"./sh", "-c", "true"}, nil); err == nil {
		t.Fatal("verify through a link leaving the folder accepted")
	}
	if runtime.GOOS == "windows" {
		return
	}
	os.WriteFile(filepath.Join(root, "hold.sh"), []byte("#!/bin/sh\n(sleep 30) &\nexit 0\n"), 0o755)
	start := time.Now()
	_ = runVerify(t.Context(), root, []string{"./hold.sh"}, nil)
	if d := time.Since(start); d > verifyWaitDelay+5*time.Second {
		t.Fatalf("verify held for %v", d)
	}
	os.WriteFile(filepath.Join(root, "f"), nil, 0o644)
	if _, err := runStep(root, root, moduleStep{Op: "chmod", Path: "f", Mode: "777"}); err != nil {
		t.Fatal(err)
	}
	if st, _ := os.Stat(filepath.Join(root, "f")); st.Mode().Perm()&0o022 != 0 {
		t.Fatalf("mode %v is writable by others", st.Mode())
	}
}

func evalOr(p string) string {
	if r, err := filepath.EvalSymlinks(p); err == nil {
		return r
	}
	return p
}

// Re-review N1: a Mac that connects before the owner accepts it gets 403 for the module list; a refusal never wipes a
// good cached list, and the "access" frame that accepts it fetches the list again.
func TestModuleListRefetchedOnAcceptance(t *testing.T) {
	var accepted atomic.Bool
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if !accepted.Load() {
			http.Error(w, `{"detail":{"error":"not_confirmed","message":"wait"}}`, 403)
			return
		}
		w.Write([]byte(`{"modules":[{"id":"demo","version":"1","files":[]}]}`))
	}))
	t.Cleanup(srv.Close)
	cfg := t.TempDir()
	// a previous good list survives a 403
	os.MkdirAll(modulesRoot(cfg), 0o700)
	os.WriteFile(filepath.Join(modulesRoot(cfg), availableName), []byte(`{"modules":[{"id":"old","version":"1"}]}`), 0o600)
	if err := fetchModuleList(t.Context(), &Config{Server: srv.URL, Token: "tok"}, cfg); err == nil {
		t.Fatal("403 accepted")
	}
	if l := availableModules(cfg); len(l) != 1 || l[0].ID != "old" {
		t.Fatalf("403 wiped the cache: %+v", l)
	}
	a := newAgent(&Config{Server: srv.URL, Token: "tok"}, newFakeBackend(), func(string, ...any) {})
	a.stateDir = cfg
	a.modsCtx = t.Context()
	a.refreshModules() // connect-time fetch while waiting: refused
	waitFor(t, func() bool { return calls.Load() == 2 }) // 1 = the direct fetch above
	ok := true
	a.handle(request{T: "access", OK: &ok}) // accepted frame, but the server still refuses: fetched, still nothing
	waitFor(t, func() bool { return calls.Load() == 3 })
	accepted.Store(true)
	a.handle(request{T: "access", OK: &ok, Mode: "control"})
	waitFor(t, func() bool { l := availableModules(cfg); return len(l) == 1 && l[0].ID == "demo" })
	n := calls.Load()
	a.handle(request{T: "access", OK: &ok, Mode: "power"}) // already fetched: no new request
	time.Sleep(100 * time.Millisecond)
	if calls.Load() != n {
		t.Fatal("fetched again although the list is here")
	}
}
