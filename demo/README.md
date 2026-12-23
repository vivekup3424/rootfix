# Demo target system

`shop/` is the codebase Rootfix diagnoses and patches: three services
(`inventory` in Go, `orders` and `payments` in Python) that call each other and
ship their logs, real tracebacks included, to the ingest API. See
[shop/README.md](shop/README.md).

`bugs/` is the catalog of known bugs. Each bug is:

| File | What |
|---|---|
| `bug.patch` | the change that introduces the bug, applied as a normal-looking commit |
| `bug.json` | commit message, the message of its fix, category, root cause (service, file, symbol), expected log symptoms |
| hidden test | fails while the bug is present, passes once it's fixed; never shown to the agent |

The visible test suite passes with every bug applied, as a bug that reached
production would. Grading a fix = visible tests still pass (nothing broke) and
the hidden test passes (the bug is gone), the same split as SWE-bench's
PASS_TO_PASS / FAIL_TO_PASS. Hidden tests accept a fix in either service where
that's legitimate; the API-contract bug must be fixed at the producer.

`history/` holds 11 small feature commits as patches (`history.json` has their
messages and authors). Applied in order to the base tree they produce exactly
`shop/`.

`scripts/shop.py` copies `shop/` to `.work/shop` as a standalone git repo and
rebuilds that history around the bug, so the bug commit sits among others like
a real regression: the feature commits, each *other* catalog bug as a past
regression followed by its fix (`fix_message` in `bug.json`), the bug, then one
to three unrelated commits on top. Dates and authors are fixed, so the same
bug always yields the same commit ids. Which commit is the bug is recorded in
`.work/shop.json`, outside the repo.

```bash
scripts/shop.py init payments-float-fee   # .work/shop = 23 commits, the bug 3 back from HEAD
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
`bug.json` and a hidden test, then `scripts/shop.py check <id>`. The patch must
also apply before the last three patches in `history/` (keep clear of the lines
they touch); `scripts/shop.py init <id>` fails loudly if it doesn't.
