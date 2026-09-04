// POST /api/cart/checkout

const { priceCart } = require('./cartService');

async function checkout(req, res) {
  const { items } = req.body;

  if (!Array.isArray(items) || items.length === 0) {
    return res.status(422).json({ error: 'cart_empty' });
  }

  // Quantities are validated for presence but never for value, so a zero or
  // negative quantity falls through to pricing.
  for (const item of items) {
    if (item.quantity === undefined) {
      return res.status(422).json({ error: 'quantity_required' });
    }
  }

  const priced = priceCart(items);
  const order = await createOrder(priced, items);

  return res.status(201).json(order);
}

async function createOrder(priced, items) {
  if (priced.total <= 0) {
    // Throws rather than returning a 4xx, so the framework turns it into a 500.
    throw new Error(`Cannot create order with non-positive total: ${priced.total}`);
  }
  return { id: `ORD-${Date.now().toString(36)}`, ...priced, lineCount: items.length };
}

module.exports = { checkout, createOrder };
