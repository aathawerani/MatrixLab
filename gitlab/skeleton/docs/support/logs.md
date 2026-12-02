# Logs

Where each service writes, and what a line looks like. EXAMPLE CONTENT: replace it.

| Service | Log | Kept for | Useful fields |
|---|---|---|---|
| api | `logs/api/api.log` | 30 days | `time`, `request_id`, `status`, `duration_ms` |
| settlement-worker | `logs/settlement/worker.log` | 90 days | `time`, `transaction_id`, `step`, `result` |
| scheduler | `logs/scheduler/jobs.log` | 90 days | `time`, `job`, `started`, `finished`, `result` |

## Following one request

Every request gets a `request_id`. It appears in the response header `X-Request-Id` and in
every log line that request causes, in every service. Ask for it first: with it, one search
finds the whole story.

## What logs never contain

Card numbers, passwords, tokens or personal identity numbers. If you see one in a log, report
it as a defect.
