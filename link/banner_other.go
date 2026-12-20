//go:build !linux

package main

// The Mac's banner is drawn by the menu bar app (banner_darwin.go); the agent draws none itself.
func startPilotBanner(string, backend, func(string, ...any)) (stop func()) { return func() {} }
