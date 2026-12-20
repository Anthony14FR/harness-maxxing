package main

// Linux app names (apptarget_linux.go): the person names an app as they see it ("Firefox", "Google Chrome",
// "Calculator", or an id of the apps list, "org.gnome.Calculator"); its windows say WM_CLASS ("Navigator", "firefox"),
// the program ("chrome"), the GTK application id. appNameKeys and windowKeys turn both into the same small keys
// (lower case, words joined by "-"), with the .desktop file of the app as the bridge. Kept free of build tags so it
// is tested on every platform.

import (
	"path/filepath"
	"strings"
)

// nameKey is the comparable form of a name: lower case, trimmed, spaces and underscores as "-", without ".desktop"
// nor ".app".
func nameKey(s string) string {
	s = strings.ToLower(strings.TrimSpace(s))
	s = strings.TrimSuffix(strings.TrimSuffix(s, ".desktop"), ".app")
	s = strings.NewReplacer(" ", "-", "_", "-").Replace(s)
	return strings.Trim(s, "-")
}

// desktopApp is one .desktop entry reduced to what matches windows.
type desktopApp struct {
	ID, Name, WMClass, Exec string
}

// execBase is the program of an Exec line ("/usr/bin/google-chrome-stable %U" -> "google-chrome-stable"; "env
// FOO=1 prog" -> "prog"; "flatpak run org.x.Y" -> "org.x.Y").
func execBase(exec string) string {
	argv, err := parseExec(exec)
	if err != nil || len(argv) == 0 {
		return ""
	}
	i := 0
	if filepath.Base(argv[0]) == "env" {
		for i = 1; i < len(argv) && (strings.Contains(argv[i], "=") || strings.HasPrefix(argv[i], "-")); i++ {
		}
	}
	if i < len(argv) && filepath.Base(argv[i]) == "flatpak" {
		for j := i + 1; j < len(argv); j++ {
			if !strings.HasPrefix(argv[j], "-") && argv[j] != "run" {
				return argv[j]
			}
		}
	}
	if i >= len(argv) {
		return ""
	}
	return filepath.Base(argv[i])
}

// appNameKeys are the keys a window of the app called name may have: the name itself, and for the .desktop entry
// whose id or name it is, its id (and the last part of a reverse-DNS id), StartupWMClass and program.
func appNameKeys(name string, apps []desktopApp) map[string]bool {
	keys := map[string]bool{}
	add := func(s string) {
		if k := nameKey(s); k != "" {
			keys[k] = true
		}
	}
	name = strings.TrimSuffix(strings.TrimSpace(name), "/")
	if i := strings.LastIndex(name, "/"); i >= 0 {
		name = name[i+1:]
	}
	add(name)
	want := nameKey(name)
	if want == "" {
		return keys
	}
	for _, a := range apps {
		if nameKey(a.ID) != want && nameKey(a.Name) != want {
			continue
		}
		add(a.ID)
		if i := strings.LastIndex(a.ID, "."); i >= 0 && strings.Count(a.ID, ".") >= 2 {
			add(a.ID[i+1:]) // org.gnome.Calculator -> calculator
		}
		add(a.WMClass)
		if e := execBase(a.Exec); e != "" {
			add(e)
		}
	}
	return keys
}

// windowKeys are the keys of a window: its WM_CLASS instance and class, its GTK application id, its process name and
// program.
func windowKeys(instance, class, appID, comm, exe string) []string {
	var l []string
	for _, s := range []string{instance, class, appID, comm, filepath.Base(exe)} {
		if k := nameKey(s); k != "" && k != "." {
			l = append(l, k)
		}
	}
	if i := strings.LastIndex(appID, "."); i >= 0 && strings.Count(appID, ".") >= 2 {
		l = append(l, nameKey(appID[i+1:]))
	}
	return l
}

// keysMatch: one key of the window is one of the app's.
func keysMatch(app map[string]bool, win []string) bool {
	for _, k := range win {
		if app[k] {
			return true
		}
	}
	return false
}

// appDisplayName is how an app with this window is named to the person: the Name of its .desktop entry when one
// matches its window, else its WM_CLASS class, else its program.
func appDisplayName(win []string, class, comm string, apps []desktopApp) string {
	have := map[string]bool{}
	for _, k := range win {
		have[k] = true
	}
	for _, a := range apps {
		if have[nameKey(a.WMClass)] || have[nameKey(a.ID)] {
			return a.Name
		}
	}
	for _, a := range apps {
		if e := nameKey(execBase(a.Exec)); e != "" && have[e] {
			return a.Name
		}
	}
	if class != "" {
		return class
	}
	return comm
}
