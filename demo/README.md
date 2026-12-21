# Demo target system

`shop/` is the codebase Rootfix diagnoses and patches: three services
(`inventory` in Go, `orders` and `payments` in Python) that call each other and
ship their logs, real tracebacks included, to the ingest API. See
[shop/README.md](shop/README.md).

`bugs/` is the catalog of known bugs. Each bug is:

| File | What |
|---|---|
| `bug.patch` | the change that introduces the bug, applied as a normal-looking commit |
| `bug.json` | commit message, category, root cause (service, file, symbol), expected log symptoms |
| hidden test | fails while the bug is present, passes once it's fixed; never shown to the agent |

The visible test suite passes with every bug applied, as a bug that reached
production would. Grading a fix = visible tests still pass (nothing broke) and
the hidden test passes (the bug is gone), the same split as SWE-bench's
PASS_TO_PASS / FAIL_TO_PASS. Hidden tests accept a fix in either service where
that's legitimate; the API-contract bug must be fixed at the producer.

`scripts/shop.py` copies `shop/` to `.work/shop` as a standalone git repo, so
the bug commit sits in history like a real regression:

```bash
scripts/shop.py init payments-float-fee   # .work/shop = clean commit + bug commit
scripts/shop.py up                        # run the services (logs: .work/logs/)
scripts/shop.py traffic -n 400            # seeded order traffic
scripts/shop.py down
scripts/shop.py grade payments-float-fee  # visible + hidden tests on .work/shop
```

| Bug | Category | Surfaces in | Root cause in |
|---|---|---|---|
| inventory-reserve-field-rename | cross-service | orders (KeyError) | inventory |
| inventory-lookup-dedupe-oob | cascading | inventory (panic) + orders (500) | inventory |
| inventory-409-nil-deref | error path only | inventory (panic) + orders (500), once stock runs out | inventory |
| payments-float-fee | single service | payments (TypeError) + orders (500) | payments |
| orders-coupon-guard | input-dependent | orders (AttributeError), unknown coupons only | orders |
| orders-currency-lower | cross-service | payments (KeyError) + orders (500) | orders |

To add a bug: change `.work/shop`, `git diff > demo/bugs/<id>/bug.patch`, write
`bug.json` and a hidden test, then `scripts/shop.py check <id>`.
