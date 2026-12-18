package agent

import (
	"bytes"
	"container/list"
	"crypto/sha256"
	"encoding/binary"
	"time"

	control "hindsight/control/v1"
	"hindsight/internal/pool"
)

const (
	groupTTL     = 30 * time.Second
	maxGroups    = 4096
	maxNeighbors = 256
)

type entry struct {
	id        pool.ID
	records   []pool.Record
	neighbors []pool.Identity
	groups    map[*group]struct{}
	lru       *list.Element
	last      time.Time
}
type group struct {
	sel           *control.Selection
	key           [32]byte
	ids           []pool.ID
	priority      uint64
	expires       time.Time
	queued, dirty bool
}
type Batch struct {
	Selection *control.Selection
	Records   []pool.Record
}
type Result struct {
	Batch Batch
	Err   error
}
type Stats struct {
	Records, Bytes, Raw, Breadcrumbs, Evicted, Admitted, Rejected, Remote, Abandoned, Exported, Failed, Dropped uint64
	Active, Slots, Used, ReadyGroups                                                                            int
	OldestSeconds, LastEvictionSeconds                                                                          float64
	Connected                                                                                                   bool
}

type storage interface {
	Capacity() int
	Width() int
	Available() int
	Drops() uint64
	Payload(pool.Record) []byte
	Release(pool.Record)
}
type index struct {
	pool      storage
	link      *Link
	entries   map[pool.ID]*entry
	groups    map[[32]byte]*group
	lru       list.List
	scheduler *scheduler
	held      int
	stats     Stats
}

func newIndex(p storage, l *Link, s *scheduler) *index {
	return &index{pool: p, link: l, entries: map[pool.ID]*entry{}, groups: map[[32]byte]*group{}, scheduler: s}
}
func (x *index) get(id pool.ID, now time.Time) *entry {
	e := x.entries[id]
	if e == nil {
		e = &entry{id: id}
		x.entries[id] = e
		e.lru = x.lru.PushFront(e)
	} else if e.lru != nil {
		x.lru.MoveToFront(e.lru)
	}
	e.last = now
	return e
}
func (x *index) release(r pool.Record) {
	x.held -= r.Count()
	x.pool.Release(r)
}
func (x *index) forget(e *entry) {
	for _, r := range e.records {
		x.release(r)
	}
	delete(x.entries, e.id)
	if e.lru != nil {
		x.lru.Remove(e.lru)
	}
}

func (x *index) ingest(r pool.Record, now time.Time) {
	switch r.Kind {
	case pool.Trigger:
		data := x.pool.Payload(r)
		if len(data)%16 == 0 && len(data) <= 1600 {
			sel := &control.Selection{TraceId: r.Trace[:], Reason: string(bytes.TrimRight(r.Extra[:], "\x00")), StartedUnixNano: now.UnixNano()}
			for len(data) > 0 {
				sel.Lateral = append(sel.Lateral, bytes.Clone(data[:16]))
				data = data[16:]
			}
			if control.Valid(sel) {
				x.selectGroup(sel, false, now)
			}
		}
		x.pool.Release(r)
	case pool.Breadcrumb:
		x.pool.Release(r)
		id := pool.Identity(r.Extra)
		if id == x.link.ID || !bytes.Equal(id[:16], x.link.ID[:16]) {
			return
		}
		e := x.get(r.Trace, now)
		for _, prev := range e.neighbors {
			if prev == id {
				return
			}
		}
		if len(e.neighbors) >= maxNeighbors {
			return
		}
		e.neighbors = append(e.neighbors, id)
		x.stats.Breadcrumbs++
		for g := range e.groups {
			x.announce(g)
		}
	case pool.Raw, pool.OTLP, pool.Packed, pool.Span:
		e := x.get(r.Trace, now)
		e.records = append(e.records, r)
		x.held += r.Count()
		x.stats.Records++
		if r.Kind == pool.Raw || r.Kind == pool.Packed {
			x.stats.Raw++
		}
		x.stats.Bytes += uint64(r.First.Size)
		for _, p := range r.More {
			x.stats.Bytes += uint64(p.Size)
		}
		for g := range e.groups {
			x.scheduler.enqueue(g)
		}
	default:
		x.pool.Release(r)
	}
	x.pressure(now)
}

