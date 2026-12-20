//go:build linux

package main

// AT-SPI2 client (Linux accessibility, the D-Bus protocol of GTK, Qt, Firefox, Chromium / Electron, LibreOffice):
// the element tree of ax_linux.go and the background text of apptarget_linux.go. Pure Go over D-Bus (godbus): the
// accessibility bus is found with org.a11y.Bus.GetAddress on the session bus; every call has its own short timeout,
// so that a frozen app never blocks Harness Link.

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"sync"
	"time"

	"github.com/godbus/dbus/v5"
)

const (
	atspiCallTimeout = time.Second // an app may take this long to answer one call
	atspiRegistry    = "org.a11y.atspi.Registry"
	atspiRootPath    = dbus.ObjectPath("/org/a11y/atspi/accessible/root")
	atspiAccessible  = "org.a11y.atspi.Accessible"
	atspiComponent   = "org.a11y.atspi.Component"
	atspiAction      = "org.a11y.atspi.Action"
	atspiText        = "org.a11y.atspi.Text"
	atspiEditable    = "org.a11y.atspi.EditableText"
	atspiValue       = "org.a11y.atspi.Value"
	atspiNullPath    = dbus.ObjectPath("/org/a11y/atspi/null")
)

// atspiRef is one accessible object: the bus name of its app and its object path.
type atspiRef struct {
	Bus  string
	Path dbus.ObjectPath
}

func (r atspiRef) null() bool { return r.Bus == "" || r.Path == "" || r.Path == atspiNullPath }

var (
	atspiMu      sync.Mutex
	atspiConn    *dbus.Conn
	atspiErr     error
	atspiTried   time.Time
	atspiEnabled bool // org.a11y.Status.IsEnabled set by us (apps such as Qt and Chromium then build their tree)
)

// sessionBusAddress is the address of the session bus: DBUS_SESSION_BUS_ADDRESS, else $XDG_RUNTIME_DIR/bus. Never
// autolaunched (a bus started by Harness Link would serve nobody).
func sessionBusAddress() string {
	if a := os.Getenv("DBUS_SESSION_BUS_ADDRESS"); a != "" {
		return a
	}
	if d := os.Getenv("XDG_RUNTIME_DIR"); d != "" {
		p := filepath.Join(d, "bus")
		if st, err := os.Stat(p); err == nil && st.Mode()&os.ModeSocket != 0 {
			return "unix:path=" + p
		}
	}
	return ""
}

// dbusConnect opens a private connection to address within the timeout.
func dbusConnect(address string, timeout time.Duration) (*dbus.Conn, error) {
	type res struct {
		c   *dbus.Conn
		err error
	}
	ch := make(chan res, 1)
	go func() {
		c, err := dbus.Connect(address)
		ch <- res{c, err}
	}()
	select {
	case r := <-ch:
		return r.c, r.err
	case <-time.After(timeout):
		go func() { // close it if it ever comes
			if r := <-ch; r.c != nil {
				r.c.Close()
			}
		}()
		return nil, errors.New("the D-Bus connection timed out")
	}
}

// sessionBus is a new private connection to the session bus (the caller closes it).
func sessionBus() (*dbus.Conn, error) {
	addr := sessionBusAddress()
	if addr == "" {
		return nil, errors.New("no D-Bus session bus (DBUS_SESSION_BUS_ADDRESS is not set)")
	}
	return dbusConnect(addr, 2*time.Second)
}

// a11yBus is the connection to the accessibility bus, opened once and again after a failure (at most every 10 s).
func a11yBus() (*dbus.Conn, error) {
	atspiMu.Lock()
	defer atspiMu.Unlock()
	if atspiConn != nil && atspiConn.Connected() {
		return atspiConn, nil
	}
	if atspiConn != nil {
		atspiConn.Close()
		atspiConn = nil
	}
	if !atspiTried.IsZero() && time.Since(atspiTried) < 10*time.Second && atspiErr != nil {
		return nil, atspiErr
	}
	atspiTried = time.Now()
	atspiConn, atspiErr = openA11yBus()
	return atspiConn, atspiErr
}

