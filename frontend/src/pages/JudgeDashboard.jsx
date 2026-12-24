import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft, ArrowUpRight, Check, ClipboardCheck, ExternalLink, FileDown,
  Github, LoaderCircle, LogOut, ScrollText, ShieldCheck, Star,
} from 'lucide-react'
import PasswordField from '../components/PasswordField.jsx'
import { clearJudgeToken, getAuthErrorMessage, handleInvalidLoginEmail, judgeApi, participantApi, readJudgeToken } from '../services/participantApi.js'
import './judge.css'

const rubric = [
  { criterion_name: 'Innovation & Originality', label: 'Originality & Inquiry', weight: '25%', description: 'How thoughtfully the student explores the question and develops an original approach.' },
  { criterion_name: 'Technical Execution', label: 'Subject Knowledge & Execution', weight: '30%', description: 'How well the project applies relevant knowledge, skills, and methods.' },
  { criterion_name: 'Impact & Utility', label: 'Relevance & Usefulness', weight: '25%', description: 'How clearly the work addresses a real need, audience, or learning objective.' },
  { criterion_name: 'Craft & Presentation', label: 'Communication & Craft', weight: '20%', description: 'The clarity, care, and completeness of the project and its supporting materials.' },
]

function formatDate(value) {
  if (!value) return 'Date unavailable'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Date unavailable' : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function JudgeSignIn({ onAuthenticated, message }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  const submit = async (event) => {
    event.preventDefault()
    setPending(true)
    setError('')
    try {
      const response = await judgeApi.login(email.trim(), password)
      const accepted = await onAuthenticated(response.access_token)
      if (!accepted) setError('This account does not have evaluator access.')
    } catch (err) {
      setError(getAuthErrorMessage(err))
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="judge-auth">
      <div className="judge-auth__grain" aria-hidden="true" />
      <Link className="judge-back-home" to="/"><ArrowLeft size={22} /> Return to Project Studio</Link>
      <section className="judge-auth-card" aria-labelledby="judge-auth-heading">
        <div className="judge-seal"><ClipboardCheck size={25} /></div>
        <p className="judge-eyebrow">Evaluator access / Mission 02</p>
        <h1 id="judge-auth-heading">Open the <em>Assessment Workspace.</em></h1>
        <p className="judge-auth-copy">Sign in with your evaluator account to review assigned student projects.</p>
        {(error || message) && <p className="judge-alert judge-alert--error" role="alert">{error || message}</p>}
        <form className="judge-form" onSubmit={submit}>
          <label>Email address<input type="email" autoComplete="username" required value={email} onInvalid={(event) => handleInvalidLoginEmail(event, setError)} onChange={(event) => setEmail(event.target.value)} /></label>
          <PasswordField id="judge-password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" maxLength={128} />
          <button className="judge-button judge-button--primary" type="submit" disabled={pending}>
            {pending ? <LoaderCircle className="judge-spin" size={18} /> : <ShieldCheck size={18} />}
            {pending ? 'Verifying access…' : 'Open evaluator workspace'}
          </button>
        </form>
      </section>
    </main>
  )
}

