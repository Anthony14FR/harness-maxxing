//go:build linux

package main

import (
	"context"
	"errors"
	"testing"

	"github.com/godbus/dbus/v5"
)

func TestAtExtents(t *testing.T) {
	// GetExtents answers one (iiii) structure: a single value in the body, never four
	r, ok := atExtents(&dbus.Call{Body: []any{[]any{int32(10), int32(20), int32(300), int32(40)}}})
	if !ok || r != (treeRect{10, 20, 300, 40}) {
		t.Fatalf("extents: %v %v", r, ok)
	}
	for _, c := range []*dbus.Call{
		nil,
		{Err: errors.New("gone")},
		{Body: []any{int32(10), int32(20), int32(300), int32(40)}},             // four values: not this interface's answer
		{Body: []any{[]any{int32(10), int32(20), int32(0), int32(40)}}},        // empty
		{Body: []any{[]any{int32(-2147483648), int32(0), int32(5), int32(5)}}}, // far off: hidden
	} {
		if _, ok := atExtents(c); ok {
			t.Errorf("no frame expected: %+v", c)
		}
	}
}

func TestAtActOutcome(t *testing.T) {
	if atActOutcome(nil, true) != atActDone || atActOutcome(nil, false) != atActNone {
		t.Fatal("answered")
	}
	refused := dbus.Error{Name: "org.freedesktop.DBus.Error.UnknownMethod"}
	if atActOutcome(refused, false) != atActNone || atActOutcome(&refused, false) != atActNone {
		t.Fatal("an error answered by the app: not done, a click may do it")
	}
	// no answer: the app may have pressed it, never pressed a second time
	if atActOutcome(context.DeadlineExceeded, false) != atActUnsure || atActOutcome(errors.New("connection closed"), false) != atActUnsure {
		t.Fatal("no answer must be unsure")
	}
}

// fakeField is an editable field for atReplace.
type fakeField struct {
	text                 []rune
	noSet, noDel, noCnt  bool
	delLies              bool
	inserted             string
	insertBytes, inserts int
}

func (f *fakeField) ops() atEditOps {
	return atEditOps{
		setContents: func(s string) (bool, error) {
			if f.noSet {
				return false, nil
			}
			f.text = []rune(s)
			return true, nil
		},
		count: func() (int32, error) {
			if f.noCnt {
				return 0, errors.New("no Text interface")
			}
			return int32(len(f.text)), nil
		},
		del: func(a, b int32) (bool, error) {
			if f.noDel {
				return false, nil
			}
			if !f.delLies {
				f.text = append(f.text[:a], f.text[b:]...)
			}
			return true, nil
		},
		insert: func(pos int32, s string) (bool, error) {
			f.inserts++
			f.inserted = s
			f.text = append(append(append([]rune{}, f.text[:pos]...), []rune(s)...), f.text[pos:]...)
			return true, nil
		},
	}
}

func TestAtReplace(t *testing.T) {
	f := &fakeField{text: []rune("old")}
	if !atReplace(f.ops(), "new") || string(f.text) != "new" || f.inserts != 0 {
		t.Fatalf("SetTextContents: %q", string(f.text))
	}
	f = &fakeField{text: []rune("old"), noSet: true}
	if !atReplace(f.ops(), "nouvé") || string(f.text) != "nouvé" {
		t.Fatalf("delete then insert: %q", string(f.text))
	}
	// the deletion refused, not done, or the count unknown: never "newold", and reported
	for _, f := range []*fakeField{
		{text: []rune("old"), noSet: true, noDel: true},
		{text: []rune("old"), noSet: true, delLies: true},
		{text: []rune("old"), noSet: true, noCnt: true},
	} {
		if atReplace(f.ops(), "new") || f.inserts != 0 || string(f.text) != "old" {
			t.Fatalf("must fail without inserting: %+v %q", f, string(f.text))
		}
	}
	f = &fakeField{text: []rune("old"), noSet: true}
	if !atReplace(f.ops(), "") || len(f.text) != 0 || f.inserts != 0 {
		t.Fatal("emptied")
	}
	if atInsertLen("café €") != 9 {
		t.Fatal("InsertText's length is in bytes")
	}
}
