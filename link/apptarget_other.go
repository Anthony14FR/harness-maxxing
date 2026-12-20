//go:build !darwin && !windows && !linux

package main

// Other systems: private mode and background targets exist on macOS, Windows and Linux (X11) only.

import "image"

const privateSupported = false

func appPID(string) int32        { return 0 }
func frontAppPID() int32         { return 0 }
func postTarget() int32          { return 0 }
func runningApps() []string      { return nil }
func privateCheck(string) string { return "" }

func maskToApp(_ backend, img image.Image, _ int32) (image.Image, error) {
	return blank(img.Bounds()), nil // never more than asked: nothing
}

func pointInApp(backend, float64, float64, float64, float64, int32) bool { return false }

func postToApp(int32, func() error) error {
	return &opError{"unsupported", "sending keys to an app in the background works on a Mac, a Windows PC or Linux only"}
}
