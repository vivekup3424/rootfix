# shop

A small storefront used as the target system for Rootfix. Three services:

| Service | Lang | Port | Does |
|---|---|---|---|
| inventory | Go | 8101 | catalog, prices, stock reservations |
| orders | Python (FastAPI) | 8102 | prices an order, reserves stock, charges payment |
| payments | Python (FastAPI) | 8103 | currency conversion, fees, charge limits |

`orders` calls `inventory` and `payments`, forwarding `X-Trace-Id`. Every
service ships its logs (with tracebacks/panic stacks) to `INGEST_URL` and/or
appends them to `LOG_FILE` as NDJSON.

```bash
pip install -r requirements.txt
cd inventory && go test ./... && cd ..
python -m pytest -q
```
