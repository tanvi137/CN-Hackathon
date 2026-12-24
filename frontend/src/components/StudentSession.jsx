import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { Navigate, useLocation } from 'react-router-dom'
import { clearParticipantToken, readParticipantToken } from '../services/participantApi.js'
import { loadStudentProfile } from '../services/studentSession.js'

const StudentSessionContext = createContext(null)

export function StudentSessionProvider({ children }) {
  const [profile, setProfile] = useState(null)
  const [status, setStatus] = useState(() => readParticipantToken() ? 'loading' : 'anonymous')
  const [error, setError] = useState('')

  const logout = useCallback(() => {
    clearParticipantToken()
    setProfile(null)
    setError('')
    setStatus('anonymous')
  }, [])

  const authenticate = useCallback(async (token) => {
    let user
    try {
      user = await loadStudentProfile(token)
    } catch (err) {
      if (readParticipantToken() === token) logout()
      throw err
    }
    setProfile(user)
    setError('')
    setStatus('authenticated')
    return true
  }, [logout])

  const restore = useCallback(async () => {
    const token = readParticipantToken()
    if (!token) { logout(); return }
    setStatus('loading')
    setError('')
    try {
      await authenticate(token)
    } catch (err) {
      if (readParticipantToken() !== token) return
      if (err.status === 401 || err.status === 403) logout()
      else { setError(err.message); setStatus('error') }
    }
  }, [authenticate, logout])

  useEffect(() => {
    let active = true
    const token = readParticipantToken()
    if (token) {
      loadStudentProfile(token).then((user) => {
        if (!active || readParticipantToken() !== token) return
        setProfile(user)
        setStatus('authenticated')
      }).catch((err) => {
        if (!active || readParticipantToken() !== token) return
        if (err.status === 401 || err.status === 403) logout()
        else { setError(err.message); setStatus('error') }
      })
    }
    window.addEventListener('studio-session-expired', logout)
    return () => { active = false; window.removeEventListener('studio-session-expired', logout) }
  }, [logout])

  const value = useMemo(() => ({ profile, status, error, authenticate, logout, restore }), [profile, status, error, authenticate, logout, restore])
  return <StudentSessionContext.Provider value={value}>{children}</StudentSessionContext.Provider>
}

export function useStudentSession() {
  return useContext(StudentSessionContext)
}

export function SessionLoading() {
  return <main className="studio-auth-page"><p role="status">Opening your student session…</p></main>
}

export function SessionRecovery() {
  const { error, restore, logout } = useStudentSession()
  return (
    <main className="studio-auth-page">
      <section className="studio-auth-card">
        <h1>Session unavailable</h1>
        <p role="alert">{error || 'Your session could not be checked.'}</p>
        <div className="studio-auth-actions">
          <button type="button" onClick={restore}>Try again</button>
          <button type="button" onClick={logout}>Sign in again</button>
        </div>
      </section>
    </main>
  )
}

export function ProtectedStudentRoute({ children, returnTo = '/studio' }) {
  const { status } = useStudentSession()
  const location = useLocation()
  if (status === 'loading') return <SessionLoading />
  if (status === 'error') return <SessionRecovery />
  if (status !== 'authenticated') {
    return <Navigate to="/participant" replace state={{ returnTo: returnTo || location.pathname }} />
  }
  return children
}
