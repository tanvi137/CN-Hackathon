import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { ArrowLeft, Check, LoaderCircle, Mail, ScrollText } from 'lucide-react'
import StudentAuthPanel from '../components/StudentAuthPanel.jsx'
import { SessionLoading, SessionRecovery, useStudentSession } from '../components/StudentSession.jsx'
import { studioApi } from '../services/studioApi.js'
import { clearPendingInvitation, readPendingInvitation, rememberInvitation } from '../services/pendingInvitation.js'
import './studio-access.css'

// Keep link secrets in component memory only. Remove them from the address bar
// before making requests or rendering links to other pages.
function useLinkToken(invitation = false) {
  const location = useLocation()
  const navigate = useNavigate()
  const [token, setToken] = useState(() => new URLSearchParams(location.search).get('token') || (invitation ? readPendingInvitation() : null))
  useLayoutEffect(() => {
    const params = new URLSearchParams(location.search)
    if (!params.has('token')) return
    if (invitation) rememberInvitation(params.get('token'))
    setToken(params.get('token'))
    params.delete('token')
    const query = params.toString()
    navigate({ pathname: location.pathname, search: query ? `?${query}` : '', hash: '' }, { replace: true, state: null })
  }, [location.pathname, location.search, navigate, invitation])
  return [token, setToken]
}

function AccessCard({ title, children }) {
  return (
    <main className="studio-auth-page">
      <Link className="studio-auth-back" to="/"><ArrowLeft size={16} /> Project Studio home</Link>
      <section className="studio-auth-card" aria-labelledby="studio-access-title">
        <div className="studio-auth-seal" aria-hidden="true"><ScrollText size={23} /></div>
        <p className="studio-auth-kicker">Project Studio / Student access</p>
        <h1 id="studio-access-title">{title}</h1>
        {children}
      </section>
    </main>
  )
}

function VerificationRequest() {
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const request = async () => {
    setPending(true); setMessage(''); setError('')
    try {
      const result = await studioApi.requestEmailVerification()
      setMessage(result.message)
    } catch (err) {
      setError(err.status === 503
        ? 'Email delivery is unavailable. Ask the platform administrator to configure SMTP_HOST, EMAIL_FROM and PUBLIC_APP_URL.'
        : err.message || 'The verification email could not be requested.')
    } finally { setPending(false) }
  }
  return (
    <div className="studio-verification-request">
      <button type="button" onClick={request} disabled={pending}>
        {pending ? <LoaderCircle className="studio-spin" size={16} /> : <Mail size={16} />}
        {pending ? 'Requesting email…' : 'Request verification email'}
      </button>
      {message && <p role="status">{message}</p>}
      {error && <p className="studio-auth-error" role="alert">{error}</p>}
    </div>
  )
}

export function StudentEntry() {
  const { status, authenticate } = useStudentSession()
  const location = useLocation()
  if (status === 'loading') return <SessionLoading />
  if (status === 'error') return <SessionRecovery />
  if (status === 'authenticated') {
    const destination = readPendingInvitation() ? '/studio/invitations/accept' : ['/studio', '/participant/legacy'].includes(location.state?.returnTo)
      ? location.state.returnTo : '/studio'
    return <Navigate to={destination} replace />
  }
  return <StudentAuthPanel onAuthenticated={authenticate} description={location.state?.passwordReset ? 'Password reset. Sign in with your new password.' : undefined} />
}

