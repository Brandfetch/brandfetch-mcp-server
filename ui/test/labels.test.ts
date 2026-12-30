import assert from 'node:assert/strict'
import { test } from 'node:test'

import { assetName, voiceErrorDetail } from '../src/labels.ts'

test('a logo or symbol is named with its theme', () => {
  assert.equal(assetName('Airbnb', 'logo', 'dark', 'asset'), "Airbnb's dark logo")
  assert.equal(assetName('Airbnb', 'symbol', 'light', 'asset'), "Airbnb's light symbol")
  assert.equal(assetName('Airbnb', 'logo', null, 'asset'), "Airbnb's logo")
})

test('an icon, image or other asset is named without its theme', () => {
  assert.equal(assetName('Airbnb', 'icon', 'dark', 'asset'), "Airbnb's icon")
  assert.equal(assetName('Airbnb', 'banner', 'light', 'image'), "Airbnb's banner")
  assert.equal(assetName('Airbnb', 'other', 'dark', 'asset'), "Airbnb's asset")
  assert.equal(assetName('Airbnb', 'other', undefined, 'image'), "Airbnb's image")
})

test('a brand with no name gets the capitalised asset alone', () => {
  assert.equal(assetName(undefined, 'icon', 'dark', 'asset'), 'Icon')
  assert.equal(assetName('', 'logo', 'dark', 'asset'), 'Dark logo')
})

test('an unavailable Brand Context API is named as such', () => {
  const detail = 'The Brand Context API is temporarily unavailable.'
  assert.equal(voiceErrorDetail('Brandfetch API error (503): upstream timeout'), detail)
  assert.equal(voiceErrorDetail('Service Temporarily Unavailable'), detail)
})

test('any other failure gets the generic line, never the raw error', () => {
  for (const error of [
    'Brandfetch API error (500): boom',
    'Unauthorized: invalid or missing API key.',
    'Brandfetch API error (15030): not a status',
    '',
  ]) {
    assert.equal(voiceErrorDetail(error), 'Try again in a moment.')
  }
})
