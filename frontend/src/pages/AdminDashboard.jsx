import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import {
  Activity, ArrowLeft, ArrowUpRight, BadgeCheck, BarChart3, Check, ChevronDown,
  CircleAlert, ClipboardList, Download, ExternalLink, Github, LoaderCircle,
  LogOut, RefreshCw, Search, Send, ShieldCheck, ScrollText, Trophy, Users, X,
} from 'lucide-react'
import DataRain from '../components/DataRain.jsx'
import PasswordField from '../components/PasswordField.jsx'
import {
  adminApi, clearAdminToken, getAuthErrorMessage, handleInvalidLoginEmail, readAdminToken,
} from '../services/participantApi.js'
import './admin.css'

function formatDate(value) {
  if (!value) return 'Not recorded'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Not recorded'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function evaluationKey(judgeId, submissionId) {
  return `${judgeId}:${submissionId}`
}

const ASSESSMENT_PROJECT_KEY = 'mission-02-admin-assessment-project'

function readAssessmentProjectId() {
  try { return window.sessionStorage.getItem(ASSESSMENT_PROJECT_KEY) || '' } catch { return '' }
}

function saveAssessmentProjectId(id) {
  try { window.sessionStorage.setItem(ASSESSMENT_PROJECT_KEY, id) } catch { /* Keep selection in memory if storage is unavailable. */ }
}

