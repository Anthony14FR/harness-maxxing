//go:build !darwin

package main

// removeLegacyMacApps: the legacy copy exists on the Mac only.
func removeLegacyMacApps() string { return "" }
