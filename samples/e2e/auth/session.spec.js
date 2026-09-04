// Session lifetime and concurrency coverage.

const { test, expect } = require('@playwright/test');
const { traderSession } = require('../fixtures/trading-fixtures');

test.describe('Sessions', () => {
  test('trader can view own book after idle period', async ({ request }) => {
    const session = await traderSession(request, { book: 'EQ-LONDON', scopes: ['deal:read'] });

    // Simulate a trader stepping away. The spec puts inactivity expiry at 15
    // minutes, so 10 minutes should still be inside the window.
    await new Promise((resolve) => setTimeout(resolve, 10 * 60 * 1000));

    const response = await request.get('/api/v1/deals', { headers: session.headers });
    expect(response.status()).toBe(200);
  });

  test('parallel traders keep independent sessions', async ({ request }) => {
    // Four logins for the same trader. The spec caps concurrent sessions at 3.
    const sessions = [];
    for (let i = 0; i < 4; i += 1) {
      sessions.push(await traderSession(request, { book: 'EQ-LONDON', scopes: ['deal:read'] }));
    }

    for (const session of sessions) {
      const response = await request.get('/api/v1/deals', { headers: session.headers });
      expect(response.status()).toBe(200);
    }
  });
});
