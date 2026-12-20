//go:build !darwin && !windows && !linux

package main

// keepAwake is a no-op outside macOS and Windows (a variable so tests can replace it).
var keepAwake = func(pid int) (stop func()) { return func() {} }
