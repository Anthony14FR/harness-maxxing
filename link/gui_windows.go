//go:build windows

package main

// Small Win32 GUI helpers shared by the banner (banner_windows.go) and the notification area icon (menubar_windows.go):
// window classes, the message loop, 32-bit pictures (DIB sections), language.

import (
	"sync"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	kernel32                  = windows.NewLazySystemDLL("kernel32.dll")
	pGetModuleHandleW         = kernel32.NewProc("GetModuleHandleW")
	pGetCurrentThreadId       = kernel32.NewProc("GetCurrentThreadId")
	pGetUserDefaultUILanguage = kernel32.NewProc("GetUserDefaultUILanguage")
	pRegisterClassExW         = user32.NewProc("RegisterClassExW")
	pCreateWindowExW          = user32.NewProc("CreateWindowExW")
	pDestroyWindow            = user32.NewProc("DestroyWindow")
	pDefWindowProcW           = user32.NewProc("DefWindowProcW")
	pGetMessageW              = user32.NewProc("GetMessageW")
	pTranslateMessage         = user32.NewProc("TranslateMessage")
	pDispatchMessageW         = user32.NewProc("DispatchMessageW")
	pPostThreadMessageW       = user32.NewProc("PostThreadMessageW")
	pSetTimer                 = user32.NewProc("SetTimer")
	pKillTimer                = user32.NewProc("KillTimer")
	pShowWindow               = user32.NewProc("ShowWindow")
	pSetWindowPos             = user32.NewProc("SetWindowPos")
	pUpdateLayeredWindow      = user32.NewProc("UpdateLayeredWindow")
	pSetWindowDisplayAffinity = user32.NewProc("SetWindowDisplayAffinity")
	pSystemParametersInfoW    = user32.NewProc("SystemParametersInfoW")
	pCreateDIBSection         = gdi32.NewProc("CreateDIBSection")
	pCreateFontW              = gdi32.NewProc("CreateFontW")
	pSetBkMode                = gdi32.NewProc("SetBkMode")
	pSetTextColor             = gdi32.NewProc("SetTextColor")
	pTextOutW                 = gdi32.NewProc("TextOutW")
	pGdiFlush                 = gdi32.NewProc("GdiFlush")
	pGetTextExtentPoint32W    = gdi32.NewProc("GetTextExtentPoint32W")
	pCreateBitmap             = gdi32.NewProc("CreateBitmap")
	pCreateIconIndirect       = user32.NewProc("CreateIconIndirect")
	pDestroyIcon              = user32.NewProc("DestroyIcon")
	pDwmFlush                 = dwmapi.NewProc("DwmFlush")
	pRegisterWindowMessageW   = user32.NewProc("RegisterWindowMessageW")
	pFindWindowW              = user32.NewProc("FindWindowW")
	pSendMessageTimeoutW      = user32.NewProc("SendMessageTimeoutW")
	pCreatePopupMenu          = user32.NewProc("CreatePopupMenu")
	pAppendMenuW              = user32.NewProc("AppendMenuW")
	pTrackPopupMenu           = user32.NewProc("TrackPopupMenu")
	pDestroyMenu              = user32.NewProc("DestroyMenu")
	pSetForegroundWindow      = user32.NewProc("SetForegroundWindow")
	pMessageBoxW              = user32.NewProc("MessageBoxW")
	pPostQuitMessage          = user32.NewProc("PostQuitMessage")
	shell32                   = windows.NewLazySystemDLL("shell32.dll")
	pShellNotifyIconW         = shell32.NewProc("Shell_NotifyIconW")
)

const (
	wmTimer      = 0x0113
	wmQuit       = 0x0012
	wmClose      = 0x0010
	wmDestroy    = 0x0002
	wmCommand    = 0x0111
	wmNull       = 0x0000
	wmApp        = 0x8000
	wsPopup      = 0x80000000
	wsExTopmost  = 0x00000008
	swHide       = 0
	swShowNoAct  = 4
	ulwAlpha     = 2
	hwndTopmost  = ^uintptr(0) // (HWND)-1
	swpNoSize    = 0x0001
	swpNoMove    = 0x0002
	swpNoAct     = 0x0010
	swpShow      = 0x0040
	swpHide      = 0x0080
	wdaExcludeFC = 0x11 // WDA_EXCLUDEFROMCAPTURE (Windows 10 2004 and later)
)

type wndClassEx struct {
	Size       uint32
	Style      uint32
	WndProc    uintptr
	ClsExtra   int32
	WndExtra   int32
	Instance   uintptr
	Icon       uintptr
	Cursor     uintptr
	Background uintptr
	MenuName   *uint16
	ClassName  *uint16
	IconSm     uintptr
}

