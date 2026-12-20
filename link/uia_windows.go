//go:build windows

package main

// UI Automation through COM in pure Go (no cgo): the IUIAutomation interfaces are called by their vtable slots
// (UIAutomationClient.h) with syscall.SyscallN. Every call runs on one locked OS thread of its own, initialised for
// the multithreaded apartment (UI Automation clients must not run on a UI thread). The automation object has short
// connection and transaction timeouts, and each job has a deadline: a frozen app can never block Harness Link - a
// worker stuck past its deadline is abandoned and the next job starts a new one.

import (
	"errors"
	"fmt"
	"runtime"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	ole32               = windows.NewLazySystemDLL("ole32.dll")
	oleaut32            = windows.NewLazySystemDLL("oleaut32.dll")
	pCoCreateInstance   = ole32.NewProc("CoCreateInstance")
	pSysAllocString     = oleaut32.NewProc("SysAllocString")
	pSysFreeString      = oleaut32.NewProc("SysFreeString")
	pSysStringLen       = oleaut32.NewProc("SysStringLen")
	pVariantClear       = oleaut32.NewProc("VariantClear")
	clsidCUIAutomation8 = windows.GUID{Data1: 0xe22ad333, Data2: 0xb25f, Data3: 0x460c, Data4: [8]byte{0x83, 0xd0, 0x05, 0x81, 0x10, 0x73, 0x95, 0xc9}}
	clsidCUIAutomation  = windows.GUID{Data1: 0xff48dba4, Data2: 0x60ef, Data3: 0x4201, Data4: [8]byte{0xaa, 0x87, 0x54, 0x10, 0x3e, 0xef, 0x59, 0x4e}}
	iidIUIAutomation    = windows.GUID{Data1: 0x30cbe57d, Data2: 0xd9d0, Data3: 0x452a, Data4: [8]byte{0xab, 0x13, 0x7a, 0xc5, 0xac, 0x48, 0x25, 0xee}}
	iidIUIAutomation2   = windows.GUID{Data1: 0x34723aff, Data2: 0x0c9d, Data3: 0x49d0, Data4: [8]byte{0x98, 0x96, 0x7a, 0xb5, 0x2d, 0xf8, 0xcd, 0x8a}}
)

// vtable slots (UIAutomationClient.h, checked against the mingw-w64 header)
const (
	vtQueryInterface = 0
	vtRelease        = 2

	// IUIAutomation
	uaElementFromHandle          = 6
	uaElementFromHandleBuildCach = 10
	uaGetFocusedElementBuildCach = 12
	uaGetControlViewWalker       = 14
	uaCreateCacheRequest         = 20
	// IUIAutomation2
	ua2PutConnectionTimeout  = 61
	ua2PutTransactionTimeout = 63

	// IUIAutomationCacheRequest
	ucrAddProperty = 3

	// IUIAutomationTreeWalker
	utwFirstChildBuildCache  = 10
	utwNextSiblingBuildCache = 12

	// IUIAutomationElement
	ueSetFocus                = 3
	ueGetCachedPropertyValue  = 12
	ueGetCurrentPatternAs     = 14
	ueGetCurrentPropertyValue = 10
	ueCurrentProcessID        = 20
	ueCurrentHasKeyboardFocus = 26
	ueCurrentBoundingRect     = 43
	ueCurrentNativeWindow     = 36
	ueCachedControlType       = 53
	ueCachedName              = 55
	ueCachedHasKeyboardFocus  = 58
	ueCachedIsEnabled         = 60
	ueCachedHelpText          = 63
	ueCachedIsPassword        = 67
	ueCachedIsOffscreen       = 70
	ueCachedBoundingRectangle = 75
	ueCachedAriaRole          = 77

	// patterns
	upInvoke          = 3 // IUIAutomationInvokePattern::Invoke
	upToggle          = 3 // IUIAutomationTogglePattern::Toggle
	upSelect          = 3 // IUIAutomationSelectionItemPattern::Select
	upExpand          = 3 // IUIAutomationExpandCollapsePattern::Expand
	upCollapse        = 4
	upExpandState     = 5 // get_CurrentExpandCollapseState
	upSetValue        = 3 // IUIAutomationValuePattern::SetValue
	upLegacyDoDefault = 4 // IUIAutomationLegacyIAccessiblePattern::DoDefaultAction
)

