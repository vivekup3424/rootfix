// logparser consumes logs.raw, fingerprints and dedupes events, and
// publishes them to logs.parsed. Only WARN and above are forwarded.
package main

import (
	"context"
	"encoding/json"
	"log/slog"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/twmb/franz-go/pkg/kgo"

	"rootfix/logparser/internal/parse"
)

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

var forwardLevels = map[string]bool{"WARN": true, "WARNING": true, "ERROR": true, "CRITICAL": true, "FATAL": true}

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	window, err := time.ParseDuration(env("DEDUPE_WINDOW", "60s"))
	if err != nil {
		log.Error("bad DEDUPE_WINDOW", "err", err)
		os.Exit(1)
	}
	inTopic, outTopic := env("RAW_TOPIC", "logs.raw"), env("PARSED_TOPIC", "logs.parsed")

	cl, err := kgo.NewClient(
		kgo.SeedBrokers(strings.Split(env("KAFKA_BOOTSTRAP", "localhost:19092"), ",")...),
		kgo.ConsumerGroup(env("GROUP_ID", "logparser")),
		kgo.ConsumeTopics(inTopic),
		kgo.DisableAutoCommit(),
		kgo.ProducerLinger(5*time.Millisecond),
	)
	if err != nil {
		log.Error("kafka client", "err", err)
		os.Exit(1)
	}
	defer cl.Close()

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	d := parse.NewDeduper(window)
	emit := func(p parse.Parsed) {
		b, _ := json.Marshal(p)
		cl.Produce(ctx, &kgo.Record{Topic: outTopic, Key: []byte(p.Fingerprint), Value: b}, func(_ *kgo.Record, err error) {
			if err != nil {
				log.Error("produce", "err", err)
			}
		})
	}

	// Rollup flusher.
	go func() {
		t := time.NewTicker(window / 4)
		defer t.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case now := <-t.C:
				for _, r := range d.Flush(now) {
					emit(r)
				}
			}
		}
	}()

	var in, out, bad int
	statsT := time.Now()
	log.Info("started", "in", inTopic, "out", outTopic, "window", window.String())
	for ctx.Err() == nil {
		fetches := cl.PollFetches(ctx)
		fetches.EachError(func(t string, p int32, err error) {
			if ctx.Err() == nil {
				log.Error("fetch", "topic", t, "partition", p, "err", err)
			}
		})
		now := time.Now()
		fetches.EachRecord(func(r *kgo.Record) {
			in++
			var ev parse.RawEvent
			if err := json.Unmarshal(r.Value, &ev); err != nil {
				bad++
				return
			}
			if !forwardLevels[strings.ToUpper(ev.Level)] {
				return
			}
			if p, ok := d.Observe(parse.Parse(ev), now); ok {
				out++
				emit(p)
			}
		})
		// At-least-once: commit only after this batch's records are produced.
		if err := cl.Flush(ctx); err == nil {
			_ = cl.CommitUncommittedOffsets(ctx)
		}
		if time.Since(statsT) > 10*time.Second {
			log.Info("stats", "in", in, "emitted", out, "bad", bad, "open_windows", d.Len())
			statsT = time.Now()
		}
	}
	log.Info("shutting down")
}
