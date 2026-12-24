import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  ArrowLeft, ArrowUpRight, Check, Clipboard, FileText, Github, LoaderCircle,
  LogOut, Plus, ScrollText, Send, ShieldCheck, Upload, Users,
} from 'lucide-react'
import { SessionLoading, useStudentSession } from '../components/StudentSession.jsx'
import { participantApi, readParticipantToken } from '../services/participantApi.js'
import './participant.css'

const emptyProject = {
  title: '', tagline: '', description: '', tech_stack: '', repo_url: '', demo_url: '',
}

const supportedExtensions = ['.pdf', '.ppt', '.pptx', '.doc', '.docx', '.md', '.txt', '.zip']
const fileAccept = supportedExtensions.join(',')

function friendlyDate(value) {
  if (!value) return 'Not submitted'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Recently updated' : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}


function ParticipantDashboard() {
  const { profile, logout: endStudentSession } = useStudentSession()
  const navigate = useNavigate()
  const token = readParticipantToken()
  const [teams, setTeams] = useState([])
  const [submissions, setSubmissions] = useState([])
  const [teamId, setTeamId] = useState('')
  const [form, setForm] = useState(emptyProject)
  const [file, setFile] = useState(null)
  const [teamMode, setTeamMode] = useState('create')
  const [teamForm, setTeamForm] = useState({ name: '', track: 'Open Innovation', kamon_symbol: 'mitsudomoe', role_in_team: 'Lead' })
  const [joinForm, setJoinForm] = useState({ invite_code: '', role_in_team: 'Builder' })
  const [loading, setLoading] = useState(true)
  const [teamPending, setTeamPending] = useState(false)
  const [saving, setSaving] = useState(false)
  const [sealing, setSealing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [copied, setCopied] = useState(false)
  const submissionFormRef = useRef(null)

  const currentTeam = useMemo(() => teams.find((team) => String(team.id) === String(teamId)) || null, [teams, teamId])
  const currentSubmission = useMemo(() => submissions.find((submission) => String(submission.team_id) === String(teamId)) || null, [submissions, teamId])
  const sealed = currentSubmission?.status === 'sealed'

  const loadDashboard = useCallback(async (authToken) => {
    setLoading(true)
    setError('')
    try {
      const [myTeams, mySubmissions] = await Promise.all([
        participantApi.teams(authToken),
        participantApi.submissions(authToken),
      ])
      setTeams(myTeams)
      setSubmissions(mySubmissions)
      setTeamId((current) => myTeams.some((team) => String(team.id) === String(current)) ? current : String(myTeams[0]?.id || ''))
      return true
    } catch (err) {
      if (err.status === 401) {
        endStudentSession()
        navigate('/participant', { replace: true })
      }
      setError(err.message || 'The participant record could not be loaded.')
      return false
    } finally {
      setLoading(false)
    }
  }, [endStudentSession, navigate])

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'auto' })
    const authToken = readParticipantToken()
    if (authToken) loadDashboard(authToken)
    else setLoading(false)
  }, [loadDashboard])

  useEffect(() => {
    if (!teamId) {
      setForm(emptyProject)
      setFile(null)
      return
    }
    const submission = submissions.find((item) => String(item.team_id) === String(teamId))
    setForm(submission ? {
      title: submission.title,
      tagline: submission.tagline,
      description: submission.description,
      tech_stack: submission.tech_stack || '',
      repo_url: submission.repo_url,
      demo_url: submission.demo_url || '',
    } : emptyProject)
    setFile(null)
  }, [teamId, submissions])

  const logout = () => {
    endStudentSession()
    navigate('/participant', { replace: true })
    setTeams([])
    setSubmissions([])
    setTeamId('')
    setError('')
    setNotice('')
  }

  const updateTeamForm = (event) => setTeamForm((current) => ({ ...current, [event.target.name]: event.target.value }))
  const updateJoinForm = (event) => setJoinForm((current) => ({ ...current, [event.target.name]: event.target.value }))
  const updateProjectForm = (event) => setForm((current) => ({ ...current, [event.target.name]: event.target.value }))

  const handleTeamCreate = async (event) => {
    event.preventDefault()
    if (!token) return
    setTeamPending(true)
    setError('')
    setNotice('')
    try {
      const team = await participantApi.createTeam({ ...teamForm, name: teamForm.name.trim(), track: teamForm.track.trim(), kamon_symbol: teamForm.kamon_symbol.trim(), role_in_team: teamForm.role_in_team.trim() }, token)
      setTeams((current) => [...current, team])
      setTeamId(String(team.id))
      setTeamForm({ name: '', track: 'Open Innovation', kamon_symbol: 'mitsudomoe', role_in_team: 'Lead' })
      setNotice(`Project group “${team.name}” is ready. Share its invite code with your classmates.`)
    } catch (err) {
      setError(err.message || 'The project group could not be created.')
    } finally {
      setTeamPending(false)
    }
  }

  const handleTeamJoin = async (event) => {
    event.preventDefault()
    if (!token) return
    setTeamPending(true)
    setError('')
    setNotice('')
    try {
      const team = await participantApi.joinTeam({ invite_code: joinForm.invite_code.trim().toUpperCase(), role_in_team: joinForm.role_in_team.trim() }, token)
      setTeams((current) => current.some((entry) => entry.id === team.id) ? current : [...current, team])
      setTeamId(String(team.id))
      setJoinForm({ invite_code: '', role_in_team: 'Builder' })
      setNotice(`You joined “${team.name}”. Your project group is ready to work.`)
    } catch (err) {
      setError(err.message || 'The group invite code could not be accepted.')
    } finally {
      setTeamPending(false)
    }
  }

  const handleFile = (event) => {
    const selected = event.target.files?.[0] || null
    setFile(null)
    if (!selected) return
    const extension = `.${selected.name.split('.').pop().toLowerCase()}`
    if (!supportedExtensions.includes(extension)) {
      setError(`That file type is not supported. Choose ${supportedExtensions.join(', ')}.`)
      event.target.value = ''
      return
    }
    if (selected.size > 15 * 1024 * 1024) {
      setError('The document must be 15 MB or smaller.')
      event.target.value = ''
      return
    }
    setError('')
    setFile(selected)
  }

  const saveDraft = async (event) => {
    event.preventDefault()
    if (!token || !currentTeam) return
    setSaving(true)
    setError('')
    setNotice('')
    const payload = {
      team_id: currentTeam.id,
      title: form.title.trim(),
      tagline: form.tagline.trim(),
      description: form.description.trim(),
      tech_stack: form.tech_stack.trim() || null,
      repo_url: form.repo_url.trim(),
      demo_url: form.demo_url.trim() || null,
    }
    try {
      let saved = await participantApi.saveSubmission(payload, token)
      setSubmissions((current) => [...current.filter((item) => item.team_id !== saved.team_id), saved])
      setNotice('Project saved as a draft.')
      if (file) {
        try {
          saved = await participantApi.uploadDocument(saved.id, file, token)
          setSubmissions((current) => [...current.filter((item) => item.team_id !== saved.team_id), saved])
          setFile(null)
          setNotice('Draft and supporting document saved successfully.')
        } catch (err) {
          setError(`Draft saved, but the document was not attached: ${err.message}`)
        }
      }
    } catch (err) {
      setError(err.message || 'The project draft could not be saved.')
    } finally {
      setSaving(false)
    }
  }

  const sealDraft = async () => {
    if (!token || !currentTeam || sealed || !submissionFormRef.current?.reportValidity()) return
    const accepted = window.confirm('Submit this project for assessment? It will be saved first. A submitted project cannot be edited or receive another document.')
    if (!accepted) return
    setSealing(true)
    setError('')
    setNotice('')
    try {
      const payload = {
        team_id: currentTeam.id,
        title: form.title.trim(),
        tagline: form.tagline.trim(),
        description: form.description.trim(),
        tech_stack: form.tech_stack.trim() || null,
        repo_url: form.repo_url.trim(),
        demo_url: form.demo_url.trim() || null,
      }
      let draft = await participantApi.saveSubmission(payload, token)
      setSubmissions((current) => [...current.filter((item) => item.team_id !== draft.team_id), draft])
      if (file) {
        draft = await participantApi.uploadDocument(draft.id, file, token)
        setSubmissions((current) => [...current.filter((item) => item.team_id !== draft.team_id), draft])
        setFile(null)
      }
      const result = await participantApi.sealSubmission(draft.id, token)
      setSubmissions((current) => [...current.filter((item) => item.team_id !== result.team_id), result])
      setNotice('Project submitted for assessment.')
    } catch (err) {
      setError(err.message || 'The project could not be submitted.')
    } finally {
      setSealing(false)
    }
  }

  const copyInviteCode = async () => {
    if (!currentTeam?.invite_code) return
    try {
      await navigator.clipboard.writeText(currentTeam.invite_code)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      setError('Could not copy the group invite code. Select and copy it manually.')
    }
  }

  if (loading) {
    return <main className="participant-loading"><LoaderCircle className="is-spinning" size={26} /><p>Opening your student workspace…</p></main>
  }

  if (!token || !profile) return <SessionLoading />

  return (
    <main className="participant-page">
      <div className="participant-page__glow" aria-hidden="true" />
      <header className="participant-topbar">
        <Link className="participant-brand" to="/"><span className="participant-brand__seal"><ScrollText size={18} /></span><span><b>PROJECT STUDIO</b><small>MISSION 02 · HACKATHON</small></span></Link>
        <div className="participant-topbar__actions"><span className="participant-topbar__role"><span /> STUDENT ACCESS</span><button type="button" className="participant-logout" onClick={logout}><LogOut size={15} /> Sign out</button></div>
      </header>

      <div className="participant-shell">
        <div className="participant-heading">
          <div><p className="participant-eyebrow">Student workspace / Mission 02</p><h1>Welcome, <em>{profile.full_name.split(' ')[0]}.</em></h1><p className="participant-heading__copy">Work with a project group, develop your idea, and submit your work for assessment and feedback.</p></div>
          <div className="participant-heading__index"><span>STUDENT PROFILE</span><b>02</b><small>PROJECT STUDIO</small></div>
        </div>

        {(error || notice) && <div className={`participant-alert ${error ? 'participant-alert--error' : 'participant-alert--success'}`} role={error ? 'alert' : 'status'}>{error || notice}<button type="button" aria-label="Dismiss message" onClick={() => { setError(''); setNotice('') }}>×</button></div>}

        <div className="participant-grid">
          <aside className="participant-rail">
            <section className="participant-panel profile-panel">
              <div className="participant-panel__eyebrow"><span>YOUR PROFILE</span><ShieldCheck size={16} /></div>
              <div className="profile-monogram" aria-hidden="true">{profile.full_name.split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase()}</div>
              <h2>{profile.full_name}</h2>
              <p>{profile.email}</p>
              <div className="profile-meta"><span>Account created</span><b>{friendlyDate(profile.created_at)}</b></div>
            </section>

            <section className="participant-panel team-panel">
              <div className="participant-panel__eyebrow"><span>YOUR PROJECT GROUP</span><Users size={16} /></div>
              {teams.length > 0 && (
                <label className="team-picker">Active project group<select value={teamId} onChange={(event) => { setTeamId(event.target.value); setError(''); setNotice('') }}>{teams.map((team) => <option key={team.id} value={team.id}>{team.name}</option>)}</select></label>
              )}
              {currentTeam ? (
                <div className="team-summary">
                  <h2>{currentTeam.name}</h2><p>{currentTeam.track} · {currentTeam.members.length} {currentTeam.members.length === 1 ? 'member' : 'members'}</p>
                  <div className="invite-code"><span>GROUP INVITE CODE</span><b>{currentTeam.invite_code}</b><button type="button" onClick={copyInviteCode} aria-label="Copy project group invite code">{copied ? <Check size={15} /> : <Clipboard size={15} />}</button></div>
                  <ul className="member-list">{currentTeam.members.map((member) => <li key={member.user_id}><span>{member.full_name}</span><small>{member.role_in_team}</small></li>)}</ul>
                </div>
              ) : (
                <div className="team-empty"><span className="team-empty__seal"><Users size={19} /></span><h2>No project group yet</h2><p>Create a group or join one with an invite code to collaborate on a project.</p></div>
              )}
              <div className="team-mode" role="group" aria-label="Create or join a project group">
                <button type="button" aria-pressed={teamMode === 'create'} className={teamMode === 'create' ? 'is-active' : ''} onClick={() => setTeamMode('create')}><Plus size={14} /> Create</button>
                <button type="button" aria-pressed={teamMode === 'join'} className={teamMode === 'join' ? 'is-active' : ''} onClick={() => setTeamMode('join')}><Users size={14} /> Join</button>
              </div>
              {teamMode === 'create' ? (
                <form className="participant-form compact-form" onSubmit={handleTeamCreate}>
                  <label>Project group name<input name="name" required minLength={2} maxLength={120} value={teamForm.name} onChange={updateTeamForm} placeholder="e.g. Community Garden Study" /></label>
                  <label>Course, subject, or project theme<input name="track" required minLength={2} maxLength={80} value={teamForm.track} onChange={updateTeamForm} /></label>
                  <label>Your role in the group<input name="role_in_team" required minLength={2} maxLength={80} value={teamForm.role_in_team} onChange={updateTeamForm} /></label>
                  <button className="participant-button participant-button--quiet" type="submit" disabled={teamPending}>{teamPending ? <LoaderCircle className="is-spinning" size={15} /> : <Plus size={15} />}{teamPending ? 'Creating group…' : 'Create project group'}</button>
                </form>
              ) : (
                <form className="participant-form compact-form" onSubmit={handleTeamJoin}>
                  <label>Group invite code<input name="invite_code" required minLength={4} maxLength={16} value={joinForm.invite_code} onChange={updateJoinForm} placeholder="Enter group code" autoCapitalize="characters" /></label>
                  <label>Your role in the group<input name="role_in_team" required minLength={2} maxLength={80} value={joinForm.role_in_team} onChange={updateJoinForm} /></label>
                  <button className="participant-button participant-button--quiet" type="submit" disabled={teamPending}>{teamPending ? <LoaderCircle className="is-spinning" size={15} /> : <Users size={15} />}{teamPending ? 'Joining group…' : 'Join project group'}</button>
                </form>
              )}
            </section>
          </aside>

          <section className="participant-panel submission-panel" aria-labelledby="submission-heading">
            <div className="submission-panel__header">
              <div><div className="participant-panel__eyebrow"><span>PROJECT WORK / MISSION 02</span><ScrollText size={16} /></div><h2 id="submission-heading">Project submission</h2><p>Save a draft while you work. Submit it when your group is ready for assessment.</p></div>
              <div className={`submission-status ${sealed ? 'is-sealed' : currentSubmission ? 'is-draft' : 'is-empty'}`}><span />{sealed ? 'SUBMITTED' : currentSubmission ? 'DRAFT' : 'NOT STARTED'}</div>
            </div>

            {currentTeam ? (
              <form ref={submissionFormRef} className="participant-form submission-form" onSubmit={saveDraft}>
                <fieldset disabled={sealed || saving || sealing}>
                  <label>Project or assignment title <span>Required</span><input name="title" required minLength={3} maxLength={180} value={form.title} onChange={updateProjectForm} placeholder="Name your project" /></label>
                  <label>Short summary <span>Required · max 280 characters</span><input name="tagline" required minLength={5} maxLength={280} value={form.tagline} onChange={updateProjectForm} placeholder="Summarize your project in one sentence" /></label>
                  <label>Project description <span>Required · at least 10 characters</span><textarea name="description" required minLength={10} value={form.description} onChange={updateProjectForm} rows={6} placeholder="Describe the assignment, your approach, what you learned, and the outcome." /></label>
                  <label>Technology stack <span>Optional · max 300 characters</span><input name="tech_stack" maxLength={300} value={form.tech_stack} onChange={updateProjectForm} placeholder="React, FastAPI, PostgreSQL…" /></label>
                  <div className="submission-form__links">
                    <label><span className="field-icon"><Github size={15} /> Project repository URL</span><input name="repo_url" type="url" required maxLength={500} value={form.repo_url} onChange={updateProjectForm} placeholder="https://github.com/group/project" /></label>
                    <label><span className="field-icon"><ArrowUpRight size={15} /> Project demo or presentation URL</span><input name="demo_url" type="url" maxLength={500} value={form.demo_url} onChange={updateProjectForm} placeholder="https://your-project.example" /></label>
                  </div>
                  <label className="upload-field">
                    <span className="upload-field__title"><Upload size={16} /> Assignment file or supporting document <small>Optional · max 15 MB</small></span>
                    <input type="file" accept={fileAccept} onChange={handleFile} />
                    {currentSubmission?.document_url ? <small className="upload-field__status"><Check size={13} /> A checked document is attached. Choose another file to replace it.</small> : <small className="upload-field__hint">PDF, PowerPoint, Word, Markdown, text, or ZIP. Uploaded files are scanned for safety.</small>}
                    {file && <small className="upload-field__status"><FileText size={13} /> {file.name} · {(file.size / (1024 * 1024)).toFixed(1)} MB</small>}
                  </label>
                </fieldset>

                {currentSubmission && <div className="submission-timestamps"><span>Last updated <b>{friendlyDate(currentSubmission.updated_at)}</b></span>{currentSubmission.submitted_at && <span>Submitted <b>{friendlyDate(currentSubmission.submitted_at)}</b></span>}{currentSubmission.seal_hash && <span>Submission reference <b>{currentSubmission.seal_hash}</b></span>}</div>}
                <div className="submission-actions">
                  <button className="participant-button participant-button--primary" type="submit" disabled={sealed || saving || sealing || !currentTeam}>{saving ? <LoaderCircle className="is-spinning" size={16} /> : <Check size={16} />}{saving ? 'Saving project…' : currentSubmission ? 'Save draft' : 'Save project'}</button>
                  <button className="participant-button participant-button--seal" type="button" onClick={sealDraft} disabled={sealed || sealing || saving}>{sealing ? <LoaderCircle className="is-spinning" size={16} /> : <Send size={15} />}{sealing ? 'Submitting…' : sealed ? 'Submitted' : 'Submit for assessment'}</button>
                </div>
                {sealed && <p className="sealed-note"><ShieldCheck size={15} /> This submission is finalized and read-only. Its submission record has been saved.</p>}
              </form>
            ) : (
              <div className="submission-empty"><div className="submission-empty__icon"><FileText size={22} /></div><h3>Start with a project group.</h3><p>Create a group or join one with an invite code. The submission form opens when you select a group.</p></div>
            )}
          </section>
        </div>

        <footer className="participant-footer"><span>PROJECT STUDIO / STUDENT WORKSPACE</span><Link to="/"><ArrowLeft size={14} /> Return to homepage</Link></footer>
      </div>
    </main>
  )
}

export default ParticipantDashboard
