// inventory: stock and prices for the shop.
//
//	GET  /healthz
//	GET  /items?skus=A,B         -> {"items":[Item...],"missing":[sku...]}
//	POST /reserve {"sku","qty"}  -> {"sku","reserved_qty","remaining"}   409 if short
//	POST /release {"sku","qty"}  -> {"sku","released_qty","remaining"}
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"runtime/debug"
	"strings"
	"syscall"
	"time"
)

type qtyReq struct {
	SKU string `json:"sku"`
	Qty int    `json:"qty"`
}

type reserveResp struct {
	SKU         string `json:"sku"`
	ReservedQty int    `json:"reserved_qty"`
	Remaining   int    `json:"remaining"`
}

type releaseResp struct {
	SKU         string `json:"sku"`
	ReleasedQty int    `json:"released_qty"`
	Remaining   int    `json:"remaining"`
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func decode(w http.ResponseWriter, r *http.Request) (qtyReq, bool) {
	var req qtyReq
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || req.SKU == "" || req.Qty <= 0 {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "want {sku, qty>0}"})
		return req, false
	}
	return req, true
}

func routes(s *Store) *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("GET /items", func(w http.ResponseWriter, r *http.Request) {
		var skus []string
		for _, sku := range strings.Split(r.URL.Query().Get("skus"), ",") {
			if sku = strings.TrimSpace(sku); sku != "" {
				skus = append(skus, sku)
			}
		}
		found, missing := s.Lookup(skus)
		if found == nil {
			found = []Item{}
		}
		if missing == nil {
			missing = []string{}
		}
		writeJSON(w, http.StatusOK, map[string]any{"items": found, "missing": missing})
	})
	mux.HandleFunc("POST /reserve", func(w http.ResponseWriter, r *http.Request) {
		req, ok := decode(w, r)
		if !ok {
			return
		}
		res, err := s.Reserve(req.SKU, req.Qty)
		switch {
		case errors.Is(err, ErrUnknownSKU):
			writeJSON(w, http.StatusNotFound, map[string]string{"error": err.Error(), "sku": req.SKU})
		case errors.Is(err, ErrInsufficientStock):
			slog.Warn("reserve rejected: insufficient stock", "sku", req.SKU, "qty", req.Qty)
			writeJSON(w, http.StatusConflict, map[string]any{"error": err.Error(), "sku": req.SKU})
		default:
			writeJSON(w, http.StatusOK, reserveResp{SKU: res.SKU, ReservedQty: res.Qty, Remaining: res.Remaining})
		}
	})
	mux.HandleFunc("POST /release", func(w http.ResponseWriter, r *http.Request) {
		req, ok := decode(w, r)
		if !ok {
			return
		}
		remaining, err := s.Release(req.SKU, req.Qty)
		if err != nil {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": err.Error(), "sku": req.SKU})
			return
		}
		writeJSON(w, http.StatusOK, releaseResp{SKU: req.SKU, ReleasedQty: req.Qty, Remaining: remaining})
	})
	return mux
}

type statusRecorder struct {
	http.ResponseWriter
	code int
}

func (r *statusRecorder) WriteHeader(code int) { r.code = code; r.ResponseWriter.WriteHeader(code) }

// middleware logs each request and turns a panic into a 500 plus an ERROR log
// carrying the panic value and stack.
func middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		traceID := r.Header.Get("X-Trace-Id")
		rec := &statusRecorder{ResponseWriter: w, code: http.StatusOK}
		defer func() {
			if p := recover(); p != nil {
				slog.Error(fmt.Sprintf("panic: %v\n\n%s", p, debug.Stack()), "trace_id", traceID)
				writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "internal error"})
				return
			}
			if r.URL.Path != "/healthz" {
				slog.Info(fmt.Sprintf("%s %s %d in %dms", r.Method, r.URL.Path, rec.code, time.Since(start).Milliseconds()), "trace_id", traceID)
			}
		}()
		next.ServeHTTP(rec, r)
	})
}

func main() {
	ship := NewShipper("inventory", os.Getenv("INGEST_URL"), os.Getenv("LOG_FILE"))
	slog.SetDefault(slog.New(ship))
	defer ship.Close()

	addr := ":" + envOr("PORT", "8101")
	srv := &http.Server{Addr: addr, Handler: middleware(routes(NewStore()))}
	go func() {
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			fmt.Fprintln(os.Stderr, "listen:", err)
			os.Exit(1)
		}
	}()
	fmt.Fprintln(os.Stderr, "inventory listening on", addr)

	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGINT, syscall.SIGTERM)
	<-sig
	_ = srv.Close()
}

func envOr(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}
