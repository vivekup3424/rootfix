# Rootfix — Architecture

An event-driven multi-agent system: live error logs in → root cause diagnosed →
Jira ticket opened → validated GitHub PR drafted → human approves.

```
 apps ──HTTP──▶ ingest (FastAPI) ──▶ Kafka: logs.raw
                                         │
                                         ▼
                              logparser (Go)  normalize · fingerprint · dedupe
                                         │
                                         ▼
                                  Kafka: logs.parsed
                                         │
                                         ▼
                        router: local SLM (llama.cpp, LoRA)  ── noise ──▶ drop / metrics
                                         │ actionable
                                         ▼
                Kafka: incidents ──▶ Triage Agent (LangGraph)
                                         │  GraphRAG: Neo4j (code/commit/incident graph)
                                         │           + Qdrant (embeddings)
                                         │  tools via MCP: github-mcp, jira-mcp
                                         ▼  A2A delegate
                                   Patch Agent (LangGraph)
                                         │ draft patch → run tests in sandbox → loop
                                         ▼
                              Human approval (interrupt) ──▶ open PR + update Jira
```

## Components

| Component | Tech | Status |
|---|---|---|
| Event ingestion | FastAPI + Kafka (Redpanda locally) | ✅ Phase 1 |
| Log parsing / dedupe | Go (franz-go) | ✅ Phase 1 |
| Demo target system | 3-service shop (Go + FastAPI) with a 6-bug catalog and hidden-test grading (`demo/`) | ✅ Phase 2 |
| Knowledge graph + vectors | Neo4j + Qdrant, loaded by `services/knowledge` (Python `ast`, Go `go/ast`, git; local `bge-small` embeddings) | ✅ Phase 3 |
| MCP servers | Python MCP SDK: GitHub, Jira, graph-query | Phase 4 |
| Agents | LangGraph (Triage, Patch), A2A between them | Phase 5 |
| Frontier LLM | Claude (`claude-opus-5-5`) via the Anthropic SDK | Phase 5 |
| SLM router | Qwen/Llama 3B–8B, LoRA (MLX on Apple Silicon) → GGUF Q4 → llama.cpp | Phase 6 |
| Evals and observability | Golden bug set, DeepEval/RAGAS, Langfuse, MLflow, CI | Phase 7 |
| Deploy | Docker → Kubernetes (kind locally) | Phase 8 |

## Event contracts

`logs.raw` (key = service)
```json
{"service":"orders","level":"ERROR","message":"...","timestamp":"RFC3339",
 "trace_id":"optional","attrs":{}}
```

`logs.parsed` (key = fingerprint)
```json
{"fingerprint":"sha1","service":"orders","level":"ERROR","exc_type":"KeyError",
 "template":"normalized message","frames":[{"file":"","line":0,"func":"","in_app":true}],
 "sample":{...raw event...},"count":1,"first_seen":"","last_seen":"","kind":"first|rollup"}
```

Fingerprint = sha1(service | exc_type | template | key frame), where the key
frame is the innermost in-app frame (not stdlib, runtime or site-packages; Go
stacks cut at `panic(...)`, Python chains reduced to the last traceback), as
the last two path elements plus function name. Line numbers are excluded so a
fingerprint survives unrelated edits.

## Knowledge graph

Built by `python -m kg index <checkout>` from the code at HEAD and the full git history.

```
(:Service)<-[:IN_SERVICE]-(:File)<-[:DEFINED_IN]-(:Symbol)
(:Symbol)-[:CALLS|USES|CONTAINS]->(:Symbol)
(:Symbol)-[:CALLS_ENDPOINT]->(:Endpoint)<-[:HANDLES]-(:Symbol)      the cross-service edge
(:Commit)-[:MODIFIES {lines}]->(:Symbol)    (:Commit)-[:TOUCHES]->(:File)    (:Commit)-[:PARENT]->(:Commit)
(:Incident)-[:RAISED_IN {depth}]->(:Symbol)    (:Incident)-[:CAUSED_BY|FIXED_BY]->(:Commit)
```

- A Symbol is a function, method, closure, class/type or module-level variable, with id `path::name`
  (`orders/clients.py::reserve`, `inventory/main.go::routes.func3`). Go closures carry the names the runtime
  prints in stack traces.
- A changed line belongs to the innermost symbol around it, in the tree of the commit that owns the line
  (added lines: the commit's tree; removed lines: its parent's). Symbols deleted since stay, marked `removed`.
- A stack frame resolves to a symbol by file-path suffix, then by name if unique in the file, else by line.
- Qdrant holds one collection of chunks, told apart by payload `kind`: `code` (a symbol's source),
  `commit` (message + diff, one per changed file), `incident` (exception line + in-app frames).

Suspect commits for an incident = commits that MODIFY a symbol within 5 hops (any direction, over
CALLS, USES, CONTAINS, CALLS_ENDPOINT, HANDLES) of the incident's in-app frames, scored
0.5^distance × 0.8^(commits since). Measured against vector-only retrieval in [ROADMAP.md](ROADMAP.md).

## Design rules
- Every claim in the README (cost, latency, accuracy) comes from a committed eval run.
- Agents never push to a default branch; PR creation sits behind a human-approval interrupt.
- MCP servers own credentials; agents see tools, not tokens.
