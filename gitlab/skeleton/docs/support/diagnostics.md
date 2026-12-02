# What to collect

For each kind of problem, what to ask for before escalating. EXAMPLE CONTENT: replace it.

## A request failed or was slow
1. The time, to the minute, and the time zone.
2. The `request_id` (response header `X-Request-Id`), or the transaction reference.
3. What the user saw: the exact message, and a screenshot of the whole screen including the
   address bar.
4. Whether it happens every time or sometimes.

## A transaction is stuck in "pending"
1. The transaction reference and its amount.
2. The lines for that `transaction_id` from the settlement worker's log.
3. The queue length shown on the operations page, with a screenshot.

## An end-of-day job did not finish
1. Which job, and the business date.
2. The scheduler log from the job's start to its last line.
3. Whether the job was started again by hand.

## Always
The product version and build the customer runs (it is on the About page and in the
inventory), and what changed recently: a deployment, a configuration change, a certificate.
