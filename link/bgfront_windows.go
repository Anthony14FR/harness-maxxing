//go:build windows

package main

// Some Win32 apps (WinForms, classic dialogs) activate their window when UI Automation presses a button or sets a
// field, even with no click: an action meant for an app in the background would then take the person's window away.
// keepFront notes the window in front before such an action and puts it back in front when it changed.

import (
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	pAttachThreadInput = user32.NewProc("AttachThreadInput")
	pGetWindowTextW    = user32.NewProc("GetWindowTextW")
)

// bgFrontWait: how long an app may take to activate itself after the action (its message queue runs after ours).
const bgFrontWait = 150 * time.Millisecond

// keepFront returns the function to call after the background action.
func keepFront() (restore func()) {
	prev, _, _ := pGetForegroundWindow.Call()
	return func() {
		if prev == 0 {
			return
		}
		for end := time.Now().Add(bgFrontWait); ; {
			now, _, _ := pGetForegroundWindow.Call()
			if now != prev && now != 0 {
				restoreFront(prev, now)
				return
			}
			if time.Now().After(end) {
				return
			}
			time.Sleep(15 * time.Millisecond)
		}
	}
}

// restoreFront puts prev back in front of now: Windows lets a thread attached to the input of the window in front
// change it (SetForegroundWindow alone is refused to a program that is not in front).
func restoreFront(prev, now uintptr) {
	_, tidNow := windowPID(now)
	cur, _, _ := pGetCurrentThreadId.Call()
	if tidNow != 0 && uintptr(tidNow) != cur {
		pAttachThreadInput.Call(cur, uintptr(tidNow), 1)
		defer pAttachThreadInput.Call(cur, uintptr(tidNow), 0)
	}
	pSetForegroundWindow.Call(prev)
}

// windowTitle is the title of a top window ("" when it has none).
func windowTitle(h uintptr) string {
	buf := make([]uint16, 256)
	n, _, _ := pGetWindowTextW.Call(h, uintptr(unsafe.Pointer(&buf[0])), uintptr(len(buf)))
	if n == 0 {
		return ""
	}
	return windows.UTF16ToString(buf[:n])
}
