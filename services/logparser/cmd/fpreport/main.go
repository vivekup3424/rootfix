// fpreport runs logs.raw NDJSON (stdin) through the parser and prints one line
// per distinct fingerprint of WARN+ events: count, service, the frame the
// fingerprint was keyed on, and the template. For checking fingerprint quality
// offline, without Kafka.
//
// With -json it prints each distinct fingerprint as a logs.parsed event instead
// (the first occurrence, with count and last_seen over the whole input).
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"sort"
	"strings"

	"rootfix/logparser/internal/parse"
)

type row struct {
	p parse.Parsed
	n int
}

func main() {
	asJSON := flag.Bool("json", false, "print logs.parsed events, one per fingerprint")
	flag.Parse()
	rows := map[string]*row{}
	sc := bufio.NewScanner(os.Stdin)
	sc.Buffer(make([]byte, 1<<20), 16<<20)
	for sc.Scan() {
		var ev parse.RawEvent
		if json.Unmarshal(sc.Bytes(), &ev) != nil {
			continue
		}
		switch strings.ToUpper(ev.Level) {
		case "ERROR", "CRITICAL", "FATAL":
		default:
			continue
		}
		p := parse.Parse(ev)
		if r, ok := rows[p.Fingerprint]; ok {
			r.n++
			if p.LastSeen.After(r.p.LastSeen) {
				r.p.LastSeen = p.LastSeen
			}
		} else {
			rows[p.Fingerprint] = &row{p, 1}
		}
	}
	out := make([]*row, 0, len(rows))
	for _, r := range rows {
		out = append(out, r)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].n != out[j].n {
			return out[i].n > out[j].n
		}
		return out[i].p.Fingerprint < out[j].p.Fingerprint
	})
	if *asJSON {
		enc := json.NewEncoder(os.Stdout)
		for _, r := range out {
			r.p.Count = r.n
			_ = enc.Encode(r.p)
		}
		return
	}
	for _, r := range out {
		key := "-"
		if f, ok := parse.KeyFrame(r.p.Frames); ok {
			key = fmt.Sprintf("%s (%s:%d)", f.Func, f.File, f.Line)
		}
		tmpl := r.p.Template
		if len(tmpl) > 90 {
			tmpl = tmpl[:90] + "..."
		}
		fmt.Printf("%5d  %s  %-9s  %s\n       key: %s\n", r.n, r.p.Fingerprint[:10], r.p.Service, tmpl, key)
	}
}
