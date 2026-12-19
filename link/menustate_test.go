package main

import (
	"bytes"
	"image/png"
	"testing"
	"time"
)

func TestPickStatePriority(t *testing.T) {
	now := time.Now()
	render := Activity{Kind: kindRender, Label: "film", Started: now, Progress: -1}
	pilot := Activity{Kind: kindPilot, Label: "Claude", Started: now, Progress: -1}
	install := Activity{Kind: kindInstall, Label: "montage", Started: now, Progress: -1}
	transcribe := Activity{Kind: kindTranscribe, Label: "rush", Started: now, Progress: -1}
	work := Activity{Kind: kindWork, Label: "ls", Started: now, Progress: -1}
	cases := []struct {
		name    string
		online  bool
		private bool
		acts    []Activity
		err     string
		want    iconState
		wantAct string // kind of the activity shown, "" = none
	}{
		{"offline beats everything", false, true, []Activity{render, install}, "boom", iconOffline, kindInstall},
		{"error beats render", true, false, []Activity{render}, "boom", iconError, kindRender},
		{"install beats render", true, false, []Activity{render, install}, "", iconInstall, kindInstall},
		{"render beats transcribe", true, false, []Activity{transcribe, render}, "", iconRender, kindRender},
		{"transcribe beats pilot", true, false, []Activity{pilot, transcribe}, "", iconTranscribe, kindTranscribe},
		{"render beats pilot", true, false, []Activity{pilot, render}, "", iconRender, kindRender},
		{"pilot beats private", true, true, []Activity{pilot}, "", iconPilot, kindPilot},
		{"private without activity", true, true, nil, "", iconPrivate, ""},
		{"work alone keeps the idle icon", true, false, []Activity{work}, "", iconIdle, kindWork},
		{"nothing", true, false, nil, "", iconIdle, ""},
	}
	for _, c := range cases {
		st, act := pickState(c.online, c.private, c.acts, c.err)
		if st != c.want {
			t.Errorf("%s: state %d, want %d", c.name, st, c.want)
		}
		got := ""
		if act != nil {
			got = act.Kind
		}
		if got != c.wantAct {
			t.Errorf("%s: activity %q, want %q", c.name, got, c.wantAct)
		}
	}
}

func TestPickStateOldestOfAKind(t *testing.T) {
	now := time.Now()
	acts := []Activity{
		{Kind: kindRender, Label: "second", Started: now},
		{Kind: kindRender, Label: "first", Started: now.Add(-time.Minute)},
	}
	if _, act := pickState(true, false, acts, ""); act == nil || act.Label != "first" {
		t.Fatalf("shown activity %+v, want the oldest render", act)
	}
}

func TestPilotOnlyDoesNotKeepAwake(t *testing.T) {
	if keepsAwake([]Activity{{Kind: kindPilot}}) {
		t.Fatal("pilot alone must not keep the Mac awake")
	}
	if keepsAwake(nil) {
		t.Fatal("no activity must not keep the Mac awake")
	}
	for _, k := range []string{kindRender, kindTranscribe, kindInstall, kindWork} {
		if !keepsAwake([]Activity{{Kind: kindPilot}, {Kind: k}}) {
			t.Fatalf("%s must keep the Mac awake", k)
		}
	}
}

func enTr(en, fr string) string { return en }
func frTr(en, fr string) string { return fr }

func TestMenuLines(t *testing.T) {
	render := Activity{Kind: kindRender, Label: "film", Progress: 0.425}
	got := menuLines(&render, "", []Activity{render}, frTr)
	want := []string{"Rendu en cours : film", "43 %", "Mac maintenu éveillé"}
	if len(got) != len(want) {
		t.Fatalf("lines %q, want %q", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("lines %q, want %q", got, want)
		}
	}

	pilot := Activity{Kind: kindPilot, Label: "Claude", Progress: -1}
	got = menuLines(&pilot, "", []Activity{pilot}, enTr)
	if len(got) != 1 || got[0] != "Claude is driving this Mac" {
		t.Fatalf("pilot lines %q", got)
	}

	got = menuLines(nil, "export", nil, enTr)
	if len(got) != 1 || got[0] != "Failed: export" {
		t.Fatalf("error lines %q", got)
	}

	if got = menuLines(nil, "", nil, enTr); len(got) != 0 {
		t.Fatalf("idle lines %q", got)
	}
}

