//go:build !windows

package main

import "os"

// makeSymlink makes a symbolic link (modules.go): a plain os.Symlink outside Windows.
func makeSymlink(to, link string) error { return os.Symlink(to, link) }

// isModLink: a link made by makeSymlink.
func isModLink(_ string, st os.FileInfo) bool { return st.Mode()&os.ModeSymlink != 0 }
