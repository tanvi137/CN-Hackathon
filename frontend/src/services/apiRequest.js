const API_BASE = (import.meta.env?.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '')

function errorMessage(payload, status) {
  const detail = payload?.detail
  if (Array.isArray(detail)) {
    return detail.map((issue) => {
      const location = issue.loc || issue.location
      const field = Array.isArray(location) ? location.filter((part) => part !== 'body').join('.') : ''
      const message = issue.msg || issue.message || 'Invalid value.'
      return field ? `${field}: ${message}` : message
    }).join(' ')
  }
  return (typeof detail === 'string' && detail) || payload?.error?.message || payload?.message || `Request failed (${status}).`
}

export class ApiError extends Error {
  constructor(message, status = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.kind = ({ 401: 'authentication', 403: 'permission', 404: 'not_found', 409: 'conflict', 422: 'validation' })[status] || (status ? 'server' : 'network')
  }
}

export async function apiRequest(path, { token, body, formData, encoded = false, method = 'GET', headers = {}, includeHeaders = false, blob = false } = {}) {
  const requestHeaders = { Accept: blob ? '*/*' : 'application/json', ...headers }
  if (token) requestHeaders.Authorization = `Bearer ${token}`
  if (formData) delete requestHeaders['Content-Type']
  else if (encoded) requestHeaders['Content-Type'] = 'application/x-www-form-urlencoded'
  else if (body !== undefined) requestHeaders['Content-Type'] = 'application/json'
  let response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method, headers: requestHeaders,
      body: formData || (body === undefined ? undefined : encoded ? body : JSON.stringify(body)),
    })
  } catch {
    throw new ApiError('Could not reach Project Studio. Check your connection and try again.')
  }
  if (response.ok && blob) return response.blob()
  const isJson = (response.headers.get('content-type') || '').includes('application/json')
  let payload = null
  if (isJson && response.status !== 204) {
    try { payload = await response.json() } catch {
      if (response.ok) throw new ApiError('The server returned an invalid response.', response.status)
    }
  }
  if (!response.ok) {
    const error = new ApiError(errorMessage(payload, response.status), response.status)
    if (response.status === 422 && Array.isArray(payload?.detail)) error.issues = payload.detail
    throw error
  }
  return includeHeaders ? { data: payload, headers: response.headers } : payload
}
