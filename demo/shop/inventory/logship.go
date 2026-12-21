package main

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"os"
	"sync"
	"time"
)

// Shipper is a slog.Handler that sends records to the rootfix ingest API in
// batches (logs.raw contract) and/or appends them to an NDJSON file.
type Shipper struct {
	service string
	url     string
	file    *os.File
	fileMu  sync.Mutex
	ch      chan map[string]any
	done    chan struct{}
	client  *http.Client
}

func NewShipper(service, ingestURL, path string) *Shipper {
	s := &Shipper{service: service, url: ingestURL, ch: make(chan map[string]any, 10000),
		done: make(chan struct{}), client: &http.Client{Timeout: 2 * time.Second}}
	if path != "" {
		if f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644); err == nil {
			s.file = f
		}
	}
	go s.run()
	return s
}

func (s *Shipper) Enabled(context.Context, slog.Level) bool { return true }
func (s *Shipper) WithAttrs([]slog.Attr) slog.Handler       { return s }
func (s *Shipper) WithGroup(string) slog.Handler            { return s }

func (s *Shipper) Handle(_ context.Context, r slog.Record) error {
	level := r.Level.String() // DEBUG INFO WARN ERROR
	ev := map[string]any{"service": s.service, "level": level, "message": r.Message,
		"timestamp": r.Time.UTC().Format(time.RFC3339Nano), "trace_id": nil}
	attrs := map[string]any{}
	r.Attrs(func(a slog.Attr) bool {
		if a.Key == "trace_id" {
			if v := a.Value.String(); v != "" {
				ev["trace_id"] = v
			}
		} else {
			attrs[a.Key] = a.Value.Any()
		}
		return true
	})
	ev["attrs"] = attrs
	if s.file != nil {
		b, _ := json.Marshal(ev)
		s.fileMu.Lock()
		s.file.Write(append(b, '\n'))
		s.fileMu.Unlock()
	}
	if s.url != "" {
		select {
		case s.ch <- ev:
		default: // drop rather than block the request path
		}
	}
	return nil
}

func (s *Shipper) run() {
	defer close(s.done)
	t := time.NewTicker(500 * time.Millisecond)
	defer t.Stop()
	var buf []map[string]any
	flush := func() {
		if len(buf) == 0 || s.url == "" {
			buf = buf[:0]
			return
		}
		b, _ := json.Marshal(map[string]any{"events": buf})
		if resp, err := s.client.Post(s.url+"/v1/logs", "application/json", bytes.NewReader(b)); err == nil {
			resp.Body.Close()
		}
		buf = buf[:0]
	}
	for {
		select {
		case ev, ok := <-s.ch:
			if !ok {
				flush()
				return
			}
			if buf = append(buf, ev); len(buf) >= 200 {
				flush()
			}
		case <-t.C:
			flush()
		}
	}
}

// Close flushes pending events.
func (s *Shipper) Close() {
	close(s.ch)
	<-s.done
	if s.file != nil {
		s.file.Close()
	}
}