func openA11yBus() (*dbus.Conn, error) {
	addr := os.Getenv("AT_SPI_BUS_ADDRESS")
	if addr == "" {
		sb, err := sessionBus()
		if err != nil {
			return nil, err
		}
		defer sb.Close()
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second) // may start at-spi-bus-launcher
		defer cancel()
		bus := sb.Object("org.a11y.Bus", "/org/a11y/bus")
		if err := bus.CallWithContext(ctx, "org.a11y.Bus.GetAddress", 0).Store(&addr); err != nil || addr == "" {
			return nil, errors.New("no accessibility bus (at-spi2-core is not running in this session)")
		}
		// ask the apps to expose their tree (Qt, Chromium and Electron wait for this flag)
		var on dbus.Variant
		if err := bus.CallWithContext(ctx, "org.freedesktop.DBus.Properties.Get", 0, "org.a11y.Status", "IsEnabled").Store(&on); err == nil {
			if b, ok := on.Value().(bool); ok && !b {
				if bus.CallWithContext(ctx, "org.freedesktop.DBus.Properties.Set", 0, "org.a11y.Status", "IsEnabled",
					dbus.MakeVariant(true)).Err == nil {
					atspiEnabled = true
				}
			}
		}
	}
	c, err := dbusConnect(addr, 2*time.Second)
	if err != nil {
		return nil, errors.New("cannot reach the accessibility bus: " + err.Error())
	}
	return c, nil
}

// a11yAvailable tells whether the accessibility registry answers (the "tree" cap).
func a11yAvailable() bool {
	c, err := a11yBus()
	if err != nil {
		return false
	}
	var n int32
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	v, err := atspiGetProp(ctx, c, atspiRef{atspiRegistry, atspiRootPath}, atspiAccessible, "ChildCount")
	if err != nil {
		return false
	}
	n, _ = v.Value().(int32)
	return n >= 0
}

func atspiCall(c *dbus.Conn, r atspiRef, method string, args ...any) *dbus.Call {
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	return c.Object(r.Bus, r.Path).CallWithContext(ctx, method, 0, args...)
}

func atspiGetProp(ctx context.Context, c *dbus.Conn, r atspiRef, iface, name string) (dbus.Variant, error) {
	var v dbus.Variant
	err := c.Object(r.Bus, r.Path).CallWithContext(ctx, "org.freedesktop.DBus.Properties.Get", 0, iface, name).Store(&v)
	return v, err
}

// atspiApps lists the apps registered on the accessibility bus with their process.
func atspiApps(c *dbus.Conn) ([]atspiRef, []int32, error) {
	var kids []atspiRef
	if err := atspiCall(c, atspiRef{atspiRegistry, atspiRootPath}, atspiAccessible+".GetChildren").Store(&kids); err != nil {
		return nil, nil, err
	}
	pids := make([]int32, len(kids))
	calls := make([]*dbus.Call, len(kids))
	ctx, cancel := context.WithTimeout(context.Background(), atspiCallTimeout)
	defer cancel()
	for i, k := range kids {
		calls[i] = c.BusObject().GoWithContext(ctx, "org.freedesktop.DBus.GetConnectionUnixProcessID", 0, nil, k.Bus)
	}
	for i, call := range calls {
		<-call.Done
		var pid uint32
		if call.Store(&pid) == nil {
			pids[i] = int32(pid)
		}
	}
	return kids, pids, nil
}

// atspiAppOf is the accessible root of the app of process pid (its bus connection); null when it has none.
func atspiAppOf(c *dbus.Conn, pid int32) atspiRef {
	kids, pids, err := atspiApps(c)
	if err != nil {
		return atspiRef{}
	}
	for i, k := range kids {
		if pids[i] == pid && !k.null() {
			return k
		}
	}
	return atspiRef{}
}

// atspiStates turns the two 32-bit words of GetState into a bit set.
func atspiStates(w []uint32) uint64 {
	var s uint64
	if len(w) > 0 {
		s = uint64(w[0])
	}
	if len(w) > 1 {
		s |= uint64(w[1]) << 32
	}
	return s
}

var (
	a11yCapMu   sync.Mutex
	a11yCapOK   bool
	a11yCapAt   time.Time
	a11yCapBusy bool
)

// a11yCap is whether the element tree can be offered (cap "tree"): checked once at the first call, then again in the
// background every 30 s (never blocks the caller after the first time).
func a11yCap() bool {
	a11yCapMu.Lock()
	if a11yCapAt.IsZero() {
		a11yCapMu.Unlock()
		ok := a11yAvailable()
		a11yCapMu.Lock()
		a11yCapOK, a11yCapAt = ok, time.Now()
		a11yCapMu.Unlock()
		return ok
	}
	ok := a11yCapOK
	if time.Since(a11yCapAt) > 30*time.Second && !a11yCapBusy {
		a11yCapBusy = true
		go func() {
			v := a11yAvailable()
			a11yCapMu.Lock()
			a11yCapOK, a11yCapAt, a11yCapBusy = v, time.Now(), false
			a11yCapMu.Unlock()
		}()
	}
	a11yCapMu.Unlock()
	return ok
}
