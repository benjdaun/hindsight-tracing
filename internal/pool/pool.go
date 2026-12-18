// Package pool is the sidecar half of docs/abi.md. A single goroutine
// drains records and releases their slots. Payload ownership may be handed
// to a reporter until it acknowledges completion.
package pool

import (
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"sync/atomic"
	"syscall"
	"unsafe"
)

const (
	Raw byte = iota + 1
	OTLP
	Breadcrumb
	Trigger
	Packed
	Span
)
const (
	header     = 4096
	descriptor = 64
	freeR      = 64
	freeW      = 128
	doneR      = 192
	doneW      = 256
	drops      = 320
)

type ID [16]byte
type Identity [32]byte

type Pool struct {
	buf                             []byte
	slots, width, descriptors, data int
	held                            []bool
}
type Part struct{ Index, Size uint32 }
type Record struct {
	Trace ID
	Kind  byte
	Extra [32]byte
	First Part
	More  []Part
}

func (r Record) Count() int {
	if r.First.Size == 0 {
		return 0
	}
	return 1 + len(r.More)
}

var le = binary.LittleEndian

// Create installs a new inode atomically so an old client can never
// write into a restarted agent's pool.
func Create(path string, slots, width int, id Identity) (*Pool, error) {
	if slots < 2 || slots > 1<<24 || width < 128 || width > 1<<24 || slots%2 != 0 || int64(slots)*(132+int64(width)) > 1<<36 {
		return nil, errors.New("invalid pool geometry")
	}
	p := &Pool{slots: slots, width: width, descriptors: header + slots*4, held: make([]bool, slots)}
	p.data = p.descriptors + slots*2*descriptor
	f, err := os.OpenFile(path+".new", os.O_RDWR|os.O_CREATE|os.O_TRUNC, 0660)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	size := p.data + slots*width
	if err = f.Truncate(int64(size)); err != nil {
		return nil, err
	}
	p.buf, err = syscall.Mmap(int(f.Fd()), 0, size, syscall.PROT_READ|syscall.PROT_WRITE, syscall.MAP_SHARED)
	if err != nil {
		return nil, err
	}
	copy(p.buf, "HIND0001")
	le.PutUint32(p.buf[8:], uint32(slots))
	le.PutUint32(p.buf[12:], uint32(width))
	copy(p.buf[16:], id[:])
	for i := range slots {
		le.PutUint32(p.buf[header+i*4:], uint32(i))
	}
	p.store(freeW, uint64(slots))
	if err = os.Rename(path+".new", path); err != nil {
		p.Close()
		return nil, err
	}
	return p, nil
}

func (p *Pool) Close() error        { return syscall.Munmap(p.buf) }
func (p *Pool) Capacity() int       { return p.slots }
func (p *Pool) Width() int          { return p.width }
func (p *Pool) Available() int      { return int(p.load(freeW) - p.load(freeR)) }
func (p *Pool) Drops() uint64       { return p.load(drops) }
func (p *Pool) load(off int) uint64 { return atomic.LoadUint64((*uint64)(unsafe.Pointer(&p.buf[off]))) }
func (p *Pool) store(off int, v uint64) {
	atomic.StoreUint64((*uint64)(unsafe.Pointer(&p.buf[off])), v)
}

// Next claims one record. Malformed metadata implies a broken producer.
// Stop using this generation instead of exposing arbitrary memory.
func (p *Pool) Next() (Record, bool, error) {
	r, w := p.load(doneR), p.load(doneW)
	var out Record
	if w == r {
		return out, false, nil
	}
	for i := uint64(0); i < w-r && i < uint64(p.slots); i++ {
		off := p.descriptors + int((r+i)%uint64(2*p.slots))*descriptor
		d := p.buf[off : off+descriptor]
		id := ID(d[:16])
		part := Part{Index: le.Uint32(d[24:]), Size: le.Uint32(d[20:])}
		if (d[17]&1 == 1) != (i == 0) || int(part.Index) >= p.slots || int(part.Size) > p.width ||
			(part.Size == 0 && d[17] != 3) || (i > 0 && (id != out.Trace || d[16] != out.Kind)) ||
			(part.Size > 0 && p.held[part.Index]) {
			return out, false, fmt.Errorf("corrupt descriptor at %d", r+i)
		}
		if part.Size > 0 {
			p.held[part.Index] = true
		}
		if i == 0 {
			out = Record{Trace: id, Kind: d[16], First: part, Extra: [32]byte(d[32:])}
		} else {
			out.More = append(out.More, part)
		}
		if d[17]&2 != 0 {
			p.store(doneR, r+i+1)
			return out, true, nil
		}
	}
	return out, false, errors.New("unterminated record")
}
func (p *Pool) bytes(part Part) []byte {
	start := p.data + int(part.Index)*p.width
	return p.buf[start : start+int(part.Size)]
}

// Payload borrows a contiguous slot or assembles fragmented data lazily.
func (p *Pool) Payload(r Record) []byte {
	if len(r.More) == 0 {
		return p.bytes(r.First)
	}
	v := make([]byte, 0, (1+len(r.More))*p.width)
	v = append(v, p.bytes(r.First)...)
	for _, part := range r.More {
		v = append(v, p.bytes(part)...)
	}
	return v
}
func (p *Pool) Release(r Record) {
	if r.Count() == 0 {
		return
	}
	w := p.load(freeW)
	put := func(i uint32) {
		if !p.held[i] {
			panic("double release")
		}
		p.held[i] = false
		le.PutUint32(p.buf[header+int(w%uint64(p.slots))*4:], i)
		w++
	}
	put(r.First.Index)
	for _, part := range r.More {
		put(part.Index)
	}
	p.store(freeW, w)
}
