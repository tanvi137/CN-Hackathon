import { afterEach, beforeEach, test } from 'node:test'
import assert from 'node:assert/strict'
import { adminApi, clearParticipantToken, participantApi, readAdminToken, readParticipantToken } from '../src/services/participantApi.js'
import { studioApi, studioDocumentAccept } from '../src/services/studioApi.js'
import { loadStudentProfile } from '../src/services/studentSession.js'

const originalFetch = globalThis.fetch
const originalWindow = globalThis.window
let calls
let response
let storage

beforeEach(() => {
  storage = new Map()
  const events = new EventTarget()
  globalThis.window = Object.assign(events, {
    sessionStorage: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
  })
  calls = []
  response = () => Response.json({ access_token: 'student-test-token', user: { role: 'student' } })
  globalThis.fetch = async (url, options) => {
    calls.push({ url, ...options })
    return response()
  }
})

afterEach(() => {
  globalThis.fetch = originalFetch
  globalThis.window = originalWindow
})

test('registration omits the legacy role and saves the student session', async () => {
  await participantApi.register('Student Name', 'student@example.test', 'test-password')
  assert.equal(calls[0].url, 'http://localhost:8000/api/auth/register')
  assert.deepEqual(JSON.parse(calls[0].body), {
    full_name: 'Student Name', email: 'student@example.test', password: 'test-password',
  })
  assert.equal(calls[0].headers.Authorization, undefined)
  assert.equal(readParticipantToken(), 'student-test-token')
})

test('Studio requests use the student session and match the backend routes', async () => {
  await participantApi.login('student@example.test', 'test-password')
  calls = []
  const cases = [
    [() => studioApi.createProject({ title: 'Example' }), 'POST', '/api/studio/projects'],
    [() => studioApi.listProjects(), 'GET', '/api/studio/projects'],
    [() => studioApi.getProject(1), 'GET', '/api/studio/projects/1'],
    [() => studioApi.updateProject(1, {}), 'PATCH', '/api/studio/projects/1'],
    [() => studioApi.archiveProject(1), 'POST', '/api/studio/projects/1/archive'],
    [() => studioApi.listMembers(1), 'GET', '/api/studio/projects/1/members'],
    [() => studioApi.removeMember(1, 2), 'DELETE', '/api/studio/projects/1/members/2'],
    [() => studioApi.createInvitation(1, { email: 'a@example.test', permission: 'viewer' }), 'POST', '/api/studio/projects/1/invitations'],
    [() => studioApi.revokeInvitation(1, 2), 'POST', '/api/studio/projects/1/invitations/2/revoke'],
    [() => studioApi.acceptInvitation('invite-test-token'), 'POST', '/api/studio/invitations/accept'],
    [() => studioApi.createVersion(1), 'POST', '/api/studio/projects/1/versions'],
    [() => studioApi.listVersions(1), 'GET', '/api/studio/projects/1/versions'],
    [() => studioApi.getVersion(1, 2), 'GET', '/api/studio/projects/1/versions/2'],
    [() => studioApi.finalizeVersion(1, 2), 'POST', '/api/studio/projects/1/versions/2/finalize'],
    [() => studioApi.listDocuments(1, 2), 'GET', '/api/studio/projects/1/versions/2/documents'],
    [() => studioApi.extractDocument(1, 2, 3), 'POST', '/api/studio/projects/1/versions/2/documents/3/extract'],
    [() => studioApi.getExtraction(1, 2, 3), 'GET', '/api/studio/projects/1/versions/2/documents/3/extraction'],
    [() => studioApi.getActiveRubric(), 'GET', '/api/studio/rubrics/active'],
    [() => studioApi.requestEvaluation(1, 2), 'POST', '/api/studio/projects/1/versions/2/evaluations'],
    [() => studioApi.listEvaluations(1, 2), 'GET', '/api/studio/projects/1/versions/2/evaluations'],
    [() => studioApi.getEvaluation(1, 2, 3), 'GET', '/api/studio/projects/1/versions/2/evaluations/3'],
    [() => studioApi.generateRecommendations(1), 'POST', '/api/studio/projects/1/recommendations'],
    [() => studioApi.getRecommendations(1, 3), 'GET', '/api/studio/projects/1/recommendations?evaluation_id=3'],
    [() => studioApi.createTask(1, {}), 'POST', '/api/studio/projects/1/tasks'],
    [() => studioApi.createTaskFromRecommendation(1, 4), 'POST', '/api/studio/projects/1/recommendations/4/tasks'],
    [() => studioApi.listTasks(1), 'GET', '/api/studio/projects/1/tasks'],
    [() => studioApi.getTask(1, 4), 'GET', '/api/studio/projects/1/tasks/4'],
    [() => studioApi.updateTask(1, 4, { status: 'completed' }), 'PATCH', '/api/studio/projects/1/tasks/4'],
    [() => studioApi.getProgress(1), 'GET', '/api/studio/projects/1/progress'],
  ]
  for (const [call, method, path] of cases) {
    await call()
    const request = calls.at(-1)
    assert.equal(request.url, `http://localhost:8000${path}`)
    assert.equal(request.method, method)
    assert.equal(request.headers.Authorization, 'Bearer student-test-token')
  }
  const invite = calls.find((call) => call.url.endsWith('/invitations/accept'))
  assert.deepEqual(JSON.parse(invite.body), { token: 'invite-test-token' })
})

