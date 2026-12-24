import { apiRequest } from './apiRequest.js'
const PARTICIPANT_TOKEN_KEY = 'mission-02-participant-token'
const JUDGE_TOKEN_KEY = 'mission-02-judge-token'
const ADMIN_TOKEN_KEY = 'mission-02-admin-token'
export const INVALID_CREDENTIALS_MESSAGE = 'Incorrect email or password.'
let volatileToken = null
let volatileJudgeToken = null
let volatileAdminToken = null

export function readParticipantToken() {
  try { return window.sessionStorage.getItem(PARTICIPANT_TOKEN_KEY) || volatileToken } catch { return volatileToken }
}

export function clearParticipantToken() {
  volatileToken = null
  try { window.sessionStorage.removeItem(PARTICIPANT_TOKEN_KEY) } catch { /* Storage may be unavailable. */ }
}

export function readJudgeToken() {
  try { return window.sessionStorage.getItem(JUDGE_TOKEN_KEY) || volatileJudgeToken } catch { return volatileJudgeToken }
}

export function clearJudgeToken() {
  volatileJudgeToken = null
  try { window.sessionStorage.removeItem(JUDGE_TOKEN_KEY) } catch { /* Storage may be unavailable. */ }
}

export function readAdminToken() {
  try { return window.sessionStorage.getItem(ADMIN_TOKEN_KEY) || volatileAdminToken } catch { return volatileAdminToken }
}

export function clearAdminToken() {
  volatileAdminToken = null
  try { window.sessionStorage.removeItem(ADMIN_TOKEN_KEY) } catch { /* Storage may be unavailable. */ }
}

function login(email, password, tokenKey) {
  const body = new URLSearchParams({ username: email, password })
  return request('/api/auth/login', {
    method: 'POST',
    token: null,
    body: body.toString(),
    encoded: true,
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  }).then((payload) => saveToken(payload, tokenKey)).catch((error) => {
    if (error.status === 401) error.message = INVALID_CREDENTIALS_MESSAGE
    throw error
  })
}

export function getAuthErrorMessage(error, fallback = 'Your sign-in details could not be verified.') {
  if (error?.status === 401) return INVALID_CREDENTIALS_MESSAGE
  return error?.message || fallback
}

export function handleInvalidLoginEmail(event, setError) {
  if (event.currentTarget.validity.typeMismatch) {
    event.preventDefault()
    setError(INVALID_CREDENTIALS_MESSAGE)
  }
}

async function request(path, { token = readParticipantToken(), body, formData, encoded = false, method = 'GET', headers = {}, includeHeaders = false } = {}) {
  return apiRequest(path, { token, body, formData, encoded, method, headers, includeHeaders })
}

function saveToken(payload, key = PARTICIPANT_TOKEN_KEY) {
  if (key === JUDGE_TOKEN_KEY) volatileJudgeToken = payload.access_token
  else if (key === ADMIN_TOKEN_KEY) volatileAdminToken = payload.access_token
  else volatileToken = payload.access_token
  try { window.sessionStorage.setItem(key, payload.access_token) } catch { /* Keep the token in memory for this view if storage is unavailable. */ }
  return payload
}

async function allPages(path, token, extraParams = {}) {
  const rows = []
  let offset = 0
  const limit = 100

  while (true) {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) })
    Object.entries(extraParams).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
    })
    const page = await request(`${path}?${params.toString()}`, { token, includeHeaders: true })
    const items = Array.isArray(page.data) ? page.data : []
    rows.push(...items)
    const rawTotal = page.headers.get('x-total-count')
    const totalHeader = rawTotal === null ? Number.NaN : Number(rawTotal)
    offset += items.length
    if (items.length === 0 || (Number.isFinite(totalHeader) && offset >= totalHeader) || items.length < limit) break
  }

  return rows
}