function AdminSignIn({ error, onAuthenticate }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [pending, setPending] = useState(false)
  const [formError, setFormError] = useState('')

  const submit = async (event) => {
    event.preventDefault()
    setPending(true)
    setFormError('')
    try {
      const result = await adminApi.login(email.trim(), password)
      const accepted = await onAuthenticate(result.access_token)
      if (!accepted) setFormError(error || 'This account does not have administrator access.')
    } catch (err) {
      setFormError(getAuthErrorMessage(err))
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="admin-auth">
      <DataRain count={420} flowSpeed={0.6} autopilot={false} />
      <div className="admin-auth__grain" aria-hidden="true" />
      <Link className="admin-back-home" to="/"><ArrowLeft size={20} /> Return to Project Studio</Link>
      <section className="admin-auth-card" aria-labelledby="admin-auth-title">
        <div className="admin-seal"><ShieldCheck size={25} /></div>
        <p className="admin-eyebrow">Project Studio / Administration</p>
        <h1 id="admin-auth-title">Open <em>platform administration.</em></h1>
        <p className="admin-auth-copy">Administrator access is reserved for authorized platform staff.</p>
        {(formError || error) && <p className="admin-alert admin-alert--error" role="alert">{formError || error}</p>}
        <form className="admin-form" onSubmit={submit}>
          <label htmlFor="admin-email">Email address
            <input id="admin-email" type="email" autoComplete="username" required value={email} onInvalid={(event) => handleInvalidLoginEmail(event, setFormError)} onChange={(event) => setEmail(event.target.value)} />
          </label>
          <PasswordField id="admin-password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" maxLength={128} />
          <button className="admin-button admin-button--primary" type="submit" disabled={pending}>
            {pending ? <LoaderCircle className="admin-spin" size={18} /> : <ShieldCheck size={18} />}
            {pending ? 'Verifying access…' : 'Open admin dashboard'}
          </button>
        </form>
        <p className="admin-auth-note">Administrative actions are verified by the platform service.</p>
      </section>
    </main>
  )
}

function StatCard({ icon: Icon, label, value, detail, tone = '' }) {
  return (
    <article className={`admin-stat ${tone ? `admin-stat--${tone}` : ''}`}>
      <span className="admin-stat__icon"><Icon size={19} /></span>
      <div><p>{label}</p><strong>{value}</strong><small>{detail}</small></div>
    </article>
  )
}

function StatusBadge({ status }) {
  const sealed = status === 'sealed'
  return <span className={`admin-status ${sealed ? 'is-sealed' : 'is-draft'}`}>{sealed ? 'SUBMITTED' : 'DRAFT'}</span>
}

function AdminDashboard() {
  const navigate = useNavigate()
  const [token, setToken] = useState(null)
  const [profile, setProfile] = useState(null)
  const [submissions, setSubmissions] = useState([])
  const [judges, setJudges] = useState([])
  const [assignments, setAssignments] = useState([])
  const [evaluations, setEvaluations] = useState([])
  const [leaderboard, setLeaderboard] = useState([])
  const [publishedState, setPublishedState] = useState({ published: false, results: [] })
  const [eligibleProjects, setEligibleProjects] = useState([])
  const [loading, setLoading] = useState(true)
  const [leaderboardLoading, setLeaderboardLoading] = useState(false)
  const [actionPending, setActionPending] = useState(false)
  const [documentPending, setDocumentPending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [selectedSubmission, setSelectedSubmission] = useState(null)
  const [selectedAssessmentProjectId, setSelectedAssessmentProjectId] = useState(readAssessmentProjectId)
  const [judgeId, setJudgeId] = useState('')
  const [submissionId, setSubmissionId] = useState('')
  const [selectedTrack, setSelectedTrack] = useState('')
  const [confirmation, setConfirmation] = useState(null)

  const handleApiError = useCallback((err) => {
    setError(err.message || 'The requested platform data could not be loaded.')
    if (err.status === 401 || err.status === 403) {
      clearAdminToken()
      setToken(null)
      setProfile(null)
    }
  }, [])

  const loadDashboard = useCallback(async (authToken) => {
    setLoading(true)
    setError('')
    setNotice('')
    try {
      const user = await adminApi.profile(authToken)
      if (user.role !== 'admin') {
        clearAdminToken()
        setToken(null)
        setProfile(null)
        setError('This portal is reserved for administrator accounts.')
        return false
      }

      setProfile(user)
      setToken(authToken)
      const [allSubmissions, allJudges, allAssignments, allEvaluations, eligiblePreview] = await Promise.all([
        adminApi.submissions(authToken),
        adminApi.judges(authToken),
        adminApi.assignments(authToken),
        adminApi.evaluations(authToken),
        adminApi.previewLeaderboard(authToken, ''),
      ])
      setSubmissions(allSubmissions)
      setJudges(allJudges)
      setAssignments(allAssignments)
      setEvaluations(allEvaluations)
      setEligibleProjects(eligiblePreview)
      setJudgeId((current) => allJudges.some((item) => String(item.id) === String(current))
        ? current
        : String(allJudges[0]?.id || ''))
      setSubmissionId((current) => allSubmissions.some((item) => String(item.id) === String(current) && item.status === 'sealed')
        ? current
        : String(allSubmissions.find((item) => item.status === 'sealed')?.id || ''))
      return true
    } catch (err) {
      handleApiError(err)
      return false
    } finally {
      setLoading(false)
    }
  }, [handleApiError])

  useEffect(() => {
    const savedToken = readAdminToken()
    if (savedToken) loadDashboard(savedToken)
    else setLoading(false)
  }, [loadDashboard])

  const tracks = useMemo(
    () => [...new Set(submissions.map((item) => item.track).filter(Boolean))].sort((a, b) => a.localeCompare(b)),
    [submissions],
  )

  const loadLeaderboard = useCallback(async (authToken, track) => {
    setLeaderboardLoading(true)
    try {
      const [preview, publication] = await Promise.all([
        adminApi.previewLeaderboard(authToken, track),
        adminApi.publishedLeaderboard(track),
      ])
      setLeaderboard(preview)
      setPublishedState(publication || { published: false, results: [] })
    } catch (err) {
      handleApiError(err)
    } finally {
      setLeaderboardLoading(false)
    }
  }, [handleApiError])

  useEffect(() => {
    if (token && profile?.role === 'admin') loadLeaderboard(token, selectedTrack)
  }, [token, profile, selectedTrack, loadLeaderboard])

  const logout = () => {
    clearAdminToken()
    setToken(null)
    setProfile(null)
    setSubmissions([])
    setAssignments([])
    setEvaluations([])
    setLeaderboard([])
    setError('')
    setNotice('')
    navigate('/admin/studio', { replace: true })
  }

  const assignmentBySubmission = useMemo(() => {
    const map = new Map()
    assignments.forEach((assignment) => {
      const key = String(assignment.submission.id)
      const current = map.get(key) || []
      current.push(assignment)
      map.set(key, current)
    })
    return map
  }, [assignments])

  const evaluationByJudgeSubmission = useMemo(
    () => new Map(evaluations.map((item) => [evaluationKey(item.judge_id, item.submission_id), item])),
    [evaluations],
  )

  const eligibleProjectById = useMemo(
    () => new Map(eligibleProjects.map((item) => [String(item.submission_id), item])),
    [eligibleProjects],
  )

  const finalizedEvaluationKeys = useMemo(
    () => new Set(evaluations.filter((item) => item.is_finalized)
      .map((item) => evaluationKey(item.judge_id, item.submission_id))),
    [evaluations],
  )

  const judgeRoster = judges

  const sealedSubmissions = useMemo(
    () => submissions.filter((item) => item.status === 'sealed'),
    [submissions],
  )

  useEffect(() => {
    if (!sealedSubmissions.length) {
      setSelectedAssessmentProjectId('')
      saveAssessmentProjectId('')
      return
    }
    const currentIsAvailable = sealedSubmissions.some(
      (item) => String(item.id) === String(selectedAssessmentProjectId),
    )
    if (currentIsAvailable) return
    const preferred = sealedSubmissions.find((item) => item.title.trim().toLowerCase() === 'hidden scroll')
    const nextId = String((preferred || sealedSubmissions[0]).id)
    setSelectedAssessmentProjectId(nextId)
    saveAssessmentProjectId(nextId)
  }, [sealedSubmissions, selectedAssessmentProjectId])

  const reviewMonitoring = useMemo(() => new Map(sealedSubmissions.map((submission) => {
    const assignmentRows = assignmentBySubmission.get(String(submission.id)) || []
    const reviewers = [...new Map(assignmentRows.map((assignment) => [
      String(assignment.judge.id),
      {
        assignment,
        evaluation: evaluationByJudgeSubmission.get(evaluationKey(assignment.judge.id, submission.id)) || null,
      },
    ])).values()]
    const finalizedReviewers = reviewers.filter(({ evaluation }) => evaluation?.is_finalized)
    const eligibleProject = eligibleProjectById.get(String(submission.id))
    const isEligible = Boolean(eligibleProject)
    const eligibilityReason = isEligible
      ? 'Three distinct judges have finalized their assessments.'
      : reviewers.length !== 3
        ? reviewers.length < 3
          ? `Awaiting assignments: ${reviewers.length} of 3 distinct judges assigned.`
          : `The three-judge rule requires exactly 3 distinct assignments; ${reviewers.length} are present.`
        : finalizedReviewers.length < 3
          ? `Awaiting finalized evaluations: ${finalizedReviewers.length} of 3 distinct judges.`
          : 'This project is not eligible under the current leaderboard requirements.'

    return [String(submission.id), {
      reviewers,
      finalizedReviewers,
      isEligible,
      eligibilityReason,
      finalScore: eligibleProject?.weighted_score ?? null,
    }]
  })), [sealedSubmissions, assignmentBySubmission, evaluationByJudgeSubmission, eligibleProjectById])

  const selectedAssessmentProject = sealedSubmissions.find(
    (item) => String(item.id) === String(selectedAssessmentProjectId),
  ) || null
  const selectedAssessmentReview = selectedAssessmentProject
    ? reviewMonitoring.get(String(selectedAssessmentProject.id))
    : null
  const selectedEligibleProject = selectedAssessmentProject
    ? eligibleProjectById.get(String(selectedAssessmentProject.id))
    : null

  const selectAssessmentProject = (event) => {
    const nextId = event.target.value
    setSelectedAssessmentProjectId(nextId)
    saveAssessmentProjectId(nextId)
  }

  const assignableSubmissions = useMemo(() => sealedSubmissions.filter((submission) => (
    !assignments.some((item) => String(item.submission.id) === String(submission.id)
      && String(item.judge.id) === String(judgeId))
  )), [sealedSubmissions, assignments, judgeId])

  const filteredSubmissions = useMemo(() => {
    const query = search.trim().toLowerCase()
    return submissions.filter((item) => {
      const matchesStatus = statusFilter === 'all' || item.status === statusFilter
      const matchesText = !query || [item.title, item.team_name, item.track, item.description]
        .some((value) => String(value || '').toLowerCase().includes(query))
      return matchesStatus && matchesText
    })
  }, [submissions, search, statusFilter])

  const sealedCount = sealedSubmissions.length
  const unassignedCount = sealedSubmissions.filter((item) => !assignmentBySubmission.has(String(item.id))).length
  const completedEvaluationCount = evaluations.filter((item) => item.is_finalized).length
  const pendingCount = assignments.filter((item) => (
    !finalizedEvaluationKeys.has(evaluationKey(item.judge.id, item.submission.id))
  )).length

  const refreshDashboard = async () => {
    if (token) await loadDashboard(token)
  }

  const submitAssignment = async (event) => {
    event.preventDefault()
    setError('')
    setNotice('')
    if (!token || !judgeId || !submissionId) {
      setError('Select an evaluator and a submitted project.')
      return
    }
    if (assignments.some((item) => String(item.judge.id) === String(judgeId)
      && String(item.submission.id) === String(submissionId))) {
      setError('This evaluator already has an assignment for that project.')
      return
    }

    setActionPending(true)
    try {
      await adminApi.assignSubmission({ submission_id: Number(submissionId), judge_id: Number(judgeId) }, token)
      setNotice('Project assigned successfully.')
      await loadDashboard(token)
      setSubmissionId('')
    } catch (err) {
      handleApiError(err)
    } finally {
      setActionPending(false)
    }
  }

  const downloadDocument = async (documentUrl) => {
    if (!token) return
    setDocumentPending(true)
    setError('')
    try {
      const blob = await adminApi.downloadDocument(documentUrl, token)
      const objectUrl = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = objectUrl
      link.download = documentUrl.split('/').pop() || 'project-document'
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(objectUrl)
    } catch (err) {
      handleApiError(err)
    } finally {
      setDocumentPending(false)
    }
  }

  const runLeaderboardAction = async () => {
    if (!token || !confirmation) return
    const action = confirmation.action
    setConfirmation(null)
    setActionPending(true)
    setError('')
    setNotice('')
    try {
      const result = action === 'publish'
        ? await adminApi.publishLeaderboard(selectedTrack, token)
        : await adminApi.unpublishLeaderboard(selectedTrack, token)
      setNotice(action === 'publish'
        ? `Leaderboard published for ${result.tracks?.join(', ') || 'the selected tracks'}.`
        : 'Leaderboard publication removed.')
      await loadLeaderboard(token, selectedTrack)
    } catch (err) {
      handleApiError(err)
    } finally {
      setActionPending(false)
    }
  }

  const authenticate = (authToken) => loadDashboard(authToken)

  if (loading && !profile) {
    return <main className="admin-loading"><LoaderCircle className="admin-spin" size={30} /><p>Opening platform administration…</p></main>
  }

  if (!token || profile?.role !== 'admin') {
    return <Navigate to="/admin/studio" replace />
  }

  return (
    <main className="admin-page">
      <DataRain className="admin-rain" count={520} flowSpeed={0.62} autopilot={false} />
      <div className="admin-page__veil" aria-hidden="true" />
      <header className="admin-topbar">
        <Link className="admin-brand" to="/">
          <span className="admin-brand__seal"><ScrollText size={20} /></span>
          <span><b>PROJECT STUDIO</b><small>PLATFORM ADMIN / 02</small></span>
        </Link>
        <div className="admin-topbar__actions">
          <span className="admin-access"><i /> PLATFORM ADMIN</span>
          <span className="admin-name">{profile.full_name}</span>
          <Link className="admin-logout" to="/admin/studio">Project Studio oversight</Link>
          <button className="admin-logout" type="button" onClick={logout}><LogOut size={17} /> Sign out</button>
        </div>
      </header>

      <div className="admin-layout">
        <aside className="admin-sidebar" aria-label="Admin dashboard sections">
          <p className="admin-eyebrow">Platform management</p>
          <a href="#overview"><Activity size={17} /> Overview</a>
          <a href="#submissions"><ScrollText size={17} /> Submissions</a>
          <a href="#judges"><Users size={17} /> Evaluators</a>
          <a href="#evaluations"><ClipboardList size={17} /> Assessments</a>
          <a href="#leaderboard"><Trophy size={17} /> Event rankings</a>
          <div className="admin-sidebar__seal" aria-hidden="true">忍</div>
        </aside>

        <div className="admin-content">
          <section className="admin-heading" id="overview">
            <div>
              <p className="admin-eyebrow">Project Studio / Operations</p>
              <h1>Project <em>Overview.</em></h1>
              <p className="admin-lede">Manage student project submissions, evaluator assignments, assessment progress, and optional Mission 02 event rankings.</p>
            </div>
            <button className="admin-button admin-button--quiet" type="button" onClick={refreshDashboard} disabled={loading}>
              {loading ? <LoaderCircle className="admin-spin" size={17} /> : <RefreshCw size={17} />} Refresh data
            </button>
          </section>

          {error && <p className="admin-alert admin-alert--error" role="alert"><CircleAlert size={18} />{error}</p>}
          {notice && <p className="admin-alert admin-alert--success" role="status"><Check size={18} />{notice}<button type="button" aria-label="Dismiss notice" onClick={() => setNotice('')}><X size={17} /></button></p>}

          {loading ? (
            <div className="admin-panel admin-loading-inline"><LoaderCircle className="admin-spin" size={25} /><span>Loading platform records…</span></div>
          ) : (
            <>
              <section className="admin-stat-grid" aria-label="Mission overview statistics">
                <StatCard icon={ScrollText} label="Student projects" value={submissions.length} detail="Draft and submitted work" />
                <StatCard icon={BadgeCheck} label="Submitted projects" value={sealedCount} detail="Ready for assessment" tone="crimson" />
                <StatCard icon={Send} label="Unassigned projects" value={unassignedCount} detail="Submitted work without an evaluator" />
                <StatCard icon={Users} label="Registered evaluators" value={judgeRoster.length} detail="Available in the evaluator directory" />
                <StatCard icon={Check} label="Completed assessments" value={completedEvaluationCount} detail="Finalized grades and feedback" tone="gold" />
                <StatCard icon={Activity} label="Pending assessments" value={pendingCount} detail="Assigned work awaiting review" />
              </section>

              <section className="admin-panel admin-section" id="submissions">
                <div className="admin-section__heading">
                  <div><p className="admin-eyebrow">01 / Student work</p><h2>Project submissions</h2></div>
                  <span className="admin-count">{filteredSubmissions.length} / {submissions.length} records</span>
                </div>
                <div className="admin-toolbar">
                  <label className="admin-search"><Search size={18} /><span className="admin-sr-only">Search student projects</span><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search project, group, course…" /></label>
                  <label className="admin-select"><span><ChevronDown size={15} /></span><select aria-label="Filter by submission status" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="all">All statuses</option><option value="sealed">Submitted</option><option value="draft">Draft</option></select></label>
                </div>
                {filteredSubmissions.length === 0 ? (
                  <div className="admin-empty"><ScrollText size={25} /><h3>No matching projects</h3><p>Try another search or submission status.</p></div>
                ) : (
                  <div className="admin-table-wrap">
                    <table className="admin-table">
                      <thead><tr><th>Project / group</th><th>Course or theme</th><th>Submission</th><th>Assignment progress</th><th>Assigned judges</th><th>Updated</th><th><span className="admin-sr-only">Details</span></th></tr></thead>
                      <tbody>{filteredSubmissions.map((item) => {
                        const assigned = [...new Map((assignmentBySubmission.get(String(item.id)) || []).map((entry) => [String(entry.judge.id), entry])).values()]
                        const assignmentComplete = item.status === 'sealed' && assigned.length === 3
                        return <tr key={item.id}>
                          <td><strong>{item.title}</strong><small>{item.team_name}</small></td>
                          <td>{item.track}</td>
                          <td><StatusBadge status={item.status} /></td>
                          <td><span className={`admin-status ${assignmentComplete ? 'is-complete' : 'is-pending'}`}>{item.status !== 'sealed' ? 'NOT SUBMITTED' : assignmentComplete ? 'FULLY ASSIGNED' : 'AWAITING ASSIGNMENTS'}</span><small>{item.status === 'sealed' ? `${assigned.length} of 3 distinct judges` : 'Assignment opens after submission'}</small></td>
                          <td>{assigned.length ? assigned.map((entry) => entry.judge.full_name).join(', ') : <span className="admin-muted">No judges assigned</span>}</td>
                          <td>{formatDate(item.updated_at)}</td>
                          <td><button className="admin-icon-button" type="button" aria-label={`View ${item.title} details`} onClick={() => setSelectedSubmission(item)}><ArrowUpRight size={18} /></button></td>
                        </tr>
                      })}</tbody>
                    </table>
                  </div>
                )}
                <p className="admin-section-note">Drafts are visible to administrators but cannot be assigned for assessment until submitted.</p>
              </section>

              <div className="admin-two-column">
                <section className="admin-panel admin-section" id="judges">
                  <div className="admin-section__heading">
                    <div><p className="admin-eyebrow">02 / Assessment assignments</p><h2>Evaluator management</h2></div>
                    <span className="admin-count">{judgeRoster.length} registered</span>
                  </div>
                  {judgeRoster.length === 0 ? (
                    <div className="admin-empty admin-empty--compact"><Users size={23} /><h3>No evaluators registered</h3><p>Registered evaluator accounts will appear here and can be assigned submitted projects.</p></div>
                  ) : (
                    <div className="admin-judge-list">{judgeRoster.map((judge) => {
                      const judgeAssignments = assignments.filter((item) => String(item.judge.id) === String(judge.id))
                      const completed = judgeAssignments.filter((item) => finalizedEvaluationKeys.has(evaluationKey(judge.id, item.submission.id))).length
                      const pending = judgeAssignments.length - completed
                      return <article className="admin-judge-card" key={judge.id}>
                        <span className="admin-judge-card__seal"><Users size={18} /></span>
                        <div className="admin-judge-card__identity"><strong>{judge.full_name}</strong><small>{judge.email}</small></div>
                        <span className="admin-judge-metric"><b>{judgeAssignments.length}</b><small>assigned</small></span>
                        <span className="admin-judge-metric"><b>{pending}</b><small>to review</small></span>
                        <span className="admin-judge-metric"><b>{completed}</b><small>assessed</small></span>
                      </article>
                    })}</div>
                  )}
                  <form className="admin-assignment-form" onSubmit={submitAssignment}>
                    <h3>Assign a submitted project</h3>
                    <label>Evaluator
                      <span className="admin-assignment-select"><select required value={judgeId} onChange={(event) => setJudgeId(event.target.value)} disabled={!judgeRoster.length}>
                        <option value="">{judgeRoster.length ? 'Choose an evaluator' : 'No evaluators available'}</option>
                        {judgeRoster.map((judge) => <option key={judge.id} value={judge.id}>{judge.full_name} · {judge.email}</option>)}
                      </select><ChevronDown size={18} aria-hidden="true" /></span>
                    </label>
                    <label>Submitted project
                      <span className="admin-assignment-select"><select required value={submissionId} onChange={(event) => setSubmissionId(event.target.value)} disabled={!assignableSubmissions.length}>
                        <option value="">{sealedSubmissions.length ? 'Choose a project' : 'No submitted projects available'}</option>
                        {assignableSubmissions.map((item) => <option key={item.id} value={item.id}>{item.title} · {item.team_name}</option>)}
                      </select><ChevronDown size={18} aria-hidden="true" /></span>
                    </label>
                    <button className="admin-button admin-button--primary" type="submit" disabled={actionPending || !judgeRoster.length || !assignableSubmissions.length}>
                      {actionPending ? <LoaderCircle className="admin-spin" size={17} /> : <Send size={17} />} Assign project
                    </button>
                    {!judgeRoster.length && <p className="admin-section-note">No evaluator accounts are currently available for assignments.</p>}
                  </form>
                </section>

                <section className="admin-panel admin-section" id="evaluations">
                  <div className="admin-section__heading">
                    <div><p className="admin-eyebrow">03 / Assessment progress</p><h2>Assessment monitoring</h2></div>
                    <span className="admin-count">One submitted project at a time</span>
                  </div>
                  {sealedSubmissions.length === 0 ? (
                    <div className="admin-empty admin-empty--compact"><ClipboardList size={23} /><h3>No submitted projects yet</h3><p>Sealed student submissions will appear here with their three-judge assignment and assessment progress.</p></div>
                  ) : (
                    <div className="admin-review-project-list">
                      <label className="admin-assessment-project-picker" htmlFor="assessment-project-select">
                        <span>Submitted project</span>
                        <span className="admin-assignment-select">
                          <select id="assessment-project-select" value={selectedAssessmentProjectId} onChange={selectAssessmentProject}>
                            {sealedSubmissions.map((submission) => (
                              <option key={submission.id} value={submission.id}>
                                {eligibleProjectById.has(String(submission.id)) ? '● ' : ''}{submission.title} · {submission.team_name}
                              </option>
                            ))}
                          </select>
                          <ChevronDown size={18} aria-hidden="true" />
                        </span>
                      </label>
                      {selectedAssessmentProject && selectedAssessmentReview && (
                        <article className="admin-review-project" key={selectedAssessmentProject.id}>
                          <div className="admin-assessment-project-facts" aria-label="Selected project information">
                            <div><span>Team</span><strong>{selectedAssessmentProject.team_name}</strong></div>
                            <div><span>Project Name</span><strong>{selectedAssessmentProject.title}</strong></div>
                            <div><span>Theme</span><strong>{selectedAssessmentProject.track}</strong></div>
                          </div>
                          <div className="admin-assessment-progress" aria-label="Assignment and evaluation progress">
                            <div>
                              <span>Assignment progress</span>
                              <strong>{selectedAssessmentReview.reviewers.length} / 3 assigned</strong>
                              <small>{selectedAssessmentReview.reviewers.length === 3 ? 'Fully assigned' : 'Awaiting assignment'}</small>
                            </div>
                            <div>
                              <span>Evaluation progress</span>
                              <strong>{selectedAssessmentReview.finalizedReviewers.length} / 3 finalized</strong>
                              <small>Finalized evaluations only</small>
                            </div>
                          </div>
                          <div className={`admin-review-project__eligibility ${selectedEligibleProject ? 'is-eligible' : ''}`} role="status">
                            {selectedEligibleProject
                              ? <><span>Leaderboard eligible · final average</span><strong>{Number(selectedEligibleProject.weighted_score).toFixed(2)}<small> / 10</small></strong></>
                              : <><CircleAlert size={15} /><span>{selectedAssessmentReview.eligibilityReason}</span></>}
                          </div>
                          <div className="admin-reviewers" aria-label={`Judge assessments for ${selectedAssessmentProject.title}`}>
                            {selectedAssessmentReview.reviewers.map(({ assignment, evaluation }) => {
                              const finalized = Boolean(evaluation?.is_finalized)
                              const judgeName = assignment.judge.full_name
                              const reviewStatus = finalized ? 'Finalized' : 'Awaiting Evaluation'
                              return <details className="admin-evaluation" key={assignment.id}>
                                <summary>
                                  <span><strong>{judgeName}</strong><small>Assigned {formatDate(assignment.assigned_at)}</small></span>
                                  <span className={`admin-status ${finalized ? 'is-complete' : 'is-pending'}`}>{reviewStatus}</span>
                                  <b>{evaluation ? Number(evaluation.weighted_score).toFixed(2) : '—'}<small>{evaluation ? ' / 10' : ''}</small></b>
                                </summary>
                                {evaluation ? <div className="admin-evaluation__body">
                                  <ul>{evaluation.scores.map((score) => <li key={score.criterion_name}><span>{score.criterion_name}<small>{Math.round(score.weight * 100)}% weight</small></span><b>{Number(score.score).toFixed(2)} / 10</b></li>)}</ul>
                                  <h4>Feedback for the student</h4><p>{evaluation.overall_feedback || 'No feedback recorded.'}</p>
                                </div> : <p className="admin-review-pending">This judge has not submitted an evaluation yet.</p>}
                              </details>
                            })}
                            {Array.from({ length: Math.max(0, 3 - selectedAssessmentReview.reviewers.length) }, (_, index) => (
                              <div className="admin-evaluation admin-evaluation--unassigned" key={`unassigned-${index}`}>
                                <span>Judge slot {selectedAssessmentReview.reviewers.length + index + 1}</span>
                                <strong>Awaiting Assignment</strong>
                              </div>
                            ))}
                          </div>
                        </article>
                      )}
                    </div>
                  )}
                </section>
              </div>

              <section className="admin-panel admin-section" id="leaderboard">
                <div className="admin-section__heading">
                  <div><p className="admin-eyebrow">04 / Mission 02 event</p><h2>Event rankings</h2></div>
                  <span className={`admin-publication ${publishedState.published ? 'is-live' : ''}`}><i />{publishedState.published ? 'PUBLICATION LIVE' : 'NOT PUBLISHED'}</span>
                </div>
                <div className="admin-leaderboard-tools">
                  <p>Preview Mission 02 rankings, then confirm before publishing them to the public event leaderboard.</p>
                  <label className="admin-select"><span><ChevronDown size={15} /></span><select aria-label="Event ranking course or theme" value={selectedTrack} onChange={(event) => setSelectedTrack(event.target.value)}><option value="">All courses or themes</option>{tracks.map((track) => <option key={track} value={track}>{track}</option>)}</select></label>
                  <button className="admin-button admin-button--quiet" type="button" onClick={() => token && loadLeaderboard(token, selectedTrack)} disabled={leaderboardLoading}>
                    {leaderboardLoading ? <LoaderCircle className="admin-spin" size={17} /> : <RefreshCw size={17} />} Preview
                  </button>
                  <button className="admin-button admin-button--primary" type="button" onClick={() => setConfirmation({ action: 'publish' })} disabled={actionPending || leaderboardLoading || leaderboard.length === 0}>
                    <Trophy size={17} /> Publish
                  </button>
                  <button className="admin-button admin-button--danger-quiet" type="button" onClick={() => setConfirmation({ action: 'unpublish' })} disabled={actionPending || !publishedState.published}>
                    Unpublish
                  </button>
                </div>
                {leaderboardLoading ? (
                  <div className="admin-empty admin-empty--compact"><LoaderCircle className="admin-spin" size={22} /><p>Calculating current event rankings…</p></div>
                ) : leaderboard.length === 0 ? (
                  <div className="admin-empty admin-empty--compact"><Trophy size={23} /><h3>No eligible projects</h3><p>Event rankings appear when submitted projects meet the assessment requirements.</p></div>
                ) : (
                  <div className="admin-table-wrap"><table className="admin-table admin-table--leaderboard"><thead><tr><th>Rank</th><th>Project / group</th><th>Course or theme</th><th>Weighted grade</th></tr></thead><tbody>{leaderboard.map((entry) => {
                    const project = submissions.find((item) => String(item.id) === String(entry.submission_id))
                    return <tr key={entry.submission_id}><td><span className="admin-rank">{String(entry.rank).padStart(2, '0')}</span></td><td><strong>{project?.title || `Project ${entry.submission_id}`}</strong><small>{entry.team_name}</small></td><td>{entry.track}</td><td><b className="admin-score">{Number(entry.weighted_score).toFixed(2)}</b></td></tr>
                  })}</tbody></table></div>
                )}
              </section>

              <footer className="admin-footer"><span>PROJECT STUDIO / ADMIN CONSOLE</span><span>MISSION 02 · PLATFORM OPERATIONS</span></footer>
            </>
          )}
        </div>
      </div>

      {selectedSubmission && <div className="admin-modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelectedSubmission(null) }}>
        <section className="admin-modal" role="dialog" aria-modal="true" aria-labelledby="admin-submission-title">
          <button className="admin-modal__close" type="button" onClick={() => setSelectedSubmission(null)} aria-label="Close submission details"><X size={20} /></button>
          <p className="admin-eyebrow">Project record / {selectedSubmission.id}</p>
          <div className="admin-modal__title"><div><h2 id="admin-submission-title">{selectedSubmission.title}</h2><p>{selectedSubmission.team_name} · {selectedSubmission.track}</p></div><StatusBadge status={selectedSubmission.status} /></div>
          <dl className="admin-detail-grid"><div><dt>Summary</dt><dd>{selectedSubmission.tagline}</dd></div><div><dt>Technology or methods</dt><dd>{selectedSubmission.tech_stack || 'Not provided'}</dd></div><div><dt>Submitted</dt><dd>{formatDate(selectedSubmission.submitted_at)}</dd></div><div><dt>Updated</dt><dd>{formatDate(selectedSubmission.updated_at)}</dd></div><div><dt>Assigned evaluators</dt><dd>{(assignmentBySubmission.get(String(selectedSubmission.id)) || []).map((item) => item.judge.full_name).join(', ') || 'None'}</dd></div></dl>
          <div className="admin-modal__copy"><h3>Student project description</h3><p>{selectedSubmission.description}</p></div>
          <div className="admin-modal__links">
            <a href={selectedSubmission.repo_url} target="_blank" rel="noreferrer"><Github size={17} /> Repository <ExternalLink size={14} /></a>
            {selectedSubmission.demo_url && <a href={selectedSubmission.demo_url} target="_blank" rel="noreferrer"><ArrowUpRight size={17} /> Live demo <ExternalLink size={14} /></a>}
            {selectedSubmission.document_url && <button type="button" onClick={() => downloadDocument(selectedSubmission.document_url)} disabled={documentPending}><Download size={17} />{documentPending ? 'Downloading…' : 'Download supporting document'}</button>}
          </div>
        </section>
      </div>}

      {confirmation && <div className="admin-modal-backdrop" role="presentation">
        <section className="admin-confirm" role="dialog" aria-modal="true" aria-labelledby="admin-confirm-title">
          <div className="admin-seal"><Trophy size={22} /></div>
          <p className="admin-eyebrow">Public event ranking action</p>
          <h2 id="admin-confirm-title">{confirmation.action === 'publish' ? 'Publish these rankings?' : 'Unpublish this leaderboard?'}</h2>
          <p>{confirmation.action === 'publish'
            ? `This will make the ${selectedTrack || 'all track'} standings visible on the public leaderboard.`
            : `This will remove the ${selectedTrack || 'current'} leaderboard publication from public view.`}</p>
          <div className="admin-confirm__actions"><button className="admin-button admin-button--quiet" type="button" onClick={() => setConfirmation(null)}>Cancel</button><button className={`admin-button ${confirmation.action === 'publish' ? 'admin-button--primary' : 'admin-button--danger'}`} type="button" onClick={runLeaderboardAction} disabled={actionPending}>{actionPending ? <LoaderCircle className="admin-spin" size={17} /> : <Check size={17} />}{confirmation.action === 'publish' ? 'Confirm publish' : 'Confirm unpublish'}</button></div>
        </section>
      </div>}
    </main>
  )
}

export default AdminDashboard
