//go:build linux

package main

// The keymap of the virtual keyboard of wlroots_linux.go. It is Harness Link's own, so that a text comes out the same
// whatever the person's layout: the US keys at their usual place (apps that look at the key code of a shortcut find
// it), and spare keys that are given, as needed, the other characters of the text.

import (
	"fmt"
	"strings"

	"github.com/jezek/xgb/xproto"
)

// wlNamed: the Linux key codes (input-event-codes.h) of the key names of keys.go.
var wlNamed = map[string]uint32{
	"ctrl": 29, "shift": 42, "alt": 56, "cmd": 125, "enter": 28, "tab": 15, "esc": 1, "backspace": 14, "delete": 111,
	"insert": 110, "home": 102, "end": 107, "pageup": 104, "pagedown": 109, "left": 105, "up": 103, "right": 106,
	"down": 108, "space": 57, "capslock": 58, "printscreen": 99, "menu": 127,
}

func init() {
	for i := range uint32(24) {
		code := 59 + i // f1-f10
		switch {
		case i >= 12:
			code = 183 + i - 12
		case i >= 10:
			code = 87 + i - 10
		}
		wlNamed[fmt.Sprintf("f%d", i+1)] = code
	}
}

// wlMods: the modifier bit of a key name (Shift, Control, Mod1, Mod4).
var wlMods = map[string]uint32{"shift": 1, "ctrl": 4, "alt": 8, "cmd": 64}

// wlRows: the US keys, from their first key code; plain characters then with Shift.
var wlRows = []struct {
	code         uint32
	plain, shift string
}{{2, "1234567890-=", "!@#$%^&*()_+"}, {16, "qwertyuiop[]", "QWERTYUIOP{}"}, {30, "asdfghjkl;'`", "ASDFGHJKL:\"~"},
	{43, `\zxcvbnm,./`, "|ZXCVBNM<>?"}, {57, " ", " "}}

type wlKey struct {
	code  uint32
	shift bool
}

var wlUS = func() map[rune]wlKey {
	m := map[rune]wlKey{}
	for _, r := range wlRows {
		for i := range len(r.plain) {
			m[rune(r.shift[i])] = wlKey{r.code + uint32(i), true}
			m[rune(r.plain[i])] = wlKey{r.code + uint32(i), false}
		}
	}
	return m
}()

// wlSpare: the key codes given to other characters: no US key there, and below 248 (the limit of X11 apps).
var wlSpare = func() (l []uint32) {
	for c := uint32(128); c < 248; c++ {
		if c < 183 || c > 194 { // f13-f24
			l = append(l, c)
		}
	}
	return l
}()

// wlKeymap writes the keymap (XKB text) with these characters on the spare keys.
func wlKeymap(spare map[rune]uint32) string {
	var codes, syms strings.Builder
	key := func(code uint32, typ string, ks ...xproto.Keysym) {
		fmt.Fprintf(&codes, "<K%d> = %d;\n", code, code+8)
		l := make([]string, len(ks))
		for i, k := range ks {
			l[i] = fmt.Sprintf("0x%x", uint32(k))
		}
		fmt.Fprintf(&syms, "key <K%d> { type = \"%s\", [ %s ] };\n", code, typ, strings.Join(l, ", "))
	}
	for name, code := range wlNamed {
		if name != "space" {
			ks, _ := keyNameKeysym(name)
			key(code, "ONE_LEVEL", ks)
		}
	}
	for _, r := range wlRows {
		for i := range len(r.plain) {
			typ := "TWO_LEVEL"
			if c := r.plain[i]; c >= 'a' && c <= 'z' {
				typ = "ALPHABETIC"
			}
			key(r.code+uint32(i), typ, runeKeysym(rune(r.plain[i])), runeKeysym(rune(r.shift[i])))
		}
	}
	for r, code := range spare {
		key(code, "ONE_LEVEL", runeKeysym(r))
	}
	return "xkb_keymap {\nxkb_keycodes \"harness\" {\nminimum = 8;\nmaximum = 255;\n" + codes.String() +
		"};\nxkb_types \"harness\" { include \"complete\" };\nxkb_compatibility \"harness\" { include \"complete\" };\n" +
		"xkb_symbols \"harness\" {\n" + syms.String() +
		"modifier_map Shift { <K42> };\nmodifier_map Lock { <K58> };\nmodifier_map Control { <K29> };\n" +
		"modifier_map Mod1 { <K56> };\nmodifier_map Mod4 { <K125> };\n};\n};\n"
}
