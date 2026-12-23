package main

import (
	"image"
	"math/rand"
	"strings"
	"testing"

	"github.com/godbus/dbus/v5"
)

func TestSpaPod(t *testing.T) {
	msg := pStruct(pInt(-7), pString("héllo"), pLong(1<<40), pBool(true), pNone(),
		pObject(spaObjFormat, spaParamFormat, podProp{spaVideoFormat, pChoice(choiceEnum, pID(8), pID(8), pID(12))},
			podProp{spaVideoSize, pRect(1280, 800)}))
	if len(msg)%8 != 0 {
		t.Fatalf("%d bytes: not aligned", len(msg))
	}
	f := structFields(msg)
	if n := int32(f.num()); n != -7 {
		t.Errorf("int %d", n)
	}
	if s := f.str(); s != "héllo" {
		t.Errorf("string %q", s)
	}
	f.next()
	if f.num() != 1 {
		t.Error("bool")
	}
	f.next()
	pr := f.next().props()
	if pr[spaVideoFormat].value().u32(0) != 8 || pr[spaVideoSize].value().u32(0) != 1280 || pr[spaVideoSize].value().u32(1) != 800 {
		t.Errorf("object %v", pr)
	}
	if f.next(); f.err == nil {
		t.Error("read after the end")
	}
	// whatever comes from the other side: an error, never a crash
	rnd := rand.New(rand.NewSource(1))
	for range 20000 {
		b := append([]byte(nil), msg...)
		for range 1 + rnd.Intn(6) {
			b[rnd.Intn(len(b))] = byte(rnd.Intn(256))
		}
		f := structFields(b[:rnd.Intn(len(b)+1)])
		for range 8 {
			p := f.next()
			p.value().u32(1)
			for _, v := range p.props() {
				v.value().u32(0)
			}
			_ = pod{podString, p.body}
		}
	}
}

const testKeymap = `xkb_keymap {
xkb_types "x" { type "ALPHABETIC" { modifiers= Shift+Lock; }; };
xkb_symbols "pc+us+fr:2" {
	key <ESC> { [ Escape ] };
	key <AE01> { symbols[Group1]= [ 1, exclam ], symbols[Group2]= [ ampersand, 1, dead_acute, dead_circumflex ] };
	key <AD03> { type[Group1]= "ALPHABETIC", type[Group2]= "FOUR_LEVEL", symbols[Group1]= [ e, E ], symbols[Group2]= [ e, E, EuroSign, cent ] };
	key <AE02> { symbols[Group1]= [ 2, at ], symbols[Group2]= [ eacute, 2, U2019, guillemotleft ] };
	key <LFSH> { symbols[Group1]= [ Shift_L ], actions[Group1]= [ SetMods(modifiers=Shift) ] };
};
};`

func TestParseLayout(t *testing.T) {
	us, fr := parseLayout(testKeymap, 0), parseLayout(testKeymap, 1)
	if us == nil || fr == nil {
		t.Fatal("not read")
	}
	if got := string(us.missing("1!2@eE é€\n")); got != " é€" {
		t.Errorf("missing in us: %q", got)
	}
	if got := string(fr.missing("1&2éeEê€¢’«日1日")); got != "日" {
		t.Errorf("missing in fr: %q", got)
	}
	k := fr.keysFor('Ê')
	if len(k) != 2 || k[0] != (layoutKey{0xfe52, 3}) || k[1] != (layoutKey{'E', 1}) {
		t.Errorf("Ê: %v", k)
	}
	if k := us.keysFor('é'); k != nil {
		t.Errorf("é in us: %v", k)
	}
	// recent desktops write numbers
	num := parseLayout(`xkb_symbols "(unnamed)" { key <AE01> { [ 0x31, 0x21, 0xfe52 ] }; key <ESC> { [ 0xff1b ] };
		key <AD03> { [ 0x65, 0x45, 0x20ac, 0x1002019 ] }; };`, 0)
	if num == nil || len(num.missing("1!eE€’ê")) != 0 || len(num.missing("2")) != 1 {
		t.Errorf("numbers: %+v", num)
	}
	if parseLayout("", 0) != nil || parseLayout("xkb_symbols { };", 0) != nil {
		t.Error("an empty keymap gave a layout")
	}
}

func TestWlKeymapReadsBack(t *testing.T) {
	l := parseLayout(wlKeymap(map[rune]uint32{'日': 128, 'é': 129}), 0)
	if l == nil {
		t.Fatal("not read")
	}
	if m := l.missing("The quick brown fox, 0123456789 `~!@#$%^&*()-_=+[]{}\\|;:'\",.<>/? 日é"); len(m) != 0 {
		t.Errorf("missing %q", string(m))
	}
}

// dots is a picture whose pixels are all different: red = x, green = y.
func dots(w, h int) *image.RGBA {
	img := image.NewRGBA(image.Rect(0, 0, w, h))
	for y := range h {
		for x := range w {
			copy(img.Pix[y*img.Stride+4*x:], []byte{byte(x), byte(y), 0, 255})
		}
	}
	return img
}

