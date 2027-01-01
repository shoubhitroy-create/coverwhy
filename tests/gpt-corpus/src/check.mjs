import {test} from 'node:test';
import assert from 'node:assert/strict';
import {pick} from './choice.mjs';
test('price selection', () => {
    assert.equal(pick(process.env.POSITIVE === 'yes' ? 1 : 0), 4);
});