// property and pattern ids (UIA_*PropertyId, UIA_*PatternId)
const (
	propControlType       = 30003
	propName              = 30005
	propHasKeyboardFocus  = 30008
	propIsEnabled         = 30010
	propHelpText          = 30013
	propIsPassword        = 30019
	propIsOffscreen       = 30022
	propBoundingRectangle = 30001
	propExpandAvailable   = 30028
	propInvokeAvailable   = 30031
	propScrollAvailable   = 30034
	propSelectAvailable   = 30036
	propToggleAvailable   = 30041
	propValueAvailable    = 30043
	propValueValue        = 30045
	propValueIsReadOnly   = 30046
	propIsSelected        = 30079
	propAriaRole          = 30101

	patInvoke     = 10000
	patValue      = 10002
	patExpand     = 10005
	patSelectItem = 10010
	patToggle     = 10015
	patLegacy     = 10018
)

const (
	hrUIATimeout = 0x80131505 // UIA_E_TIMEOUT: the app answered late (the action may still be done)
	vtEmpty      = 0
	vtI4         = 3
	vtBSTR       = 8
	vtBool       = 11
	vtR8         = 5
)

// comObj is a COM interface pointer: its first word is the address of its vtable.
type comObj struct{ vt *[128]uintptr }

func (o *comObj) call(slot int, args ...uintptr) uintptr {
	a := make([]uintptr, 0, len(args)+1)
	a = append(a, uintptr(unsafe.Pointer(o)))
	a = append(a, args...)
	r, _, _ := syscall.SyscallN(o.vt[slot], a...)
	return r
}

func (o *comObj) release() {
	if o != nil {
		o.call(vtRelease)
	}
}

func failed(hr uintptr) bool { return int32(uint32(hr)) < 0 }

func hrErr(what string, hr uintptr) error {
	return fmt.Errorf("%s: 0x%08x", what, uint32(hr))
}

// variant is a VARIANT (24 bytes on 64-bit Windows).
type variant struct {
	VT  uint16
	_   [3]uint16
	Val uint64
	_   uint64
}

func (v *variant) clear() { pVariantClear.Call(uintptr(unsafe.Pointer(v))) }

// bstrString reads a BSTR (at most max UTF-16 units) and frees it.
func bstrString(b *uint16, max int) string {
	if b == nil {
		return ""
	}
	defer pSysFreeString.Call(uintptr(unsafe.Pointer(b)))
	return bstrPeek(b, max)
}

// bstrPeek reads a BSTR (at most max UTF-16 units) without freeing it.
func bstrPeek(b *uint16, max int) string {
	if b == nil {
		return ""
	}
	n, _, _ := pSysStringLen.Call(uintptr(unsafe.Pointer(b)))
	if n == 0 {
		return ""
	}
	return windows.UTF16ToString(unsafe.Slice(b, min(int(n), max)))
}

func newBSTR(s string) (*uint16, error) {
	p, err := windows.UTF16PtrFromString(s)
	if err != nil {
		return nil, err
	}
	var b *uint16
	r, _, _ := pSysAllocString.Call(uintptr(unsafe.Pointer(p)))
	*(*uintptr)(unsafe.Pointer(&b)) = r // the BSTR is not Go memory
	if b == nil {
		return nil, errors.New("out of memory")
	}
	return b, nil
}

// ---- the worker: one locked OS thread in the multithreaded apartment ----

type uiaWorker struct {
	jobs   chan func()
	dead   atomic.Bool // abandoned: its thread ends after the job it is stuck in
	auto   *comObj     // IUIAutomation
	walker *comObj     // control view walker
	cache  *comObj     // the properties read for every element, in one call
}

var (
	uiaMu      sync.Mutex
	uiaCur     *uiaWorker
	uiaInitErr error // the first init failed: no element tree on this computer (stays)
	uiaTried   bool
)

