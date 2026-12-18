package coordinator

import (
	"encoding/hex"
	"testing"
	"time"

	control "hindsight/control/v1"
)

func TestCycleLateEdgeAndRetry(t *testing.T) {
	h := New(true)
	a, b, c, d := make([]byte, 32), make([]byte, 32), make([]byte, 32), make([]byte, 32)
	a[31], b[31], c[31], d[31] = 1, 2, 3, 4
	now := time.Now()
	sel := &control.Selection{TraceId: make([]byte, 16), Reason: "error", StartedUnixNano: now.UnixNano()}
	announce := func(src []byte, neighbors ...[]byte) {
		h.accept(string(src), &control.Frame{Selection: sel, Neighbors: neighbors}, now)
	}
	register := func(id []byte) chan *control.Selection {
		s := &session{make(chan *control.Selection, 10)}
		h.agents[string(id)] = s
		return s.send
	}
	qa, qb := register(a), register(b)
	announce(a, b, b)
	announce(b, a)
	announce(b, a, c)
	announce(a, b, d)
	if len(qa) != 0 || len(qb) != 1 {
		t.Fatal("cycle or repeated sends")
	}
	qc := register(c)
	h.sweep(now.Add(retryAfter))
	if len(qc) != 1 {
		t.Fatal("late join not retried")
	}
	announce(c, b)
	h.sweep(now.Add(retryWindow))
	g := h.groups[control.Key(sel)]
	if len(g.seen) != 3 || g.missed != 1 || len(g.pending) != 0 {
		t.Fatal(g)
	}
	if got := g.hops[string(c)]; got.From != hex.EncodeToString(b) || !got.Sent || got.Missed {
		t.Fatalf("retried breadcrumb: %+v", got)
	}
	if got := g.hops[string(d)]; got.From != hex.EncodeToString(a) || got.Sent || !got.Missed {
		t.Fatalf("expired breadcrumb: %+v", got)
	}
	h.sweep(now.Add(remember))
	if len(h.groups) != 0 {
		t.Fatal("expired group retained")
	}
}
