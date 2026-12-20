//go:build linux

package main

// The Linux tray icon: a StatusNotifierItem (org.kde.StatusNotifierItem) with its menu (com.canonical.dbusmenu) on
// the session bus, registered with the org.kde.StatusNotifierWatcher of the desktop: KDE Plasma, GNOME with the
// AppIndicator extension (Ubuntu's default), XFCE, Cinnamon, MATE, LXQt, Budgie. Pure Go (godbus), no GTK.

import (
	"context"
	"fmt"
	"os"
	"sync"
	"time"

	"github.com/godbus/dbus/v5"
	"github.com/godbus/dbus/v5/introspect"
	"github.com/godbus/dbus/v5/prop"
)

const (
	sniPath     = dbus.ObjectPath("/StatusNotifierItem")
	sniMenuPath = dbus.ObjectPath("/MenuBar")
	sniIface    = "org.kde.StatusNotifierItem"
	sniWatcher  = "org.kde.StatusNotifierWatcher"
	menuIface   = "com.canonical.dbusmenu"
)

// trayItem is one line of the menu. Children make a submenu; Sep a separator; a line without OnClick is disabled.
type trayItem struct {
	ID       int32
	Label    string
	Sep      bool
	Disabled bool
	OnClick  func()
	Children []trayItem
}

// tray is the icon and its menu on the session bus.
type tray struct {
	conn  *dbus.Conn
	name  string
	props *prop.Properties

	mu       sync.Mutex
	items    []trayItem
	rev      uint32
	sig      string
	onOpen   func() // the menu is about to open (refresh it)
	watcher  string // unique name of the watcher registered with ("" = none)
	icon     []trayPixmap
	tooltip  string
	quitOnce sync.Once
}

// menuLayout is dbusmenu's (ia{sv}av).
type menuLayout struct {
	ID       int32
	Props    map[string]dbus.Variant
	Children []dbus.Variant
}

// newTray exports the item and its menu on a new session bus connection (not registered yet: see register).
func newTray(title string, icon []trayPixmap) (*tray, error) {
	c, err := sessionBus()
	if err != nil {
		return nil, err
	}
	t := &tray{conn: c, icon: icon, tooltip: title}
	t.name = fmt.Sprintf("org.kde.StatusNotifierItem-%d-1", os.Getpid())
	if r, err := c.RequestName(t.name, dbus.NameFlagDoNotQueue); err != nil || r != dbus.RequestNameReplyPrimaryOwner {
		c.Close()
		return nil, fmt.Errorf("cannot own %s: %v", t.name, err)
	}
	if err := c.Export(sniObject{t}, sniPath, sniIface); err != nil {
		c.Close()
		return nil, err
	}
	t.props, err = prop.Export(c, sniPath, prop.Map{sniIface: {
		"Category":            {Value: "ApplicationStatus", Emit: prop.EmitFalse},
		"Id":                  {Value: "harness-link", Emit: prop.EmitFalse},
		"Title":               {Value: title, Emit: prop.EmitFalse},
		"Status":              {Value: "Active", Emit: prop.EmitFalse},
		"WindowId":            {Value: int32(0), Emit: prop.EmitFalse},
		"IconName":            {Value: "", Emit: prop.EmitFalse},
		"IconPixmap":          {Value: icon, Emit: prop.EmitFalse},
		"OverlayIconName":     {Value: "", Emit: prop.EmitFalse},
		"OverlayIconPixmap":   {Value: []trayPixmap{}, Emit: prop.EmitFalse},
		"AttentionIconName":   {Value: "", Emit: prop.EmitFalse},
		"AttentionIconPixmap": {Value: []trayPixmap{}, Emit: prop.EmitFalse},
		"AttentionMovieName":  {Value: "", Emit: prop.EmitFalse},
		"ToolTip":             {Value: sniTooltip(title), Emit: prop.EmitFalse},
		"ItemIsMenu":          {Value: true, Emit: prop.EmitFalse},
		"Menu":                {Value: sniMenuPath, Emit: prop.EmitFalse},
	}})
	if err != nil {
		c.Close()
		return nil, err
	}
	if err := c.Export(menuObject{t}, sniMenuPath, menuIface); err != nil {
		c.Close()
		return nil, err
	}
	if _, err := prop.Export(c, sniMenuPath, prop.Map{menuIface: {
		"Version":       {Value: uint32(3), Emit: prop.EmitFalse},
		"TextDirection": {Value: "ltr", Emit: prop.EmitFalse},
		"Status":        {Value: "normal", Emit: prop.EmitFalse},
		"IconThemePath": {Value: []string{}, Emit: prop.EmitFalse},
	}}); err != nil {
		c.Close()
		return nil, err
	}
	for path, node := range map[dbus.ObjectPath]*introspect.Node{
		sniPath: {Name: string(sniPath), Interfaces: []introspect.Interface{introspect.IntrospectData, prop.IntrospectData,
			{Name: sniIface, Methods: introspect.Methods(sniObject{}), Properties: t.props.Introspection(sniIface),
				Signals: []introspect.Signal{{Name: "NewIcon"}, {Name: "NewToolTip"}, {Name: "NewTitle"},
					{Name: "NewStatus", Args: []introspect.Arg{{Name: "status", Type: "s"}}}}}}},
		sniMenuPath: {Name: string(sniMenuPath), Interfaces: []introspect.Interface{introspect.IntrospectData, prop.IntrospectData,
			{Name: menuIface, Methods: introspect.Methods(menuObject{}), Signals: []introspect.Signal{
				{Name: "LayoutUpdated", Args: []introspect.Arg{{Name: "revision", Type: "u"}, {Name: "parent", Type: "i"}}},
				{Name: "ItemsPropertiesUpdated", Args: []introspect.Arg{{Name: "updatedProps", Type: "a(ia{sv})"},
					{Name: "removedProps", Type: "a(ias)"}}}}}}},
	} {
		if err := c.Export(introspect.NewIntrospectable(node), path, "org.freedesktop.DBus.Introspectable"); err != nil {
			c.Close()
			return nil, err
		}
	}
	return t, nil
}

