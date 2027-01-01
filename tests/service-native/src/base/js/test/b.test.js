'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { coupon } = require('../lib/cart.js');

test('no coupon', () => {
  assert.strictEqual(coupon(5, ''), 5);
});

test('coupon later', { skip: true }, () => {});
