'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { total, label } = require('../lib/cart.js');

test('total uses counts', () => {
  assert.strictEqual(total([{ price: 2, count: 3 }]), 6);
});

test('label', () => {
  assert.strictEqual(label(1), 'small');
});
