//go:build linux

package main

// Keys and text for an app in the background (apptarget_linux.go postToApp): sent to its window with XSendEvent, the
// modifiers carried in each event's state (never pressed on the person's keyboard), so the app in front, the pointer
// and the person's typing are left alone. Text goes through accessibility first (a11yInsertText).

import (
	"time"

	"github.com/jezek/xgb/xproto"
)

var bgModMask = map[xproto.Keysym]uint16{
	0xffe3: xproto.ModMaskControl, 0xffe4: xproto.ModMaskControl,
	0xffe1: xproto.ModMaskShift, 0xffe2: xproto.ModMaskShift,
	0xffe9: xproto.ModMask1, 0xffea: xproto.ModMask1, 0xffe7: xproto.ModMask1,
	0xffeb: xproto.ModMask4, 0xffec: xproto.ModMask4,
}

// bgKey sends one key event to the app pid's window; a modifier only changes the state of the next events.
func (b *x11Backend) bgKey(pid int32, ks xproto.Keysym, down bool) error {
	if m, ok := bgModMask[ks]; ok {
		b.mu.Lock()
		if down {
			b.bgMods |= m
		} else {
			b.bgMods &^= m
		}
		b.mu.Unlock()
		return nil
	}
	win, err := keyWindow(pid)
	if err != nil {
		return err
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.sendKey(win, ks, down, b.bgMods)
}

// keyWindow is the window of the app pid that takes key events sent to it: its window, or one inside it, where a
// client selected core key events. Apps that read the keyboard through XInput 2 only (GTK 3 and 4, Chromium,
// Electron) select none: XSendEvent cannot reach them, said as an error rather than keys lost silently.
func keyWindow(pid int32) (xproto.Window, error) {
	w, ok := appWindow(pid)
	if !ok {
		return 0, &opError{"not_found", "the app shows no window"}
	}
	if kw := xwKeyListener(w.client, 3); kw != 0 {
		return kw, nil
	}
	return 0, &opError{"unsupported", "this app does not take keys in the background (GTK and Chromium apps read the " +
		"keyboard in a way that cannot be reached without the focus): bring it forward (open_app) and press the keys, " +
		"or use set_text / tap_element on its ui_tree; type in the background works in its text fields"}
}

// bgText types s in the app pid: through accessibility at the caret of its focused field, else as key events to its
// window.
func (b *x11Backend) bgText(pid int32, s string) error {
	if a11yInsertText(pid, s) {
		return nil
	}
	win, err := keyWindow(pid)
	if err != nil {
		return err
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	for _, r := range s {
		var ks xproto.Keysym
		switch r {
		case '\r':
			continue
		case '\n':
			ks = 0xff0d
		case '\t':
			ks = 0xff09
		default:
			ks = runeKeysym(r)
		}
		if err := b.sendKey(win, ks, true, 0); err != nil {
			return err
		}
		if err := b.sendKey(win, ks, false, 0); err != nil {
			return err
		}
		time.Sleep(2 * time.Millisecond)
	}
	return nil
}

// sendKey sends a key press or release of ks to win with XSendEvent (called with mu held). A character missing from
// the keyboard layout is mapped on a spare keycode first, as for real typing.
func (b *x11Backend) sendKey(win xproto.Window, ks xproto.Keysym, down bool, mods uint16) error {
	m, err := b.keymap()
	if err != nil {
		return err
	}
	kc, shift, found := m.find(ks)
	if !found {
		if kc, err = b.scratchFor(m, ks, nil); err != nil {
			return err
		}
		shift = false
		b.scheduleRestore()
	}
	if shift {
		mods |= xproto.ModMaskShift
	}
	ev := xproto.KeyPressEvent{Detail: kc, Time: xproto.TimeCurrentTime, Root: b.root, Event: win, Child: 0,
		RootX: 1, RootY: 1, EventX: 1, EventY: 1, State: mods, SameScreen: true}
	var raw []byte
	mask := uint32(xproto.EventMaskKeyPress)
	if down {
		raw = ev.Bytes()
	} else {
		raw = xproto.KeyReleaseEvent(ev).Bytes()
		mask = xproto.EventMaskKeyRelease
	}
	if err := xproto.SendEventChecked(b.conn, false, win, mask, string(raw)).Check(); err != nil {
		b.drop()
		return &opError{"failed", "cannot send the key: " + err.Error()}
	}
	return nil
}
