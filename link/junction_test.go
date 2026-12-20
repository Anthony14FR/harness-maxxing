package main

import (
	"encoding/binary"
	"testing"
	"unicode/utf16"
)

func TestJunctionData(t *testing.T) {
	b, err := junctionData(`C:\Users\me\AppData\Roaming\HarnessLink\modules\montage\1.0.0\`)
	if err != nil {
		t.Fatal(err)
	}
	if binary.LittleEndian.Uint32(b) != reparseTagMountPoint || int(binary.LittleEndian.Uint16(b[4:]))+8 != len(b) {
		t.Fatal("header")
	}
	subLen, prnOff, prnLen := binary.LittleEndian.Uint16(b[10:]), binary.LittleEndian.Uint16(b[12:]), binary.LittleEndian.Uint16(b[14:])
	read := func(off, n uint16) string {
		u := make([]uint16, n/2)
		for i := range u {
			u[i] = binary.LittleEndian.Uint16(b[16+int(off)+2*i:])
		}
		return string(utf16.Decode(u))
	}
	if s := read(0, subLen); s != `\??\C:\Users\me\AppData\Roaming\HarnessLink\modules\montage\1.0.0` {
		t.Fatalf("substitute %q", s)
	}
	if s := read(prnOff, prnLen); s != `C:\Users\me\AppData\Roaming\HarnessLink\modules\montage\1.0.0` {
		t.Fatalf("print %q", s)
	}
	if _, err := junctionData(`relative\path`); err == nil {
		t.Fatal("relative accepted")
	}
}
