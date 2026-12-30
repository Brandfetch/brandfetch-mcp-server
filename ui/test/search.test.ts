import assert from 'node:assert/strict'
import { test } from 'node:test'

import { parseSearchQuery, stepIndex } from '../src/search.ts'

test('a bare domain is a domain', () => {
  assert.deepEqual(parseSearchQuery('nike.com'), { value: 'nike.com', isDomain: true })
  assert.deepEqual(parseSearchQuery('  Nike.COM '), { value: 'nike.com', isDomain: true })
})

test('a URL is cut down to its hostname without www.', () => {
  assert.deepEqual(parseSearchQuery('https://www.nike.com/en/help'), {
    value: 'nike.com',
    isDomain: true,
  })
  assert.deepEqual(parseSearchQuery('nike.com/path'), { value: 'nike.com', isDomain: true })
  assert.deepEqual(parseSearchQuery('http://docs.stripe.com?x=1#top'), {
    value: 'docs.stripe.com',
    isDomain: true,
  })
})

test('plain text stays text', () => {
  assert.deepEqual(parseSearchQuery('nike'), { value: 'nike', isDomain: false })
  assert.deepEqual(parseSearchQuery(' stripe docs '), { value: 'stripe docs', isDomain: false })
  assert.deepEqual(parseSearchQuery(''), { value: '', isDomain: false })
})

test('an email address is not a domain', () => {
  // A full-width at sign, as pasted from some keyboards, counts too.
  assert.deepEqual(parseSearchQuery('a＠b.com'), { value: 'a＠b.com', isDomain: false })
  assert.deepEqual(parseSearchQuery('owner@brandfetch.test'), {
    value: 'owner@brandfetch.test',
    isDomain: false,
  })
})

test('other schemes, addresses and single labels are text', () => {
  for (const value of ['ftp://nike.com', 'mailto:nike.com', 'localhost', '127.0.0.1', 'nike.']) {
    assert.equal(parseSearchQuery(value).isDomain, false, value)
  }
})

test('arrow keys step through the rows and wrap', () => {
  assert.equal(stepIndex(0, 5, 1), 1)
  assert.equal(stepIndex(4, 5, 1), 0)
  assert.equal(stepIndex(0, 5, -1), 4)
  assert.equal(stepIndex(3, 5, -1), 2)
})

test('the first step goes to the nearest end, and no rows means no row', () => {
  assert.equal(stepIndex(-1, 5, 1), 0)
  assert.equal(stepIndex(-1, 5, -1), 4)
  assert.equal(stepIndex(-1, 0, 1), -1)
  assert.equal(stepIndex(2, 0, -1), -1)
})
