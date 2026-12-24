// Invitation links are bearer secrets. Keep a short-lived, tab-scoped copy
// while the student signs in or follows a verification link in this tab.
const KEY = 'studio-pending-invitation'
const TTL = 60 * 60 * 1000
let memory = null

export function rememberInvitation(token) {
  if (!token) return
  memory = { token, expiresAt: Date.now() + TTL }
  try { window.sessionStorage.setItem(KEY, JSON.stringify(memory)) } catch { /* Memory remains available. */ }
}

export function readPendingInvitation() {
  let entry = memory
  try {
    const stored = window.sessionStorage.getItem(KEY)
    if (stored) entry = JSON.parse(stored)
  } catch { /* Use memory if storage is unavailable. */ }
  if (!entry || typeof entry.token !== 'string' || entry.expiresAt <= Date.now()) {
    clearPendingInvitation()
    return null
  }
  return entry.token
}

export function clearPendingInvitation() {
  memory = null
  try { window.sessionStorage.removeItem(KEY) } catch { /* Storage may be unavailable. */ }
}
