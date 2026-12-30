import assert from 'node:assert/strict'
import { test } from 'node:test'

import { isLightColor } from '../src/contrast.ts'

test('takes dark text where dark has the higher contrast', () => {
  assert.equal(isLightColor('#FFFFFF'), true)
  assert.equal(isLightColor('#1ED760'), true)
  assert.equal(isLightColor('#b3b3b3'), true)
  // Mid blue: white reads at about 2.9:1, dark at about 6.4:1.
  assert.equal(isLightColor('#509BF5'), true)
})

test('takes light text where light has the higher contrast', () => {
  assert.equal(isLightColor('#191414'), false)
  assert.equal(isLightColor('#535353'), false)
  assert.equal(isLightColor('#1A73E8'), false)
})

test('treats a value that is not a hex as dark', () => {
  assert.equal(isLightColor('rgb(0, 0, 0)'), false)
  assert.equal(isLightColor('#fff'), false)
})