export const participantApi = {
  login(email, password) { return login(email, password, PARTICIPANT_TOKEN_KEY) },
  register(fullName, email, password) {
    return request('/api/auth/register', {
      method: 'POST',
      token: null,
      body: { full_name: fullName, email, password },
    }).then(saveToken)
  },
  profile(token) { return request('/api/auth/me', { token }) },
  teams(token) { return request('/api/teams/mine?limit=100&offset=0', { token }) },
  async legacyHistory(token) {
    const [teams, submissions] = await Promise.all([
      allPages('/api/teams/mine', token), allPages('/api/submissions', token),
    ])
    const teamIds = new Set(teams.map((team) => team.id))
    return submissions.filter((item) => teamIds.has(item.team_id))
  },
  createTeam(payload, token) { return request('/api/teams', { method: 'POST', body: payload, token }) },
  joinTeam(payload, token) { return request('/api/teams/join', { method: 'POST', body: payload, token }) },
  submissions(token) { return request('/api/submissions?limit=100&offset=0', { token }) },
  saveSubmission(payload, token) { return request('/api/submissions', { method: 'POST', body: payload, token }) },
  uploadDocument(submissionId, file, token) {
    const form = new FormData()
    form.append('file', file)
    return request(`/api/submissions/${submissionId}/document`, { method: 'POST', formData: form, token })
  },
  sealSubmission(submissionId, token) { return request(`/api/submissions/${submissionId}/seal`, { method: 'POST', token }) },
}

export const judgeApi = {
  login(email, password) { return login(email, password, JUDGE_TOKEN_KEY) },
  assignments(token) { return request('/api/judge/assignments?limit=100&offset=0', { token }) },
  assignment(assignmentId, token) { return request(`/api/judge/assignments/${assignmentId}`, { token }) },
  evaluation(assignmentId, token) { return request(`/api/judge/assignments/${assignmentId}/evaluation`, { token }) },
  submitEvaluation(assignmentId, payload, token) {
    return request(`/api/judge/assignments/${assignmentId}/evaluate`, { method: 'POST', body: payload, token })
  },
  async downloadDocument(documentUrl, token) {
    return apiRequest(documentUrl, { token, blob: true })
  },
}

export const adminApi = {
  login(email, password) { return login(email, password, ADMIN_TOKEN_KEY) },
  profile(token) { return request('/api/auth/me', { token }) },
  studioSummary(token) { return request('/api/admin/studio/summary', { token }) },
  studioStudents(token, query = '') { return allPages('/api/admin/studio/students', token, { q: query }) },
  studioProjects(token, { q = '', status = '', academic_level = '', domain = '', project_type = '', attention = '', sort = 'updated' } = {}) {
    return allPages('/api/admin/studio/projects', token, { q, status, academic_level, domain, project_type, attention, sort })
  },
  studioProject(token, projectId) { return request(`/api/admin/studio/projects/${encodeURIComponent(projectId)}`, { token }) },
  studioEvaluations(token, flaggedOnly = false) {
    return allPages('/api/admin/studio/evaluations', token, { flagged_only: flaggedOnly })
  },
  studioEvaluation(token, evaluationId) {
    return request(`/api/admin/studio/evaluations/${encodeURIComponent(evaluationId)}`, { token })
  },
  judges(token) { return allPages('/api/admin/judges', token) },
  submissions(token) { return allPages('/api/submissions', token) },
  assignments(token) { return allPages('/api/admin/assignments', token) },
  evaluations(token) { return allPages('/api/admin/evaluations', token) },
  previewLeaderboard(token, track) {
    return allPages('/api/admin/leaderboard/preview', token, { track })
  },
  publishedLeaderboard(track) {
    const params = new URLSearchParams({ limit: '1', offset: '0' })
    if (track) params.set('track', track)
    return request(`/api/leaderboard?${params.toString()}`, { token: null })
  },
  assignSubmission(payload, token) {
    return request('/api/admin/assignments', { method: 'POST', body: payload, token })
  },
  publishLeaderboard(track, token) {
    const query = track ? `?track=${encodeURIComponent(track)}` : ''
    return request(`/api/admin/leaderboard/publish${query}`, { method: 'POST', token })
  },
  unpublishLeaderboard(track, token) {
    const query = track ? `?track=${encodeURIComponent(track)}` : ''
    return request(`/api/admin/leaderboard/unpublish${query}`, { method: 'POST', token })
  },
  async downloadDocument(documentUrl, token) {
    return apiRequest(documentUrl, { token, blob: true })
  },
}
