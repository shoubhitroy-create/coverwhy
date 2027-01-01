'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { total } = require('../lib/cart.js');

test('total uses counts', () => {
  assert.strictEqual(total([{ price: 2, count: 3 }]), 6);
});
