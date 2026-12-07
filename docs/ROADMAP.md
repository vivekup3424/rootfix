# Roadmap

Each phase ends with something runnable and a measured result.

| # | Phase | Done when |
|---|---|---|
| 0 | Skeleton, compose infra, docs | `make up` brings up Kafka, Neo4j, Qdrant, Postgres |
| 1 | Ingest (FastAPI) → Kafka → Go logparser | Synthetic log flood is deduped to one fingerprint per bug; parser throughput benchmarked |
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
