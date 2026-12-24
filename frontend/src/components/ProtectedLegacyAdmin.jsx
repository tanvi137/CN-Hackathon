import { useEffect, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { LoaderCircle } from 'lucide-react'
import { adminApi, clearAdminToken, readAdminToken } from '../services/participantApi.js'

export default function ProtectedLegacyAdmin({ children }) {
  const [state, setState] = useState(() => readAdminToken() ? 'checking' : 'signed-out')
  const [attempt, setAttempt] = useState(0)
  const token = readAdminToken()

  useEffect(() => {
    if (!token) return
    let active = true
    adminApi.profile(token).then((user) => {
      if (!active) return
      if (user.role !== 'admin') {
        clearAdminToken()
        setState('signed-out')
      } else setState('authorized')
    }).catch((error) => {
      if (!active) return
      if (error.status === 401 || error.status === 403) {
        clearAdminToken()
        setState('signed-out')
      } else setState('error')
    })
    return () => { active = false }
  }, [token, attempt])

  if (state === 'signed-out' || !token) return <Navigate to="/admin/studio" replace />
  if (state === 'error') return <main className="admin-loading" role="alert">
    <p>Administrator access could not be verified.</p>
    <button className="ps-button" onClick={() => { setState('checking'); setAttempt((n) => n + 1) }}>Retry</button>
  </main>
  if (state !== 'authorized') return <main className="admin-loading" role="status">
    <LoaderCircle className="admin-spin" size={30}/><p>Verifying administrator access…</p>
  </main>
  return children
}
