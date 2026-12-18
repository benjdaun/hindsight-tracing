// Package coordinator discovers a graph from triggered breadcrumbs.
// Connection and traversal updates are serialized under mu. Network sends
// only happen outside mu. No trace payloads pass through this package.
package coordinator

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promauto"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	control "hindsight/control/v1"
)

const (
	MaxGroups   = 8192
	MaxAgents   = 256
	retryAfter  = 100 * time.Millisecond
	retryWindow = 3 * time.Second
	remember    = 30 * time.Second
)

var (
	routes      = promauto.NewCounter(prometheus.CounterOpts{Name: "hindsight_breadcrumb_routes_total", Help: "New destinations discovered via breadcrumbs."})
	dispatched  = promauto.NewCounter(prometheus.CounterOpts{Name: "hindsight_dispatches_total", Help: "Selections queued on agent streams including retries."})
	reports     = promauto.NewCounter(prometheus.CounterOpts{Name: "hindsight_agent_reports_total", Help: "Agent announcements including late breadcrumbs."})
	connections = promauto.NewGauge(prometheus.GaugeOpts{Name: "hindsight_agents_connected", Help: "Live agent streams."})
	traversals  = promauto.NewCounter(prometheus.CounterOpts{Name: "hindsight_traversals_total", Help: "Distinct triggered groups."})
	abandoned   = promauto.NewCounter(prometheus.CounterOpts{Name: "hindsight_unreachable_total", Help: "Destinations not acknowledged before deadline."})
	overflow    = promauto.NewCounter(prometheus.CounterOpts{Name: "hindsight_control_overflow_total", Help: "Graph limit exceeded."})
	latency     = promauto.NewHistogram(prometheus.HistogramOpts{Name: "hindsight_protection_seconds", Help: "Local admission to each remote acknowledgement.", Buckets: []float64{.001, .002, .005, .01, .025, .05, .1, .2, .5, 1, 3}})
)

type session struct{ send chan *control.Selection }
type delivery struct{ next, deadline time.Time }
type group struct {
	sel     *control.Selection
	expires time.Time
	seen    map[string]bool
	pending map[string]delivery
	last    time.Duration
	missed  int
	hops    map[string]hop
}
type hop struct {
	From   string `json:"from"`
	To     string `json:"to"`
	Sent   bool   `json:"sent"`
	Missed bool   `json:"missed"`
}
type Hub struct {
	control.UnimplementedControlServer
	mu          sync.Mutex
	agents      map[string]*session
	groups      map[[32]byte]*group
	observeHops bool
}

func New(observeHops bool) *Hub {
	return &Hub{agents: make(map[string]*session), groups: make(map[[32]byte]*group), observeHops: observeHops}
}