// sniTooltip is the hover text: (icon name, icon pixmaps, title, text).
func sniTooltip(title string) any {
	return struct {
		Icon  string
		Pix   []trayPixmap
		Title string
		Text  string
	}{"", []trayPixmap{}, title, ""}
}

// register tells the desktop's watcher about the item when one runs, again when the watcher changed (the panel
// restarted); false when there is none.
func (t *tray) register() bool {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	var owner string
	if t.conn.BusObject().CallWithContext(ctx, "org.freedesktop.DBus.GetNameOwner", 0, sniWatcher).Store(&owner) != nil || owner == "" {
		t.mu.Lock()
		t.watcher = ""
		t.mu.Unlock()
		return false
	}
	t.mu.Lock()
	same := owner == t.watcher
	t.mu.Unlock()
	if same {
		return true
	}
	if err := t.conn.Object(sniWatcher, "/StatusNotifierWatcher").CallWithContext(ctx,
		sniWatcher+".RegisterStatusNotifierItem", 0, t.name).Err; err != nil {
		return false
	}
	t.mu.Lock()
	t.watcher = owner
	t.mu.Unlock()
	return true
}

// registered is the watcher the item is registered with ("" = none).
func (t *tray) registered() string {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.watcher
}

// setIcon shows new pixmaps (only when they changed).
func (t *tray) setIcon(icon []trayPixmap) {
	t.mu.Lock()
	same := pixmapsEqual(icon, t.icon)
	t.icon = icon
	t.mu.Unlock()
	if same {
		return
	}
	t.props.SetMust(sniIface, "IconPixmap", icon)
	_ = t.conn.Emit(sniPath, sniIface+".NewIcon")
}

// setTooltip changes the hover text.
func (t *tray) setTooltip(s string) {
	t.mu.Lock()
	same := s == t.tooltip
	t.tooltip = s
	t.mu.Unlock()
	if same {
		return
	}
	t.props.SetMust(sniIface, "ToolTip", sniTooltip(s))
	_ = t.conn.Emit(sniPath, sniIface+".NewToolTip")
}

// setMenu replaces the menu (the panel is told only when it changed).
func (t *tray) setMenu(items []trayItem) {
	sig := menuSig(items)
	t.mu.Lock()
	t.items = items
	if sig == t.sig {
		t.mu.Unlock()
		return
	}
	t.sig = sig
	t.rev++
	rev := t.rev
	t.mu.Unlock()
	_ = t.conn.Emit(sniMenuPath, menuIface+".LayoutUpdated", rev, int32(0))
}

func menuSig(items []trayItem) string {
	s := ""
	for _, it := range items {
		s += fmt.Sprintf("%d|%s|%v|%v|%v[%s]", it.ID, it.Label, it.Sep, it.Disabled || it.OnClick == nil && len(it.Children) == 0,
			len(it.Children) > 0, menuSig(it.Children))
	}
	return s
}

func (t *tray) close() {
	t.quitOnce.Do(func() { t.conn.Close() })
}

