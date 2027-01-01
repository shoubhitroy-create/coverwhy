'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { coupon } = require('../lib/cart.js');

test('no coupon', () => {
  assert.strictEqual(coupon(5, ''), 5);
});

test('ten off', () => {
  assert.strictEqual(coupon(50, 'TEN'), 40);
});

test('coupon later', { skip: true }, () => {});
