package main

import (
	"strings"
	"testing"
)

func TestAppNames(t *testing.T) {
	apps := []desktopApp{
		{ID: "google-chrome", Name: "Google Chrome", Exec: "/usr/bin/google-chrome-stable %U"},
		{ID: "org.gnome.Calculator", Name: "Calculator", Exec: "gnome-calculator"},
		{ID: "firefox", Name: "Firefox Web Browser", WMClass: "firefox", Exec: "env MOZ_X11=1 firefox %u"},
		{ID: "org.libreoffice.LibreOffice.writer", Name: "LibreOffice Writer", Exec: "flatpak run org.libreoffice.LibreOffice --writer"},
	}
	cases := []struct {
		name                           string
		instance, class, id, comm, exe string
		want                           bool
	}{
		{"Google Chrome", "google-chrome", "Google-chrome", "", "chrome", "/opt/google/chrome/chrome", true},
		{"google-chrome", "google-chrome", "Google-chrome", "", "chrome", "", true},
		{"Calculator", "gnome-calculator", "Gnome-calculator", "org.gnome.Calculator", "gnome-calculato", "", true},
		{"org.gnome.Calculator", "gnome-calculator", "Gnome-calculator", "", "", "/usr/bin/gnome-calculator", true},
		{"Firefox Web Browser", "Navigator", "firefox", "", "firefox-bin", "", true},
		{"firefox", "Navigator", "firefox", "", "", "", true},
		{"Firefox", "Navigator", "Google-chrome", "", "chrome", "", false},
		{"LibreOffice Writer", "", "", "org.libreoffice.LibreOffice", "", "", true},
		{"/Applications/Calculator.app", "gnome-calculator", "", "org.gnome.Calculator", "", "", true},
		{"Terminal", "xterm", "XTerm", "", "xterm", "", false},
	}
	for _, c := range cases {
		keys := appNameKeys(c.name, apps)
		if got := keysMatch(keys, windowKeys(c.instance, c.class, c.id, c.comm, c.exe)); got != c.want {
			t.Errorf("%q vs %s/%s/%s/%s: %v, want %v (keys %v)", c.name, c.instance, c.class, c.id, c.comm, got, c.want, keys)
		}
	}
	if n := appDisplayName(windowKeys("gnome-calculator", "Gnome-calculator", "org.gnome.Calculator", "", ""), "Gnome-calculator", "", apps); n != "Calculator" {
		t.Errorf("display name %q", n)
	}
	if n := appDisplayName(windowKeys("xterm", "XTerm", "", "xterm", ""), "XTerm", "xterm", apps); n != "XTerm" {
		t.Errorf("display name %q", n)
	}
	if e := execBase(`env A=1 B=2 /usr/bin/prog --x`); e != "prog" {
		t.Errorf("execBase %q", e)
	}
	if k := nameKey("  Google Chrome.app "); k != "google-chrome" || strings.Contains(nameKey("a_b c"), " ") {
		t.Errorf("nameKey %q", k)
	}
}