test('verification and file requests use the correct bodies and credentials', async () => {
  await participantApi.login('student@example.test', 'test-password')
  calls = []
  await studioApi.requestEmailVerification()
  assert.equal(calls[0].url, 'http://localhost:8000/api/auth/email-verification/request')
  assert.equal(calls[0].headers.Authorization, 'Bearer student-test-token')
  await studioApi.confirmEmailVerification('verification-test-token')
  assert.equal(calls[1].headers.Authorization, undefined)
  assert.deepEqual(JSON.parse(calls[1].body), { token: 'verification-test-token' })
  const file = new File(['# Evidence'], 'evidence.md', { type: 'text/markdown' })
  await studioApi.uploadDocument(1, 2, file)
  assert.equal(calls[2].url, 'http://localhost:8000/api/studio/projects/1/versions/2/documents')
  assert.equal(calls[2].body.get('file').name, 'evidence.md')
  assert.equal(calls[2].headers['Content-Type'], undefined)
  response = () => new Response('private file')
  assert.equal(await (await studioApi.downloadDocument(1, 2, 3)).text(), 'private file')
  assert.equal(calls[3].headers.Authorization, 'Bearer student-test-token')
  assert.equal(studioDocumentAccept, '.pdf,.docx,.txt,.md')
})

test('permission errors preserve the session and authentication errors expire it once', async () => {
  await participantApi.login('student@example.test', 'test-password')
  let expired = 0
  window.addEventListener('studio-session-expired', () => { expired += 1 })
  for (const [status, kind] of [[403, 'permission'], [404, 'not_found'], [409, 'conflict'], [422, 'validation']]) {
    response = () => Response.json({ detail: 'Server explanation' }, { status })
    await assert.rejects(studioApi.getProject(1), (err) =>
      err.status === status && err.kind === kind && err.message === 'Server explanation')
    assert.equal(readParticipantToken(), 'student-test-token')
  }
  response = () => Response.json({ detail: 'Invalid credentials' }, { status: 401 })
  await assert.rejects(studioApi.getProject(1), (err) => err.kind === 'authentication')
  assert.equal(readParticipantToken(), null)
  assert.equal(expired, 1)
})

test('network failures are distinct and mutations are never retried', async () => {
  globalThis.fetch = async () => { calls.push({}); throw new Error('offline') }
  await assert.rejects(studioApi.createProject({ title: 'Example' }, 'test-token'), (err) => err.kind === 'network')
  assert.equal(calls.length, 1)
})

test('admin login retains its separate token and form encoding', async () => {
  await adminApi.login('admin@example.test', 'test-password')
  assert.equal(calls[0].headers['Content-Type'], 'application/x-www-form-urlencoded')
  assert.equal(new URLSearchParams(calls[0].body).get('username'), 'admin@example.test')
  assert.equal(readAdminToken(), 'student-test-token')
  assert.equal(readParticipantToken(), null)
})

test('Admin Studio oversight calls use the separate Admin token and authorized routes', async () => {
  await adminApi.login('admin@example.test', 'test-password')
  calls = []
  await adminApi.studioSummary(readAdminToken())
  assert.equal(calls[0].url, 'http://localhost:8000/api/admin/studio/summary')
  assert.equal(calls[0].headers.Authorization, 'Bearer student-test-token')
  response = () => new Response('[]', { headers: { 'Content-Type': 'application/json', 'X-Total-Count': '0' } })
  assert.deepEqual(await adminApi.studioStudents(readAdminToken(), 'Ada'), [])
  assert.match(calls[1].url, /\/api\/admin\/studio\/students\?limit=100&offset=0&q=Ada$/)
  assert.deepEqual(await adminApi.studioProjects(readAdminToken(), { status: 'archived' }), [])
  const projectsUrl = new URL(calls[2].url)
  assert.equal(projectsUrl.pathname, '/api/admin/studio/projects')
  assert.equal(projectsUrl.searchParams.get('limit'), '100')
  assert.equal(projectsUrl.searchParams.get('offset'), '0')
  assert.equal(projectsUrl.searchParams.get('status'), 'archived')
  assert.equal(projectsUrl.searchParams.get('sort'), 'updated')
  assert.deepEqual(await adminApi.studioEvaluations(readAdminToken(), true), [])
  assert.match(calls[3].url, /\/api\/admin\/studio\/evaluations\?limit=100&offset=0&flagged_only=true$/)
  assert.equal(calls.every((call) => call.headers.Authorization === 'Bearer student-test-token'), true)
})

test('student session validation accepts only the current Student profile', async () => {
  await participantApi.login('student@example.test', 'test-password')
  response = () => Response.json({ id: 1, role: 'student' })
  assert.equal((await loadStudentProfile('student-test-token')).role, 'student')
  response = () => Response.json({ id: 2, role: 'admin' })
  await assert.rejects(loadStudentProfile('student-test-token'), (err) => err.status === 403)
  response = () => Response.json({ detail: 'Invalid credentials' }, { status: 401 })
  await assert.rejects(loadStudentProfile('student-test-token'), (err) => err.status === 401)
  response = () => {
    clearParticipantToken()
    return Response.json({ id: 1, role: 'student' })
  }
  await assert.rejects(loadStudentProfile('student-test-token'), (err) => err.status === 401)
  await assert.rejects(loadStudentProfile(null), (err) => err.status === 401)
})
