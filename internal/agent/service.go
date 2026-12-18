package agent

import (
	"context"
	"encoding/json"
	"log"
	"net/http"
	"sync/atomic"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"hindsight/internal/pool"
)

type Exporter interface {
	Export(context.Context, Batch) error
}
type Service struct {
	x        *index
	pool     *pool.Pool
	exporter Exporter
	snapshot atomic.Pointer[Stats]
}

func New(p *pool.Pool, link *Link, exporter Exporter, rate int, policies map[string]Policy) (*Service, error) {
	sched, err := newScheduler(rate, policies)
	if err != nil {
		return nil, err
	}
	a := &Service{x: newIndex(p, link, sched), pool: p, exporter: exporter}
	a.update(time.Now())
	return a, nil
}
func (a *Service) update(now time.Time) {
	s := a.x.snapshot(now)
	a.snapshot.Store(&s)
}
func (a *Service) Status(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(a.snapshot.Load())
}
func (a *Service) Register() {
	fields := map[string]func(*Stats) float64{
		"records_total":         func(s *Stats) float64 { return float64(s.Records) },
		"bytes_total":           func(s *Stats) float64 { return float64(s.Bytes) },
		"breadcrumbs_total":     func(s *Stats) float64 { return float64(s.Breadcrumbs) },
		"slots_used":            func(s *Stats) float64 { return float64(s.Used) },
		"slots":                 func(s *Stats) float64 { return float64(s.Slots) },
		"dropped_total":         func(s *Stats) float64 { return float64(s.Dropped) },
		"evicted_total":         func(s *Stats) float64 { return float64(s.Evicted) },
		"admitted_total":        func(s *Stats) float64 { return float64(s.Admitted) },
		"rejected_total":        func(s *Stats) float64 { return float64(s.Rejected) },
		"remote_total":          func(s *Stats) float64 { return float64(s.Remote) },
		"abandoned_total":       func(s *Stats) float64 { return float64(s.Abandoned) },
		"exported_total":        func(s *Stats) float64 { return float64(s.Exported) },
		"failed_total":          func(s *Stats) float64 { return float64(s.Failed) },
		"ready_groups":          func(s *Stats) float64 { return float64(s.ReadyGroups) },
		"oldest_seconds":        func(s *Stats) float64 { return s.OldestSeconds },
		"last_eviction_seconds": func(s *Stats) float64 { return s.LastEvictionSeconds },
	}
	for name, get := range fields {
		opts := prometheus.Opts{Name: "hindsight_" + name, Help: "Sidecar " + name + "."}
		f := func() float64 { return get(a.snapshot.Load()) }
		if len(name) >= 6 && name[len(name)-6:] == "_total" {
			prometheus.MustRegister(prometheus.NewCounterFunc(prometheus.CounterOpts(opts), f))
		} else {
			prometheus.MustRegister(prometheus.NewGaugeFunc(prometheus.GaugeOpts(opts), f))
		}
	}
}

// Run keeps one writer for all index state. The export worker borrows
// immutable records and acknowledges before their slot IDs can be reused.
func (a *Service) Run(ctx context.Context) error {
	worker, cancel := context.WithCancel(context.Background())
	jobs := make(chan Batch, 1)
	results := make(chan Result, 1)
	done := make(chan struct{})
	go func() {
		defer close(done)
		for b := range jobs {
			deadline, stop := context.WithTimeout(worker, 3*time.Second)
			err := a.exporter.Export(deadline, b)
			stop()
			results <- Result{b, err}
		}
	}()
	defer func() { cancel(); close(jobs); <-done }()
	poll := time.NewTicker(time.Millisecond)
	defer poll.Stop()
	sweep := time.NewTicker(100 * time.Millisecond)
	defer sweep.Stop()
	x := a.x
	busy, more := false, false
	var draining time.Time
	shutdown := ctx.Done()
	var again = make(chan struct{})
	close(again)
	for {
		var next chan struct{}
		if more {
			next = again
		}
		select {
		case <-shutdown:
			shutdown = nil
			draining = time.Now().Add(4 * time.Second)
		case <-x.link.Registered:
			x.sweep(time.Now(), true)
		case sel := <-x.link.In:
			x.selectGroup(sel, true, time.Now())
		case res := <-results:
			busy = false
			if res.Err != nil {
				log.Printf("export failed: %v", res.Err)
			}
			x.complete(res)
		case now := <-sweep.C:
			x.sweep(now, false)
			a.update(now)
		case <-next:
		case <-poll.C:
		}
		now := time.Now()
		more = true
		for range 1024 {
			r, ok, err := a.pool.Next()
			if err != nil {
				return err
			}
			if !ok {
				more = false
				break
			}
			x.ingest(r, now)
		}
		if !busy {
			b := x.batch(now)
			if len(b.Records) > 0 {
				busy = true
				jobs <- b
			}
		}
		if !draining.IsZero() && ((!busy && !more && x.scheduler.size == 0) || now.After(draining)) {
			return nil
		}
	}
}
