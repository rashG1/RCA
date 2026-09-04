# Deal Splitting — Functional Specification

Version 4.2 · Owner: Trading Platform · Status: Approved

## Purpose

A *split* divides a single executed deal across two or more counterparties. Each
resulting portion is a **leg**. Splitting exists so that a block trade executed
by one trader can be allocated to several funds without re-executing in the
market.

## Preconditions

A deal may be split only when all of the following hold:

- The deal is in state `EXECUTED`. Deals in `PENDING`, `CANCELLED` or any
  terminal state are not splittable.
- The trader holds the `deal:split` permission for the deal's book.
- The system is not in `MAINTENANCE` state. During maintenance all mutating
  trade operations are rejected.
- The sum of requested leg notionals equals the parent deal's notional exactly.
  Partial splits that do not sum to the parent are rejected.

## Split operation

`POST /api/v1/deals/{dealId}/split` accepts a list of legs, each carrying a
counterparty identifier and a notional amount.

On success the endpoint returns `200` with the parent deal moved to state
`SPLIT` and each created leg in state `PENDING_SETTLEMENT`.

Documented failure responses:

- `409 Conflict` — the deal is not in `EXECUTED` state, or has already been split.
- `422 Unprocessable Entity` — leg notionals do not sum to the parent notional.
- `403 Forbidden` — the trader lacks `deal:split`, or the system is in maintenance.

The endpoint does not return `500` under any documented condition. A `500` from
this endpoint always indicates a defect.

## Settlement of split deals

This is the part most frequently misunderstood, and the source of most
incidents involving splits.

**Every leg settles independently.** Each leg is acknowledged separately by its
counterparty and moves `PENDING_SETTLEMENT → CONFIRMED → SETTLED` on its own
timeline. Legs do not settle as a group and one leg reaching `SETTLED` says
nothing about the others.

**A split deal reaches a terminal state only when _all_ of its legs have
settled.** The parent deal transitions `SPLIT → SETTLED` if and only if every
leg is in state `SETTLED`. If any leg is in any other state, the parent remains
`SPLIT`. This is a hard invariant: a parent deal in `SETTLED` with an
unsettled leg is a data-integrity violation and must page the on-call engineer.

**Settlement is asynchronous.** Acknowledgement arrives from counterparties over
a message queue. The 99th-percentile time from split to full settlement is
**8 seconds** in production and up to **20 seconds** in staging, where the
counterparty simulator batches acknowledgements on a 5-second cycle.

Any client waiting for a split deal to settle must poll or subscribe until the
parent reports `SETTLED`; assuming settlement completes synchronously with the
split call is incorrect and will produce intermittent failures.

## Notifications

When a leg settles, a `settlement.leg.settled` event is published. When the
parent settles, `settlement.deal.settled` is published. Consumers must not
assume the parent event implies anything about individual leg ordering.

## Audit

Every state transition is written to the audit log with the correlation id of
the originating request. Correlation ids propagate from the inbound HTTP header
`x-correlation-id` through every downstream service and message, and are the
supported way to trace a single split end to end.
