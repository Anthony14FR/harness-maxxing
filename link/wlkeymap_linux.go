//go:build linux

package main

// What the person's keyboard layout can type. The portal takes keysyms, and the desktop silently drops one that is not
// on the layout in use: a text would come out with holes. So the layout is read first (any Wayland client is given it,
// as XKB text), and each character gets the keys a person would press: its own key, or a dead key then the letter (ê on
// a French keyboard). What is left goes through accessibility, or is refused by name, before anything is typed.

import (
	"context"
	_ "embed"
	"errors"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"golang.org/x/text/unicode/norm"
)

// keysymNames: name, keysym and character (hexadecimal) of X11's keysymdef.h; the dead keys have no character.
//
//go:embed keysyms.txt
var keysymNames string

type keysym struct {
	ks uint32
	r  rune // 0: a dead key
}

// keysymTable is the table by name; keysymByValue the same by keysym (recent desktops write numbers).
var keysymTable = sync.OnceValue(func() map[string]keysym {
	m := map[string]keysym{}
	for _, l := range strings.Split(strings.TrimSpace(keysymNames), "\n") {
		f := strings.Fields(l)
		ks, _ := strconv.ParseUint(f[1], 16, 32)
		k := keysym{ks: uint32(ks)}
		if len(f) > 2 {
			r, _ := strconv.ParseUint(f[2], 16, 32)
			k.r = rune(r)
		}
		m[f[0]] = k
	}
	return m
})

var keysymByValue = sync.OnceValue(func() map[uint32]keysym {
	m := map[uint32]keysym{}
	for _, k := range keysymTable() {
		m[k.ks] = k
	}
	return m
})

// keysymOf reads a keysym of a keymap: its name, U and the character, or a number.
func keysymOf(name string) (keysym, bool) {
	if k, ok := keysymTable()[name]; ok {
		return k, true
	}
	if len(name) >= 5 && name[0] == 'U' {
		if r, err := strconv.ParseUint(name[1:], 16, 32); err == nil && r <= 0x10ffff {
			if r < 0x100 {
				return keysym{uint32(r), rune(r)}, true
			}
			return keysym{0x01000000 | uint32(r), rune(r)}, true
		}
	}
	if s, ok := strings.CutPrefix(name, "0x"); ok {
		if v, err := strconv.ParseUint(s, 16, 32); err == nil {
			if v>>24 == 1 {
				return keysym{uint32(v), rune(v & 0xffffff)}, true
			}
			k, ok := keysymByValue()[uint32(v)]
			return k, ok
		}
	}
	return keysym{}, false
}

// deadMarks: the dead key of each combining accent.
var deadMarks = map[rune]string{0x300: "dead_grave", 0x301: "dead_acute", 0x302: "dead_circumflex", 0x303: "dead_tilde",
	0x304: "dead_macron", 0x306: "dead_breve", 0x307: "dead_abovedot", 0x308: "dead_diaeresis", 0x30a: "dead_abovering",
	0x30b: "dead_doubleacute", 0x30c: "dead_caron", 0x327: "dead_cedilla", 0x328: "dead_ogonek"}

// layoutKey is a keysym as the layout has it, and its level: 1 with Shift, 2 with AltGr, 3 with both.
type layoutKey struct {
	ks    uint32
	level int
}

// layout is what one layout of a keymap types.
type layout struct {
	chars map[rune]layoutKey
	dead  map[uint32]layoutKey
}

var (
	xkbKeyRe  = regexp.MustCompile(`(?s)key\s*<[^>]*>\s*\{(.*?)\}\s*;`)
	xkbListRe = regexp.MustCompile(`(?s)type\s*\[[^\]]*\]|(?:(symbols|actions)\s*\[[^\]]*\]\s*=\s*)?\[([^\]]*)\]`)
	xkbOneRe  = regexp.MustCompile(`\{[^}]*\}|[^,\s]+`)
)

