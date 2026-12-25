package engine

import (
	"net-merge/internal/nics"
	"testing"
	"time"
)

func TestAdaptiveBurst(t *testing.T) {
	s := NewScheduler([]nics.Nic{nic("A", "10.0.0.1", 100), nic("B", "10.0.0.2", 1)})
	s.Adaptive = true
	s.SetAuto(true)
	now := time.Now()
	s.now = func() time.Time { return now }
	pick := func() *Slot { return s.acquire(Fam4, nil, 0, "host:443") }
	a := pick()
	seen := map[string]bool{a.Name: true}
	for i := 0; i < 3; i++ {
		seen[pick().Name] = true
	}
	if len(seen) != 2 {
		t.Fatal("burst starved second path")
	}
	now = now.Add(2 * time.Second)
	s.observe(a, Fam4, time.Second, true)
	if pick() == a {
		t.Fatal("ignored timeout")
	}
	now = now.Add(3 * time.Minute)
	if a.quality[Fam4].failures(now) > .01 {
		t.Fatal("stale timeout")
	}
	s.Fail(a, Fam4, time.Minute)
	if pick() == a {
		t.Fatal("ignored cooldown")
	}
}

func TestAdaptiveLatency(t *testing.T) {
	s := NewScheduler([]nics.Nic{nic("A", "10.0.0.1", 1), nic("B", "10.0.0.2", 1)})
	s.Adaptive = true
	a := s.Acquire(nil)
	b := s.Acquire(map[string]struct{}{a.key: {}})
	s.observe(a, Fam4, 500*time.Millisecond, false)
	s.observe(b, Fam4, 30*time.Millisecond, false)
	if s.acquire(Fam4, nil, 0, "host") != b {
		t.Fatal("ignored latency")
	}
}

func TestAdaptiveReset(t *testing.T) {
	n := nic("A", "10.0.0.1", 1)
	s := NewScheduler([]nics.Nic{n})
	sl := s.Acquire(nil)
	for i := 0; i < 2; i++ {
		s.observe(sl, Fam4, time.Second, true)
		if i == 0 {
			n.Index++
		} else {
			n = nic("A", "10.0.0.2", 1)
			n.Index = 1
		}
		s.Update([]nics.Nic{n})
		if sl.quality[Fam4].penalty != 0 {
			t.Fatal("inherited penalty")
		}
	}
}

func TestAdaptiveWarmPhone(t *testing.T) {
	phone := nic("Phone", "10.0.0.2", 1)
	phone.Phone = true
	s := NewScheduler([]nics.Nic{nic("Router", "10.0.0.1", 100), phone})
	s.Adaptive = true
	s.SetAuto(true)
	for _, sl := range s.slots {
		sl.peak[Fam4] = minMeasuredPeak
	}
	for i := 0; i < 4; i++ {
		if s.acquire(Fam4, nil, 0, "host:443").Name == "Phone" {
			return
		}
	}
	t.Fatal("standby starved phone across four concurrent opens")
}

func TestSharedGateway(t *testing.T) {
	links := []nics.Nic{nic("slow", "10.0.0.2", 10), nic("fast", "10.0.0.1", 1)}
	s := NewScheduler(nil)
	s.Adaptive = true
	shared := map[string]string{"slow": "fast", "fast": "fast"}
	s.UpdateGrouped(links, shared)
	fast := s.Acquire(nil)
	if fast.Name != "fast" {
		t.Fatal("ignored preferred path")
	}
	backup := s.Acquire(map[string]struct{}{"fast": {}})
	if backup.Name != "slow" {
		t.Fatal("backup unavailable for retry")
	}
	s.SetState(fast, Fam4, true)
	s.SetState(backup, Fam4, true)
	for i := 0; i < 10; i++ {
		if s.acquire(Fam4, nil, 0, "site") != fast || s.AcquireUDP(Fam4, nil, 100) != fast {
			t.Fatal("duplicate gateway in pool")
		}
	}
	s.SetState(fast, Fam4, false)
	if s.Acquire(nil) != backup {
		t.Fatal("unhealthy primary selected")
	}
	s.SetState(fast, Fam4, true)
	if s.Acquire(nil) != fast {
		t.Fatal("failed to recover")
	}
	s.UpdateGrouped(links, map[string]string{"slow": "slow", "fast": "slow"})
	if s.Acquire(nil) != backup {
		t.Fatal("preference change ignored")
	}
	s.UpdateGrouped(links[:1], shared)
	if s.Acquire(nil) != backup {
		t.Fatal("lost remaining link")
	}
	s.UpdateGrouped(links, nil)
	picks := acquireN(s, 400)
	if countBy(picks, "slow") == 0 || countBy(picks, "fast") == 0 {
		t.Fatal("did not resume independent merging")
	}
}
func TestSharedGatewayWithIndependentThird(t *testing.T) {
	s := NewScheduler(nil)
	s.UpdateGrouped([]nics.Nic{nic("A", "10.0.0.1", 1), nic("B", "10.0.0.2", 1), nic("C", "10.0.0.3", 1)}, map[string]string{"A": "A", "B": "A"})
	p := acquireN(s, 10)
	if countBy(p, "A") != 5 || countBy(p, "C") != 5 {
		t.Fatal("third network lost or duplicate path used")
	}
}