// find is the item id in the menu (nil when gone).
func findItem(items []trayItem, id int32) *trayItem {
	for i := range items {
		if items[i].ID == id {
			return &items[i]
		}
		if f := findItem(items[i].Children, id); f != nil {
			return f
		}
	}
	return nil
}

func itemProps(it trayItem) map[string]dbus.Variant {
	p := map[string]dbus.Variant{}
	if it.Sep {
		p["type"] = dbus.MakeVariant("separator")
		return p
	}
	p["label"] = dbus.MakeVariant(it.Label)
	p["enabled"] = dbus.MakeVariant(!it.Disabled && (it.OnClick != nil || len(it.Children) > 0))
	if len(it.Children) > 0 {
		p["children-display"] = dbus.MakeVariant("submenu")
	}
	return p
}

func layoutOf(id int32, props map[string]dbus.Variant, kids []trayItem, depth int32) menuLayout {
	l := menuLayout{ID: id, Props: props, Children: []dbus.Variant{}}
	if depth == 0 {
		return l
	}
	for _, k := range kids {
		l.Children = append(l.Children, dbus.MakeVariant(layoutOf(k.ID, itemProps(k), k.Children, depth-1)))
	}
	return l
}

// sniObject: org.kde.StatusNotifierItem's methods. ItemIsMenu: a click shows the menu, nothing else to do.
type sniObject struct{ t *tray }

func (sniObject) Activate(x, y int32) *dbus.Error          { return nil }
func (sniObject) SecondaryActivate(x, y int32) *dbus.Error { return nil }
func (sniObject) ContextMenu(x, y int32) *dbus.Error       { return nil }
func (sniObject) Scroll(delta int32, o string) *dbus.Error { return nil }

// menuObject: com.canonical.dbusmenu.
type menuObject struct{ t *tray }

func (m menuObject) GetLayout(parent, depth int32, names []string) (uint32, menuLayout, *dbus.Error) {
	t := m.t
	t.mu.Lock()
	defer t.mu.Unlock()
	if parent == 0 {
		return t.rev, layoutOf(0, map[string]dbus.Variant{"children-display": dbus.MakeVariant("submenu")}, t.items, depth), nil
	}
	it := findItem(t.items, parent)
	if it == nil {
		return t.rev, menuLayout{ID: parent, Props: map[string]dbus.Variant{}, Children: []dbus.Variant{}}, nil
	}
	return t.rev, layoutOf(parent, itemProps(*it), it.Children, depth), nil
}

type menuProps struct {
	ID    int32
	Props map[string]dbus.Variant
}

func (m menuObject) GetGroupProperties(ids []int32, names []string) ([]menuProps, *dbus.Error) {
	t := m.t
	t.mu.Lock()
	defer t.mu.Unlock()
	out := []menuProps{}
	for _, id := range ids {
		if it := findItem(t.items, id); it != nil {
			out = append(out, menuProps{id, itemProps(*it)})
		}
	}
	return out, nil
}

func (m menuObject) GetProperty(id int32, name string) (dbus.Variant, *dbus.Error) {
	t := m.t
	t.mu.Lock()
	defer t.mu.Unlock()
	if it := findItem(t.items, id); it != nil {
		if v, ok := itemProps(*it)[name]; ok {
			return v, nil
		}
	}
	return dbus.MakeVariant(""), nil
}

func (m menuObject) Event(id int32, event string, data dbus.Variant, ts uint32) *dbus.Error {
	t := m.t
	if event == "opened" && id == 0 && t.onOpen != nil {
		go t.onOpen()
	}
	if event != "clicked" {
		return nil
	}
	t.mu.Lock()
	var f func()
	if it := findItem(t.items, id); it != nil && !it.Disabled {
		f = it.OnClick
	}
	t.mu.Unlock()
	if f != nil {
		go f()
	}
	return nil
}

type menuEvent struct {
	ID    int32
	Event string
	Data  dbus.Variant
	TS    uint32
}

func (m menuObject) EventGroup(events []menuEvent) ([]int32, *dbus.Error) {
	for _, e := range events {
		_ = m.Event(e.ID, e.Event, e.Data, e.TS)
	}
	return []int32{}, nil
}

func (m menuObject) AboutToShow(id int32) (bool, *dbus.Error) {
	if id == 0 && m.t.onOpen != nil {
		m.t.onOpen()
	}
	return false, nil
}

func (m menuObject) AboutToShowGroup(ids []int32) ([]int32, []int32, *dbus.Error) {
	for _, id := range ids {
		if id == 0 && m.t.onOpen != nil {
			m.t.onOpen()
		}
	}
	return []int32{}, []int32{}, nil
}
