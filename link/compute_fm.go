package main

// Frame Maxxing renders (job kind "fm"): the server prepares the film (its soundtrack, voice and keys stay there) and
// copies the project into a job folder; this computer takes the pictures in its own Chrome / Edge and encodes them
// with its ffmpeg, through a Frame Maxxing release that Harness Link downloads once per version from GitHub
// (makushingu/frame-maxxing, tag vX.Y.Z) into workDir()/compute/fm-<version>.
//
// The film's page runs with access to local files (Frame Maxxing opens it from disk), so a render also needs the
// Terminal function: it never gives Harness more than the person already allowed.

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const (
	fmRelease    = "https://codeload.github.com/makushingu/frame-maxxing/tar.gz/refs/tags/v"
	fmArchiveMax = 64 << 20  // the release archive (about 1 MB today)
	fmTreeMax    = 256 << 20 // its files once extracted
	fmNodeMajor  = 22
	fmScript     = "harness-render.mjs"
)

// fmRenderScript renders the film of a job folder without rebuilding its soundtrack (the server already did, with
// its sample pack and voices): `node harness-render.mjs <project> <video file>`, run in the job folder.
const fmRenderScript = `// Written by Harness Link: renders a Frame Maxxing film as the server prepared it.
import { resolve } from 'node:path';
import { openProject } from './src/project.js';
import { refreshRuntime } from './src/sound.js';
import { render } from './src/render.js';

const [dir, out] = process.argv.slice(2);
const log = (l) => process.stderr.write(l + '\n');
try {
  const project = openProject(dir);
  refreshRuntime(project, log);
  const file = await render(project, { out: resolve(out), onLog: log, onNote: log, onWarn: (m) => log('warning  ' + m) });
  process.stdout.write(file + '\n');
} catch (e) {
  log('fm: ' + (e && e.message ? e.message : String(e)));
  process.exitCode = 1;
}
`

var fmFormats = map[string]bool{"mp4": true, "webm": true, "mov": true, "gif": true}

// fmArgs checks the two arguments of an fm job: the project folder and the video file, both in the job folder.
func fmArgs(args []string) error {
	if len(args) != 2 {
		return badRequest("args: the project folder and the video file")
	}
	for _, x := range args {
		if err := safeArg(x); err != nil {
			return err
		}
	}
	ext := strings.ToLower(strings.TrimPrefix(filepath.Ext(args[1]), "."))
	if !fmFormats[ext] {
		return badRequest("args: the video file ends in .mp4, .webm, .mov or .gif")
	}
	return nil
}

// nodeMajor is the major version of a `node --version` answer (v22.11.0 -> 22), 0 when unreadable.
func nodeMajor(v string) int {
	v = strings.TrimPrefix(strings.TrimSpace(v), "v")
	n, _ := strconv.Atoi(strings.SplitN(v, ".", 2)[0])
	return n
}

// fmTools finds node (22 or newer), ffmpeg and ffprobe; a missing one is said with how to install it.
func fmTools(ctx context.Context) (string, error) {
	node, err := exec.LookPath("node")
	if err != nil {
		return "", &opError{"missing", "Node.js 22 or newer is not installed on this computer (https://nodejs.org)"}
	}
	vctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	out, _ := exec.CommandContext(vctx, node, "--version").Output()
	if m := nodeMajor(string(out)); m < fmNodeMajor {
		return "", &opError{"missing", fmt.Sprintf("Frame Maxxing needs Node.js %d or newer (this computer has %s): update it from https://nodejs.org",
			fmNodeMajor, strings.TrimSpace(string(out)))}
	}
	for _, x := range []string{"ffmpeg", "ffprobe"} {
		if _, err := exec.LookPath(x); err != nil {
			return "", &opError{"missing", x + " is not installed on this computer (Windows: winget install Gyan.FFmpeg; " +
				"Mac: brew install ffmpeg; Linux: the ffmpeg package), then restart Harness Link"}
		}
	}
	return node, nil
}

// fmToolkit returns the render script of Frame Maxxing v, downloading the release the first time.
func (a *agent) fmToolkit(ctx context.Context, v string) (string, error) {
	if !versionRe.MatchString(v) {
		return "", badRequest("version: the Frame Maxxing version of the server (x.y.z)")
	}
	dir := filepath.Join(workDir(), "compute", "fm-"+v)
	if _, err := os.Stat(filepath.Join(dir, "src", "render.js")); err != nil {
		a.say(lAction, "Installing Frame Maxxing "+v+" for renders (once)")
		ictx, cancel := context.WithTimeout(ctx, installMax)
		defer cancel()
		if err := installFM(ictx, fmRelease+v, v, dir); err != nil {
			return "", err
		}
	}
	script := filepath.Join(dir, fmScript)
	if b, err := os.ReadFile(script); err != nil || string(b) != fmRenderScript {
		if err := os.WriteFile(script, []byte(fmRenderScript), 0o644); err != nil {
			return "", fileErr(err)
		}
	}
	return script, nil
}