// parseLayout reads the layout number group (from 0) of a keymap. Nil when there is nothing to read.
func parseLayout(keymap string, group int) *layout {
	i := strings.Index(keymap, "xkb_symbols")
	if i < 0 {
		return nil
	}
	l := &layout{chars: map[rune]layoutKey{}, dead: map[uint32]layoutKey{}}
	for _, m := range xkbKeyRe.FindAllStringSubmatch(keymap[i:], -1) {
		var groups []string
		for _, g := range xkbListRe.FindAllStringSubmatch(m[1], -1) {
			if g[1] != "actions" && !strings.HasPrefix(g[0], "type") {
				groups = append(groups, g[2])
			}
		}
		if len(groups) == 0 {
			continue
		}
		for level, name := range xkbOneRe.FindAllString(groups[group%len(groups)], -1) {
			k, ok := keysymOf(name)
			if !ok || level > 3 {
				continue
			}
			// the first key wins, as for the desktop
			if k.r == 0 {
				if _, has := l.dead[k.ks]; !has {
					l.dead[k.ks] = layoutKey{k.ks, level}
				}
			} else if _, has := l.chars[k.r]; !has {
				l.chars[k.r] = layoutKey{k.ks, level}
			}
		}
	}
	if len(l.chars) == 0 {
		return nil
	}
	return l
}

// keysFor is what to press for a character; nil when this layout cannot type it.
func (l *layout) keysFor(r rune) []layoutKey {
	if k, ok := l.chars[r]; ok {
		return []layoutKey{k}
	}
	d := []rune(norm.NFD.String(string(r)))
	if len(d) != 2 {
		return nil
	}
	dead, ok1 := l.dead[keysymTable()[deadMarks[d[1]]].ks]
	base, ok2 := l.chars[d[0]]
	if !ok1 || !ok2 {
		return nil
	}
	return []layoutKey{dead, base}
}

// missing lists the characters of s this layout cannot type (each once).
func (l *layout) missing(s string) []rune {
	var out []rune
	for _, r := range s {
		if r != '\n' && r != '\r' && r != '\t' && l.keysFor(r) == nil && !slices.Contains(out, r) {
			out = append(out, r)
		}
	}
	return out
}

var errNoKeyboard = errors.New("no keyboard is plugged in")

// readKeymap asks the desktop for the keymap of its keyboard.
func readKeymap() (string, error) {
	w, err := wlDial()
	if err != nil {
		return "", err
	}
	defer w.close()
	var caps uint32
	seat, _ := w.bind("wl_seat", 1, func(op uint16, a *wlArgs) {
		if op == 0 {
			caps = a.u32()
		}
	})
	if seat == 0 {
		return "", errNoWayland
	}
	if err := w.sync(); err != nil {
		return "", err
	}
	if caps&2 == 0 { // get_keyboard would end the connection
		return "", errNoKeyboard
	}
	text := ""
	w.req(seat, 1, w.newID(func(op uint16, a *wlArgs) {
		if format, size := a.u32(), a.u32(); op == 0 && format == 1 && len(w.fds) > 0 {
			if fd := w.fds[0]; size > 0 && size < 4<<20 {
				b := make([]byte, size)
				if n, err := syscall.Pread(fd, b, 0); err == nil {
					text = strings.TrimRight(string(b[:n]), "\x00")
				}
			}
		}
	}))
	return text, w.sync()
}

// currentGroup is which layout of the keymap is in use (several can be set): only the desktop's settings say it.
func currentGroup() int {
	desktop := strings.ToUpper(os.Getenv("XDG_CURRENT_DESKTOP"))
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	switch {
	case strings.Contains(desktop, "KDE"):
		c, err := sessionBus()
		if err != nil {
			return 0
		}
		defer c.Close()
		var n uint32
		if c.Object("org.kde.keyboard", "/Layouts").CallWithContext(ctx, "org.kde.KeyboardLayouts.getLayout", 0).Store(&n) == nil {
			return int(n)
		}
	case strings.Contains(desktop, "GNOME"):
		get := func(key string) []string {
			out, _ := exec.CommandContext(ctx, "gsettings", "get", "org.gnome.desktop.input-sources", key).Output()
			return regexp.MustCompile(`\('[^']*', '[^']*'\)`).FindAllString(string(out), -1)
		}
		if used := get("mru-sources"); len(used) > 0 { // the one in use comes first
			return max(0, slices.Index(get("sources"), used[0])) % 4 // a keymap holds 4 layouts
		}
	}
	return 0
}

// currentLayout is the layout in use, nil when the desktop does not tell. wake presses a harmless key and waits: a computer
// without a keyboard has one from the first key on, and the apps need a moment to notice.
func currentLayout(logf func(string, ...any), wake func()) *layout {
	text, err := readKeymap()
	if errors.Is(err, errNoKeyboard) {
		wake()
		text, err = readKeymap()
	}
	if err != nil || text == "" {
		logf("keyboard layout unknown: %v", err)
		return nil
	}
	l := parseLayout(text, currentGroup())
	if l == nil {
		logf("keyboard layout unknown: its keymap (%d bytes) cannot be read", len(text))
	}
	return l
}
