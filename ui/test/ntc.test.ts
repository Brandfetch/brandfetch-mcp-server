import assert from 'node:assert/strict'
import { test } from 'node:test'

import { colorName } from '../src/ntc.ts'

test('names a colour the list holds by its exact hex', () => {
  assert.equal(colorName('#FFFFFF'), 'White')
  assert.equal(colorName('#000000'), 'Black')
})

test('names any other colour after the nearest one in the list', () => {
  assert.equal(colorName('#1ED760'), 'Malachite')
  assert.equal(colorName('#191414'), 'Cod Gray')
  assert.equal(colorName('#1DB954'), 'Mountain Meadow')
  assert.equal(colorName('#121212'), 'Cod Gray')
  assert.equal(colorName('#535353'), 'Emperor')
  assert.equal(colorName('#B3B3B3'), 'Nobel')
})

test('reads lowercase, shorthand and unprefixed hex', () => {
  assert.equal(colorName('#1ed760'), 'Malachite')
  assert.equal(colorName('fff'), 'White')
})

test('has no name for a value that is not a hex colour', () => {
  assert.equal(colorName('rgb(0, 0, 0)'), undefined)
  assert.equal(colorName(''), undefined)
})
