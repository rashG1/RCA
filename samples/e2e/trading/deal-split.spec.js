// E2E coverage for deal splitting and settlement.
// Run: npx playwright test --reporter=json --output-file=results.json

const { test, expect } = require('@playwright/test');
const { createExecutedDeal, traderSession, waitForState } = require('../fixtures/trading-fixtures');

test.describe('Deal splitting', () => {
  let session;

  test.beforeEach(async ({ request }) => {
    session = await traderSession(request, { book: 'EQ-LONDON', scopes: ['deal:split'] });
  });

  test('split settles once both legs are acknowledged', async ({ request }) => {
    const deal = await createExecutedDeal(request, session, { notional: 1000000 });

    const response = await request.post(`/api/v1/deals/${deal.id}/split`, {
      headers: session.headers,
      data: {
        legs: [
          { counterpartyId: 'CPTY-ALPHA', notional: 600000 },
          { counterpartyId: 'CPTY-BETA', notional: 400000 },
        ],
      },
    });
    expect(response.status()).toBe(200);

    // The parent is terminal only when every leg has settled.
    const settlement = await waitForState(request, session, deal.id, 'SETTLED', { timeout: 20000 });
    expect(settlement.parent.state).toBe('SETTLED');
    expect(settlement.legs.every((leg) => leg.state === 'SETTLED')).toBe(true);
  });

  test('split is rejected while the system is in maintenance', async ({ request }) => {
    const deal = await createExecutedDeal(request, session, { notional: 500000 });

    await request.post('/api/v1/admin/system-state', {
      headers: session.headers,
      data: { state: 'MAINTENANCE' },
    });

    // NOTE: no wait for propagation here — see the spec on the configuration bus.
    const response = await request.post(`/api/v1/deals/${deal.id}/split`, {
      headers: session.headers,
      data: {
        legs: [
          { counterpartyId: 'CPTY-ALPHA', notional: 250000 },
          { counterpartyId: 'CPTY-BETA', notional: 250000 },
        ],
      },
    });
    expect(response.status()).toBe(403);
  });

  test('unbalanced legs are rejected', async ({ request }) => {
    const deal = await createExecutedDeal(request, session, { notional: 1000000 });

    const response = await request.post(`/api/v1/deals/${deal.id}/split`, {
      headers: session.headers,
      data: {
        legs: [
          { counterpartyId: 'CPTY-ALPHA', notional: 600000 },
          { counterpartyId: 'CPTY-BETA', notional: 300000 },
        ],
      },
    });
    expect(response.status()).toBe(422);
  });
});
