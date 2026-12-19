package main

import (
	"io"
	"os"
	"testing"
)

// TestMacInfoPlistCommandPrintsTheConstant checks that `harness-link mac-info-plist` prints infoPlist byte for byte.
func TestMacInfoPlistCommandPrintsTheConstant(t *testing.T) {
	old := os.Stdout
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	os.Stdout = w
	code := realMain([]string{"mac-info-plist"})
	w.Close()
	os.Stdout = old
	out, _ := io.ReadAll(r)
	if code != 0 || string(out) != infoPlist {
		t.Fatalf("code %d, output differs from infoPlist: %q", code, out)
	}
}
