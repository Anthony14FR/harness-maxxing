package main

import (
	"time"

	"golang.org/x/sys/unix"
)

// bootTime is when macOS last started (kern.boottime), zero when it cannot be read. Activity and lock files older
// than this were written before a reboot: their PID may now belong to another process (final review M1).
func bootTime() time.Time {
	tv, err := unix.SysctlTimeval("kern.boottime")
	if err != nil || tv.Sec <= 0 {
		return time.Time{}
	}
	return time.Unix(tv.Sec, int64(tv.Usec)*1000)
}
