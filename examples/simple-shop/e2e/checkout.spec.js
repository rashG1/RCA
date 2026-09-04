const { test, expect } = require('@playwright/test');

const CORRELATION = 'x-correlation-id';

function headers(id) {
  return { [CORRELATION]: id, 'Content-Type': 'application/json' };
}

test.describe('Checkout', () => {
  test('order of exactly 50 gets free shipping', async ({ request }) => {
    const correlationId = 'e2e-shop-4f19c2ab7d30';

    const response = await request.post('/api/cart/checkout', {
      headers: headers(correlationId),
      data: { items: [{ sku: 'SKU-100', price: 25.0, quantity: 2 }] },
    });

    expect(response.status()).toBe(201);
    const order = await response.json();

    // Spec 1.3: free shipping applies at £50 or more, inclusive.
    expect(order.shipping).toBe(0);
    expect(order.freeShipping).toBe(true);
  });

  test('order just over the threshold gets free shipping', async ({ request }) => {
    const response = await request.post('/api/cart/checkout', {
      headers: headers('e2e-shop-91bd0e5a2c47'),
      data: { items: [{ sku: 'SKU-100', price: 25.5, quantity: 2 }] },
    });

    const order = await response.json();
    expect(order.shipping).toBe(0);
  });

  test('zero quantity is rejected with 422', async ({ request }) => {
    const response = await request.post('/api/cart/checkout', {
      headers: headers('e2e-shop-c07e83fa1b96'),
      data: { items: [{ sku: 'SKU-100', price: 25.0, quantity: 0 }] },
    });

    expect(response.status()).toBe(422);
    expect((await response.json()).error).toBe('quantity_invalid');
  });
});