// uiaCacheProps: read in one cross-process call with each element.
var uiaCacheProps = []int{propControlType, propName, propHasKeyboardFocus, propIsEnabled, propHelpText, propIsPassword,
	propIsOffscreen, propBoundingRectangle, propExpandAvailable, propInvokeAvailable, propScrollAvailable,
	propSelectAvailable, propToggleAvailable, propValueAvailable, propValueValue, propValueIsReadOnly, propIsSelected,
	propAriaRole}

func startUIAWorker() (*uiaWorker, error) {
	w := &uiaWorker{jobs: make(chan func())}
	ready := make(chan error, 1)
	go func() {
		runtime.LockOSThread() // never unlocked: the thread ends with the worker
		if err := windows.CoInitializeEx(0, windows.COINIT_MULTITHREADED); err != nil {
			ready <- fmt.Errorf("COM: %w", err)
			return
		}
		defer windows.CoUninitialize()
		if err := w.init(); err != nil {
			ready <- err
			return
		}
		ready <- nil
		for f := range w.jobs {
			f()
			if w.dead.Load() {
				return
			}
		}
	}()
	select {
	case err := <-ready:
		if err != nil {
			return nil, err
		}
		return w, nil
	case <-time.After(10 * time.Second):
		return nil, errors.New("UI Automation did not start in time")
	}
}

func (w *uiaWorker) init() error {
	var auto *comObj
	hr, _, _ := pCoCreateInstance.Call(uintptr(unsafe.Pointer(&clsidCUIAutomation8)), 0, 1, // CLSCTX_INPROC_SERVER
		uintptr(unsafe.Pointer(&iidIUIAutomation)), uintptr(unsafe.Pointer(&auto)))
	if failed(hr) || auto == nil {
		hr, _, _ = pCoCreateInstance.Call(uintptr(unsafe.Pointer(&clsidCUIAutomation)), 0, 1,
			uintptr(unsafe.Pointer(&iidIUIAutomation)), uintptr(unsafe.Pointer(&auto)))
		if failed(hr) || auto == nil {
			return hrErr("UI Automation is not available", hr)
		}
	}
	w.auto = auto
	// Windows 8 and later: short timeouts, so that an app that does not answer is given up quickly
	var a2 *comObj
	if hr := auto.call(vtQueryInterface, uintptr(unsafe.Pointer(&iidIUIAutomation2)), uintptr(unsafe.Pointer(&a2))); !failed(hr) && a2 != nil {
		a2.call(ua2PutConnectionTimeout, 2000)
		a2.call(ua2PutTransactionTimeout, 1000)
		a2.release()
	}
	if hr := auto.call(uaGetControlViewWalker, uintptr(unsafe.Pointer(&w.walker))); failed(hr) || w.walker == nil {
		return hrErr("UI Automation walker", hr)
	}
	if hr := auto.call(uaCreateCacheRequest, uintptr(unsafe.Pointer(&w.cache))); failed(hr) || w.cache == nil {
		return hrErr("UI Automation cache request", hr)
	}
	for _, p := range uiaCacheProps {
		w.cache.call(ucrAddProperty, uintptr(p))
	}
	return nil
}

// uiaGet is the current worker, started the first time (and again after one was abandoned).
func uiaGet() (*uiaWorker, error) {
	uiaMu.Lock()
	defer uiaMu.Unlock()
	if uiaCur != nil {
		return uiaCur, nil
	}
	if uiaTried && uiaInitErr != nil {
		return nil, uiaInitErr
	}
	w, err := startUIAWorker()
	if !uiaTried {
		uiaTried, uiaInitErr = true, err
	}
	if err != nil {
		return nil, err
	}
	uiaCur = w
	return w, nil
}

// uiaAvailable: UI Automation started on this computer (the "tree" cap).
func uiaAvailable() bool {
	_, err := uiaGet()
	return err == nil
}

