import assert from 'node:assert/strict'
import { test } from 'node:test'

import { TABS, emptyTabText } from '../src/tabs.ts'

test('the card always has its six tabs, in order', () => {
  assert.deepEqual(
    TABS.map((tab) => tab.label),
    ['About', 'Logos', 'Colors', 'Fonts', 'Images', 'Brand voice'],
  )
})

test('a brand with no data gets a placeholder on every asset tab', () => {
  const expected = {
    logos: 'There are no logos for this brand yet.',
    colors: 'There are no colors for this brand yet.',
    fonts: 'There are no fonts for this brand yet.',
    images: 'There are no images for this brand yet.',
  }
  assert.deepEqual(emptyTabText({}), expected)
  assert.deepEqual(emptyTabText({ logos: [], colors: [], fonts: [], images: [] }), expected)
  assert.deepEqual(emptyTabText({ logos: null, colors: null, fonts: null, images: null }), expected)
})

test('an asset with no file to load counts as missing', () => {
  const text = emptyTabText({
    logos: [{ formats: [] }, { formats: [{ src: '' }] }],
    images: [{ formats: [] }, {}],
    fonts: [{ name: null }, { name: '' }],
  })
  assert.equal(text.logos, 'There are no logos for this brand yet.')
  assert.equal(text.images, 'There are no images for this brand yet.')
  assert.equal(text.fonts, 'There are no fonts for this brand yet.')
})

test('a tab with something to show gets no placeholder', () => {
  const src = 'https://cdn.brandfetch.io/acme.example/logo.svg'
  assert.deepEqual(
    emptyTabText({
      logos: [{ formats: [] }, { formats: [{ src }] }],
      colors: [{ hex: '#112233' }],
      fonts: [{ name: 'Inter' }],
      images: [{ formats: [{ src }] }],
    }),
    {},
  )
})
