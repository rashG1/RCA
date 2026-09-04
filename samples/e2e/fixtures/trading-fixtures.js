// Shared fixtures for the trading suite.
//
// Deliberately included in the sample data because in practice the bug is in the
// helper far more often than in the test that tripped over it — this is exactly
// the file the E2E connector follows imports to reach.

const CORRELATION_HEADER = 'x-correlation-id';

function newCorrelationId() {
  return 'e2e-' + Math.random().toString(16).slice(2) + Date.now().toString(16);
}

/** Log in and return headers carrying the session token and a correlation id. */
async function traderSession(request, { book, scopes }) {
  const correlationId = newCorrelationId();
  const response = await request.post('/api/v1/auth/login', {
    headers: { [CORRELATION_HEADER]: correlationId },
    data: {
      username: process.env.E2E_TRADER_USER,
      password: process.env.E2E_TRADER_PASSWORD,
      book,
      scopes,
    },
  });

  if (response.status() !== 200) {
    throw new Error(`Login failed with ${response.status()} (correlation ${correlationId})`);
  }

  const body = await response.json();
  return {
    token: body.token,
    correlationId,
    headers: {
      Authorization: `Bearer ${body.token}`,
      [CORRELATION_HEADER]: correlationId,
    },
  };
}

/** Create a deal already in EXECUTED state, ready to be split. */
async function createExecutedDeal(request, session, { notional }) {
  const response = await request.post('/api/v1/deals', {
    headers: session.headers,
    data: { notional, instrument: 'GB00B03MLX29', side: 'BUY', state: 'EXECUTED' },
  });

  if (response.status() !== 201) {
    throw new Error(
      `Deal setup failed with ${response.status()} (correlation ${session.correlationId})`
    );
  }
  return response.json();
}

/**
 * Poll settlement until the parent reaches `target`.
 *
 * Settlement is asynchronous; the staging counterparty simulator batches
 * acknowledgements on a 5 second cycle, so the default timeout must comfortably
 * exceed one full cycle.
 */
async function waitForState(request, session, dealId, target, { timeout = 20000 } = {}) {
  const deadline = Date.now() + timeout;
  let last = null;

  while (Date.now() < deadline) {
    const response = await request.get(`/api/v1/deals/${dealId}/settlement`, {
      headers: session.headers,
    });
    if (response.status() === 200) {
      last = await response.json();
      if (last.parent.state === target) return last;
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }

  throw new Error(
    `Timed out after ${timeout}ms waiting for deal ${dealId} to reach ${target}. ` +
      `Last observed: parent=${last ? last.parent.state : 'unknown'}, ` +
      `legs=${last ? last.legs.map((l) => l.state).join(',') : 'unknown'} ` +
      `(correlation ${session.correlationId})`
  );
}

module.exports = { traderSession, createExecutedDeal, waitForState, newCorrelationId };