type winMsg struct {
	Hwnd    uintptr
	Message uint32
	WParam  uintptr
	LParam  uintptr
	Time    uint32
	Pt      struct{ X, Y int32 }
	Private uint32
}

var classMu sync.Mutex
var classes = map[string]bool{}

// registerClass registers a window class once (proc 0: DefWindowProcW).
func registerClass(name string, proc uintptr) error {
	classMu.Lock()
	defer classMu.Unlock()
	if classes[name] {
		return nil
	}
	if proc == 0 {
		proc = pDefWindowProcW.Addr()
	}
	inst, _, _ := pGetModuleHandleW.Call(0)
	wc := wndClassEx{WndProc: proc, Instance: inst, ClassName: windows.StringToUTF16Ptr(name)}
	wc.Size = uint32(unsafe.Sizeof(wc))
	if r, _, err := pRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc))); r == 0 {
		return err
	}
	classes[name] = true
	return nil
}

func createWindow(exStyle uintptr, class, title string, style uintptr, x, y, w, h int, parent uintptr) uintptr {
	inst, _, _ := pGetModuleHandleW.Call(0)
	hw, _, _ := pCreateWindowExW.Call(exStyle, uintptr(unsafe.Pointer(windows.StringToUTF16Ptr(class))),
		uintptr(unsafe.Pointer(windows.StringToUTF16Ptr(title))), style, uintptr(x), uintptr(y), uintptr(w), uintptr(h),
		parent, 0, inst, 0)
	return hw
}

func currentThreadID() uint32 {
	t, _, _ := pGetCurrentThreadId.Call()
	return uint32(t)
}

// dib is a 32-bit top-down picture GDI can draw into, its pixels (BGRA) seen by Go.
type dib struct {
	dc, bmp, old uintptr
	pix          []byte
	w, h         int
}

func newDIB(w, h int) (*dib, bool) {
	screen, _, _ := pGetDC.Call(0)
	defer pReleaseDC.Call(0, screen)
	dc, _, _ := pCreateCompatibleDC.Call(screen)
	if dc == 0 {
		return nil, false
	}
	bi := bitmapInfo{Header: bitmapInfoHeader{Width: int32(w), Height: -int32(h), Planes: 1, BitCount: 32}}
	bi.Header.Size = uint32(unsafe.Sizeof(bi.Header))
	var bits unsafe.Pointer
	bmp, _, _ := pCreateDIBSection.Call(dc, uintptr(unsafe.Pointer(&bi)), 0, uintptr(unsafe.Pointer(&bits)), 0, 0)
	if bmp == 0 || bits == nil {
		pDeleteDC.Call(dc)
		return nil, false
	}
	old, _, _ := pSelectObject.Call(dc, bmp)
	return &dib{dc: dc, bmp: bmp, old: old, pix: unsafe.Slice((*byte)(bits), w*h*4), w: w, h: h}, true
}

func (d *dib) free() {
	if d == nil {
		return
	}
	pSelectObject.Call(d.dc, d.old)
	pDeleteObject.Call(d.bmp)
	pDeleteDC.Call(d.dc)
}

// putLayered shows the premultiplied picture d as the content of the layered window hw at x, y.
func putLayered(hw uintptr, d *dib, x, y int) bool {
	screen, _, _ := pGetDC.Call(0)
	defer pReleaseDC.Call(0, screen)
	pt := struct{ X, Y int32 }{int32(x), int32(y)}
	sz := struct{ CX, CY int32 }{int32(d.w), int32(d.h)}
	src := struct{ X, Y int32 }{}
	blend := [4]byte{0, 0, 255, 1} // AC_SRC_OVER, 0, opaque, AC_SRC_ALPHA
	r, _, _ := pUpdateLayeredWindow.Call(hw, screen, uintptr(unsafe.Pointer(&pt)), uintptr(unsafe.Pointer(&sz)), d.dc,
		uintptr(unsafe.Pointer(&src)), 0, uintptr(unsafe.Pointer(&blend)), ulwAlpha)
	return r != 0
}

// frenchWindows: the display language of Windows is French.
func frenchWindows() bool {
	l, _, _ := pGetUserDefaultUILanguage.Call()
	return l&0x3ff == 0x0c // LANG_FRENCH
}

var winFR = sync.OnceValue(frenchWindows)

// trw picks the French text when Windows is in French.
func trw(en, fr string) string {
	if winFR() {
		return fr
	}
	return en
}

// systemScale is the DPI scale of the main screen (1 = 96 dpi).
func systemScale() float64 {
	if pGetDpiForSystem.Find() == nil {
		if d, _, _ := pGetDpiForSystem.Call(); d > 0 {
			return float64(d) / 96
		}
	}
	return 1
}
