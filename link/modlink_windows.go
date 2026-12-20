//go:build windows

package main

import (
	"errors"
	"os"
	"path/filepath"

	"golang.org/x/sys/windows"
)

// makeSymlink makes the link of a module step: a symbolic link when Windows allows it (Developer Mode, or Harness
// Link run as administrator); else a junction for a folder and a hard link (else a copy) for a file, which need no
// right. A relative target is relative to the link's folder, as for a symbolic link.
func makeSymlink(to, link string) error {
	err := os.Symlink(to, link)
	if err == nil {
		return nil
	}
	abs := to
	if !filepath.IsAbs(abs) {
		abs = filepath.Join(filepath.Dir(link), to)
	}
	st, serr := os.Stat(abs)
	if serr != nil {
		return err // nothing to point at yet: the symbolic link's own error says why
	}
	if st.IsDir() {
		return makeJunction(abs, link)
	}
	if os.Link(abs, link) == nil {
		return nil
	}
	return copyFile(abs, link)
}

// isModLink: a link made by makeSymlink (symbolic link or junction; a hard link or a copy is a plain file).
func isModLink(path string, st os.FileInfo) bool {
	if st.Mode()&os.ModeSymlink != 0 {
		return true
	}
	if st.Mode()&os.ModeIrregular != 0 { // a junction
		_, err := os.Readlink(path)
		return err == nil
	}
	return false
}

func makeJunction(target, link string) error {
	data, err := junctionData(filepath.Clean(target))
	if err != nil {
		return err
	}
	if err := os.Mkdir(link, 0o755); err != nil {
		return err
	}
	p, err := windows.UTF16PtrFromString(link)
	if err != nil {
		os.Remove(link)
		return err
	}
	h, err := windows.CreateFile(p, windows.GENERIC_WRITE, 0, nil, windows.OPEN_EXISTING,
		windows.FILE_FLAG_BACKUP_SEMANTICS|windows.FILE_FLAG_OPEN_REPARSE_POINT, 0)
	if err != nil {
		os.Remove(link)
		return err
	}
	var n uint32
	err = windows.DeviceIoControl(h, windows.FSCTL_SET_REPARSE_POINT, &data[0], uint32(len(data)), nil, 0, &n, nil)
	windows.CloseHandle(h)
	if err != nil {
		os.Remove(link)
		return errors.Join(errors.New("cannot make a junction"), err)
	}
	return nil
}
