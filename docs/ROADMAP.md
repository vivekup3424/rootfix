# Roadmap

Each phase ends with something runnable and a measured result.

| # | Phase | Done when |
|---|---|---|
| 0 | ✅ Skeleton, compose infra, docs | `make up` brings up Kafka (Redpanda), Neo4j, Qdrant, Postgres |
| 1 | ✅ Ingest (FastAPI) → Kafka → Go logparser | Synthetic log flood is deduped to one fingerprint per bug; parser throughput benchmarked |
| 2 | Demo target system + bug injector | 2–3 services in their own GitHub repo; a script injects a known bug and produces real tracebacks |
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
