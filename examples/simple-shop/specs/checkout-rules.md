# Checkout Pricing Rules

Version 1.3 · Owner: Commerce · Status: Approved

## Shipping

Standard shipping is **£4.99**.

**Free shipping applies to orders of £50 or more.** The threshold is inclusive:
an order whose goods subtotal is exactly £50.00 ships free. This was changed
from "over £50" in version 1.2 after customer complaints about orders landing
one penny short.

The threshold is evaluated against the **goods subtotal**, before tax is added.
Tax must never push an order over the free-shipping line.

## Tax

VAT is 20%, applied to the goods subtotal only. Shipping is not taxed.

## Order total

`total = goods subtotal + tax + shipping`

All monetary values are rounded to two decimal places at the point of display.

## Validation

`POST /api/cart/checkout` rejects invalid carts before pricing them:

- An empty cart returns `422` with `{"error": "cart_empty"}`.
- A line without a quantity returns `422` with `{"error": "quantity_required"}`.
- **A line with a quantity of zero or less returns `422` with
  `{"error": "quantity_invalid"}`.** Quantities are positive integers.

A valid cart returns `201` with the priced order.

The endpoint has no documented `500` response. Any `500` from checkout is a
defect: validation failures must be rejected with a `422` before an order is
ever constructed.
