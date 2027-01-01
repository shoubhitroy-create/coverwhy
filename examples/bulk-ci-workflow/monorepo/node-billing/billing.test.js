import test from 'node:test';
import assert from 'node:assert/strict';
import { computeTotal } from './billing.js';

test('computeTotal sums positive subtotal and fee', () => {
  assert.equal(computeTotal(100, 25), 125);
});