// uiaAbandon forgets a worker stuck in a call: the next job starts a new one. Its elements are dropped with it.
func uiaAbandon(w *uiaWorker) {
	w.dead.Store(true)
	uiaMu.Lock()
	if uiaCur == w {
		uiaCur = nil
	}
	uiaMu.Unlock()
	uiTree.reset(w)
}

var errUIATimeout = &opError{"timeout", "the app did not answer in time (busy or frozen): try again, or use screenshots"}

// uiaRun runs f on the worker's thread and waits at most timeout for it.
func uiaRun(timeout time.Duration, f func(w *uiaWorker) error) error {
	w, err := uiaGet()
	if err != nil {
		return &opError{"unsupported", "the element tree is not available on this computer (" + err.Error() + "): use screenshots"}
	}
	done := make(chan error, 1)
	job := func() {
		defer func() {
			if p := recover(); p != nil {
				done <- fmt.Errorf("UI Automation: %v", p)
			}
		}()
		done <- f(w)
	}
	t := time.NewTimer(timeout)
	defer t.Stop()
	select {
	case w.jobs <- job:
	case <-t.C:
		uiaAbandon(w)
		return errUIATimeout
	}
	select {
	case err := <-done:
		return err
	case <-t.C:
		uiaAbandon(w)
		return errUIATimeout
	}
}

// ---- element helpers (on the worker's thread) ----

func (w *uiaWorker) fromHandle(hwnd uintptr, cached bool) (*comObj, error) {
	var el *comObj
	var hr uintptr
	if cached {
		hr = w.auto.call(uaElementFromHandleBuildCach, hwnd, uintptr(unsafe.Pointer(w.cache)), uintptr(unsafe.Pointer(&el)))
	} else {
		hr = w.auto.call(uaElementFromHandle, hwnd, uintptr(unsafe.Pointer(&el)))
	}
	if failed(hr) || el == nil {
		return nil, hrErr("the window does not answer UI Automation", hr)
	}
	return el, nil
}

// children lists the control-view children of el, each with its cached properties (stops at max or the deadline).
func (w *uiaWorker) children(el *comObj, max int, deadline time.Time) []*comObj {
	var out []*comObj
	var c *comObj
	if hr := w.walker.call(utwFirstChildBuildCache, uintptr(unsafe.Pointer(el)), uintptr(unsafe.Pointer(w.cache)),
		uintptr(unsafe.Pointer(&c))); failed(hr) || c == nil {
		return nil
	}
	for c != nil {
		out = append(out, c)
		if len(out) >= max || time.Now().After(deadline) {
			break
		}
		var next *comObj
		if hr := w.walker.call(utwNextSiblingBuildCache, uintptr(unsafe.Pointer(c)), uintptr(unsafe.Pointer(w.cache)),
			uintptr(unsafe.Pointer(&next))); failed(hr) {
			break
		}
		c = next
	}
	return out
}

func cachedBSTR(el *comObj, slot int) string {
	var b *uint16
	if failed(el.call(slot, uintptr(unsafe.Pointer(&b)))) {
		return ""
	}
	return bstrString(b, 2000)
}

func cachedInt(el *comObj, slot int) int32 {
	var v int32
	if failed(el.call(slot, uintptr(unsafe.Pointer(&v)))) {
		return 0
	}
	return v
}

// cachedProp reads a cached property as a VARIANT: a string, a bool, an int, or nil.
func cachedProp(el *comObj, prop int) any {
	var v variant
	if failed(el.call(ueGetCachedPropertyValue, uintptr(prop), uintptr(unsafe.Pointer(&v)))) {
		return nil
	}
	defer v.clear()
	switch v.VT {
	case vtBool:
		return int16(v.Val) != 0
	case vtI4:
		return int(int32(v.Val))
	case vtBSTR:
		return bstrPeek(*(**uint16)(unsafe.Pointer(&v.Val)), 2000) // freed by VariantClear
	case vtR8:
		return *(*float64)(unsafe.Pointer(&v.Val))
	}
	return nil
}

func propBool(v any) bool { b, _ := v.(bool); return b }

func propString(v any) string {
	switch x := v.(type) {
	case string:
		return x
	case float64:
		return fmt.Sprintf("%g", x)
	case int:
		return fmt.Sprint(x)
	}
	return ""
}

