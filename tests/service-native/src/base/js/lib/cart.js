'use strict';

function total(items) {
  let sum = 0;
  for (const item of items) {
    sum += item.price * (item.count || 1);
  }
  return sum;
}

function coupon(sum, code) {
  if (code === 'TEN') {
    return sum - 10;
  }
  return sum;
}

module.exports = { total, coupon };