// installFM downloads the release archive and extracts it next to dir, then moves it into place (never half there).
func installFM(ctx context.Context, url, v, dir string) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	resp, err := (&http.Client{}).Do(req)
	if err != nil {
		return &opError{"failed", "downloading Frame Maxxing failed: " + shortErr(err)}
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return &opError{"failed", fmt.Sprintf("downloading Frame Maxxing %s failed: GitHub answered %d", v, resp.StatusCode)}
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, fmArchiveMax+1))
	if err != nil {
		return &opError{"failed", "downloading Frame Maxxing failed: " + shortErr(err)}
	}
	if len(data) > fmArchiveMax {
		return &opError{"failed", "the Frame Maxxing archive is larger than expected"}
	}
	parent := filepath.Dir(dir)
	if err := os.MkdirAll(parent, 0o755); err != nil {
		return fileErr(err)
	}
	tmp, err := os.MkdirTemp(parent, "fm-"+v+"-part-")
	if err != nil {
		return fileErr(err)
	}
	defer os.RemoveAll(tmp)
	if err := untarFM(data, tmp); err != nil {
		return err
	}
	var pkg struct {
		Name    string `json:"name"`
		Version string `json:"version"`
	}
	if b, err := os.ReadFile(filepath.Join(tmp, "package.json")); err != nil || json.Unmarshal(b, &pkg) != nil ||
		pkg.Name != "frame-maxxing" || pkg.Version != v {
		return &opError{"failed", "the downloaded archive is not Frame Maxxing " + v}
	}
	if _, err := os.Stat(filepath.Join(tmp, "src", "render.js")); err != nil {
		return &opError{"failed", "the downloaded Frame Maxxing has no renderer"}
	}
	_ = os.RemoveAll(dir) // a broken earlier install
	if err := os.Rename(tmp, dir); err != nil {
		if _, e2 := os.Stat(filepath.Join(dir, "src", "render.js")); e2 == nil {
			return nil // another render installed it at the same time
		}
		return fileErr(err)
	}
	return nil
}

// untarFM extracts a GitHub archive (one top folder, stripped) into dst: regular files and folders only, every path
// inside dst, a bounded total size.
func untarFM(data []byte, dst string) error {
	zr, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		return &opError{"failed", "the Frame Maxxing archive is not a .tar.gz"}
	}
	tr := tar.NewReader(zr)
	var total int64
	for {
		h, err := tr.Next()
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return &opError{"failed", "the Frame Maxxing archive is damaged: " + shortErr(err)}
		}
		name := strings.ReplaceAll(h.Name, `\`, "/")
		_, rest, ok := strings.Cut(name, "/")
		if !ok || rest == "" || h.Typeflag == tar.TypeXGlobalHeader {
			continue
		}
		clean := path.Clean(rest)
		if path.IsAbs(clean) || clean == ".." || strings.HasPrefix(clean, "../") || strings.Contains(clean, ":") {
			return &opError{"failed", "the Frame Maxxing archive holds a path outside its folder"}
		}
		p := filepath.Join(dst, filepath.FromSlash(clean))
		switch h.Typeflag {
		case tar.TypeDir:
			if err := os.MkdirAll(p, 0o755); err != nil {
				return fileErr(err)
			}
		case tar.TypeReg:
			total += h.Size
			if total > fmTreeMax {
				return &opError{"failed", "the Frame Maxxing archive is larger than expected"}
			}
			if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
				return fileErr(err)
			}
			f, err := os.OpenFile(p, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
			if err != nil {
				return fileErr(err)
			}
			_, err = io.Copy(f, io.LimitReader(tr, h.Size))
			if cerr := f.Close(); err == nil {
				err = cerr
			}
			if err != nil {
				return fileErr(err)
			}
		default: // links and devices: never
		}
	}
}

// fmEnv: the environment of a render, without a hook that would run a command after it.
func fmEnv(env []string) []string {
	out := env[:0:0]
	for _, e := range env {
		if !strings.HasPrefix(strings.ToUpper(e), "FM_ON_RENDER=") {
			out = append(out, e)
		}
	}
	return out
}
