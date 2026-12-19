package main

import (
	"archive/tar"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

// Modules: optional packs the paired server describes with a manifest (server/maxxing/devices/modules.py). Link
// downloads each file of the manifest, checks its SHA-256, then runs the install steps, which come from a closed set
// (unpack, chmod, symlink, write_file) and never leave the module folder (a symlink link may also be ~/harness-<name>,
// directly in the home folder). Nothing else the manifest says is ever run, except its one verify command, whose
// program must be a file of the module itself (never a shell or a program outside it, never a file a write_file step
// made), run without a shell and with a timeout. Installs and removals asked by the server need the Terminal
// function (the verify program runs code); the person's own menu requests do not (modreq.go).
//
// Layout: <config>/modules/<id>/<version>/ for the files, <config>/modules/installed.json for the state and
// <config>/modules/available.json for the last list the server gave (used by `adopt`).

const (
	modulesDirName   = "modules"
	installedName    = "installed.json"
	availableName    = "available.json"
	downloadDirName  = ".download"
	maxModuleFile    = 4 << 30  // bytes of one downloaded file
	maxUnpacked      = 16 << 30 // bytes written by all the unpack steps of one install
	maxModuleList    = 4 << 20  // bytes of the list the server gives
	verifyTimeout    = 2 * time.Minute
	verifyWaitDelay  = 5 * time.Second // after the timeout, how long a child holding the output may keep it open
	maxVerifyOutput  = 64 << 10        // bytes of verify output kept (for the error message)
	maxVerifyArgs    = 32              // arguments of the verify command
	moduleFetchLimit = 30 * time.Minute
)

var (
	moduleIDRe      = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]{0,63}$`)
	moduleVersionRe = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$`)
	moduleShaRe     = regexp.MustCompile(`^[0-9a-f]{64}$`)
	moduleModeRe    = regexp.MustCompile(`^0?[0-7]{3,4}$`)
	// homeLinkRe is the only place outside the module folder a symlink step may create: ~/harness-<name>, directly in
	// the home folder (never in a subfolder such as ~/Library/LaunchAgents). The Montage card uses ~/harness-rendus.
	homeLinkRe = regexp.MustCompile(`^~/harness-[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)
)

// modulesMu serialises the installs, removals and adoptions of this process.
var modulesMu sync.Mutex

// moduleFile is one file of a manifest.
type moduleFile struct {
	Name   string `json:"name"`
	SHA256 string `json:"sha256"`
	Size   int64  `json:"size"`
}

// moduleStep is one install step: op is unpack (file, to), chmod (path, mode), symlink (target, link) or
// write_file (path, content).
type moduleStep struct {
	Op      string `json:"op"`
	File    string `json:"file,omitempty"`
	To      string `json:"to,omitempty"`
	Path    string `json:"path,omitempty"`
	Mode    string `json:"mode,omitempty"`
	Target  string `json:"target,omitempty"`
	Link    string `json:"link,omitempty"`
	Content string `json:"content,omitempty"`
}

// manifest is a module card as the server gives it.
type manifest struct {
	ID          string            `json:"id"`
	Name        string            `json:"name,omitempty"`        // shown in the menu bar app
	Description string            `json:"description,omitempty"` // shown in the menu bar app's confirmation
	SizeMB      float64           `json:"size_mb,omitempty"`     // download size, for the menu bar app
	Version     string            `json:"version"`
	Platforms   []string          `json:"platforms"`
	Caps        []string          `json:"caps"`
	Files       []moduleFile      `json:"files"`
	Steps       []moduleStep      `json:"steps"`
	Verify      []string          `json:"verify"`
	Commands    map[string]string `json:"commands"`
}

// installed is the state of one installed module. Commands values are relative to Path; Links are the symlinks
// made under the home folder (removed with the module).
type installed struct {
	ID       string            `json:"id"`
	Version  string            `json:"version"`
	Caps     []string          `json:"caps"`
	Path     string            `json:"path"`
	Commands map[string]string `json:"commands"`
	Links    []string          `json:"links,omitempty"`
}

// modulesRoot is <config>/modules.
func modulesRoot(cfg string) string { return filepath.Join(cfg, modulesDirName) }

// relInside reports whether p is a non-empty relative path made only of plain components (no "..", no root, no
// backslash, no NUL).
func relInside(p string) bool {
	if p == "" || strings.HasPrefix(p, "/") || strings.ContainsAny(p, "\\\x00") || filepath.IsAbs(p) {
		return false
	}
	for _, c := range strings.Split(p, "/") {
		if c == ".." {
			return false
		}
	}
	return true
}

// validateManifest checks a manifest the way the server does, because the server's check cannot be trusted by the
// device: ids, hashes, closed steps and paths that stay inside the module folder.
func validateManifest(m *manifest) error {
	if !moduleIDRe.MatchString(m.ID) {
		return badRequest("invalid module id %q", m.ID)
	}
	if !moduleVersionRe.MatchString(m.Version) {
		return badRequest("invalid module version %q", m.Version)
	}
	names := map[string]bool{}
	for i := range m.Files {
		f := &m.Files[i]
		f.SHA256 = strings.ToLower(f.SHA256)
		if !relInside(f.Name) || strings.Contains(f.Name, "/") || strings.HasPrefix(f.Name, ".") {
			return badRequest("invalid file name %q", f.Name)
		}
		if !moduleShaRe.MatchString(f.SHA256) {
			return badRequest("file %s: sha256 is required", f.Name)
		}
		if f.Size < 0 || f.Size > maxModuleFile {
			return badRequest("file %s: invalid size", f.Name)
		}
		if names[f.Name] {
			return badRequest("duplicate file %q", f.Name)
		}
		names[f.Name] = true
	}
	for _, s := range m.Steps {
		switch s.Op {
		case "unpack":
			if !names[s.File] || !relInside(s.To) {
				return badRequest("unpack: invalid file or destination")
			}
		case "chmod":
			if !relInside(s.Path) || !moduleModeRe.MatchString(s.Mode) {
				return badRequest("chmod: invalid path or mode")
			}
		case "symlink":
			// a link under ~/ only as ~/harness-<name> (audit E1/F5: never ~/Library, never a subfolder)
			if strings.HasPrefix(s.Link, "~") && !homeLinkRe.MatchString(s.Link) {
				return badRequest("symlink: a link in the home folder must be ~/harness-<name>, not %q", s.Link)
			}
			if !relInside(s.Target) || (!homeLinkRe.MatchString(s.Link) && !relInside(s.Link)) {
				return badRequest("symlink: invalid target or link")
			}
		case "write_file":
			if !relInside(s.Path) {
				return badRequest("write_file: invalid path")
			}
		default:
			return badRequest("unknown install step %q", s.Op)
		}
	}
	if err := checkVerify(m); err != nil {
		return err
	}
	for name, c := range m.Commands {
		if name == "" || !relInside(c) {
			return badRequest("invalid command %q", name)
		}
	}
	return nil
}

// checkVerify confines the verify command (audit E1): a program that is a file of the module (a relative path, never
// absolute, never a bare name looked up in the PATH such as sh), never a file a write_file step writes (its content is
// not covered by a SHA-256), and a bounded list of arguments. It is run without a shell (runVerify).
func checkVerify(m *manifest) error {
	if len(m.Verify) == 0 {
		return nil
	}
	if len(m.Verify) > maxVerifyArgs {
		return badRequest("verify: too many arguments")
	}
	for _, a := range m.Verify {
		if strings.ContainsRune(a, 0) {
			return badRequest("verify: invalid argument")
		}
	}
	prog := m.Verify[0]
	if !relInside(prog) || !strings.Contains(prog, "/") {
		// a bare name (sh, bash, python3) is looked up in the PATH by older Links: ./name names a file of the module
		return badRequest("verify: the program must be a file of the module (./name or dir/name), not %q", prog)
	}
	clean := filepath.Clean(filepath.FromSlash(prog))
	for _, s := range m.Steps {
		if s.Op == "write_file" && filepath.Clean(filepath.FromSlash(s.Path)) == clean {
			return badRequest("verify: %q is written by a write_file step", prog)
		}
	}
	return nil
}

// supportsHere reports whether the manifest lists this system (an empty list means no restriction).
func (m *manifest) supportsHere() bool {
	if len(m.Platforms) == 0 {
		return true
	}
	here := runtime.GOOS + "/" + runtime.GOARCH
	for _, p := range m.Platforms {
		if p == here {
			return true
		}
	}
	return false
}

// checkPlatform refuses a module made for other systems, with a message that names both.
func (m *manifest) checkPlatform() error {
	if m.supportsHere() {
		return nil
	}
	return &opError{"unsupported", fmt.Sprintf("module %s is made for %s, not for %s/%s",
		m.ID, strings.Join(m.Platforms, ", "), runtime.GOOS, runtime.GOARCH)}
}

// installedModules reads the state file; a missing or broken file means no module.
func installedModules(cfg string) []installed {
	b, err := os.ReadFile(filepath.Join(modulesRoot(cfg), installedName))
	if err != nil {
		return nil
	}
	var l []installed
	if json.Unmarshal(b, &l) != nil {
		return nil
	}
	return l
}

// saveInstalled writes the state file atomically, sorted by id.
func saveInstalled(cfg string, l []installed) error {
	sort.Slice(l, func(i, j int) bool { return l[i].ID < l[j].ID })
	if l == nil {
		l = []installed{}
	}
	b, err := json.MarshalIndent(l, "", "  ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(modulesRoot(cfg), 0o700); err != nil {
		return err
	}
	return writeFileAtomic(filepath.Join(modulesRoot(cfg), installedName), append(b, '\n'), 0o600)
}

// modulePath is the folder of an installed module.
func modulePath(cfg, id string) (string, bool) {
	for _, m := range installedModules(cfg) {
		if m.ID == id {
			if st, err := os.Stat(m.Path); err == nil && st.IsDir() {
				return m.Path, true
			}
		}
	}
	return "", false
}

// moduleSummary is the part of a module the server is told (hello.modules).
func moduleSummary(m installed) map[string]any {
	caps := m.Caps
	if caps == nil {
		caps = []string{}
	}
	return map[string]any{"id": m.ID, "version": m.Version, "caps": caps}
}

// moduleDetail is what module_list and module_install answer for one module.
func moduleDetail(m installed) map[string]any {
	d := moduleSummary(m)
	d["path"] = m.Path
	cmds := m.Commands
	if cmds == nil {
		cmds = map[string]string{}
	}
	d["commands"] = cmds
	return d
}

// realInside reports whether p, with every existing symlink followed, is root or lies inside it. The part of p that
// does not exist yet is checked lexically (it holds no symlink).
func realInside(root, p string) bool {
	rr, err := filepath.EvalSymlinks(root)
	if err != nil {
		return false
	}
	existing, rest := p, ""
	for {
		if _, err := os.Lstat(existing); err == nil {
			break
		}
		parent := filepath.Dir(existing)
		if parent == existing {
			return false
		}
		rest = filepath.Join(filepath.Base(existing), rest)
		existing = parent
	}
	re, err := filepath.EvalSymlinks(existing)
	if err != nil {
		return false
	}
	full := filepath.Join(re, rest)
	return full == rr || strings.HasPrefix(full, rr+string(filepath.Separator))
}

// within joins a manifest path to the module folder and refuses anything that resolves outside it.
func within(root, rel string) (string, error) {
	if !relInside(rel) {
		return "", badRequest("path %q is not inside the module folder", rel)
	}
	p := filepath.Join(root, filepath.FromSlash(rel))
	if !realInside(root, p) {
		return "", badRequest("path %q leaves the module folder", rel)
	}
	return p, nil
}

// installModule installs m for the paired server: download and check every file, run the steps, run verify, then
// record the module. Any failure removes the version folder (and the links made under ~/) and records nothing.
// progress is called with 0..1.
func installModule(ctx context.Context, cfg, server, tok string, m manifest, progress func(float64)) (inst installed, err error) {
	if progress == nil {
		progress = func(float64) {}
	}
	if err := validateManifest(&m); err != nil {
		return installed{}, err
	}
	if err := m.checkPlatform(); err != nil {
		return installed{}, err
	}
	modulesMu.Lock()
	defer modulesMu.Unlock()
	root := filepath.Join(modulesRoot(cfg), m.ID, m.Version)
	stage := root + ".new" // everything is built here; an installed version is replaced only once this works
	if err := os.RemoveAll(stage); err != nil {
		return installed{}, err
	}
	if err := os.MkdirAll(filepath.Join(stage, downloadDirName), 0o700); err != nil {
		return installed{}, err
	}
	defer func() {
		if err != nil {
			os.RemoveAll(stage)
			os.Remove(filepath.Dir(root)) // the id folder, only if empty
		}
	}()
	if err := downloadModuleFiles(ctx, server, tok, m, filepath.Join(stage, downloadDirName), progress); err != nil {
		return installed{}, err
	}
	unpacked := map[string]bool{}
	for _, s := range m.Steps {
		if s.Op == "unpack" {
			unpacked[s.File] = true
		}
	}
	for _, f := range m.Files { // a file no step unpacks is part of the module as it is
		if !unpacked[f.Name] {
			if err := os.Rename(filepath.Join(stage, downloadDirName, f.Name), filepath.Join(stage, f.Name)); err != nil {
				return installed{}, err
			}
		}
	}
	var homeLinks []homeLink
	for i, s := range m.Steps {
		if err := ctx.Err(); err != nil {
			return installed{}, err
		}
		l, serr := runStep(stage, root, s)
		if l != nil {
			homeLinks = append(homeLinks, *l)
		}
		if serr != nil {
			return installed{}, fmt.Errorf("step %d (%s): %w", i+1, s.Op, serr)
		}
		progress(0.9 + 0.08*float64(i+1)/float64(len(m.Steps)))
	}
	os.RemoveAll(filepath.Join(stage, downloadDirName))
	// the files write_file made, links followed: verify never runs one of them, even through a symlink step
	var written []string
	for _, s := range m.Steps {
		if s.Op == "write_file" {
			if p, err := filepath.EvalSymlinks(filepath.Join(stage, filepath.FromSlash(s.Path))); err == nil {
				written = append(written, p)
			}
		}
	}
	if err := runVerify(ctx, stage, m.Verify, written); err != nil {
		return installed{}, err
	}
	// swap: the old folder stays as .old until the new one is in place and recorded
	old := root + ".old"
	if err := os.RemoveAll(old); err != nil {
		return installed{}, err
	}
	hadOld := false
	if _, serr := os.Lstat(root); serr == nil {
		if err := os.Rename(root, old); err != nil {
			return installed{}, err
		}
		hadOld = true
	}
	var undo []func()
	rollback := func() {
		for i := len(undo) - 1; i >= 0; i-- {
			undo[i]()
		}
		if hadOld {
			os.RemoveAll(root)
			os.Rename(old, root)
		}
	}
	if err := os.Rename(stage, root); err != nil {
		rollback()
		return installed{}, err
	}
	var links []string
	for _, l := range homeLinks {
		u, lerr := createHomeLink(l)
		if lerr != nil {
			rollback()
			return installed{}, lerr
		}
		undo = append(undo, u)
		links = append(links, l.path)
	}
	inst = installed{ID: m.ID, Version: m.Version, Caps: m.Caps, Path: root, Commands: m.Commands, Links: links}
	list := installedModules(cfg)
	kept := list[:0:0]
	var prev *installed
	for i, o := range list {
		if o.ID != m.ID {
			kept = append(kept, o)
		} else {
			prev = &list[i]
		}
	}
	if err := saveInstalled(cfg, append(kept, inst)); err != nil {
		rollback()
		return installed{}, err
	}
	os.RemoveAll(old)
	if prev != nil && prev.Path != root {
		removeLinks(prev.Links, prev.Path)
	}
	removeOtherVersions(cfg, m.ID, m.Version)
	progress(1)
	return inst, nil
}

// removeOtherVersions deletes the folders of the older versions of a module once the new one is recorded.
func removeOtherVersions(cfg, id, keep string) {
	dir := filepath.Join(modulesRoot(cfg), id)
	entries, _ := os.ReadDir(dir)
	for _, e := range entries {
		if e.Name() != keep {
			os.RemoveAll(filepath.Join(dir, e.Name()))
		}
	}
}

// downloadModuleFiles fetches every file of m into dir, checking its size and SHA-256.
func downloadModuleFiles(ctx context.Context, server, tok string, m manifest, dir string, progress func(float64)) error {
	var total, done int64
	for _, f := range m.Files {
		total += f.Size
	}
	if total == 0 {
		total = 1
	}
	client := serverClient(moduleFetchLimit)
	for _, f := range m.Files {
		u := server + "/api/devices/modules/" + url.PathEscape(m.ID) + "/files/" + url.PathEscape(f.Name)
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
		if err != nil {
			return err
		}
		req.Header.Set("Authorization", "Bearer "+tok)
		resp, err := client.Do(req)
		if err != nil {
			return fmt.Errorf("download %s: %w", f.Name, err)
		}
		err = func() error {
			defer resp.Body.Close()
			if resp.StatusCode != http.StatusOK {
				return fmt.Errorf("download %s: %w", f.Name, serverError(resp))
			}
			part := filepath.Join(dir, f.Name+".partial")
			out, err := os.OpenFile(part, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o600)
			if err != nil {
				return err
			}
			h := sha256.New()
			base := done
			pw := &progressWriter{fn: func(n int64) { progress(0.9 * float64(base+n) / float64(total)) }}
			n, err := io.Copy(io.MultiWriter(out, h, pw), io.LimitReader(resp.Body, f.Size+1))
			if cerr := out.Close(); err == nil {
				err = cerr
			}
			switch {
			case err != nil:
				return fmt.Errorf("download %s: %w", f.Name, err)
			case n != f.Size:
				return fmt.Errorf("download %s: %d bytes, expected %d", f.Name, n, f.Size)
			case hex.EncodeToString(h.Sum(nil)) != f.SHA256:
				return fmt.Errorf("download %s: the file does not match its checksum", f.Name)
			}
			done += n
			return os.Rename(part, filepath.Join(dir, f.Name))
		}()
		if err != nil {
			return err
		}
	}
	return nil
}

// progressWriter reports how many bytes went through it.
type progressWriter struct {
	n  int64
	fn func(int64)
}

// Write counts p and reports the total now and then.
func (w *progressWriter) Write(p []byte) (int, error) {
	before := w.n
	w.n += int64(len(p))
	if w.n>>20 != before>>20 {
		w.fn(w.n)
	}
	return len(p), nil
}

// runStep runs one closed step inside root (the folder being built). final is where root ends up: a link under ~/
// must point there, not into root. A link under ~/ is not made here: it is returned, made once the module is in place.
func runStep(root, final string, s moduleStep) (link *homeLink, err error) {
	switch s.Op {
	case "unpack":
		dst, err := within(root, s.To)
		if err != nil {
			return nil, err
		}
		if err := os.MkdirAll(dst, 0o755); err != nil {
			return nil, err
		}
		if !realInside(root, dst) {
			return nil, badRequest("path %q leaves the module folder", s.To)
		}
		return nil, unpackArchive(filepath.Join(root, downloadDirName, s.File), dst, root)
	case "chmod":
		p, err := within(root, s.Path)
		if err != nil {
			return nil, err
		}
		mode, err := strconv.ParseUint(s.Mode, 8, 32)
		if err != nil {
			return nil, badRequest("invalid mode %q", s.Mode)
		}
		// no write bit for the group or the others (audit F5), no setuid/setgid/sticky
		return nil, os.Chmod(p, os.FileMode(mode)&0o755)
	case "write_file":
		p, err := within(root, s.Path)
		if err != nil {
			return nil, err
		}
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			return nil, err
		}
		if !realInside(root, filepath.Dir(p)) {
			return nil, badRequest("path %q leaves the module folder", s.Path)
		}
		return nil, os.WriteFile(p, []byte(s.Content), 0o644)
	case "symlink":
		return makeLink(root, final, s)
	}
	return nil, badRequest("unknown install step %q", s.Op)
}

// homeLink is a symlink under ~/ to make once the module is in place; to is an absolute path in the final folder.
type homeLink struct{ path, to string }

// makeLink creates the symlink of a step when its link is inside the module folder (relative target); for a link
// under ~/ it only checks and returns it (target in the final folder).
func makeLink(root, final string, s moduleStep) (*homeLink, error) {
	target, err := within(root, s.Target)
	if err != nil {
		return nil, err
	}
	if strings.HasPrefix(s.Link, "~") {
		// only ~/harness-<name>, directly in the home folder (checked again here: runStep may be called alone)
		if !homeLinkRe.MatchString(s.Link) {
			return nil, badRequest("link %q: a link in the home folder must be ~/harness-<name>", s.Link)
		}
		h, err := os.UserHomeDir()
		if err != nil {
			return nil, err
		}
		linkPath := filepath.Join(h, s.Link[2:])
		if filepath.Dir(linkPath) != filepath.Clean(h) {
			return nil, badRequest("link %q leaves the home folder", s.Link)
		}
		if st, err := os.Lstat(linkPath); err == nil && st.Mode()&os.ModeSymlink == 0 {
			return nil, fmt.Errorf("%s exists and is not a link", linkPath)
		}
		return &homeLink{path: linkPath, to: filepath.Join(final, filepath.FromSlash(s.Target))}, nil
	}
	linkPath, err := within(root, s.Link)
	if err != nil {
		return nil, err
	}
	to, err := filepath.Rel(filepath.Dir(linkPath), target)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(filepath.Dir(linkPath), 0o755); err != nil {
		return nil, err
	}
	if st, err := os.Lstat(linkPath); err == nil {
		if st.Mode()&os.ModeSymlink == 0 {
			return nil, fmt.Errorf("%s exists and is not a link", linkPath)
		}
		os.Remove(linkPath)
	}
	return nil, os.Symlink(to, linkPath)
}

// createHomeLink makes (or replaces) a symlink under ~/; the returned func puts back what was there before.
func createHomeLink(l homeLink) (undo func(), err error) {
	if err := os.MkdirAll(filepath.Dir(l.path), 0o755); err != nil {
		return nil, err
	}
	prev, perr := os.Readlink(l.path)
	if st, err := os.Lstat(l.path); err == nil {
		if st.Mode()&os.ModeSymlink == 0 {
			return nil, fmt.Errorf("%s exists and is not a link", l.path)
		}
		os.Remove(l.path)
	}
	if err := os.Symlink(l.to, l.path); err != nil {
		return nil, err
	}
	return func() {
		os.Remove(l.path)
		if perr == nil {
			os.Symlink(prev, l.path)
		}
	}, nil
}

// removeLinks deletes the home symlinks that still point into root.
func removeLinks(links []string, root string) {
	for _, l := range links {
		if dest, err := os.Readlink(l); err == nil && (dest == root || strings.HasPrefix(dest, root+string(filepath.Separator))) {
			os.Remove(l)
		}
	}
}

// unpackArchive extracts a tar (gzip or not) into dst. It refuses absolute names, "..", device files, symlinks and
// hardlinks that point outside dst, and anything that would be written through a link leaving root.
func unpackArchive(archive, dst, root string) error {
	f, err := os.Open(archive)
	if err != nil {
		return err
	}
	defer f.Close()
	var r io.Reader = f
	magic := make([]byte, 2)
	if _, err := io.ReadFull(f, magic); err == nil && magic[0] == 0x1f && magic[1] == 0x8b {
		f.Seek(0, io.SeekStart)
		gz, err := gzip.NewReader(f)
		if err != nil {
			return err
		}
		defer gz.Close()
		r = gz
	} else {
		f.Seek(0, io.SeekStart)
	}
	tr := tar.NewReader(r)
	var written int64
	for {
		h, err := tr.Next()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return fmt.Errorf("unpack: %w", err)
		}
		name := strings.TrimPrefix(h.Name, "./")
		if name == "" || name == "." {
			continue
		}
		if !relInside(strings.TrimSuffix(name, "/")) {
			return fmt.Errorf("unpack: unsafe name %q", h.Name)
		}
		p := filepath.Join(dst, filepath.FromSlash(name))
		if !realInside(root, filepath.Dir(p)) {
			return fmt.Errorf("unpack: %q would be written outside the module folder", h.Name)
		}
		switch h.Typeflag {
		case tar.TypeDir:
			if err := os.MkdirAll(p, 0o755); err != nil {
				return err
			}
		case tar.TypeReg:
			if written += h.Size; written > maxUnpacked {
				return errors.New("unpack: the archive is too large")
			}
			if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
				return err
			}
			os.Remove(p)
			// mode of the archive without the group/other write bits (audit F5); the owner can always write
			out, err := os.OpenFile(p, os.O_CREATE|os.O_EXCL|os.O_WRONLY, os.FileMode(h.Mode)&0o755|0o200)
			if err != nil {
				return err
			}
			_, err = io.Copy(out, tr)
			if cerr := out.Close(); err == nil {
				err = cerr
			}
			if err != nil {
				return err
			}
			os.Chmod(p, os.FileMode(h.Mode)&0o755|0o200)
		case tar.TypeSymlink:
			if h.Linkname == "" || filepath.IsAbs(h.Linkname) || strings.HasPrefix(h.Linkname, "/") || strings.Contains(h.Linkname, "\\") {
				return fmt.Errorf("unpack: link %q points to %q", h.Name, h.Linkname)
			}
			lex := filepath.Join(filepath.Dir(p), h.Linkname)
			if lex != filepath.Clean(root) && !strings.HasPrefix(lex, filepath.Clean(root)+string(filepath.Separator)) {
				return fmt.Errorf("unpack: link %q points outside the module folder", h.Name)
			}
			if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
				return err
			}
			os.Remove(p)
			if err := os.Symlink(h.Linkname, p); err != nil {
				return err
			}
			if !realInside(root, p) { // a chain of links that leaves anyway
				os.Remove(p)
				return fmt.Errorf("unpack: link %q points outside the module folder", h.Name)
			}
		case tar.TypeLink:
			ln := strings.TrimPrefix(h.Linkname, "./")
			if !relInside(ln) {
				return fmt.Errorf("unpack: hard link %q points to %q", h.Name, h.Linkname)
			}
			src := filepath.Join(dst, filepath.FromSlash(ln))
			if st, err := os.Lstat(src); err != nil || !st.Mode().IsRegular() || !realInside(root, src) {
				return fmt.Errorf("unpack: hard link %q points to %q, which is not a file of the archive", h.Name, h.Linkname)
			}
			if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
				return err
			}
			os.Remove(p)
			if err := os.Link(src, p); err != nil {
				return err
			}
		default:
			return fmt.Errorf("unpack: %q is a special file (type %q), refused", h.Name, string(h.Typeflag))
		}
	}
}

// runVerify runs the manifest's verify command in the module folder; exit code 0 is required. The program is always a
// regular file of the module folder (links followed, never outside it, never one of the written files), run without
// a shell; it is killed after verifyTimeout, and a child that keeps its output open is cut off verifyWaitDelay later,
// so a verify can never hold modulesMu (and every later install or removal) forever. Its output is capped.
func runVerify(ctx context.Context, root string, argv []string, written []string) error {
	if len(argv) == 0 {
		return nil
	}
	if err := checkVerify(&manifest{Verify: argv}); err != nil {
		return err
	}
	bin, err := within(root, argv[0])
	if err != nil {
		return err
	}
	real, err := filepath.EvalSymlinks(bin)
	if err != nil {
		return fmt.Errorf("the module check %s is missing", argv[0])
	}
	if st, err := os.Stat(real); err != nil || !st.Mode().IsRegular() {
		return badRequest("the module check %s is not a file", argv[0])
	}
	for _, w := range written {
		if real == w {
			return badRequest("the module check %s is a file written by the card", argv[0])
		}
	}
	vctx, cancel := context.WithTimeout(ctx, verifyTimeout)
	defer cancel()
	cmd := exec.CommandContext(vctx, real, argv[1:]...)
	cmd.Dir = root
	cmd.Env = append(os.Environ(), "HARNESS_LINK_MODULE="+root)
	cmd.WaitDelay = verifyWaitDelay
	out := &cappedBuffer{max: maxVerifyOutput}
	cmd.Stdout, cmd.Stderr = out, out
	if err := cmd.Run(); err != nil {
		msg := firstRunes(out.String(), 300)
		if msg != "" {
			msg = ": " + msg
		}
		return fmt.Errorf("the module check failed (%v)%s", err, msg)
	}
	return nil
}

// cappedBuffer keeps the first max bytes written to it and drops the rest (never fails, so the command never blocks).
type cappedBuffer struct {
	mu  sync.Mutex
	buf []byte
	max int
}

// Write keeps what fits.
func (b *cappedBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if room := b.max - len(b.buf); room > 0 {
		if len(p) < room {
			room = len(p)
		}
		b.buf = append(b.buf, p[:room]...)
	}
	return len(p), nil
}

// String is what was kept.
func (b *cappedBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return string(b.buf)
}

// removeModule deletes an installed module, its folder and the links it made under ~/.
func removeModule(cfg, id string) error {
	if !moduleIDRe.MatchString(id) {
		return badRequest("invalid module id %q", id)
	}
	modulesMu.Lock()
	defer modulesMu.Unlock()
	list := installedModules(cfg)
	kept := list[:0:0]
	var found *installed
	for i := range list {
		if list[i].ID == id {
			found = &list[i]
			continue
		}
		kept = append(kept, list[i])
	}
	if found == nil {
		return &opError{"not_found", "module " + id + " is not installed"}
	}
	removeLinks(found.Links, found.Path)
	if err := os.RemoveAll(filepath.Join(modulesRoot(cfg), id)); err != nil {
		return err
	}
	return saveInstalled(cfg, kept)
}

// availableModules reads the cache of the list the server gave.
func availableModules(cfg string) []manifest {
	b, err := os.ReadFile(filepath.Join(modulesRoot(cfg), availableName))
	if err != nil {
		return nil
	}
	var body struct {
		Modules []manifest `json:"modules"`
	}
	if json.Unmarshal(b, &body) != nil {
		return nil
	}
	return body.Modules
}

// fetchModuleList asks the paired server for its module list and caches it (atomic, 0600). Errors are for the log.
func fetchModuleList(ctx context.Context, c *Config, cfg string) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.Server+"/api/devices/modules", nil)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+c.Token)
	resp, err := serverClient(30 * time.Second).Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return serverError(resp)
	}
	b, err := io.ReadAll(io.LimitReader(resp.Body, maxModuleList+1))
	if err != nil {
		return err
	}
	if len(b) > maxModuleList {
		return errors.New("the module list is too large")
	}
	var probe struct {
		Modules []manifest `json:"modules"`
	}
	if err := json.Unmarshal(b, &probe); err != nil {
		return err
	}
	if err := os.MkdirAll(modulesRoot(cfg), 0o700); err != nil {
		return err
	}
	return writeFileAtomic(filepath.Join(modulesRoot(cfg), availableName), b, 0o600)
}

// adoptModule moves an existing folder to <config>/modules/<id>/<version>/ after checking that every file of the
// cached manifest is in it with the right SHA-256. Nothing is downloaded and no step runs. A refusal leaves the
// folder as it was.
func adoptModule(cfg, id, src string) (installed, error) {
	var m *manifest
	for _, c := range availableModules(cfg) {
		if c.ID == id {
			c := c
			m = &c
		}
	}
	if m == nil {
		return installed{}, errors.New("unknown module " + id + " (the list from the server is not here yet: connect Harness Link first)")
	}
	if err := validateManifest(m); err != nil {
		return installed{}, err
	}
	if err := m.checkPlatform(); err != nil {
		return installed{}, err
	}
	src, err := filepath.Abs(src)
	if err != nil {
		return installed{}, err
	}
	if st, err := os.Stat(src); err != nil || !st.IsDir() {
		return installed{}, errors.New(src + " is not a folder")
	}
	if len(m.Files) == 0 {
		return installed{}, errors.New("this module lists no file to check: nothing can be adopted")
	}
	for _, f := range m.Files {
		got, err := fileSHA256(filepath.Join(src, f.Name))
		if err != nil {
			return installed{}, fmt.Errorf("%s: %w", f.Name, err)
		}
		if got != f.SHA256 {
			return installed{}, fmt.Errorf("%s does not match the module (checksum differs)", f.Name)
		}
	}
	modulesMu.Lock()
	defer modulesMu.Unlock()
	dest := filepath.Join(modulesRoot(cfg), m.ID, m.Version)
	if _, err := os.Lstat(dest); err == nil {
		return installed{}, errors.New("module " + m.ID + " " + m.Version + " is already installed")
	}
	if err := os.MkdirAll(filepath.Dir(dest), 0o700); err != nil {
		return installed{}, err
	}
	if err := os.Rename(src, dest); err != nil {
		return installed{}, fmt.Errorf("cannot move the folder (same disk needed): %w", err)
	}
	inst := installed{ID: m.ID, Version: m.Version, Caps: m.Caps, Path: dest, Commands: m.Commands}
	list := installedModules(cfg)
	kept := list[:0:0]
	for _, o := range list {
		if o.ID != m.ID {
			kept = append(kept, o)
		}
	}
	if err := saveInstalled(cfg, append(kept, inst)); err != nil {
		os.Rename(dest, src)
		return installed{}, err
	}
	removeOtherVersions(cfg, m.ID, m.Version)
	return inst, nil
}

// fileSHA256 is the hex SHA-256 of a regular file.
func fileSHA256(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	if st, err := f.Stat(); err != nil || !st.Mode().IsRegular() {
		return "", errors.New("not a file")
	}
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

// cliModule is `harness-link module list|path <id>|remove <id>|adopt <id> <folder>`.
func cliModule(dir string, args []string) int {
	const use = "Usage: harness-link module list | path ID | remove ID | adopt ID FOLDER\n"
	if len(args) == 0 {
		cliOutput(use)
		return 2
	}
	switch {
	case args[0] == "list" && len(args) == 1:
		l := installedModules(dir)
		if len(l) == 0 {
			cliOutput("No module installed.\n")
		}
		for _, m := range l {
			cliOutput(fmt.Sprintf("%s %s  %s\n", m.ID, m.Version, m.Path))
		}
	case args[0] == "path" && len(args) == 2:
		p, ok := modulePath(dir, args[1])
		if !ok {
			cliOutput("Module " + args[1] + " is not installed.\n")
			return 1
		}
		cliOutput(p + "\n")
	case args[0] == "remove" && len(args) == 2:
		if err := removeModule(dir, args[1]); err != nil {
			cliOutput("Cannot remove: " + shortErr(err) + "\n")
			return 1
		}
		cliOutput("Module " + args[1] + " removed.\n")
	case args[0] == "adopt" && len(args) == 3:
		m, err := adoptModule(dir, args[1], args[2])
		if err != nil {
			cliOutput("Cannot adopt: " + shortErr(err) + "\n")
			return 1
		}
		cliOutput("Module " + m.ID + " " + m.Version + " adopted: " + m.Path + "\n")
	default:
		cliOutput(use)
		return 2
	}
	return 0
}

// serveModule answers module_install, module_remove and module_list (run in the work goroutine).
func (a *agent) serveModule(r request) (map[string]any, error) {
	if a.stateDir == "" {
		return nil, &opError{"unsupported", "modules need a configuration folder"}
	}
	if r.T == "module_list" {
		l := []map[string]any{}
		for _, m := range installedModules(a.stateDir) {
			l = append(l, moduleDetail(m))
		}
		return map[string]any{"modules": l}, nil
	}
	// audit E1: a module's verify runs a program on this computer, so a server request needs the Terminal function
	// (Compute alone no longer allows it); the person's own menu requests go through runModuleRequest instead
	if !a.fn.allowed("terminal") {
		return nil, &opError{"off", "installing or removing a module needs the Terminal function, which is off on this computer (harness-link allow terminal turns it on)"}
	}
	if a.priv != nil && a.priv.get() != "" {
		return nil, &opError{"private", "private mode is on: modules are not installed or removed until the person turns it off"}
	}
	if r.T == "module_remove" {
		if err := a.removeModuleNow(r.Module); err != nil {
			return nil, err
		}
		return map[string]any{"removed": r.Module}, nil
	}
	var m manifest
	if len(r.Manifest) == 0 || json.Unmarshal(r.Manifest, &m) != nil || m.ID == "" {
		return nil, badRequest("module_install needs a manifest object")
	}
	if r.Module != "" && r.Module != m.ID {
		return nil, badRequest("module %q does not match the manifest (%q)", r.Module, m.ID)
	}
	inst, err := a.installModuleNow(m)
	if err != nil {
		return nil, err
	}
	return map[string]any{"module": moduleDetail(inst)}, nil
}

// removeModuleNow removes a module, logs it and sends a new hello (server message and menu request alike).
func (a *agent) removeModuleNow(id string) error {
	if err := removeModule(a.stateDir, id); err != nil {
		return err
	}
	a.say(lInfo, "Module "+clean(id)+" removed")
	a.helloAgain()
	return nil
}

// installModuleNow installs a module with its install activity and progress (the icon and the menu show it), then
// sends a new hello. A failure is flagged for the menu bar app.
func (a *agent) installModuleNow(m manifest) (installed, error) {
	// the label is shown as is in the French menu ("Installation en cours : …"): the module's name, no English verb
	label := m.Name
	if label == "" {
		label = m.ID
	}
	end := a.declare(kindInstall, label)
	defer end()
	a.say(lInfo, "Installing module "+clean(m.ID)+" "+clean(m.Version)+"...")
	inst, err := installModule(context.Background(), a.stateDir, a.cfg.Server, a.cfg.Token, m, func(p float64) {
		_ = setProgress(a.stateDir, os.Getpid(), kindInstall, p)
	})
	if err != nil {
		a.flagError("Module " + m.ID)
		a.say(lErr, "Module "+clean(m.ID)+" failed: "+shortErr(err))
		return installed{}, err
	}
	a.say(lOK, "Module "+clean(m.ID)+" "+clean(m.Version)+" installed")
	a.helloAgain()
	return inst, nil
}
