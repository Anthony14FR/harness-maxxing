package main

import (
	"os/exec"
	"strconv"
)

// keepAwake stops the Mac from idle-sleeping while process pid lives: caffeinate -i -w pid (it exits with the
// pid). It is a variable so tests can replace it.
var keepAwake = func(pid int) (stop func()) {
	c := exec.Command("/usr/bin/caffeinate", "-i", "-w", strconv.Itoa(pid))
	if err := c.Start(); err != nil {
		return func() {}
	}
	return func() {
		c.Process.Kill()
		c.Wait()
	}
}
