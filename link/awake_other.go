//go:build !darwin

package main

// keepAwake is a no-op outside macOS (a variable so tests can replace it).
var keepAwake = func(pid int) (stop func()) { return func() {} }