func (x *index) selectGroup(sel *control.Selection, remote bool, now time.Time) {
	key := control.Key(sel)
	if g := x.groups[key]; g != nil {
		if remote {
			x.announce(g)
		}
		return
	}
	if len(x.groups) >= maxGroups || (!remote && !x.scheduler.lane(sel.Reason).admit.AllowN(now, 1)) {
		x.stats.Rejected++
		return
	}
	if remote {
		x.stats.Remote++
	} else {
		x.stats.Admitted++
	}
	h := sha256.Sum256(sel.TraceId)
	g := &group{sel: sel, key: key, priority: binary.BigEndian.Uint64(h[:]), expires: now.Add(groupTTL)}
	g.ids = append(g.ids, pool.ID(sel.TraceId))
	for _, id := range sel.Lateral {
		g.ids = append(g.ids, pool.ID(id))
	}
	x.groups[key] = g
	for _, id := range g.ids {
		e := x.get(id, now)
		if e.lru != nil {
			x.lru.Remove(e.lru)
			e.lru = nil
		}
		if e.groups == nil {
			e.groups = make(map[*group]struct{})
		}
		e.groups[g] = struct{}{}
		if len(e.records) > 0 {
			x.scheduler.enqueue(g)
		}
	}
	x.announce(g)
}

func (x *index) announce(g *group) {
	f := &control.Frame{Selection: g.sel}
	seen := map[pool.Identity]bool{}
	for _, id := range g.ids {
		for _, addr := range x.entries[id].neighbors {
			if !seen[addr] && len(f.Neighbors) < maxNeighbors {
				f.Neighbors = append(f.Neighbors, addr[:])
				seen[addr] = true
			}
		}
	}
	select {
	case x.link.Out <- f:
		g.dirty = false
	default:
		g.dirty = true
	}
}

func (x *index) removeGroup(g *group) {
	x.scheduler.remove(g)
	delete(x.groups, g.key)
	for _, id := range g.ids {
		e := x.entries[id]
		if e == nil {
			continue
		}
		delete(e.groups, g)
		if len(e.groups) == 0 {
			x.forget(e)
		}
	}
}
func (x *index) pressure(now time.Time) {
	n := x.pool.Capacity()
	for x.held > n*8/10 || x.lru.Len() > n*2 {
		oldest := x.lru.Back()
		if oldest == nil {
			break
		}
		e := oldest.Value.(*entry)
		if len(e.records) > 0 {
			x.stats.Evicted++
			x.stats.LastEvictionSeconds = now.Sub(e.last).Seconds()
		}
		x.forget(e)
	}
	for x.held > n*9/10 {
		g := x.scheduler.victim()
		if g == nil {
			break
		}
		x.removeGroup(g)
		x.stats.Abandoned++
	}
}
func (x *index) sweep(now time.Time, replay bool) {
	for _, g := range x.groups {
		if !now.Before(g.expires) {
			if g.queued {
				x.stats.Abandoned++
			}
			x.removeGroup(g)
		} else if replay || g.dirty {
			x.announce(g)
		}
	}
}
func (x *index) batch(now time.Time) Batch {
	for {
		g := x.scheduler.next(now)
		if g == nil {
			return Batch{}
		}
		b := Batch{Selection: g.sel}
		for _, id := range g.ids {
			e := x.entries[id]
			b.Records = append(b.Records, e.records...)
			e.records = nil
		}
		if len(b.Records) > 0 {
			return b
		}
	}
}
func (x *index) complete(result Result) {
	for _, r := range result.Batch.Records {
		x.release(r)
	}
	if result.Err != nil {
		x.stats.Failed++
	} else {
		x.stats.Exported += uint64(len(result.Batch.Records))
	}
}
func (x *index) snapshot(now time.Time) Stats {
	s := x.stats
	s.Active = len(x.entries)
	s.Slots = x.pool.Capacity()
	s.Used = s.Slots - x.pool.Available()
	s.ReadyGroups = x.scheduler.size
	s.Dropped = x.pool.Drops()
	s.Connected = x.link.Ready.Load()
	if oldest := x.lru.Back(); oldest != nil {
		s.OldestSeconds = now.Sub(oldest.Value.(*entry).last).Seconds()
	}
	return s
}
