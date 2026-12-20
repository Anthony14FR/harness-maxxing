package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

type fmTarEntry struct {
	name, body string
	kind       byte
}

func makeFmTarGz(t *testing.T, entries []fmTarEntry) []byte {
	t.Helper()
	var buf bytes.Buffer
	zw := gzip.NewWriter(&buf)
	tw := tar.NewWriter(zw)
	for _, e := range entries {
		h := &tar.Header{Name: e.name, Mode: 0o644, Typeflag: e.kind}
		if e.kind == tar.TypeReg {
			h.Size = int64(len(e.body))
		}
		if e.kind == tar.TypeSymlink {
			h.Linkname = "/etc/passwd"
		}
		if err := tw.WriteHeader(h); err != nil {
			t.Fatal(err)
		}
		if e.kind == tar.TypeReg {
			if _, err := tw.Write([]byte(e.body)); err != nil {
				t.Fatal(err)
			}
		}
	}
	tw.Close()
	zw.Close()
	return buf.Bytes()
}

func fmRel(v string) []fmTarEntry {
	return []fmTarEntry{
		{name: "frame-maxxing-" + v + "/", kind: tar.TypeDir},
		{name: "frame-maxxing-" + v + "/package.json", body: `{"name":"frame-maxxing","version":"` + v + `","type":"module"}`, kind: tar.TypeReg},
		{name: "frame-maxxing-" + v + "/src/render.js", body: "export const render = 1\n", kind: tar.TypeReg},
		{name: "frame-maxxing-" + v + "/bin/link", kind: tar.TypeSymlink},
	}
}

func TestFmArchiveExtractsInsideItsFolder(t *testing.T) {
	dst := t.TempDir()
	if err := untarFM(makeFmTarGz(t, fmRel("0.1.0")), dst); err != nil {
		t.Fatal(err)
	}
	if b, err := os.ReadFile(filepath.Join(dst, "src", "render.js")); err != nil || string(b) != "export const render = 1\n" {
		t.Fatalf("render.js: %q %v", b, err)
	}
	if _, err := os.Lstat(filepath.Join(dst, "bin", "link")); err == nil {
		t.Fatal("a link of the archive was extracted")
	}
	for _, bad := range []string{"top/../../evil.js", "top/../escape.js"} {
		d := t.TempDir()
		err := untarFM(makeFmTarGz(t, []fmTarEntry{{name: bad, body: "x", kind: tar.TypeReg}}), d)
		if err == nil {
			t.Fatalf("%s was extracted", bad)
		}
	}
	if err := untarFM([]byte("not gzip"), t.TempDir()); err == nil {
		t.Fatal("a damaged archive was accepted")
	}
}

func TestFmInstallChecksTheRelease(t *testing.T) {
	good := makeFmTarGz(t, fmRel("0.1.0"))
	other := makeFmTarGz(t, fmRel("0.2.0"))
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v0.1.0":
			w.Write(good)
		case "/v0.3.0":
			w.Write(other) // a tag that does not hold the version it names
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()
	root := t.TempDir()
	dir := filepath.Join(root, "fm-0.1.0")
	if err := installFM(context.Background(), srv.URL+"/v0.1.0", "0.1.0", dir); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(dir, "src", "render.js")); err != nil {
		t.Fatal(err)
	}
	if err := installFM(context.Background(), srv.URL+"/v0.3.0", "0.3.0", filepath.Join(root, "fm-0.3.0")); err == nil {
		t.Fatal("an archive of another version was installed")
	}
	if err := installFM(context.Background(), srv.URL+"/v9.9.9", "9.9.9", filepath.Join(root, "fm-9.9.9")); err == nil {
		t.Fatal("a missing release was installed")
	}
	left, _ := os.ReadDir(root)
	if len(left) != 1 {
		t.Fatalf("half installs left behind: %v", left)
	}
}

func TestFmJobArguments(t *testing.T) {
	for _, ok := range [][]string{{"film", "out.mp4"}, {"film", "film.webm"}, {"x", "a.GIF"}} {
		if err := fmArgs(ok); err != nil {
			t.Fatalf("%v refused: %v", ok, err)
		}
	}
	for _, bad := range [][]string{{"film"}, {"film", "out.exe"}, {"../x", "out.mp4"}, {"film", "C:out.mp4"}, {"film", "a/b.mp4"}, {"a", "b.mp4", "c"}} {
		if err := fmArgs(bad); err == nil {
			t.Fatalf("%v accepted", bad)
		}
	}
	if nodeMajor("v22.11.0\n") != 22 || nodeMajor("v18.1.0") != 18 || nodeMajor("") != 0 {
		t.Fatal("nodeMajor")
	}
	env := fmEnv([]string{"PATH=/bin", "FM_ON_RENDER=rm -rf /", "fm_on_render=x", "FM_CHROME=/c"})
	if len(env) != 2 || env[0] != "PATH=/bin" || env[1] != "FM_CHROME=/c" {
		t.Fatalf("fmEnv: %v", env)
	}
}
