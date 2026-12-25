package engine

import (
	"math"
	"time"
)

// All accesses hold Scheduler.mu. Keep only the last burst per path and family.
type pathQuality struct {
	target                 string
	since, sampled, failed time.Time
	picks                  int
	latency, penalty       float64
}

func (q *pathQuality) pick(now time.Time, target string) {
	if target != q.target || now.Sub(q.since) >= time.Second {
		q.target, q.since, q.picks = target, now, 0
	}
	q.picks++
}

func (q *pathQuality) failures(now time.Time) float64 {
	return q.penalty * math.Exp2(-now.Sub(q.failed).Seconds()/15)
}

func (s *Scheduler) observe(sl *Slot, f Family, elapsed time.Duration, failed bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	q := &sl.quality[f]
	now := s.now()
	if failed {
		q.penalty = math.Min(6, q.failures(now)+2)
		q.failed = now
		return
	}
	if now.Sub(q.sampled) > time.Minute || q.latency == 0 {
		q.latency = elapsed.Seconds()
	} else {
		q.latency = .8*q.latency + .2*elapsed.Seconds()
	}
	q.sampled = now
}

func (q *pathQuality) cost(now time.Time, target string, load int64, relative float64) float64 {
	// Reserve a share for concurrent TCP opens before their bytes reach busy().
	pressure := float64(load)
	if q.target == target && now.Sub(q.since) < time.Second {
		pressure = math.Max(pressure, float64(q.picks))
	}
	latency := .08
	if q.latency > 0 && now.Sub(q.sampled) < time.Minute {
		latency = q.latency
	}
	return (1 + pressure) * (1 + math.Min(1, latency*2) + q.failures(now)) / math.Sqrt(math.Max(.25, relative))
}

// Filter after health tiers and retry exclusions. Keep all slots registered
// for probes, established flows, per-family fallback and quota enforcement.
func (s *Scheduler) distinctGateways(pool []*Slot) []*Slot {
	if len(s.gatewayGroups) == 0 || len(pool) < 2 {
		return pool
	}
	out := pool[:0]
	for _, sl := range pool {
		group := s.gatewayGroups[sl.key]
		if group != "" {
			duplicate := false
			for i, other := range out {
				if s.gatewayGroups[other.key] == group {
					if sl.key == group {
						out[i] = sl
					}
					duplicate = true
					break
				}
			}
			if duplicate {
				continue
			}
		}
		out = append(out, sl)
	}
	return out
}