func TestIconPNGPointsIs144DPI(t *testing.T) {
	data := iconPNGPoints(iconRender, 3)
	cfg, err := png.DecodeConfig(bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	if cfg.Width != 38 || cfg.Height != 28 {
		t.Fatalf("size %dx%d, want 38x28", cfg.Width, cfg.Height)
	}
	// pHYs: 5669 pixels per metre on both axes (144 dpi), unit metre -> 19x14 points for NSImage.
	phys := []byte{0, 0, 0, 9, 'p', 'H', 'Y', 's', 0, 0, 0x16, 0x25, 0, 0, 0x16, 0x25, 1}
	if !bytes.Contains(data, phys) {
		t.Fatal("no 144 dpi pHYs chunk")
	}
	if _, err := png.Decode(bytes.NewReader(data)); err != nil {
		t.Fatalf("not a valid PNG any more: %v", err)
	}
}

func TestModuleMenuItems(t *testing.T) {
	avail := []manifest{
		{ID: "montage", Name: "Montage", SizeMB: 2100, Description: "Render videos", Platforms: []string{"darwin/arm64"}},
		{ID: "other", Name: "Other", SizeMB: 300, Platforms: []string{"windows/amd64"}},
		{ID: "bare", SizeMB: 0},
	}
	inst := []installed{{ID: "montage"}}
	es := moduleMenu(inst, avail, "darwin/arm64", frTr)
	if len(es) != 2 {
		t.Fatalf("entries %+v, want montage and bare (other is not for this platform)", es)
	}
	if es[0].Label != "Montage (installé, 2,1 Go)" || es[0].Action != "remove" || es[0].ActionLabel != "Désinstaller…" || es[0].ID != "montage" {
		t.Errorf("installed entry %+v", es[0])
	}
	if es[1].Label != "bare" || es[1].Action != "install" || es[1].ActionLabel != "Installer…" {
		t.Errorf("bare entry %+v", es[1])
	}
	en := moduleMenu(nil, avail[:1], "darwin/arm64", enTr)
	if en[0].Label != "Montage (2.1 GB)" || en[0].Action != "install" || en[0].ActionLabel != "Install…" {
		t.Errorf("english entry %+v", en[0])
	}
	if got := moduleMenu(nil, []manifest{{ID: "m", Name: "M", SizeMB: 850, Platforms: []string{"darwin/arm64"}}}, "darwin/arm64", frTr)[0].Label; got != "M (850 Mo)" {
		t.Errorf("small size label %q", got)
	}
	// empty: one disabled line
	for _, c := range []struct {
		tr   func(string, string) string
		want string
	}{{enTr, "No module available"}, {frTr, "Aucun module disponible"}} {
		e := moduleMenu(nil, nil, "darwin/arm64", c.tr)
		if len(e) != 1 || e[0].Label != c.want || e[0].Action != "" {
			t.Errorf("empty menu %+v", e)
		}
	}
	// installed but missing from the server list: still removable
	e := moduleMenu([]installed{{ID: "gone"}}, nil, "darwin/arm64", enTr)
	if len(e) != 1 || e[0].Action != "remove" || e[0].Label != "gone (installed)" {
		t.Errorf("installed-only entry %+v", e)
	}
}

func TestBannerView(t *testing.T) {
	now := time.Now()
	run := pilotBanner{PID: 7, Since: now.Add(-time.Minute)}
	done2 := pilotBanner{PID: 7, Since: now.Add(-time.Minute), DoneAt: now.Add(-1 * time.Second)}
	done5 := pilotBanner{PID: 7, Since: now.Add(-time.Minute), DoneAt: now.Add(-3 * time.Second)}
	for _, c := range []struct {
		name        string
		b           pilotBanner
		ok, alive   bool
		show, green bool
	}{
		{"no file", pilotBanner{}, false, true, false, false},
		{"driving", run, true, true, true, false},
		{"done 1 s ago", done2, true, true, true, true},
		{"done 3 s ago", done5, true, true, false, false},
		{"agent dead", run, true, false, false, false},
	} {
		show, green := bannerView(c.b, c.ok, c.alive, now)
		if show != c.show || green != c.green {
			t.Errorf("%s: got %v %v, want %v %v", c.name, show, green, c.show, c.green)
		}
	}
}

func TestBannerNotifyOncePerDone(t *testing.T) {
	now := time.Now()
	d := now.Add(-time.Second)
	b := pilotBanner{PID: 7, Since: now.Add(-time.Minute), DoneAt: d}
	if !bannerNotify(b, true, time.Time{}, now) {
		t.Fatal("a new done: notify")
	}
	if bannerNotify(b, true, d, now) {
		t.Fatal("the same done again: no second notification")
	}
	if bannerNotify(pilotBanner{PID: 7, DoneAt: now.Add(-time.Minute)}, true, time.Time{}, now) {
		t.Fatal("an old done (menu bar app restarted): no notification")
	}
	if bannerNotify(pilotBanner{PID: 7}, true, time.Time{}, now) || bannerNotify(b, false, time.Time{}, now) {
		t.Fatal("no done: no notification")
	}
}


func TestBannerColor(t *testing.T) {
	if c := bannerColor("violet"); c != [3]float64{0.76, 0.352, 0.955} {
		t.Fatalf("violet %v", c)
	}
	if c := bannerColor("green"); c != [3]float64{0.333, 0.799, 0.292} {
		t.Fatalf("green %v", c)
	}
	if bannerColor("") != bannerColor("violet") || bannerColor("<script>") != bannerColor("violet") {
		t.Fatal("unknown or missing accent: the violet of Harness")
	}
}
