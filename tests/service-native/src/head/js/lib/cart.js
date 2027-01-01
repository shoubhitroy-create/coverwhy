'use strict';

function total(items) {
  let sum = 0;
  for (const item of items) {
    sum += item.price * (item.count || 1);
  }
  return sum;
}

function coupon(sum, code) {
  if (code === 'FREE') {
    return 0;
  }
  if (code === 'TEN') {
    return sum - 10;
  }
  return sum;
}

function label(sum) {
  return sum > 100 ? 'large' : 'small';
}

module.exports = { total, coupon, label };