function JudgeDashboard() {
  const { assignmentId } = useParams()
  const navigate = useNavigate()
  const [token, setToken] = useState(null)
  const [profile, setProfile] = useState(null)
  const [assignments, setAssignments] = useState([])
  const [assignmentsLoaded, setAssignmentsLoaded] = useState(false)
  const [assignment, setAssignment] = useState(null)
  const [evaluation, setEvaluation] = useState(null)
  const [scores, setScores] = useState({})
  const [feedback, setFeedback] = useState('')
  const [reviewMode, setReviewMode] = useState(false)
  const [assignmentStatusFilter, setAssignmentStatusFilter] = useState('awaiting')
  const [loading, setLoading] = useState(true)
  const [reviewLoading, setReviewLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [documentLoading, setDocumentLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const handleSessionError = (err) => {
    if (err.status === 401 || err.status === 403) {
      clearJudgeToken()
      setToken(null)
      setProfile(null)
    }
  }

  const loadJudge = useCallback(async (authToken) => {
    setLoading(true)
    setError('')
    let authenticatedJudge = false
    try {
      const user = await participantApi.profile(authToken)
      if (user.role !== 'judge') {
        clearJudgeToken()
        setToken(null)
        setProfile(null)
        setError('This workspace is reserved for evaluator accounts.')
        return false
      }
      authenticatedJudge = true
      setProfile(user)
      setToken(authToken)
      setAssignments([])
      setAssignmentsLoaded(false)
      const items = await judgeApi.assignments(authToken)
      setAssignments(items)
      setAssignmentsLoaded(true)
      return true
    } catch (err) {
      if (err.status === 401 || err.status === 403) {
        clearJudgeToken()
        setToken(null)
        setProfile(null)
      } else if (authenticatedJudge) {
        setAssignmentsLoaded(false)
      }
      setError(err.message || 'Assigned projects could not be loaded.')
      return authenticatedJudge && err.status !== 401 && err.status !== 403
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    const authToken = readJudgeToken()
    if (authToken) loadJudge(authToken)
    else setLoading(false)
  }, [loadJudge])

  useEffect(() => {
    if (!token || !assignmentId) {
      setAssignment(null)
      setEvaluation(null)
      setScores({})
      setFeedback('')
      return undefined
    }
    let cancelled = false
    setReviewLoading(true)
    setError('')
    setNotice('')
    setEvaluation(null)
    setAssignment(null)
    setReviewMode(false)
    const loadReview = async () => {
      try {
        const selected = await judgeApi.assignment(assignmentId, token)
        let savedEvaluation = null
        try {
          savedEvaluation = await judgeApi.evaluation(assignmentId, token)
        } catch (err) {
          if (err.status !== 404) throw err
        }
        if (cancelled) return
        setAssignment(selected)
        setEvaluation(savedEvaluation)
        setReviewMode(false)
        setScores(savedEvaluation
          ? Object.fromEntries(savedEvaluation.scores.map((item) => [item.criterion_name, String(item.score)]))
          : Object.fromEntries(rubric.map((item) => [item.criterion_name, ''])))
        setFeedback(savedEvaluation?.overall_feedback || '')
      } catch (err) {
        if (!cancelled) {
          handleSessionError(err)
          setError(err.message || 'This assignment could not be opened.')
        }
      } finally {
        if (!cancelled) setReviewLoading(false)
      }
    }
    loadReview()
    return () => { cancelled = true }
  }, [assignmentId, token])

  const authenticate = (authToken) => loadJudge(authToken)

  const logout = () => {
    clearJudgeToken()
    setToken(null)
    setProfile(null)
    setAssignments([])
    setAssignment(null)
    setEvaluation(null)
    setError('')
    setNotice('')
    navigate('/judge', { replace: true })
  }

  const setScore = (criterion, value) => setScores((current) => ({ ...current, [criterion]: value }))

  const submitReview = async (event) => {
    event?.preventDefault?.()
    if (!assignment || !token || evaluation) return
    setSaving(true)
    setError('')
    setNotice('')
    const payload = {
      overall_feedback: feedback.trim(),
      scores: rubric.map(({ criterion_name }) => ({ criterion_name, score: Number(scores[criterion_name]) })),
    }
    try {
      const result = await judgeApi.submitEvaluation(assignment.id, payload, token)
      setEvaluation(result)
      setNotice('Assessment submitted successfully.')
      // The submission endpoint commits the review; reload its persisted status
      // so the project list and completion marker follow the database response.
      try {
        setAssignments(await judgeApi.assignments(token))
      } catch (refreshError) {
        handleSessionError(refreshError)
        setAssignments((current) => current.map((item) => item.id === assignment.id
          ? { ...item, status: 'reviewed' }
          : item))
        setNotice('Assessment submitted. The project status will refresh when the workspace reloads.')
      }
    } catch (err) {
      handleSessionError(err)
      setError(err.message || 'The assessment could not be submitted.')
    } finally {
      setSaving(false)
    }
  }

  const reviewEvaluation = (event) => {
    event.preventDefault()
    if (feedback.trim().length === 0) {
      setError('Feedback cannot be blank.')
      return
    }
    setError('')
    setReviewMode(true)
  }

  const downloadDocument = async () => {
    if (!assignment?.submission.document_url || !token) return
    setDocumentLoading(true)
    setError('')
    try {
      const blob = await judgeApi.downloadDocument(assignment.submission.document_url, token)
      const objectUrl = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = objectUrl
      anchor.download = assignment.submission.document_url.split('/').pop() || 'project-document'
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 30000)
    } catch (err) {
      handleSessionError(err)
      setError(err.message || 'The project document could not be downloaded.')
    } finally {
      setDocumentLoading(false)
    }
  }

  if (loading) return <main className="judge-loading"><LoaderCircle className="judge-spin" size={27} /><p>Opening the assessment workspace…</p></main>
  if (!token || !profile) return <JudgeSignIn onAuthenticated={authenticate} message={error} />

  const submission = assignment?.submission
  const completedCount = assignments.filter((item) => item.status === 'reviewed').length
  const pendingCount = assignments.filter((item) => item.status === 'pending').length
  const visibleAssignments = assignments.filter((item) => (
    assignmentStatusFilter === 'complete'
      ? item.status === 'reviewed'
      : item.status !== 'reviewed'
  ))

  return (
    <main className="judge-page">
      <header className="judge-topbar">
        <Link className="judge-brand" to="/"><span className="judge-brand__seal"><ScrollText size={19} /></span><span><b>PROJECT STUDIO</b><small>EVALUATION / MISSION 02</small></span></Link>
        <div className="judge-topbar__actions"><span className="judge-access"><i /> EVALUATOR</span><span className="judge-name">{profile.full_name}</span><button className="judge-logout" type="button" onClick={logout}><LogOut size={17} /> Sign out</button></div>
      </header>

      <div className="judge-shell">
        <header className="judge-page-heading">
          <div><p className="judge-eyebrow">Evaluator workspace / Project assessment</p><h1>Welcome, <em>{profile.full_name.split(' ')[0]}.</em></h1><p className="judge-lede">{assignmentId ? 'Assess this submitted project against the rubric. Submitted assessments are final.' : 'Your assigned student projects and assessment progress are gathered here.'}</p></div>
          <div className="judge-summary" aria-label="Project assessment summary">
            <div><b>{assignments.length}</b><span>ASSIGNED</span></div>
            <div><b>{pendingCount}</b><span>TO REVIEW</span></div>
            <div><b>{completedCount}</b><span>ASSESSED</span></div>
          </div>
        </header>

        {(error || notice) && <div className={`judge-alert ${notice && !error ? 'judge-alert--success' : ''}`} role={error ? 'alert' : 'status'}>{error || notice}</div>}

        {!assignmentId ? (
          assignments.length ? (
            <>
              <div className="judge-assignment-filters" role="group" aria-label="Filter projects by assessment status">
                <button type="button" className={assignmentStatusFilter === 'complete' ? 'is-active' : ''} aria-pressed={assignmentStatusFilter === 'complete'} onClick={() => setAssignmentStatusFilter('complete')}>
                  <span>ASSESSMENT COMPLETE</span><b>{completedCount}</b>
                </button>
                <button type="button" className={assignmentStatusFilter === 'awaiting' ? 'is-active' : ''} aria-pressed={assignmentStatusFilter === 'awaiting'} onClick={() => setAssignmentStatusFilter('awaiting')}>
                  <span>AWAITING REVIEW</span><b>{pendingCount}</b>
                </button>
              </div>
              {visibleAssignments.length ? (
                <section className="judge-assignment-grid" aria-label={`${assignmentStatusFilter === 'complete' ? 'Completed' : 'Awaiting review'} assigned projects`}>
              {visibleAssignments.map((item, index) => (
                <article className="judge-assignment-card" key={item.id}>
                  <div className="judge-assignment-card__top"><span>{String(index + 1).padStart(2, '0')} / PROJECT {item.id}</span><span className={`judge-status ${item.status === 'reviewed' ? 'is-reviewed' : ''}`}>{item.status === 'reviewed' && <span className="judge-status__marker" aria-hidden="true">●</span>} {item.status === 'reviewed' ? 'ASSESSMENT COMPLETE' : 'AWAITING REVIEW'}</span></div>
                  <p className="judge-assignment-card__track">{item.submission.track} · MISSION 02</p>
                  <h2>{item.submission.title}</h2>
                  <p className="judge-assignment-card__tagline">{item.submission.tagline}</p>
                  <div className="judge-assignment-card__meta"><span>Project group: {item.submission.team_name}</span><span>Assigned {formatDate(item.assigned_at)}</span></div>
                  <Link className="judge-button judge-button--outline" to={`/judge/assignments/${item.id}`}>Open assessment <ArrowUpRight size={18} /></Link>
                </article>
              ))}
                </section>
              ) : (
                <section className="judge-empty judge-empty--compact" aria-live="polite">
                  <span><ClipboardCheck size={25} /></span>
                  <h2>{assignmentStatusFilter === 'complete' ? 'No completed assessments yet.' : 'No projects are awaiting review.'}</h2>
                  <p>{assignmentStatusFilter === 'complete' ? 'Projects will appear here after their assessment is submitted.' : 'All assigned projects have been assessed.'}</p>
                </section>
              )}
            </>
          ) : assignmentsLoaded ? (
            <section className="judge-empty"><span><ClipboardCheck size={25} /></span><h2>No projects assigned yet.</h2><p>Projects assigned to your evaluator account will appear here.</p></section>
          ) : (
            <section className="judge-empty"><span><ClipboardCheck size={25} /></span><h2>Projects could not be loaded.</h2><p>{error || 'The workspace could not retrieve your assigned projects.'}</p><button className="judge-button judge-button--outline" type="button" onClick={() => loadJudge(token)}>Retry projects</button></section>
          )
        ) : (
          <section className="judge-review-layout" aria-label="Student project assessment">
            <div className="judge-review-main">
              <button className="judge-back-link" type="button" onClick={() => navigate('/judge')}><ArrowLeft size={18} /> All assigned projects</button>
              {reviewLoading ? <div className="judge-review-loading"><LoaderCircle className="judge-spin" size={25} /><span>Loading project…</span></div> : submission ? (
                <>
                  <article className="judge-project-card">
                    <div className="judge-project-card__top"><div><p className="judge-eyebrow">SUBMITTED PROJECT / {submission.id}</p><h2>{submission.title}</h2></div><span className="judge-status is-sealed">SUBMITTED</span></div>
                    <p className="judge-project-tagline">{submission.tagline}</p>
                    <dl className="judge-project-meta"><div><dt>Project group</dt><dd>{submission.team_name}</dd></div><div><dt>Course, subject, or theme</dt><dd>{submission.track}</dd></div><div><dt>Group identifier</dt><dd>{submission.kamon_symbol}</dd></div><div><dt>Submission status</dt><dd>{submission.status.toUpperCase() === 'SEALED' ? 'SUBMITTED' : submission.status.toUpperCase()}</dd></div><div><dt>Assigned</dt><dd>{formatDate(assignment.assigned_at)}</dd></div><div><dt>Submitted</dt><dd>{formatDate(submission.submitted_at)}</dd></div></dl>
                    <div className="judge-project-copy"><h3>Project description</h3><p>{submission.description}</p></div>
                    <div className="judge-project-copy"><h3>Technology stack</h3><p>{submission.tech_stack || 'Not provided'}</p></div>
                    <div className="judge-project-links">
                      <a href={submission.repo_url} target="_blank" rel="noreferrer"><Github size={18} /> GitHub repository <ExternalLink size={15} /></a>
                      {submission.demo_url && <a href={submission.demo_url} target="_blank" rel="noreferrer"><ArrowUpRight size={18} /> Project presentation <ExternalLink size={15} /></a>}
                      {submission.document_url && <button type="button" onClick={downloadDocument} disabled={documentLoading}>{documentLoading ? <LoaderCircle className="judge-spin" size={18} /> : <FileDown size={18} />} Supporting document {documentLoading ? '· Loading' : ''}</button>}
                    </div>
                  </article>
                </>
              ) : !reviewLoading && <div className="judge-empty judge-empty--compact"><h2>Project unavailable.</h2><p>It may have been removed or is not assigned to this evaluator account.</p></div>}
            </div>

            {submission && !reviewLoading && (
              <aside className="judge-rubric-panel">
                <div className="judge-rubric-heading"><div><p className="judge-eyebrow">ASSESSMENT RUBRIC / 01</p><h2>Project assessment</h2></div><Star size={20} /></div>
                {evaluation ? (
                  <div className="judge-evaluation-result">
                    <p className="judge-result-kicker"><Check size={17} /> FINAL ASSESSMENT</p>
                    <div className="judge-weighted-score"><b>{evaluation.weighted_score.toFixed(2)}</b><span>/ 10</span></div>
                    <ul>{rubric.map((criterion) => {
                      const recorded = evaluation.scores.find((item) => item.criterion_name === criterion.criterion_name)
                      return <li key={criterion.criterion_name}><span>{criterion.label}<small>{criterion.weight} weight</small></span><b>{recorded?.score.toFixed(2) ?? '—'}</b></li>
                    })}</ul>
                    <div className="judge-feedback-result"><h3>Overall feedback</h3><p>{evaluation.overall_feedback}</p></div>
                    <p className="judge-final-note">This assessment is final and cannot be revised.</p>
                  </div>
                ) : assignment.status === 'reviewed' ? (
                  <div className="judge-evaluation-result">
                    <p className="judge-result-kicker"><Check size={17} /> ASSESSMENT COMPLETE</p>
                    <p className="judge-final-note">This project is marked assessed. Its assessment record could not be loaded, so scoring is locked.</p>
                  </div>
                ) : reviewMode ? (
                  <div className="judge-evaluation-preview">
                    <p className="judge-result-kicker"><ClipboardCheck size={17} /> REVIEW BEFORE SUBMITTING</p>
                    <p className="judge-rubric-note">Check each score and your feedback. Submitting makes this assessment final.</p>
                    <ul>{rubric.map((criterion) => (
                      <li key={criterion.criterion_name}><span>{criterion.label}<small>{criterion.weight} weight</small></span><b>{Number(scores[criterion.criterion_name]).toFixed(2)}</b></li>
                    ))}</ul>
                    <div className="judge-feedback-result"><h3>Overall feedback</h3><p>{feedback.trim()}</p></div>
                    <div className="judge-preview-actions">
                      <button className="judge-button judge-button--outline" type="button" onClick={() => setReviewMode(false)}>Back to scoring</button>
                      <button className="judge-button judge-button--primary" type="button" disabled={saving} onClick={() => submitReview()}>{saving ? <LoaderCircle className="judge-spin" size={18} /> : <Check size={18} />}{saving ? 'Submitting assessment…' : 'Confirm assessment'}</button>
                    </div>
                  </div>
                ) : (
                  <form className="judge-evaluation-form" onSubmit={reviewEvaluation}>
                    <p className="judge-rubric-note">Score each criterion from 0 to 10. The platform applies the rubric weights.</p>
                    {rubric.map((criterion, index) => (
                      <fieldset className="judge-criterion" key={criterion.criterion_name}>
                        <legend><span>{String(index + 1).padStart(2, '0')}</span><b>{criterion.label}</b><small>{criterion.weight}</small></legend>
                        <p>{criterion.description}</p>
                        <label htmlFor={`score-${index}`}>Grade <span>(0–10)</span></label>
                        <input id={`score-${index}`} type="number" min="0" max="10" step="0.01" required value={scores[criterion.criterion_name] ?? ''} onChange={(event) => setScore(criterion.criterion_name, event.target.value)} aria-label={`${criterion.label} grade from 0 to 10`} />
                      </fieldset>
                    ))}
                    <label className="judge-feedback-label" htmlFor="overall-feedback">Feedback for the student <span>Required · max 10,000 characters</span></label>
                    <textarea id="overall-feedback" required minLength="1" maxLength="10000" value={feedback} onChange={(event) => setFeedback(event.target.value)} placeholder="Share clear, constructive feedback the student can use." />
                    <button className="judge-button judge-button--primary" type="submit" disabled={saving}><ClipboardCheck size={18} /> Review grades and feedback</button>
                    <p className="judge-final-note">Submitting records this assessment permanently. Revisions are not supported.</p>
                  </form>
                )}
              </aside>
            )}
          </section>
        )}

        <footer className="judge-footer"><span>PROJECT STUDIO / MISSION 02</span><span>EVALUATOR ACCESS / {profile.email}</span></footer>
      </div>
    </main>
  )
}

export default JudgeDashboard
