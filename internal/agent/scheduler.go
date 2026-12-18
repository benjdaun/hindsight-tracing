package agent

import (
	"fmt"
	"time"

	"golang.org/x/time/rate"
)

// Limits apply per reason. Local controls admission. Report controls all
// batches, including remote ones. A zero rate means unlimited.
type Policy struct {
	Weight int `json:"weight"`
	Local  int `json:"local"`
	Report int `json:"report"`
}

type lane struct {
	Policy
	admit, report *rate.Limiter
	queued        map[*group]struct{}
	credit        int
}
type scheduler struct {
	lanes    map[string]*lane
	fallback *lane
	global   *rate.Limiter
	size     int
}

func bucket(n int) *rate.Limiter {
	if n == 0 {
		return rate.NewLimiter(rate.Inf, 1)
	}
	return rate.NewLimiter(rate.Limit(n), n)
}
func makeLane(p Policy) *lane {
	return &lane{Policy: p, admit: bucket(p.Local), report: bucket(p.Report), queued: map[*group]struct{}{}}
}
func newScheduler(global int, policies map[string]Policy) (*scheduler, error) {
	s := &scheduler{global: bucket(global), lanes: map[string]*lane{}}
	s.fallback = makeLane(Policy{Weight: 1, Local: 500, Report: 500})
	s.lanes[""] = s.fallback
	for name, p := range policies {
		if name == "" || p.Weight <= 0 || p.Weight > 10000 || p.Local < 0 || p.Report < 0 {
			return nil, fmt.Errorf("invalid policy for %q", name)
		}
		s.lanes[name] = makeLane(p)
	}
	return s, nil
}
func (s *scheduler) lane(reason string) *lane {
	if l := s.lanes[reason]; l != nil {
		return l
	}
	return s.fallback
}
func (s *scheduler) enqueue(g *group) {
	if !g.queued {
		s.lane(g.sel.Reason).queued[g] = struct{}{}
		g.queued = true
		s.size++
	}
}
func (s *scheduler) remove(g *group) {
	if g.queued {
		delete(s.lane(g.sel.Reason).queued, g)
		s.size--
		g.queued = false
	}
}

// Smooth weighted round robin across eligible lanes. Identical trace
// priorities bias overloaded agents toward preserving the same groups.
func (s *scheduler) next(now time.Time) *group {
	if s.size == 0 || s.global.TokensAt(now) < 1 {
		return nil
	}
	var best *lane
	total := 0
	for _, l := range s.lanes {
		if len(l.queued) == 0 {
			l.credit = 0
			continue
		}
		if l.report.TokensAt(now) < 1 {
			continue
		}
		l.credit += l.Weight
		total += l.Weight
		if best == nil || l.credit > best.credit {
			best = l
		}
	}
	if best == nil {
		return nil
	}
	best.credit -= total
	best.report.AllowN(now, 1)
	s.global.AllowN(now, 1)
	var top *group
	for g := range best.queued {
		if top == nil || g.priority > top.priority {
			top = g
		}
	}
	s.remove(top)
	return top
}

// Select the most overrepresented lane by queued group count per unit
// weight, then its lowest-priority group. Protect shared records until
// their final selecting group is abandoned.
func (s *scheduler) victim() *group {
	var worst *lane
	for _, l := range s.lanes {
		if len(l.queued) > 0 && (worst == nil || len(l.queued)*worst.Weight > len(worst.queued)*l.Weight) {
			worst = l
		}
	}
	if worst == nil {
		return nil
	}
	var low *group
	for g := range worst.queued {
		if low == nil || g.priority < low.priority {
			low = g
		}
	}
	return low
}