func (h *Hub) Connect(stream control.Control_ConnectServer) error {
	hello, err := stream.Recv()
	if err != nil {
		return err
	}
	if len(hello.Agent) != 32 || hello.Selection != nil {
		return status.Error(codes.InvalidArgument, "expected hello")
	}
	id := string(hello.Agent)
	s := &session{send: make(chan *control.Selection, 256)}
	h.mu.Lock()
	if h.agents[id] != nil {
		h.mu.Unlock()
		return status.Error(codes.AlreadyExists, "duplicate agent")
	}
	h.agents[id] = s
	connections.Inc()
	h.mu.Unlock()
	defer func() { h.mu.Lock(); delete(h.agents, id); connections.Dec(); h.mu.Unlock() }()
	// Empty selection acknowledges registration, separate from collection.
	if err = stream.Send(&control.Selection{}); err != nil {
		return err
	}
	done := make(chan error, 1)
	go func() {
		for {
			f, err := stream.Recv()
			if err != nil {
				done <- err
				return
			}
			if !control.Valid(f.Selection) || len(f.Neighbors) > MaxAgents {
				done <- status.Error(codes.InvalidArgument, "invalid selection")
				return
			}
			h.accept(id, f, time.Now())
		}
	}()
	for {
		select {
		case <-stream.Context().Done():
			return stream.Context().Err()
		case err := <-done:
			return err
		case sel := <-s.send:
			if err = stream.Send(sel); err != nil {
				return err
			}
		}
	}
}
func (h *Hub) accept(id string, f *control.Frame, now time.Time) {
	h.mu.Lock()
	defer h.mu.Unlock()
	reports.Inc()
	key := control.Key(f.Selection)
	g := h.groups[key]
	if g == nil {
		if len(h.groups) >= MaxGroups {
			overflow.Inc()
			return
		}
		g = &group{sel: f.Selection, expires: now.Add(remember), seen: map[string]bool{}, pending: map[string]delivery{}}
		if h.observeHops {
			g.hops = make(map[string]hop)
		}
		h.groups[key] = g
		traversals.Inc()
	}
	if !g.seen[id] {
		if len(g.seen) >= MaxAgents {
			overflow.Inc()
			return
		}
		if _, requested := g.pending[id]; requested {
			delete(g.pending, id)
			latency.Observe(float64(now.UnixNano()-g.sel.StartedUnixNano) / 1e9)
		}
		g.seen[id] = true
		g.last = time.Duration(now.UnixNano() - g.sel.StartedUnixNano)
	}
	for _, neighbor := range f.Neighbors {
		dest := string(neighbor)
		if len(dest) != 32 || dest[:16] != id[:16] || g.seen[dest] {
			continue
		}
		if _, ok := g.pending[dest]; ok {
			continue
		}
		if len(g.seen)+len(g.pending) >= MaxAgents {
			overflow.Inc()
			break
		}
		if g.hops != nil && len(g.hops) < MaxAgents {
			g.hops[dest] = hop{From: hex.EncodeToString([]byte(id)), To: hex.EncodeToString(neighbor)}
		}
		routes.Inc()
		h.route(g, dest, delivery{deadline: now.Add(retryWindow)}, now)
	}
}
func (h *Hub) route(g *group, id string, d delivery, now time.Time) {
	if s := h.agents[id]; s != nil {
		select {
		case s.send <- g.sel:
			dispatched.Inc()
			if edge, ok := g.hops[id]; ok && !edge.Sent {
				edge.Sent = true
				g.hops[id] = edge
			}
		default:
		}
	}
	d.next = now.Add(retryAfter)
	g.pending[id] = d
}
func (h *Hub) sweep(now time.Time) {
	h.mu.Lock()
	defer h.mu.Unlock()
	for key, g := range h.groups {
		if !now.Before(g.expires) {
			delete(h.groups, key)
			continue
		}
		for id, d := range g.pending {
			if !now.Before(d.deadline) {
				delete(g.pending, id)
				g.missed++
				if edge, ok := g.hops[id]; ok {
					edge.Missed = true
					g.hops[id] = edge
				}
				abandoned.Inc()
			} else if !now.Before(d.next) {
				h.route(g, id, d, now)
			}
		}
	}
}
func (h *Hub) Run(ctx context.Context) {
	tick := time.NewTicker(50 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case now := <-tick.C:
			h.sweep(now)
		}
	}
}

// Observations is a bounded diagnostic for the demo. Enable only on a
// private admin listener. Time includes acknowledgement back to the hub.
func (h *Hub) Observations(w http.ResponseWriter, r *http.Request) {
	type row struct {
		Trace     string   `json:"trace"`
		Reason    string   `json:"reason"`
		Protected int      `json:"protected"`
		Pending   int      `json:"pending"`
		Missed    int      `json:"missed"`
		Micros    int64    `json:"micros"`
		Agents    []string `json:"agents,omitempty"`
		Hops      []hop    `json:"hops,omitempty"`
	}
	trace := r.URL.Query().Get("trace")
	h.mu.Lock()
	rows := make([]row, 0, len(h.groups))
	for _, g := range h.groups {
		id := hex.EncodeToString(g.sel.TraceId)
		if trace != "" && id != trace {
			continue
		}
		result := row{Trace: id, Reason: g.sel.Reason, Protected: len(g.seen), Pending: len(g.pending), Missed: g.missed, Micros: g.last.Microseconds()}
		if trace != "" && g.hops != nil {
			for agent := range g.seen {
				result.Agents = append(result.Agents, hex.EncodeToString([]byte(agent)))
			}
			for _, edge := range g.hops {
				result.Hops = append(result.Hops, edge)
			}
		}
		rows = append(rows, result)
	}
	h.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(rows)
}
