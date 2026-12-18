// Package pool transfers complete Unix stream records to a single owner
// of the agent's bounded slot storage. Reporters borrow immutable slots.
package pool

import (
	"bufio"
	"encoding/binary"
	"errors"
	"io"
	"net"
	"os"
	"sync"
	"sync/atomic"
)

const (
	Raw byte = iota + 1
	OTLP
	Breadcrumb
	Trigger
	Packed
	Span
)
const header = 53
const maxPayload = 65536

type ID [16]byte
type Identity [32]byte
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

type frame struct {
	record Record
	data   []byte
}

type Pool struct {
	slots, width int
	free         []uint32
	buf          []byte
	held         []bool
	drops        atomic.Uint64
	listener     net.Listener
	stop         chan struct{}
	incoming     chan *frame
	cache        sync.Pool
}

func Create(path string, slots, width int, id Identity) (*Pool, error) {
	if slots < 2 || slots > 1<<24 || width < 128 || width > 1<<24 || int64(slots)*int64(width) > 1<<36 {
		return nil, errors.New("invalid pool geometry")
	}
	socket := path + ".sock"
	if info, err := os.Lstat(socket); err == nil && info.Mode()&os.ModeSocket != 0 {
		if err = os.Remove(socket); err != nil {
			return nil, err
		}
	}
	listener, err := net.Listen("unix", socket)
	if err != nil {
		return nil, err
	}
	if err = os.WriteFile(path+".new", id[:], 0600); err == nil {
		err = os.Rename(path+".new", path+".id")
	}
	if err != nil {
		listener.Close()
		return nil, err
	}
	p := &Pool{slots: slots, width: width, free: make([]uint32, slots), held: make([]bool, slots), buf: make([]byte, slots*width), listener: listener, stop: make(chan struct{}), incoming: make(chan *frame, 256)}
	for i := range slots {
		p.free[i] = uint32(slots - i - 1)
	}
	p.cache.New = func() any { return &frame{data: make([]byte, 2048)} }
	go p.accept()
	return p, nil
}

func (p *Pool) accept() {
	active := make(chan struct{}, 64)
	for {
		c, err := p.listener.Accept()
		if err != nil {
			return
		}
		select {
		case active <- struct{}{}:
			go func() {
				defer func() { c.Close(); <-active }()
				done := make(chan struct{})
				go func() {
					select {
					case <-p.stop:
						c.Close()
					case <-done:
					}
				}()
				defer close(done)
				p.read(bufio.NewReaderSize(c, 8192))
			}()
		default:
			c.Close()
			p.drops.Add(1)
		}
	}
}
func (p *Pool) read(r io.Reader) {
	var h [header]byte
	for {
		if n, err := io.ReadFull(r, h[:]); err != nil {
			if n != 0 {
				p.drops.Add(1)
			}
			return
		}
		size := int(le.Uint32(h[:]))
		if size > maxPayload || h[20] < Raw || h[20] > Span {
			p.drops.Add(1)
			return
		}
		f := p.cache.Get().(*frame)
		f.record = Record{Trace: ID(h[4:20]), Kind: h[20], Extra: [32]byte(h[21:])}
		if cap(f.data) < size {
			f.data = make([]byte, size)
		}
		f.data = f.data[:size]
		if _, err := io.ReadFull(r, f.data); err != nil {
			p.drops.Add(1)
			p.cache.Put(f)
			return
		}
		select {
		case p.incoming <- f:
		case <-p.stop:
			return
		}
	}
}
func (p *Pool) Close() error   { close(p.stop); return p.listener.Close() }
func (p *Pool) Capacity() int  { return p.slots }
func (p *Pool) Available() int { return len(p.free) }
func (p *Pool) Width() int     { return p.width }
func (p *Pool) Drops() uint64  { return p.drops.Load() }

func (p *Pool) Next() (Record, bool, error) {
	select {
	case f := <-p.incoming:
		defer p.cache.Put(f)
		r, data := f.record, f.data
		if len(data) > len(p.free)*p.width {
			p.drops.Add(1)
			return Record{}, false, nil
		}
		for len(data) > 0 {
			last := len(p.free) - 1
			i := p.free[last]
			p.free = p.free[:last]
			p.held[i] = true
			n := min(len(data), p.width)
			part := Part{i, uint32(n)}
			copy(p.bytes(part), data[:n])
			data = data[n:]
			if r.First.Size == 0 {
				r.First = part
			} else {
				r.More = append(r.More, part)
			}
		}
		return r, true, nil
	default:
		return Record{}, false, nil
	}
}
func (p *Pool) bytes(part Part) []byte {
	start := int(part.Index) * p.width
	return p.buf[start : start+int(part.Size)]
}
func (p *Pool) Payload(r Record) []byte {
	if len(r.More) == 0 {
		return p.bytes(r.First)
	}
	v := make([]byte, 0, r.Count()*p.width)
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
	put := func(i uint32) {
		if !p.held[i] {
			panic("double release")
		}
		p.held[i] = false
		p.free = append(p.free, i)
	}
	put(r.First.Index)
	for _, part := range r.More {
		put(part.Index)
	}
}
