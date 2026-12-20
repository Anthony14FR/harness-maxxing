package main

// Links of the modules on Windows (modlink_windows.go): without Developer Mode or administrator rights Windows refuses
// symbolic links, so a link to a folder is made as a junction (no right needed), and a link to a file as a hard link
// (else a copy). junctionData builds the reparse data of a junction; pure, tested on every platform.

import (
	"encoding/binary"
	"errors"
	"strings"
	"unicode/utf16"
)

const reparseTagMountPoint = 0xA0000003

// junctionData is the REPARSE_DATA_BUFFER of a junction to the absolute folder target (C:\...).
func junctionData(target string) ([]byte, error) {
	target = strings.TrimSuffix(target, `\`)
	if len(target) < 3 || target[1] != ':' || target[2] != '\\' {
		return nil, errors.New("a junction needs an absolute path with a drive letter")
	}
	sub := utf16.Encode([]rune(`\??\` + target))
	prn := utf16.Encode([]rune(target))
	path := make([]byte, 0, (len(sub)+len(prn)+2)*2)
	for _, u := range append(append(sub, 0), append(prn, 0)...) {
		path = binary.LittleEndian.AppendUint16(path, u)
	}
	if 8+len(path) > 0xffff-8 {
		return nil, errors.New("path too long for a junction")
	}
	b := make([]byte, 0, 16+len(path))
	b = binary.LittleEndian.AppendUint32(b, reparseTagMountPoint)
	b = binary.LittleEndian.AppendUint16(b, uint16(8+len(path)))  // ReparseDataLength
	b = binary.LittleEndian.AppendUint16(b, 0)                    // Reserved
	b = binary.LittleEndian.AppendUint16(b, 0)                    // SubstituteNameOffset
	b = binary.LittleEndian.AppendUint16(b, uint16(len(sub)*2))   // SubstituteNameLength
	b = binary.LittleEndian.AppendUint16(b, uint16(len(sub)*2+2)) // PrintNameOffset
	b = binary.LittleEndian.AppendUint16(b, uint16(len(prn)*2))   // PrintNameLength
	return append(b, path...), nil
}
