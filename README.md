# Rootfix

Autonomous DevOps and code-remediation agent. It ingests live error logs, finds
the root cause across a codebase and past incidents, opens a Jira ticket, and
drafts a validated GitHub pull request that a human approves.

- Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Roadmap: [docs/ROADMAP.md](docs/ROADMAP.md)

## Quick start

```bash
make up          # Redpanda (Kafka), Neo4j, Qdrant, Postgres, ingest, logparser
make loggen      # 2,000 synthetic events: 80% INFO noise, 3 repeating bugs
make tail-parsed # deduplicated, fingerprinted error events
make setup       # one-time: venvs for the tests and the knowledge service
make test        # Go + Python unit tests
make e2e         # dedupe check + throughput benchmark (results: docs/ROADMAP.md)
```

Demo target system (Phase 2): a 3-service shop with injectable bugs, see
[demo/README.md](demo/README.md).

```bash
scripts/shop.py list                      # the bug catalog
make demo-run BUG=orders-currency-lower   # run the shop with a bug, summarize its errors
make demo-check                           # all bugs: symptoms + hidden-test grading
make e2e-demo                             # through ingest -> Kafka -> logparser
```

Knowledge graph (Phase 3): code, commits and past incidents in Neo4j, text chunks in Qdrant.

```bash
make kg-setup                             # one-time: venv with the Neo4j/Qdrant clients and a local embedding model
scripts/shop.py init payments-float-fee   # a 23-commit shop history with the bug somewhere in it
make kg-index                             # index .work/shop (REPO=path for another checkout)
make kg-eval                              # which commit caused each incident? vector-only vs. graph
```

| Service | Port |
|---|---|
| ingest API | http://localhost:8000/docs |
| Kafka (external) | localhost:19092 |
| Neo4j browser | http://localhost:7474 (neo4j / rootfix-dev) |
| Qdrant | http://localhost:6333/dashboard |
