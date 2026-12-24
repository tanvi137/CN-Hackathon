import { afterEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { clearPendingInvitation, readPendingInvitation, rememberInvitation } from '../src/services/pendingInvitation.js'

afterEach(() => {
  clearPendingInvitation()
  delete globalThis.window
})

test('invitation survives a same-tab navigation and is cleared on completion', () => {
  const storage = new Map()
  globalThis.window = { sessionStorage: {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  } }
  rememberInvitation('synthetic-invitation')
  assert.equal(readPendingInvitation(), 'synthetic-invitation')
  clearPendingInvitation()
  assert.equal(readPendingInvitation(), null)
  assert.equal(storage.size, 0)
})
