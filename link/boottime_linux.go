package main

import (
	"bufio"
	"os"
	"strconv"
	"strings"
	"time"
)

// bootTime is when Linux last started (btime of /proc/stat), zero when it cannot be read. Activity and lock files
// older than this were written before a reboot: their PID may now belong to another process (final review M1).
func bootTime() time.Time {
	f, err := os.Open("/proc/stat")
	if err != nil {
		return time.Time{}
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		if rest, ok := strings.CutPrefix(sc.Text(), "btime "); ok {
			if n, err := strconv.ParseInt(strings.TrimSpace(rest), 10, 64); err == nil && n > 0 {
				return time.Unix(n, 0)
			}
		}
	}
	return time.Time{}
}
