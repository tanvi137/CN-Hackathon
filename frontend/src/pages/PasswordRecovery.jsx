import { useLayoutEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { ArrowLeft, LoaderCircle, ScrollText } from 'lucide-react'
import PasswordField from '../components/PasswordField.jsx'
import { useStudentSession } from '../components/StudentSession.jsx'
import { studioApi } from '../services/studioApi.js'
import './studio-access.css'
import './participant.css'

function RecoveryCard({ title, children }) {
  return <main className="studio-auth-page">
    <Link className="studio-auth-back" to="/participant"><ArrowLeft size={16}/> Student sign in</Link>
    <section className="studio-auth-card" aria-labelledby="recovery-title">
      <div className="studio-auth-seal" aria-hidden="true"><ScrollText size={23}/></div>
      <p className="studio-auth-kicker">Project Studio / Student access</p>
      <h1 id="recovery-title">{title}</h1>
      {children}
    </section>
  </main>
}

export function ForgotPassword() {
  const location = useLocation()
  const [email, setEmail] = useState(() => typeof location.state?.email === 'string' ? location.state.email : '')
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const submit = async (event) => {
    event.preventDefault()
    if (pending) return
    setPending(true); setError(''); setMessage('')
    try {
      const result = await studioApi.requestPasswordReset(email.trim())
      setMessage(result.message)
    } catch (err) {
      setError(err.status === 429 ? 'Too many requests. Please wait before trying again.'
        : err.status === 422 ? 'Enter a valid email address.' : 'Recovery is temporarily unavailable. Please try again later.')
    } finally { setPending(false) }
  }
  return <RecoveryCard title="Forgot password">
    <p>Enter your Student account email to request a single-use reset link.</p>
    <form className="participant-form recovery-form" onSubmit={submit}>
      <label>Email address<input type="email" autoComplete="email" required value={email} onChange={e=>setEmail(e.target.value)}/></label>
      <button type="submit" disabled={pending}>{pending && <LoaderCircle className="studio-spin" size={16}/>} {pending?'Sending…':'Request reset link'}</button>
    </form>
    {message && <p role="status">{message}</p>}
    {error && <p className="studio-auth-error" role="alert">{error}</p>}
  </RecoveryCard>
}

export function ResetPassword() {
  const location = useLocation()
  const navigate = useNavigate()
  const { logout } = useStudentSession()
  const [token] = useState(() => new URLSearchParams(location.hash.slice(1)).get('token'))
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [invalid, setInvalid] = useState(!token)
  useLayoutEffect(() => {
    if (location.hash) navigate({ pathname: location.pathname, search: '', hash: '' }, { replace: true })
  }, [location.hash, location.pathname, navigate])
  const submit = async (event) => {
    event.preventDefault()
    if (pending || !token) return
    setError('')
    if (password !== confirmation) { setError('Passwords do not match.'); return }
    setPending(true)
    try {
      await studioApi.confirmPasswordReset(token, password, confirmation)
      logout()
      navigate('/participant', { replace: true, state: { passwordReset: true } })
    } catch (err) {
      if (err.status === 400) { setInvalid(true); setError('This reset link is invalid or expired.') }
      else setError(err.status === 429 ? 'Too many attempts. Please wait before trying again.' : 'Password could not be reset. Please try again.')
    } finally { setPending(false) }
  }
  return <RecoveryCard title="Reset password">
    {invalid ? <><p className="studio-auth-error" role="alert">{error || 'This reset link is missing or expired.'}</p>
      <div className="studio-auth-actions"><Link to="/forgot-password">Request a new link</Link></div></>
      : <><p>Choose a new password for your Student account.</p>
        <form className="participant-form recovery-form" onSubmit={submit}>
          <PasswordField id="reset-password" label="New password" autoComplete="new-password" maxLength={128} value={password} onChange={e=>setPassword(e.target.value)}/>
          <PasswordField id="reset-confirm" label="Confirm password" autoComplete="new-password" maxLength={128} value={confirmation} onChange={e=>setConfirmation(e.target.value)}/>
          {error && <p className="studio-auth-error" role="alert">{error}</p>}
          <button type="submit" disabled={pending}>{pending && <LoaderCircle className="studio-spin" size={16}/>} {pending?'Resetting…':'Reset password'}</button>
        </form></>}
  </RecoveryCard>
}
