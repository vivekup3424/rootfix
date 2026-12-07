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
	File string `json:"file"`
	Line int    `json:"line"`
	Func string `json:"func"`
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

// Frames extracts stack frames (Python or Go), innermost last.
func Frames(msg string) []Frame {
	var out []Frame
	for _, m := range pyFrame.FindAllStringSubmatch(msg, -1) {
		line, _ := strconv.Atoi(m[2])
		out = append(out, Frame{File: m[1], Line: line, Func: m[3]})
	}
	if len(out) > 0 {
		return out
	}
	ms := goFrame.FindAllStringSubmatch(msg, -1)
	// Go prints innermost first; reverse to match Python ordering.
	for i := len(ms) - 1; i >= 0; i-- {
		line, _ := strconv.Atoi(ms[i][3])
		out = append(out, Frame{File: ms[i][2], Line: line, Func: ms[i][1]})
	}
	return out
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
	if n := len(frames); n > 0 {
		b.WriteByte('|')
		b.WriteString(frames[n-1].File)
		b.WriteByte(':')
		b.WriteString(frames[n-1].Func)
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
