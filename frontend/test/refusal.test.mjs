import assert from 'node:assert/strict'
import test from 'node:test'
import { refusal } from '../src/lib/refusal.js'

test('a refused sign-in says what the server said, not that a session expired', () => {
  const out = refusal('That phone number and PIN do not match.', false)
  assert.equal(out.message, 'That phone number and PIN do not match.')
  assert.notEqual(out.message, 'Session expired')
  assert.equal(out.signOut, false, 'a mistyped PIN signed the worker out')
})

test('a refused sign-in with no reason still does not blame the session', () => {
  const out = refusal('', false)
  assert.match(out.message, /phone number and PIN/)
  assert.equal(out.signOut, false)
})

test('a token the server no longer accepts ends the session', () => {
  const out = refusal('Unknown user', true)
  assert.equal(out.message, 'Session expired')
  assert.equal(out.signOut, true)
})
