# Services

One row per running part of the product. EXAMPLE CONTENT: replace it with the real services.

| Service | What it does | How to tell it is healthy | If it is down |
|---|---|---|---|
| api | Accepts requests from channels and partners | `GET /health` answers 200 within a second | No requests are accepted; channels show an error |
| settlement-worker | Posts settled transactions to accounts | Its queue length stays near zero | Transactions stay "pending"; nothing is lost |
| scheduler | Starts the end-of-day jobs | The last run of each job is today's | Reports and reconciliation are late |
