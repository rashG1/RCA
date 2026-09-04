# Simple Shop — a worked example

A deliberately tiny project you can read in about a minute, with **two planted
bugs** and the failures they produce. It exists so you can watch RCA Copilot
trace a failing test to a specific line before pointing it at anything real.

```bash
rca doctor  -c examples/simple-shop/rca.yaml                      # what is plugged in
rca plan    examples/simple-shop/results.json -c examples/simple-shop/rca.yaml   # free
rca analyze examples/simple-shop/results.json -c examples/simple-shop/rca.yaml
```

## What is here

```
app/cartService.js       pricing logic            ← bug 1
app/checkoutRoute.js     the HTTP handler         ← bug 2
specs/checkout-rules.md  the product spec         ← the source of truth
openapi.yaml             the API contract
component_map.yaml       route → service → logs → source
e2e/checkout.spec.js     the Playwright tests
results.json             a failed run (2 failures, 1 pass)
rca.yaml                 about the smallest useful config
```

## The two bugs

**1 — an off-by-one on a threshold.** `cartService.shippingFor` uses `>` where
the specification says "£50 **or more**". An order of exactly £50 is charged
£4.99. The test fails with `Expected: 0, Received: 4.99`.

This is the case where **the specification decides the answer**. Nothing in the
code or the test is self-evidently wrong — `>` is perfectly reasonable code, and
the test's expectation is just an assertion. Only the spec settles which one is
out of line. Without a spec source, the best any tool can say is "these two
disagree".

**2 — a missing validation branch.** `checkoutRoute.checkout` validates that a
quantity is *present* but never that it is *positive*, so a zero-quantity line
falls through to pricing, produces a zero total, and `createOrder` throws — a
500 where the spec mandates a 422.

This is the case where **the API contract decides the answer**. `openapi.yaml`
documents `201` and `422` for this endpoint and no `500`, so the 500 is a
contract violation by definition. That conclusion needs no reasoning at all,
which is why it comes back `confirmed`.

## What it should produce

```
Findings
Tests  Fault domain    Confidence  Root cause
    1  product defect  confirmed   cartService.shippingFor uses a strict `>` against
                                   the £50 threshold, so an order of exactly £50 is
                                   charged £4.99 instead of shipping free
    1  product defect  confirmed   shop-checkout validates quantity for presence but
                                   never for value, so a zero-quantity line falls
                                   through to pricing and order construction throws,
                                   producing a 500 where the spec mandates 422

  spend   4 calls · $0.00 (subscription) · ~155s
```

## Things worth noticing

**The two failures are routed differently.** The assertion mismatch leads with
the specification; the 500 leads with the API catalog and logs. That is the
taxonomy doing its job — a timeout and a 5xx need different investigations.

**Triage cost nothing.** Both clusters were classified by deterministic rules;
no model was consulted before the planning stage.

**Two sources are unplugged.** CloudWatch and Confluence are off in
`rca.yaml`. The run proceeds without them and records the gap, which is exactly
what happens on a real project you have not finished wiring up.

**Try breaking it.** Change `>` to `>=` in `cartService.js` and re-run — the
first finding should change character entirely, because the evidence changed.
Or set `sources.product_specs.enabled: false` and watch the first finding drop
from `confirmed` to `possible`: without the spec, the system can no longer tell
which side of the disagreement is wrong, and it says so rather than guessing.
