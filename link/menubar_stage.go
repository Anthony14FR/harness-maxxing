package main

import (
	"fmt"
	"os"
	"path/filepath"
)

// replaceBundle builds the complete new app bundle in a hidden sibling folder, signs it there, and only then swaps
// it in place of the current app. The live bundle is never modified: if building or signing fails, the current app
// (and its macOS permissions) stays exactly as it was. build fills the staging folder, sign signs it.
func replaceBundle(app string, build func(dir string) error, sign func(dir string) error) error {
	parent, name := filepath.Dir(app), filepath.Base(app)
	staged := filepath.Join(parent, "."+name+".new")
	old := filepath.Join(parent, "."+name+".old")
	_ = os.RemoveAll(staged) // leftovers of a crashed run
	if _, err := os.Lstat(app); err != nil {
		// a crash between the two renames left the only copy in .old: put it back before anything else
		if _, oerr := os.Lstat(old); oerr == nil {
			if err := os.Rename(old, app); err != nil {
				return err
			}
		}
	}
	_ = os.RemoveAll(old)
	if err := os.MkdirAll(parent, 0o755); err != nil {
		return err
	}
	if err := build(staged); err != nil {
		_ = os.RemoveAll(staged)
		return err
	}
	if err := sign(staged); err != nil {
		_ = os.RemoveAll(staged)
		return fmt.Errorf("the menu bar app could not be signed (%v): run `harness-link background on` from the Terminal app", err)
	}
	_, statErr := os.Lstat(app)
	hadApp := statErr == nil
	if hadApp {
		if err := os.Rename(app, old); err != nil {
			_ = os.RemoveAll(staged)
			return err
		}
	}
	if err := os.Rename(staged, app); err != nil {
		if hadApp {
			_ = os.Rename(old, app)
		}
		_ = os.RemoveAll(staged)
		return err
	}
	_ = os.RemoveAll(old)
	return nil
}
