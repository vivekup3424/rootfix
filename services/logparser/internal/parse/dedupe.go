package parse

import (
	"sync"
	"time"
)

// Deduper suppresses repeats of a fingerprint inside a window. The first
// occurrence is emitted at once; when the window closes, a "rollup" with the
// total count is emitted if the fingerprint repeated.
type Deduper struct {
	mu     sync.Mutex
	window time.Duration
	seen   map[string]*entry
}

type entry struct {
	p       Parsed
	opened  time.Time
	repeats int
}

func NewDeduper(window time.Duration) *Deduper {
	return &Deduper{window: window, seen: map[string]*entry{}}
}

// Observe returns (event, true) when p should be emitted now.
func (d *Deduper) Observe(p Parsed, now time.Time) (Parsed, bool) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if e, ok := d.seen[p.Fingerprint]; ok {
		e.repeats++
		e.p.Count++
		if p.LastSeen.After(e.p.LastSeen) {
			e.p.LastSeen = p.LastSeen
		}
		return Parsed{}, false
	}
	d.seen[p.Fingerprint] = &entry{p: p, opened: now}
	return p, true
}

// Flush closes expired windows and returns rollups for those that repeated.
func (d *Deduper) Flush(now time.Time) []Parsed {
	d.mu.Lock()
	defer d.mu.Unlock()
	var out []Parsed
	for fp, e := range d.seen {
		if now.Sub(e.opened) < d.window {
			continue
		}
		if e.repeats > 0 {
			r := e.p
			r.Kind = "rollup"
			out = append(out, r)
		}
		delete(d.seen, fp)
	}
	return out
}

func (d *Deduper) Len() int {
	d.mu.Lock()
	defer d.mu.Unlock()
	return len(d.seen)
}
