//go:build windows

package main

import (
	"runtime"
	"sync"
	"time"

	"golang.org/x/sys/windows"
)

var pSetThreadExecutionState = windows.NewLazySystemDLL("kernel32.dll").NewProc("SetThreadExecutionState")

const (
	esSystemRequired = 0x00000001
	esContinuous     = 0x80000000
)

// keepAwake stops the PC from going to sleep while process pid lives and until stop is called: a thread of its own
// holds SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) (the screen may still turn off, as with caffeinate
// -i on the Mac). It is a variable so tests can replace it.
var keepAwake = func(pid int) (stop func()) {
	done := make(chan struct{})
	go func() {
		runtime.LockOSThread() // the request belongs to the thread that made it
		defer runtime.UnlockOSThread()
		if r, _, _ := pSetThreadExecutionState.Call(esContinuous | esSystemRequired); r == 0 {
			return
		}
		defer pSetThreadExecutionState.Call(esContinuous)
		tick := time.NewTicker(5 * time.Second)
		defer tick.Stop()
		for {
			select {
			case <-done:
				return
			case <-tick.C:
				if !pidAlive(pid) {
					return
				}
			}
		}
	}()
	var once sync.Once
	return func() { once.Do(func() { close(done) }) }
}
