import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, ArrowUpRight, LoaderCircle, LockKeyhole, ScrollText } from 'lucide-react'
import PasswordField from './PasswordField.jsx'
import { getAuthErrorMessage, participantApi } from '../services/participantApi.js'
import '../pages/participant.css'

export default function StudentAuthPanel({ onAuthenticated, description }) {
  const [mode, setMode] = useState('login')
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [registrationConflict, setRegistrationConflict] = useState(false)
  const [fieldErrors, setFieldErrors] = useState({})
  const registering = mode === 'register'
  const clearField = (name) => setFieldErrors((previous) => {
    const next = { ...previous }
    delete next[name]
    return next
  })
  const fieldError = (name) => fieldErrors[name] && <small className="auth-field-error" id={name + '-error'} role="alert">{fieldErrors[name]}</small>
  const fieldA11y = (name) => ({ 'aria-invalid': Boolean(fieldErrors[name]), 'aria-describedby': fieldErrors[name] ? name + '-error' : undefined })

  const submit = async (event) => {
    event.preventDefault()
    if (pending) return
    setError('')
    setRegistrationConflict(false)
    const issues = {}
    if (registering && fullName.trim().length < 2) issues.full_name = 'Enter at least 2 characters.'
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) issues.email = 'Enter a valid email address.'
    if (!password) issues.password = 'Enter your password.'
    if (registering && password !== confirmPassword) issues.confirm = 'Passwords do not match.'
    setFieldErrors(issues)
    if (Object.keys(issues).length) return
    setPending(true)
    setError('')
    try {
      const response = registering
        ? await participantApi.register(fullName.trim(), email.trim(), password)
        : await participantApi.login(email.trim(), password)
      const loaded = await onAuthenticated(response.access_token)
      if (!loaded) setError('This account could not open a student profile. Check that it has student access, then try again.')
    } catch (err) {
      if (err.status === 422 && Array.isArray(err.issues)) {
        const fields = {}
        for (const issue of err.issues) {
          const name = (issue.location || issue.loc || []).at(-1)
          if (['full_name', 'email', 'password'].includes(name)) fields[name] = issue.message || issue.msg || 'Check this field.'
        }
        if (Object.keys(fields).length) setFieldErrors(fields)
        else setError('Check the account details and try again.')
      } else if (registering && err.status === 400) {
        setRegistrationConflict(true)
        setError('Unable to create an account with these details. If you already have an account, sign in or reset your password.')
      }
      else if (err.status === 429) setError('Too many attempts. Wait a moment before trying again.')
      else setError(getAuthErrorMessage(err))
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="participant-auth">
      <div className="participant-auth__grain" aria-hidden="true" />
      <Link className="participant-back" to="/" aria-label="Return to the Project Studio homepage"><ArrowLeft size={16} /> Return to Project Studio</Link>
      <section className="auth-card" aria-labelledby="auth-title">
        <div className="auth-card__seal" aria-hidden="true"><ScrollText size={25} /></div>
        <p className="participant-eyebrow">Student Project Studio / Mission 02</p>
        <h1 id="auth-title">{registering ? 'Create your student account.' : 'Welcome back.'}</h1>
        <p className="auth-card__copy">{description || 'Sign in to access your Project Studio account and learning workspace.'}</p>
        <div className="auth-tabs" role="group" aria-label="Student account options">
          <button type="button" aria-pressed={!registering} className={!registering ? 'is-active' : ''} onClick={() => { setMode('login'); setError(''); setRegistrationConflict(false); setFieldErrors({}); setPassword(''); setConfirmPassword('') }}>Sign in</button>
          <button type="button" aria-pressed={registering} className={registering ? 'is-active' : ''} onClick={() => { setMode('register'); setError(''); setRegistrationConflict(false); setFieldErrors({}); setPassword(''); setConfirmPassword('') }}>Create account</button>
        </div>
        <form className="participant-form auth-form" onSubmit={submit} noValidate>
          {registering && <label>Full name<input {...fieldA11y('full_name')} autoComplete="name" required minLength={2} maxLength={120} value={fullName} onChange={(event) => { setFullName(event.target.value); clearField('full_name') }} />{fieldError('full_name')}</label>}
          <label>Email address<input {...fieldA11y('email')} type="email" autoComplete="email" required value={email} onChange={(event) => { setEmail(event.target.value); clearField('email') }} />{fieldError('email')}</label>
          <PasswordField id="participant-password" value={password} onChange={(event) => { setPassword(event.target.value); clearField('password') }} autoComplete={registering ? 'new-password' : 'current-password'} maxLength={128} />
          {fieldError('password')}
          {!registering && <Link className="auth-recovery-link" to="/forgot-password">Forgot password?</Link>}
          {registering && <><PasswordField id="participant-password-confirm" label="Confirm password" value={confirmPassword} onChange={(event) => { setConfirmPassword(event.target.value); clearField('confirm') }} autoComplete="new-password" maxLength={128} />{fieldError('confirm')}</>}
          {error && <p className="participant-alert participant-alert--error" role="alert">{error}</p>}
          {registrationConflict && <div className="auth-recovery-link">
            <button type="button" onClick={() => { setMode('login'); setError(''); setRegistrationConflict(false); setFieldErrors({}); setPassword(''); setConfirmPassword('') }}>Sign in instead</button>
            {' · '}<Link to="/forgot-password" state={{ email: email.trim() }}>Reset password</Link>
          </div>}
          <button className="participant-button participant-button--primary auth-submit" type="submit" disabled={pending}>
            {pending ? <LoaderCircle className="is-spinning" size={17} /> : <LockKeyhole size={16} />}
            {pending ? 'Opening your workspace…' : registering ? 'Create student account' : 'Open student workspace'}
            {!pending && <ArrowUpRight size={16} />}
          </button>
        </form>
        <p className="auth-card__note">Your account gives you access to your own project workspace.</p>
      </section>
    </main>
  )
}

