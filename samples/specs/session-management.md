# Session Management — Functional Specification

Version 2.8 · Owner: Platform Security · Status: Approved

## Session lifetime

A trader session is created on successful login and is valid for **15 minutes
of inactivity**. Every authenticated request resets the inactivity timer. The
absolute maximum session lifetime is **8 hours** regardless of activity, after
which re-authentication is required.

Sessions are represented as a signed JWT in the `Authorization: Bearer` header.
The token carries `sub` (trader id), `book` (the trading book), `scopes`, and
`exp`.

## Expiry behaviour

An expired session produces `401 Unauthorized` with body
`{"error": "session_expired"}`. A valid session lacking the required scope
produces `403 Forbidden` with `{"error": "insufficient_scope"}`.

These two are frequently confused. `401` means *we do not know who you are any
more*; `403` means *we know exactly who you are and you may not do this*. Test
suites that retry on `401` but not `403` are correct; the reverse is not.

## Refresh

`POST /api/v1/sessions/refresh` exchanges a session that is valid but within 2
minutes of expiry for a new one. Refreshing an already-expired session fails
with `401`; there is no grace period.

## Maintenance mode

When the system is placed in `MAINTENANCE` via
`POST /api/v1/admin/system-state`, existing sessions remain valid but all
mutating operations return `403` with `{"error": "maintenance_mode"}`. Read
operations continue to succeed.

**Entering maintenance is not instantaneous.** The state change is propagated to
each service through the configuration bus and takes up to **3 seconds** to
apply everywhere. A client that sets maintenance and immediately asserts that a
mutating call is rejected may observe the call succeeding. The
`GET /api/v1/admin/system-state` endpoint reports `applied: true` only once
every service has acknowledged the change, and clients that need determinism
must poll it.

## Concurrent sessions

A trader may hold at most **3 concurrent sessions**. Creating a fourth
invalidates the oldest. Automated suites that log in repeatedly without logging
out will silently invalidate their own earlier sessions — a common cause of
`401` failures in long parallel test runs that have nothing to do with expiry.
