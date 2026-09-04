// Cart pricing for the sample shop.
//
// Small on purpose: this exists so you can watch RCA Copilot trace a failing
// test all the way to a specific line, in a codebase you can read in a minute.

const FREE_SHIPPING_THRESHOLD = 50.0;
const STANDARD_SHIPPING = 4.99;
const TAX_RATE = 0.2;

function subtotal(items) {
  return items.reduce((total, item) => total + item.price * item.quantity, 0);
}

function shippingFor(orderTotal) {
  // Spec: free shipping applies to orders of £50 OR MORE.
  return orderTotal > FREE_SHIPPING_THRESHOLD ? 0 : STANDARD_SHIPPING;
}

function priceCart(items) {
  const goods = subtotal(items);
  const tax = round(goods * TAX_RATE);
  const shipping = shippingFor(goods);

  return {
    goods: round(goods),
    tax,
    shipping,
    total: round(goods + tax + shipping),
    freeShipping: shipping === 0,
  };
}

function round(value) {
  return Math.round(value * 100) / 100;
}

module.exports = { priceCart, shippingFor, subtotal, FREE_SHIPPING_THRESHOLD };