export function VerifyEmail() {
  const { status: sessionStatus } = useStudentSession()
  const navigate = useNavigate()
  const [token, setToken] = useLinkToken()
  const [status, setStatus] = useState(token ? 'loading' : 'missing')
  const [error, setError] = useState('')
  const [attemptNumber, setAttemptNumber] = useState(0)
  const attempt = useRef(null)
  const attemptedToken = useRef(null)
  useEffect(() => {
    if (!token) return
    let active = true
    if (!attempt.current || attemptedToken.current !== token) {
      attemptedToken.current = token
      attempt.current = studioApi.confirmEmailVerification(token)
    }
    attempt.current.then(() => {
      if (!active) return
      setStatus('success')
      setToken(null)
      attempt.current = null
      attemptedToken.current = null
    }).catch((err) => {
      if (!active) return
      setError(err.message || 'Email verification could not be completed.')
      setStatus(err.kind === 'network' ? 'network' : 'invalid')
      if (err.kind !== 'network') setToken(null)
      attempt.current = null
      attemptedToken.current = null
    })
    return () => { active = false }
  }, [token, attemptNumber, setToken])
  const retry = () => {
    attempt.current = null
    setError('')
    setStatus('loading')
    setAttemptNumber((value) => value + 1)
  }
  useEffect(() => {
    if (status !== 'success' || sessionStatus === 'loading') return
    const destination = sessionStatus === 'authenticated'
      ? (readPendingInvitation() ? '/studio/invitations/accept' : '/studio')
      : '/participant'
    navigate(destination, {
      replace: true, state: { emailVerified: true },
    })
  }, [status, sessionStatus, navigate])
  return (
    <AccessCard title="Verify your email">
      {status === 'loading' && <p role="status"><LoaderCircle className="studio-spin" size={17} /> Verifying your email…</p>}
      {status === 'success' && <p role="status"><Check size={17} /> Email verified. You can now accept invitations.</p>}
      {status === 'missing' && <p className="studio-auth-error" role="alert">This link has no verification token. Request a new email from your Student account.</p>}
      {(status === 'invalid' || status === 'network') && <p className="studio-auth-error" role="alert">{error}</p>}
      {status === 'network' && <button type="button" onClick={retry}>Try again</button>}
      {status !== 'loading' && <div className="studio-auth-actions"><Link to="/participant">Open Student access</Link></div>}
    </AccessCard>
  )
}

export function InvitationAccept() {
  const [token, setToken] = useLinkToken(true)
  const { status, profile, authenticate, logout } = useStudentSession()
  const [pending, setPending] = useState(false)
  const [accepted, setAccepted] = useState(false)
  const [error, setError] = useState('')
  const [needsVerification, setNeedsVerification] = useState(false)
  const accept = async () => {
    setPending(true); setError(''); setNeedsVerification(false)
    try {
      await studioApi.acceptInvitation(token)
      setAccepted(true)
      clearPendingInvitation()
      setToken(null)
    } catch (err) {
      setError(err.message || 'The invitation could not be accepted.')
      setNeedsVerification(err.status === 403)
      if (err.status === 400 || err.status === 409 || err.status === 422) {
        clearPendingInvitation()
        setToken(null)
      }
    } finally { setPending(false) }
  }
  if (status === 'loading') return <SessionLoading />
  if (status === 'error') return <SessionRecovery />
  if (token && status === 'anonymous') {
    return <StudentAuthPanel onAuthenticated={authenticate} description="Sign in with the Student email that received this invitation." />
  }
  return (
    <AccessCard title="Project invitation">
      {accepted ? <p role="status"><Check size={17} /> Invitation accepted. Your project access is ready.</p>
        : !token && !error ? <p className="studio-auth-error" role="alert">This invitation link is missing. Ask the project owner for a new link.</p>
          : token && <p>Accept this invitation as {profile?.email}. Your email must be verified.</p>}
      {error && <p className="studio-auth-error" role="alert">{error}</p>}
      {needsVerification && <>
        <p>Verify your account email before accepting. Keep this page open and open the verification link in a separate tab.</p>
        <VerificationRequest />
      </>}
      {token && status === 'authenticated' && <div className="studio-auth-actions">
        <button type="button" disabled={pending} onClick={accept}>{pending ? 'Accepting…' : 'Accept invitation'}</button>
        <button type="button" disabled={pending} onClick={() => { logout(); setError(''); setNeedsVerification(false) }}>Switch account</button>
      </div>}
      {(!token || accepted) && <div className="studio-auth-actions"><Link to="/participant">Open Student access</Link></div>}
    </AccessCard>
  )
}
