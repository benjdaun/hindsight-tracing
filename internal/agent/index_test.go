package agent

import (
	control "hindsight/control/v1"
	"hindsight/internal/pool"
	"testing"
	"time"
)

type fake struct{ n, released int }

func (f *fake) Capacity() int              { return f.n }
func (f *fake) Width() int                 { return 128 }
func (f *fake) Available() int             { return f.n }
func (f *fake) Drops() uint64              { return 0 }
func (f *fake) Payload(pool.Record) []byte { panic("unexpected data-plane read") }
func (f *fake) Release(r pool.Record)      { f.released += r.Count() }
func newTest(n int) *index {
	s, _ := newScheduler(0, map[string]Policy{"error": {Weight: 3, Local: 1}, "spam": {Weight: 1}})
	return newIndex(&fake{n: n}, NewLink(pool.Identity{}), s)
}
func data(i byte) pool.Record {
	return pool.Record{Trace: pool.ID{i}, Kind: pool.OTLP, First: pool.Part{Size: 8}}
}
func sel(i byte, reason string, others ...byte) *control.Selection {
	id := pool.ID{i}
	s := &control.Selection{TraceId: id[:], Reason: reason}
	for _, other := range others {
		o := pool.ID{other}
		s.Lateral = append(s.Lateral, o[:])
	}
	return s
}
func TestWholeTraceLRU(t *testing.T) {
	x := newTest(10)
	now := time.Now()
	for _, i := range []byte{1, 2, 1, 2, 3, 4, 5, 6, 7} {
		x.ingest(data(i), now)
	}
	if x.held != 7 || x.entries[pool.ID{1}] != nil || x.pool.(*fake).released != 2 {
		t.Fatal(x.held)
	}
}
func TestOverlappingGroupsAndLateEdges(t *testing.T) {
	x := newTest(32)
	now := time.Now()
	for i := byte(1); i < 4; i++ {
		x.ingest(data(i), now)
	}
	x.selectGroup(sel(1, "error", 2), false, now)
	x.selectGroup(sel(3, "spam", 2), true, now)
	first := x.batch(now)
	if len(first.Records) != 2 {
		t.Fatal(first)
	}
	second := x.batch(now)
	if len(second.Records) != 1 {
		t.Fatal(second)
	}
	x.complete(Result{Batch: first})
	x.complete(Result{Batch: second})
	x.ingest(data(1), now)
	late := x.batch(now)
	if len(late.Records) != 1 {
		t.Fatal("late data lost")
	}
	x.ingest(pool.Record{Trace: pool.ID{2}, Kind: pool.Breadcrumb, Extra: [32]byte{31: 4}}, now)
	if len(x.link.Out) != 4 {
		t.Fatal("late edge not announced for both groups")
	}
	x.sweep(now.Add(groupTTL), false)
	if len(x.entries) != 0 || x.held != 1 {
		t.Fatal("in-flight batch reused")
	}
	x.complete(Result{Batch: late})
	if x.held != 0 {
		t.Fatal(x.held)
	}
}
func TestAdmissionAndPriority(t *testing.T) {
	now := time.Now()
	x := newTest(100)
	x.selectGroup(sel(1, "error"), false, now)
	x.selectGroup(sel(2, "error"), false, now)
	x.selectGroup(sel(3, "error"), true, now)
	if x.stats.Rejected != 1 || x.stats.Remote != 1 {
		t.Fatal(x.stats)
	}
	x.ingest(data(1), now)
	for i := byte(4); i <= 93; i++ {
		x.selectGroup(sel(i, "spam"), true, now)
		x.ingest(data(i), now)
	}
	if x.stats.Abandoned != 1 || x.held != 90 {
		t.Fatal(x.stats, x.held)
	}
	b := x.batch(now)
	if b.Selection.Reason != "error" {
		t.Fatal("spam starved errors")
	}
	var priority uint64 = ^uint64(0)
	for range 89 {
		b = x.batch(now)
		p := x.groups[control.Key(b.Selection)].priority
		if priority < p {
			t.Fatal("priority inversion")
		}
		priority = p
	}
}
func TestWeightedAndRateLimited(t *testing.T) {
	x := newTest(200)
	now := time.Now()
	for i := byte(1); i <= 100; i++ {
		name := "spam"
		if i%2 == 0 {
			name = "error"
		}
		x.selectGroup(sel(i, name), true, now)
		x.ingest(data(i), now)
	}
	errorCount := 0
	for range 40 {
		if x.batch(now).Selection.Reason == "error" {
			errorCount++
		}
	}
	if errorCount != 30 {
		t.Fatal("weighted share", errorCount)
	}
	x.scheduler.global = bucket(1)
	if x.batch(now).Selection == nil || x.batch(now).Selection != nil || x.batch(now.Add(time.Second)).Selection == nil {
		t.Fatal("rate limit")
	}
}