func TestUpright(t *testing.T) {
	src := dots(3, 2)
	// where the top left pixel of the upright picture comes from
	for tr, want := range map[int][2]byte{0: {0, 0}, 1: {0, 1}, 2: {2, 1}, 3: {2, 0}, 4: {2, 0}, 5: {0, 0}, 6: {0, 1}, 7: {2, 1}} {
		img := upright(src, tr, false)
		if w := img.Rect.Dx(); (tr%2 == 1) != (w == 2) {
			t.Errorf("transform %d: %v", tr, img.Rect)
		}
		if got := [2]byte{img.Pix[0], img.Pix[1]}; got != want {
			t.Errorf("transform %d: top left is %v, wanted %v", tr, got, want)
		}
	}
	if img := upright(src, 0, true); img.Pix[1] != 1 {
		t.Error("lines not turned over")
	}
}

func TestShmImage(t *testing.T) {
	for format, mem := range map[uint32][]byte{0: {3, 2, 1, 9}, 1: {3, 2, 1, 9}, 0x34324258: {1, 2, 3, 9}, 0x34325852: {9, 3, 2, 1},
		0x34325842: {9, 1, 2, 3}, 0x34324742: {1, 2, 3, 0}, 0x34324752: {3, 2, 1, 0}, 0x30335258: words(1<<22 | 2<<12 | 3<<2),
		0x30334258: words(3<<22 | 2<<12 | 1<<2)} {
		img := shmImage(mem, format, 1, 1, 4)
		if img == nil || [4]byte(img.Pix) != [4]byte{1, 2, 3, 255} {
			t.Errorf("format %#x: %v", format, img)
		}
	}
	if shmImage(make([]byte, 64), 0x20203852, 1, 1, 4) != nil {
		t.Error("an unknown format was read")
	}
}

func TestWholeDesktop(t *testing.T) {
	left := &wlOutput{x: -1280, y: 0, lw: 1280, lh: 800, mw: 1280, mh: 800}
	hidpi := &wlOutput{x: 0, y: 0, lw: 960, lh: 540, mw: 1920, mh: 1080}
	x, y, w, h := wholeDesktop([]*wlOutput{left, hidpi}, hidpi, 100, 200)
	if w != (1280+960)*16 || h != 800*16 || x != 1280*16+100*8+4 || y != 200*8+4 {
		t.Errorf("got %d,%d of %dx%d", x, y, w, h)
	}
}

func TestPortalScreens(t *testing.T) {
	pair := func(a, b int32) dbus.Variant { return dbus.MakeVariant([]any{a, b}) }
	list := portalScreens([][]any{
		{uint32(50), map[string]dbus.Variant{"position": pair(1280, 0), "size": pair(960, 540), "pipewire-serial": dbus.MakeVariant(uint64(77))}},
		{uint32(49), map[string]dbus.Variant{"position": pair(0, 0), "size": pair(1280, 800)}},
		{"not a screen"},
	})
	if len(list) != 2 || list[0].node != 49 || !list[0].d.Main || list[1].d.Main || list[1].serial != 77 {
		t.Fatalf("%+v", list)
	}
	s := list[1]
	if !s.sized(dots(1920, 1080)) || s.sized(dots(1920, 1080)) || s.d.scale != 2 {
		t.Errorf("size: %+v", s)
	}
	if x, y := portalPoint(s, 1919, 0); x != 959.75 || y != 0.25 {
		t.Errorf("point %g,%g", x, y)
	}
	outs := []*wlOutput{{x: 0, y: 0, lw: 1280, lh: 800}, {x: 1280, y: 0, lw: 960, lh: 540}}
	if matchOutputs(list, outs); list[0].out != outs[0] || list[1].out != outs[1] {
		t.Error("outputs not matched")
	}
	if portalScreens(nil) != nil || portalScreens("x") != nil {
		t.Error("screens out of nothing")
	}
}

func TestWaylandNotes(t *testing.T) {
	for _, n := range []string{noteShareIdle, noteShareAsk, noteShareNo, noteShareView, noteShareLocked, noteNoPortal, noteNoRemote} {
		if len([]rune(n)) > 200 { // Harness cuts them there
			t.Errorf("%d characters: %s", len([]rune(n)), n)
		}
	}
	if e := notOnKeyboard([]rune("日")); !strings.Contains(e.Error(), "日") {
		t.Error(e)
	}
}

func TestPrivateRefused(t *testing.T) {
	old := privateSupported
	defer func() { privateSupported = old }()
	for _, c := range []struct {
		words string
		can   bool
		want  bool
	}{{"off", false, false}, {"firefox", false, true}, {"firefox", true, false}, {"off", true, false}} {
		privateSupported = c.can
		if got := privateRefused(strings.Fields(c.words)); got != c.want {
			t.Errorf("private %s (possible: %v): refused %v", c.words, c.can, got)
		}
	}
}
