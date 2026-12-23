# Roadmap

Each phase ends with something runnable and a measured result.

| # | Phase | Done when |
|---|---|---|
| 0 | ✅ Skeleton, compose infra, docs | `make up` brings up Kafka (Redpanda), Neo4j, Qdrant, Postgres |
| 1 | ✅ Ingest (FastAPI) → Kafka → Go logparser | Synthetic log flood is deduped to one fingerprint per bug; parser throughput benchmarked |
| 2 | ✅ Demo target system + bug injector | 3 services; a script commits a known bug into a standalone git repo and produces real tracebacks. (Pushing it to its own GitHub repo moves to Phase 4, where github-mcp needs it.) |
| 3 | ✅ Knowledge graph + vectors | Repo, commits, call graph, past incidents loaded into Neo4j; chunks in Qdrant; a multi-hop query works |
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

### Phase 3: knowledge graph + vectors (2026-12-23)
Reproduce with `make kg-setup && make up && make kg-eval` (about 2 minutes). Raw output: `evals/results/phase3_retrieval.json`.

What's indexed (`services/knowledge`): code structure at HEAD (functions, methods, closures, types, module variables; calls and uses; HTTP client calls joined to the handlers that serve them), every commit with the symbols it changed, and past incidents with the commit that caused and the commit that fixed each. Message + diff per changed file, and every symbol's source, are embedded into Qdrant with `BAAI/bge-small-en-v1.5`, run locally.

The question asked of it: **given one incident fingerprint, which commit caused it?** To make that non-trivial, `scripts/shop.py init BUG` now builds a 23-commit history: 11 feature commits (`demo/history/`), the other five bugs as past regressions each followed by its fix, the bug, then 1 to 3 unrelated commits. The final tree is unchanged, so the Phase 2 results above still hold (`make demo-check` and `make e2e-demo` re-run, all pass).

Four rankers, on the 10 incident fingerprints the 6 bugs produce:

| Ranker | How | hit@1 | hit@3 | MRR |
|---|---|---|---|---|
| recency | newest commit first | 0/10 | 7/10 | 0.36 |
| vector-only | incident text vs. commit chunks in Qdrant | 0/10 | 5/10 | 0.27 |
| **graph** | commits that changed code within 5 hops of the failing frames in Neo4j; score = 0.5^hops × 0.8^(commits since) | **5/10** | **9/10** | **0.72** |
| graph + vector | reciprocal rank fusion of the two | 5/10 | 6/10 | 0.62 |

The half that needs multi-hop reasoning, where the error surfaces in a different service from the commit that caused it:

| Ranker | hit@1 | hit@3 | MRR |
|---|---|---|---|
| recency | 0/5 | 3/5 | 0.33 |
| vector-only | 0/5 | 2/5 | 0.19 |
| graph | 1/5 | 4/5 | 0.53 |
| graph + vector | 2/5 | 2/5 | 0.49 |

Rank of the bug commit among 23, per incident:

| Bug | Incident | Root cause is | Hops | recency | vector | graph | graph + vector |
|---|---|---|---|---|---|---|---|
| inventory-409-nil-deref | orders: HTTPStatusError | another service | 2 | 2 | 3 | 1 | 1 |
| inventory-409-nil-deref | inventory: panic | same service | 0 | 2 | 2 | 1 | 1 |
| inventory-lookup-dedupe-oob | inventory: panic | same service | 0 | 3 | 9 | 1 | 4 |
| inventory-lookup-dedupe-oob | orders: HTTPStatusError | another service | 3 | 3 | 20 | 2 | 10 |
| inventory-reserve-field-rename | orders: KeyError | another service | 3 | 4 | 3 | 2 | 1 |
| orders-coupon-guard | orders: AttributeError | same service | 0 | 2 | 2 | 1 | 1 |
| orders-currency-lower | orders: HTTPStatusError | same service | 0 | 3 | 7 | 1 | 2 |
| orders-currency-lower | payments: KeyError | another service | 3 | 3 | 5 | 2 | 4 |
| payments-float-fee | payments: TypeError | same service | 1 | 4 | 2 | 2 | 1 |
| payments-float-fee | orders: HTTPStatusError | another service | 4 | 4 | 19 | 6 | 11 |

The multi-hop query, for `orders: KeyError: 'reserved_qty'` (the failing frame is in orders, the cause is a struct tag in inventory):

```
orders/clients.py::reserve -[CALLS_ENDPOINT]-> inventory POST /reserve <-[HANDLES]- inventory/main.go::routes.func3
  -[USES]-> inventory/main.go::reserveResp <-[MODIFIES]- 4c247b5 inventory: rename reserved_qty to reserved in /reserve response
```

Cost: indexing one history (23 commits, 98 symbols, 142 chunks) takes 1.2 s to extract, 0.1 s to load Neo4j and 2.9 s to embed. A query takes 14 ms vector-only, 38 ms graph (medians).

Takeaways:
- The graph ranker puts the culprit in the top 3 for 9 of 10 incidents; vector-only manages 5, and is worse than "blame the newest commit". An error message shares few words with the diff that caused it, and the one commit containing every file (the initial import) is vector-only's top result for 6 of the 10 queries.
- Fusing the two is worse than the graph alone (MRR 0.62 vs. 0.72): on the two inventory-lookup incidents and one payments-float-fee incident the vector ranks are 9, 20 and 19 and drag a graph rank of 1, 2 and 6 down. It lifts the culprit from 2nd to 1st in two cases (`KeyError: 'reserved_qty'` and the Decimal × float `TypeError`), both errors whose wording appears in the culprit's diff. Rank fusion with equal weights is the wrong combination; Phase 5 should let the graph pick the candidates and use text only to break ties.
- The graph ranker's five misses have two causes. In three, a newer, unrelated commit sits nearer the failing frame ("payments: log declined charges" twice, the `[]`-instead-of-null change once). In the other two, including the rank-6 miss with the longest path (4 hops), the top suspect is the *fix* of a past bug in `orders/clients.py::charge`: recent, close, and no longer a change at all once paired with the commit it reverts.
- The hop and age decays (0.5, 0.8) were fixed before the first run and not tuned. Across a 3×3 grid around them the graph ranker's MRR ranges 0.54 to 0.72 and hit@3 from 6/10 to 9/10; the low end is age decay 0.9 with hop decay 0.3, so the result depends on weighting recent commits fairly heavily.
- Past incidents are loaded and linked (8 or 9 per history) and can be looked up by fingerprint or by text, but aren't used for ranking yet. The fingerprint lookup did find the earlier incident both times a fingerprint recurred: orders' `charge` 500, caused once by each of two different bugs, so the past cause there is a lead, not the answer.
- This is 10 queries from 6 bugs on a 98-symbol repo whose history we wrote. It shows the pieces work and which way the comparison leans; the 50-bug golden set in Phase 7 is the measurement to trust.

Known limits, in the order they'd probably pay off:
- A bug and its later fix both rank as suspects although together they change nothing. History isn't revert-aware.
- There's no deploy or onset time, so "recent" means commit order. Knowing when a fingerprint first appeared would cut the candidate list directly.
- Calls are resolved by name, without types: a method call on an arbitrary object resolves only if the method name is unique in the repo. Go HTTP clients aren't detected, and a service is assumed to be a top-level directory whose callers name it `<SERVICE>_URL`.
- Each commit's tree is extracted in full to map its changed lines to symbols. Fine at this size, wasteful on a large repo.
- One repo at a time: `kg index` replaces the graph and the collection.
- The embedding model is small and general-purpose; a code-specific one wasn't tried.
