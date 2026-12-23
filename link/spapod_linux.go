//go:build linux

package main

// SPA POD, the binary values of the PipeWire protocol (pipewire_linux.go): every value is a size and a type (two
// 32-bit words), then its body padded to 8 bytes. Only what a screen capture needs. Native byte order: Harness Link is
// built for little-endian machines only.

import (
	"encoding/binary"
	"errors"
)

const (
	podNone      = 1
	podBool      = 2
	podID        = 3
	podInt       = 4
	podLong      = 5
	podString    = 8
	podRectangle = 10
	podFraction  = 11
	podStruct    = 14
	podObject    = 15
	podFd        = 18
	podChoice    = 19

	choiceNone  = 0
	choiceRange = 1
	choiceEnum  = 3
	choiceFlags = 4
)

var le = binary.LittleEndian

func podRaw(typ uint32, body []byte) []byte {
	out := make([]byte, 8, 8+(len(body)+7)&^7)
	le.PutUint32(out, uint32(len(body)))
	le.PutUint32(out[4:], typ)
	out = append(out, body...)
	for len(out)%8 != 0 {
		out = append(out, 0)
	}
	return out
}

func words(v ...uint32) []byte {
	out := make([]byte, 4*len(v))
	for i, x := range v {
		le.PutUint32(out[4*i:], x)
	}
	return out
}

func pInt(v int32) []byte      { return podRaw(podInt, words(uint32(v))) }
func pID(v uint32) []byte      { return podRaw(podID, words(v)) }
func pLong(v uint64) []byte    { return podRaw(podLong, le.AppendUint64(nil, v)) }
func pString(s string) []byte  { return podRaw(podString, append([]byte(s), 0)) }
func pRect(w, h uint32) []byte { return podRaw(podRectangle, words(w, h)) }
func pFrac(n, d uint32) []byte { return podRaw(podFraction, words(n, d)) }
func pNone() []byte            { return podRaw(podNone, nil) }

func pBool(v bool) []byte {
	if v {
		return podRaw(podBool, words(1))
	}
	return podRaw(podBool, words(0))
}

func pStruct(fields ...[]byte) []byte {
	var body []byte
	for _, f := range fields {
		body = append(body, f...)
	}
	return podRaw(podStruct, body)
}

// pChoice: the values are complete PODs of one type; the choice holds that type once, then the bare bodies.
func pChoice(kind uint32, vals ...[]byte) []byte {
	size := le.Uint32(vals[0])
	body := append(words(kind, 0), vals[0][:8]...)
	for _, v := range vals {
		body = append(body, v[8:8+size]...)
	}
	return podRaw(podChoice, body)
}

type podProp struct {
	key uint32
	val []byte
}

func pObject(typ, id uint32, props ...podProp) []byte {
	body := words(typ, id)
	for _, p := range props {
		body = append(body, words(p.key, 0)...)
		body = append(body, p.val...)
	}
	return podRaw(podObject, body)
}

// pDict is a dictionary as the protocol writes it: a struct of the count, then key, value, key, value.
func pDict(kv ...string) []byte {
	f := [][]byte{pInt(int32(len(kv) / 2))}
	for _, s := range kv {
		f = append(f, pString(s))
	}
	return pStruct(f...)
}

// ---- reading ----

var errPod = errors.New("bad PipeWire message")

// pod is one value: its type and its body (without padding).
type pod struct {
	typ  uint32
	body []byte
}

// podNext reads the first value of b and returns what follows it.
func podNext(b []byte) (pod, []byte, error) {
	if len(b) < 8 {
		return pod{}, nil, errPod
	}
	n, t := uint64(le.Uint32(b)), le.Uint32(b[4:])
	if n > uint64(len(b)-8) {
		return pod{}, nil, errPod
	}
	p := pod{t, b[8 : 8+n]}
	return p, b[min(uint64(len(b)), 8+(n+7)&^7):], nil
}

// podFields is the values of a struct body, read one after the other; the first mistake makes every later read fail.
type podFields struct {
	b   []byte
	err error
}

// structFields opens a message: one struct.
func structFields(msg []byte) *podFields {
	p, _, err := podNext(msg)
	if err == nil && p.typ != podStruct {
		err = errPod
	}
	return &podFields{b: p.body, err: err}
}

func (f *podFields) next() pod {
	if f.err != nil {
		return pod{}
	}
	p, rest, err := podNext(f.b)
	f.b, f.err = rest, err
	return p
}

// num reads an int, an id, a bool or a file descriptor index as a 32-bit value.
func (f *podFields) num() uint32 {
	p := f.next()
	if f.err != nil {
		return 0
	}
	switch p.typ {
	case podInt, podID, podBool, podFd, podLong:
		if len(p.body) >= 4 {
			return le.Uint32(p.body)
		}
	}
	f.err = errPod
	return 0
}

func (f *podFields) str() string {
	p := f.next()
	if p.typ != podString || len(p.body) == 0 {
		return ""
	}
	return string(p.body[:len(p.body)-1])
}

// value is the plain value of a property: a choice (even of a fixed value) gives its default, the first one.
func (p pod) value() pod {
	if p.typ != podChoice || len(p.body) < 16 {
		return p
	}
	n := uint64(le.Uint32(p.body[8:]))
	if n > uint64(len(p.body)-16) {
		return pod{}
	}
	return pod{le.Uint32(p.body[12:]), p.body[16 : 16+n]}
}

func (p pod) u32(i int) uint32 {
	if len(p.body) < 4*i+4 {
		return 0
	}
	return le.Uint32(p.body[4*i:])
}

// props reads an object: its properties by key (nil when p is not an object).
func (p pod) props() map[uint32]pod {
	if p.typ != podObject || len(p.body) < 8 {
		return nil
	}
	out := map[uint32]pod{}
	for b := p.body[8:]; len(b) >= 16; {
		key := le.Uint32(b)
		v, rest, err := podNext(b[8:])
		if err != nil {
			return nil
		}
		out[key], b = v, rest
	}
	return out
}
