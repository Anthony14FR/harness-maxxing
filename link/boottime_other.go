//go:build !darwin && !linux

package main

import "time"

// bootTime is unknown on these systems (nobody reads the activity files there): zero, so only the PID is checked.
func bootTime() time.Time { return time.Time{} }
