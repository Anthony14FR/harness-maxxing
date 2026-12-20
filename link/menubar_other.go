//go:build !darwin && !windows && !linux

package main

// Background mode with a menu bar icon exists on the Mac (menubar_darwin.go) and Windows (menubar_windows.go) only.

const backgroundSupported = false

const backgroundOnText = ""

func runMenubar() int { return 2 }

func installBackground() error { return nil }

func removeBackground(bool) error { return nil }

func backgroundStatus() string { return "" }

// firstRun: the downloaded app exists on the Mac only (firstrun_darwin.go).
func firstRun() (int, bool) { return 0, false }