// readInfoWin reads the cached properties of an element (no cross-process call).
func readInfoWin(el *comObj) utInfo {
	inf := utInfo{Selected: -1}
	inf.Type = int(cachedInt(el, ueCachedControlType))
	inf.Name = cachedBSTR(el, ueCachedName)
	inf.Help = cachedBSTR(el, ueCachedHelpText)
	inf.Aria = cachedBSTR(el, ueCachedAriaRole)
	inf.Enabled = cachedInt(el, ueCachedIsEnabled) != 0
	inf.Focused = cachedInt(el, ueCachedHasKeyboardFocus) != 0
	inf.Password = cachedInt(el, ueCachedIsPassword) != 0
	inf.Offscreen = cachedInt(el, ueCachedIsOffscreen) != 0
	var r winRect
	if !failed(el.call(ueCachedBoundingRectangle, uintptr(unsafe.Pointer(&r)))) && r.Right > r.Left && r.Bottom > r.Top {
		inf.Rect = utRect{float64(r.Left), float64(r.Top), float64(r.Right - r.Left), float64(r.Bottom - r.Top)}
	}
	inf.Invoke = propBool(cachedProp(el, propInvokeAvailable))
	inf.Toggle = propBool(cachedProp(el, propToggleAvailable))
	inf.Select = propBool(cachedProp(el, propSelectAvailable))
	inf.Expd = propBool(cachedProp(el, propExpandAvailable))
	inf.Scroll = propBool(cachedProp(el, propScrollAvailable))
	inf.ValuePat = propBool(cachedProp(el, propValueAvailable))
	if inf.ValuePat {
		inf.Value = propString(cachedProp(el, propValueValue))
		inf.ReadOnly = propBool(cachedProp(el, propValueIsReadOnly))
	}
	if inf.Select {
		if v, ok := cachedProp(el, propIsSelected).(bool); ok {
			inf.Selected = map[bool]int{false: 0, true: 1}[v]
		}
	}
	return inf
}

// pattern returns a pattern interface of el (nil when it has none).
func pattern(el *comObj, id int) *comObj {
	iid, ok := iidPattern[id]
	if !ok {
		return nil
	}
	var p *comObj
	if failed(el.call(ueGetCurrentPatternAs, uintptr(id), uintptr(unsafe.Pointer(&iid)), uintptr(unsafe.Pointer(&p)))) {
		return nil
	}
	return p
}

// the IIDs of the pattern interfaces asked by pattern()
var iidPattern = map[int]windows.GUID{
	patInvoke:     {Data1: 0xfb377fbe, Data2: 0x8ea6, Data3: 0x46d5, Data4: [8]byte{0x9c, 0x73, 0x64, 0x99, 0x64, 0x2d, 0x30, 0x59}},
	patValue:      {Data1: 0xa94cd8b1, Data2: 0x0844, Data3: 0x4cd6, Data4: [8]byte{0x9d, 0x2d, 0x64, 0x05, 0x37, 0xab, 0x39, 0xe9}},
	patExpand:     {Data1: 0x619be086, Data2: 0x1f4e, Data3: 0x4ee4, Data4: [8]byte{0xba, 0xfa, 0x21, 0x01, 0x28, 0x73, 0x87, 0x30}},
	patSelectItem: {Data1: 0xa8efa66a, Data2: 0x0fda, Data3: 0x421a, Data4: [8]byte{0x91, 0x94, 0x38, 0x02, 0x1f, 0x35, 0x78, 0xea}},
	patToggle:     {Data1: 0x94cf8058, Data2: 0x9b8d, Data3: 0x4ab9, Data4: [8]byte{0x8b, 0xfd, 0x4c, 0xd0, 0xa3, 0x3c, 0x8c, 0x70}},
	patLegacy:     {Data1: 0x828055ad, Data2: 0x355b, Data3: 0x4435, Data4: [8]byte{0x86, 0xd5, 0x3b, 0x51, 0xc1, 0x4a, 0x9b, 0x1b}},
}
