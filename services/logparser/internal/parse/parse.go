// Package parse turns raw log events into normalized, fingerprinted events.
package parse

import (
	"crypto/sha1"
	"encoding/hex"
	"encoding/json"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// RawEvent mirrors the logs.raw contract produced by the ingest service.
type RawEvent struct {
	Service   string          `json:"service"`
	Level     string          `json:"level"`
	Message   string          `json:"message"`
	Timestamp time.Time       `json:"timestamp"`
	TraceID   *string         `json:"trace_id,omitempty"`
	Attrs     json.RawMessage `json:"attrs,omitempty"`
}

type Frame struct {
	File  string `json:"file"`
	Line  int    `json:"line"`
	Func  string `json:"func"`
	InApp bool   `json:"in_app"` // false for stdlib, runtime and third-party frames
}

// Parsed is the logs.parsed contract.
type Parsed struct {
	Fingerprint string    `json:"fingerprint"`
	Service     string    `json:"service"`
	Level       string    `json:"level"`
	ExcType     string    `json:"exc_type,omitempty"`
	Template    string    `json:"template"`
	Frames      []Frame   `json:"frames,omitempty"`
	Sample      RawEvent  `json:"sample"`
	Count       int       `json:"count"`
	FirstSeen   time.Time `json:"first_seen"`
	LastSeen    time.Time `json:"last_seen"`
	Kind        string    `json:"kind"` // "first" or "rollup"
}

var (
	// Python:  File "/srv/app/orders.py", line 42, in create_order
	pyFrame = regexp.MustCompile(`File "([^"]+)", line (\d+), in (\S+)`)
	// Go:      main.handler(...)\n\t/srv/main.go:42 +0x1d
	goFrame = regexp.MustCompile(`(?m)^(\S+)\(.*\)\n\t(\S+\.go):(\d+)`)
	// Last "SomeError: message" line of a traceback.
	excLine = regexp.MustCompile(`(?m)^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)|panic):\s?(.*)$`)

	reUUID   = regexp.MustCompile(`\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b`)
	reHex    = regexp.MustCompile(`\b0x[0-9a-fA-F]+\b|\b[0-9a-fA-F]{16,}\b`)
	reIP     = regexp.MustCompile(`\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b`)
	reQuoted = regexp.MustCompile(`'[^']*'|"[^"]*"`)
	reNum    = regexp.MustCompile(`\b\d+(?:\.\d+)?\b`)
	reSpace  = regexp.MustCompile(`\s+`)
)

// Normalize replaces variable tokens so that repeats of one bug share a template.
func Normalize(s string) string {
	s = reUUID.ReplaceAllString(s, "<uuid>")
	s = reIP.ReplaceAllString(s, "<ip>")
	s = reHex.ReplaceAllString(s, "<hex>")
	s = reQuoted.ReplaceAllString(s, "<str>")
	s = reNum.ReplaceAllString(s, "<num>")
	return strings.TrimSpace(reSpace.ReplaceAllString(s, " "))
}

const pyTraceHeader = "Traceback (most recent call last):"

// Frames extracts stack frames (Python or Go), innermost last.
//
// Python: with chained exceptions ("During handling of the above exception..."),
// only the last traceback is kept: it belongs to the exception that was raised.
// Go: a recovered panic's stack starts with the recovery path (debug.Stack, the
// deferred func, then panic(...)); only the frames below panic(...) are kept,
// because that is where it panicked.
func Frames(msg string) []Frame {
	var out []Frame
	if i := strings.LastIndex(msg, pyTraceHeader); i >= 0 {
		for _, m := range pyFrame.FindAllStringSubmatch(msg[i:], -1) {
			line, _ := strconv.Atoi(m[2])
			out = append(out, Frame{File: m[1], Line: line, Func: m[3], InApp: pyInApp(m[1])})
		}
		if len(out) > 0 {
			return out
		}
	}
	ms := goFrame.FindAllStringSubmatch(msg, -1)
	for i, m := range ms {
		if m[1] == "panic" {
			ms = ms[i+1:]
			break
		}
	}
	// Go prints innermost first; reverse to match Python ordering.
	for i := len(ms) - 1; i >= 0; i-- {
		line, _ := strconv.Atoi(ms[i][3])
		out = append(out, Frame{File: ms[i][2], Line: line, Func: ms[i][1], InApp: goInApp(ms[i][1], ms[i][2])})
	}
	return out
}

func pyInApp(file string) bool {
	return !strings.HasPrefix(file, "<") &&
		!strings.Contains(file, "/site-packages/") &&
		!strings.Contains(file, "/dist-packages/") &&
		!strings.Contains(file, "/lib/python")
}

func goInApp(fn, file string) bool {
	return !strings.HasPrefix(fn, "runtime.") && !strings.HasPrefix(fn, "runtime/") &&
		!strings.Contains(file, "/pkg/mod/") && !strings.Contains(file, "/go/src/")
}

// KeyFrame is the frame the fingerprint is keyed on: the innermost in-app
// frame (where the app's own code failed), else the innermost frame.
func KeyFrame(frames []Frame) (Frame, bool) {
	for i := len(frames) - 1; i >= 0; i-- {
		if frames[i].InApp {
			return frames[i], true
		}
	}
	if len(frames) == 0 {
		return Frame{}, false
	}
	return frames[len(frames)-1], true
}

// pathTail keeps the last two path elements, so one bug fingerprints the same
// whether the code runs from /srv, a laptop checkout or a container.
func pathTail(file string) string {
	parts := strings.Split(file, "/")
	if len(parts) > 2 {
		parts = parts[len(parts)-2:]
	}
	return strings.Join(parts, "/")
}

// Parse builds a Parsed event (count 1) from a raw event.
func Parse(ev RawEvent) Parsed {
	frames := Frames(ev.Message)

	headline := ev.Message
	excType := ""
	if ms := excLine.FindAllStringSubmatch(ev.Message, -1); len(ms) > 0 {
		last := ms[len(ms)-1]
		excType, headline = last[1], last[0]
	} else if i := strings.IndexByte(headline, '\n'); i >= 0 {
		headline = headline[:i]
	}
	template := Normalize(headline)

	// Fingerprint on where it broke, not on line numbers (which shift between commits).
	var b strings.Builder
	b.WriteString(ev.Service)
	b.WriteByte('|')
	b.WriteString(excType)
	b.WriteByte('|')
	b.WriteString(template)
	if f, ok := KeyFrame(frames); ok {
		b.WriteByte('|')
		b.WriteString(pathTail(f.File))
		b.WriteByte(':')
		b.WriteString(f.Func)
	}
	sum := sha1.Sum([]byte(b.String()))

	ts := ev.Timestamp
	if ts.IsZero() {
		ts = time.Now().UTC()
	}
	return Parsed{
		Fingerprint: hex.EncodeToString(sum[:]),
		Service:     ev.Service,
		Level:       strings.ToUpper(ev.Level),
		ExcType:     excType,
		Template:    template,
		Frames:      frames,
		Sample:      ev,
		Count:       1,
		FirstSeen:   ts,
		LastSeen:    ts,
		Kind:        "first",
	}
}
