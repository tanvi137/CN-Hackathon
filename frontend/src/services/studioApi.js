import { apiRequest } from './apiRequest.js'
import { clearParticipantToken, readParticipantToken } from './participantApi.js'

async function studentRequest(path, options = {}) {
  const token = options.token === undefined ? readParticipantToken() : options.token
  try {
    return await apiRequest(path, { ...options, token })
  } catch (error) {
    if (error.status === 401 && token && token === readParticipantToken()) {
      clearParticipantToken()
      window.dispatchEvent(new Event('studio-session-expired'))
    }
    throw error
  }
}

const project = (id) => `/api/studio/projects/${encodeURIComponent(id)}`
const version = (projectId, versionId) => `${project(projectId)}/versions/${encodeURIComponent(versionId)}`
const documentPath = (projectId, versionId, documentId) =>
  `${version(projectId, versionId)}/documents/${encodeURIComponent(documentId)}`
const post = (path, body, token) => studentRequest(path, { method: 'POST', body, token })

async function uploadChunkedPdf(id, versionId, file, token) {
  if (file.size > 15 * 1024 * 1024) throw new Error('PDF exceeds the 15 MB limit.')
  const bytes = await file.arrayBuffer()
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  const sha256 = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('')
  const path = `${version(id, versionId)}/pdf-uploads`
  const session = await post(path, { filename: file.name, size: file.size, sha256 }, token)
  for (let offset = 0, index = 0; offset < file.size; offset += session.chunk_size, index++) {
    const formData = new FormData()
    formData.append('token', session.token)
    formData.append('index', String(index))
    formData.append('file', file.slice(offset, offset + session.chunk_size), 'chunk')
    // Repeating an identical chunk is safe if a response was lost.
    try {
      await studentRequest(`${path}/chunk`, { method: 'POST', formData, token })
    } catch (error) {
      if (error.status) throw error
      await studentRequest(`${path}/chunk`, { method: 'POST', formData, token })
    }
  }
  return post(`${path}/finish`, { token: session.token }, token)
}

export const studioApi = {
  requestPasswordReset(email) {
    return apiRequest('/api/auth/password-reset/request', { method: 'POST', body: { email } })
  },
  confirmPasswordReset(token, password, confirmPassword) {
    return apiRequest('/api/auth/password-reset/confirm', {
      method: 'POST', body: { token, password, confirm_password: confirmPassword },
    })
  },
  requestEmailVerification(token) {
    return post('/api/auth/email-verification/request', undefined, token)
  },
  confirmEmailVerification(token) {
    return apiRequest('/api/auth/email-verification/confirm', { method: 'POST', body: { token } })
  },
  createProject(payload, token) { return post('/api/studio/projects', payload, token) },
  listProjects(token) { return studentRequest('/api/studio/projects', { token }) },
  getProject(id, token) { return studentRequest(project(id), { token }) },
  updateProject(id, payload, token) { return studentRequest(project(id), { method: 'PATCH', body: payload, token }) },
  archiveProject(id, token) { return post(`${project(id)}/archive`, undefined, token) },
  listMembers(id, token) { return studentRequest(`${project(id)}/members`, { token }) },
  removeMember(id, memberId, token) {
    return studentRequest(`${project(id)}/members/${encodeURIComponent(memberId)}`, { method: 'DELETE', token })
  },
  createInvitation(id, payload, token) { return post(`${project(id)}/invitations`, payload, token) },
  sendInvitation(id, invitationId, invitationToken, token) {
    return post(`${project(id)}/invitations/${encodeURIComponent(invitationId)}/send`, { token: invitationToken }, token)
  },
  revokeInvitation(id, invitationId, token) {
    return post(`${project(id)}/invitations/${encodeURIComponent(invitationId)}/revoke`, undefined, token)
  },
  acceptInvitation(invitationToken, token) {
    return post('/api/studio/invitations/accept', { token: invitationToken }, token)
  },
  createVersion(id, payload = {}, token) { return post(`${project(id)}/versions`, payload, token) },
  listVersions(id, token) { return studentRequest(`${project(id)}/versions`, { token }) },
  getVersion(id, versionId, token) { return studentRequest(version(id, versionId), { token }) },
  finalizeVersion(id, versionId, token) { return post(`${version(id, versionId)}/finalize`, undefined, token) },
  uploadDocument(id, versionId, file, token) {
    if (file.name.toLowerCase().endsWith('.pdf') && file.size > 1024 * 1024) {
      return uploadChunkedPdf(id, versionId, file, token)
    }
    const formData = new FormData()
    formData.append('file', file)
    return studentRequest(`${version(id, versionId)}/documents`, { method: 'POST', formData, token })
  },
  listDocuments(id, versionId, token) { return studentRequest(`${version(id, versionId)}/documents`, { token }) },
  downloadDocument(id, versionId, documentId, token) {
    return studentRequest(`${documentPath(id, versionId, documentId)}/download`, { token, blob: true })
  },
  extractDocument(id, versionId, documentId, token) {
    return post(`${documentPath(id, versionId, documentId)}/extract`, undefined, token)
  },
  getExtraction(id, versionId, documentId, token) {
    return studentRequest(`${documentPath(id, versionId, documentId)}/extraction`, { token })
  },
  getActiveRubric(token) { return studentRequest('/api/studio/rubrics/active', { token }) },
  requestEvaluation(id, versionId, payload = {}, token) { return post(`${version(id, versionId)}/evaluations`, payload, token) },
  listEvaluations(id, versionId, token) { return studentRequest(`${version(id, versionId)}/evaluations`, { token }) },
  getEvaluation(id, versionId, evaluationId, token) {
    return studentRequest(`${version(id, versionId)}/evaluations/${encodeURIComponent(evaluationId)}`, { token })
  },
  generateRecommendations(id, token) { return post(`${project(id)}/recommendations`, undefined, token) },
  getRecommendations(id, evaluationId, token) {
    const query = evaluationId == null ? '' : `?${new URLSearchParams({ evaluation_id: String(evaluationId) })}`
    return studentRequest(`${project(id)}/recommendations${query}`, { token })
  },
  createTask(id, payload, token) { return post(`${project(id)}/tasks`, payload, token) },
  createTaskFromRecommendation(id, recommendationId, payload = {}, token) {
    return post(`${project(id)}/recommendations/${encodeURIComponent(recommendationId)}/tasks`, payload, token)
  },
  listTasks(id, token) { return studentRequest(`${project(id)}/tasks`, { token }) },
  getTask(id, taskId, token) { return studentRequest(`${project(id)}/tasks/${encodeURIComponent(taskId)}`, { token }) },
  updateTask(id, taskId, payload, token) {
    return studentRequest(`${project(id)}/tasks/${encodeURIComponent(taskId)}`, { method: 'PATCH', body: payload, token })
  },
  getProgress(id, token) { return studentRequest(`${project(id)}/progress`, { token }) },
}

export const studioDocumentAccept = '.pdf,.docx,.txt,.md'
