# Finding a request in the logs (example)

> A worked example for the fictional company.

Every request carries a `request_id`. Ask the person reporting the problem for it first: it is
in the response header `X-Request-Id`, and on the error screen.

1. Open the support pack for the version the customer runs:
   `Products/<product>/v<line>/<version>/Support/logs.md` lists each service's log.
2. Search each log for the `request_id`. The lines, in time order, are the whole story.
3. No `request_id`? Use the time to the minute and the transaction reference instead, as
   described in `diagnostics.md` of the same support pack.
