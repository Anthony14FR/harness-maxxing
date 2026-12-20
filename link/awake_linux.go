//go:build linux

package main

// keepAwake stops the computer from idle-sleeping while a long job runs (the Mac's caffeinate -i): an inhibitor
// lock of systemd-logind ("idle", on the system bus: its automatic idle action) and one of the desktop (GNOME's
// session manager "suspend" flag, else org.freedesktop.ScreenSaver, which KDE, XFCE and others use for idle
// suspend), held by this process and released by stop (or when this process ends: D-Bus drops them with its
// connections). Nothing when neither bus answers. It is a variable so tests can replace it.

import (
	"context"
	"os"
	"strconv"
	"time"

	"github.com/godbus/dbus/v5"
)

var keepAwake = func(pid int) (stop func()) {
	why := "Harness Link: a job runs (process " + strconv.Itoa(pid) + ")"
	var undo []func()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	if sys, err := dbus.ConnectSystemBus(); err == nil {
		var fd dbus.UnixFD
		err := sys.Object("org.freedesktop.login1", "/org/freedesktop/login1").CallWithContext(ctx,
			"org.freedesktop.login1.Manager.Inhibit", 0, "idle", "Harness Link", why, "block").Store(&fd)
		if err == nil {
			f := os.NewFile(uintptr(fd), "inhibit")
			undo = append(undo, func() { f.Close(); sys.Close() })
		} else {
			sys.Close()
		}
	}
	if ses, err := sessionBus(); err == nil {
		held := false
		var cookie uint32
		// GNOME: flag 4 = suspending the session or computer
		if ses.Object("org.gnome.SessionManager", "/org/gnome/SessionManager").CallWithContext(ctx,
			"org.gnome.SessionManager.Inhibit", 0, "harness-link", uint32(0), why, uint32(4)).Store(&cookie) == nil {
			c := cookie
			undo = append(undo, func() {
				ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
				defer cancel()
				ses.Object("org.gnome.SessionManager", "/org/gnome/SessionManager").CallWithContext(ctx,
					"org.gnome.SessionManager.Uninhibit", 0, c)
			})
			held = true
		} else if ses.Object("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver").CallWithContext(ctx,
			"org.freedesktop.ScreenSaver.Inhibit", 0, "Harness Link", why).Store(&cookie) == nil {
			c := cookie
			undo = append(undo, func() {
				ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
				defer cancel()
				ses.Object("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver").CallWithContext(ctx,
					"org.freedesktop.ScreenSaver.UnInhibit", 0, c)
			})
			held = true
		}
		if held {
			undo = append(undo, func() { ses.Close() })
		} else {
			ses.Close()
		}
	}
	return func() {
		for _, f := range undo { // in order: an Uninhibit before its bus is closed
			f()
		}
		undo = nil
	}
}
