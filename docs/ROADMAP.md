# Roadmap

Each phase ends with something runnable and a measured result.

| # | Phase | Done when |
|---|---|---|
| 0 | ✅ Skeleton, compose infra, docs | `make up` brings up Kafka (Redpanda), Neo4j, Qdrant, Postgres |
| 1 | ✅ Ingest (FastAPI) → Kafka → Go logparser | Synthetic log flood is deduped to one fingerprint per bug; parser throughput benchmarked |
| 2 | ✅ Demo target system + bug injector | 3 services; a script commits a known bug into a standalone git repo and produces real tracebacks. (Pushing it to its own GitHub repo moves to Phase 4, where github-mcp needs it.) |
| 3 | Knowledge graph + vectors | Repo, commits, call graph, past incidents loaded into Neo4j; chunks in Qdrant; a multi-hop query works |
| 4 | MCP servers | github-mcp, jira-mcp, graph-mcp pass MCP contract tests |
| 5 | Triage + Patch agents (LangGraph, A2A, Claude) | Injected bug → Jira ticket + draft PR with passing tests, after human approval |
| 6 | SLM router | LoRA-tuned quantized model filters noise; cost/latency vs. all-frontier baseline measured |
| 7 | Evals + observability | 50-bug golden set runs in CI; Langfuse traces; MLflow tracks regressions |
| 8 | Kubernetes deploy | Whole stack on kind via Helm/kustomize |

## Metrics to measure (baseline first, then the improvement)
- Root-cause retrieval accuracy: vector-only vs. GraphRAG, on multi-hop bugs
- Cost per incident and p95 latency: all-frontier vs. SLM-routed
- Patch success rate (tests pass), tool-call accuracy, hallucination rate

## Results

### Phase 1: ingest → Kafka → logparser (2026-12-08)
Reproduce with `make up && make e2e`. Measured on an Apple M5 (10 cores), Docker Desktop, single Redpanda node, one logparser instance.

| Check | Result |
|---|---|
| Dedupe: 2,000-event flood via ingest API (~400 errors from 3 bugs, varying line numbers/values) | **3** distinct `first` fingerprints in `logs.parsed`: one per bug ✅ |
| Parser micro-benchmark (`go test -bench`, one Python traceback) | 4.5 µs/op, 36 allocs/op (~220k parses/s, one core) |
| Parser through Kafka: drain 500k preloaded events from `logs.raw` | 2.3 s → **~217k events/s** (incl. consumer-group join) |
| Parser through Kafka: drain 1M preloaded events | 3.8 s → **~263k events/s** |
| Ingest API: 50k events, one client, batches of 500 | **~21.6k events/s** |

Takeaways:
- The ingest API, not the parser, is the bottleneck (~10× slower): one uvicorn worker, gzip at `acks=all`, and per-event JSON encoding. Scale with workers before tuning.
- Throughput figures include filtering: ~80% of the synthetic events are INFO and are dropped before parsing.
- The parser runs a single poll loop; partition-parallel processing is the next lever if it ever becomes the bottleneck.

### Phase 2: demo shop + bug injector (2026-12-21)
Reproduce with `make demo-setup && make demo-check` (no Docker needed), then `make up && make e2e-demo`.

A 3-service shop (Go inventory, Python orders and payments, trace ids forwarded between them) and 6 bugs, each a commit plus a hidden test. Seeded traffic: 400 requests, ~24% of which are expected failures (unknown coupon/sku, out of stock, over limit) that log WARN, not ERROR.

| Bug | Category | ERROR events in logs (400 requests) | Hidden test: with bug / bug commit reverted |
|---|---|---|---|
| (clean) | | 0 | |
| inventory-409-nil-deref | error path | inventory panic ×15, orders 500 ×15 | fail / pass |
| inventory-lookup-dedupe-oob | cascading | inventory panic ×384, orders 500 ×384 | fail / pass |
| inventory-reserve-field-rename | cross-service | orders KeyError ×328 | fail / pass |
| orders-coupon-guard | input-dependent | orders AttributeError ×22 | fail / pass |
| orders-currency-lower | cross-service | payments KeyError ×318, orders 500 ×318 | fail / pass |
| payments-float-fee | single service | payments TypeError ×318, orders 500 ×318 | fail / pass |

The visible test suite passes with every bug applied.

Through the pipeline (ingest → Kafka → logparser), every bug yields exactly one `first` fingerprint per symptom, keyed on an app frame:

| Bug | Fingerprint key frame(s) | Root cause |
|---|---|---|
| inventory-409-nil-deref | `main.routes.func3` (inventory/main.go); orders `reserve` | inventory/main.go |
| inventory-lookup-dedupe-oob | `(*Store).Lookup` (inventory/store.go); orders `lookup_items` | inventory/store.go |
| inventory-reserve-field-rename | orders `reserve` (orders/clients.py) | **inventory**/main.go |
| orders-coupon-guard | `apply_coupon` (orders/coupons.py) | orders/coupons.py |
| orders-currency-lower | payments `to_local` (payments/fees.py); orders `charge` | **orders**/clients.py |
| payments-float-fee | `processing_fee` (payments/fees.py); orders `charge` | payments/fees.py |

Takeaways:
- Real tracebacks broke the Phase 1 parser, which had only seen synthetic ones. Every recovered Go panic was keyed on `runtime/debug.Stack`, and orders' `HTTPStatusError` got **one fingerprint whether inventory or payments failed** (URL normalized away, key frame inside httpx), so two incidents would have been merged. Fixed: keep only the last traceback of a Python exception chain, cut Go stacks at `panic(...)`, key on the innermost in-app frame, and hash only the last two path elements (stable across checkouts). Real traces are now regression fixtures in `services/logparser/internal/parse/testdata/`.
- The fix costs ~8% parse time: 9.1 → 9.8 µs/op, 36 → 38 allocs on today's run. (Phase 1's 4.5 µs/op isn't comparable: the old code also measures ~9.1 µs/op on this machine today.)
- In 2 of 6 bugs the fingerprint points at the wrong service: the error surfaces in the consumer or producer on the other side of an API call. Logs alone can't find those root causes; that's the case Phases 3 and 5 have to solve (commit history plus the call graph).
- `orders-currency-lower` and `payments-float-fee` share orders' `charge` fingerprint, as they should (same symptom, same call site). Telling them apart takes the payments error on the same trace id.
- Found and fixed a log-loss bug on the way: the Python shipper dropped its in-flight batch at shutdown, which hid the rare, late errors of the error-path bug.

