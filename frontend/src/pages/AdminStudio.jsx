import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, LoaderCircle, LogOut, RefreshCw, Search, ShieldCheck } from 'lucide-react'
import PasswordField from '../components/PasswordField.jsx'
import { adminApi, clearAdminToken, getAuthErrorMessage, readAdminToken } from '../services/participantApi.js'
import { academicLevels } from '../services/studioProjectForm.js'
import './project-studio.css'

function Metric({ label, value }) { return <article className="ps-stat"><small>{label}</small><strong>{value ?? '—'}</strong></article> }

function ProjectInspection({ projectId, token }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const inspect = async () => {
    if (open) { setOpen(false); return }
    setOpen(true); setPending(true); setError('')
    try { setData(await adminApi.studioProject(token, projectId)) }
    catch (err) { setError(err.message || 'Project details could not be loaded.') }
    finally { setPending(false) }
  }
  return <>
    <button className="ps-button" aria-expanded={open} onClick={inspect}>{open?'Close project details':'Inspect project'}</button>
    {open && <div className="ps-list">
      {pending && <p role="status">Loading project details…</p>}
      {error && <p role="alert">{error}</p>}
      {!pending && !error && data && <>
        <p>Collaborators: {data.members.map(m=>m.name+' ('+m.permission+')').join(', ')||'None'}</p>
        <p>Recommendations: {data.recommendations} · Tasks: {data.tasks.pending} pending, {data.tasks.in_progress} in progress, {data.tasks.completed} completed</p>
        {data.versions.map(v=><article className="ps-item" key={v.number}>
          <b>Version {v.number} · {v.finalized?'Finalized':'Draft'}</b>
          {v.documents.length?v.documents.map((d,i)=><p key={i}>{d.name} · Scan {d.scan_status} · Extraction {d.extraction_status||'Not extracted'}</p>):<p>No documents.</p>}
        </article>)}
        {!data.versions.length && <p>No versions yet.</p>}
      </>}
    </div>}
  </>
}

export default function AdminStudio() {
  const [token, setToken] = useState(readAdminToken())
  const [profile, setProfile] = useState(null)
  const [summary, setSummary] = useState(null)
  const [students, setStudents] = useState([])
  const [projects, setProjects] = useState([])
  const [evaluations, setEvaluations] = useState([])
  const [selected, setSelected] = useState(null)
  const [inspectingId, setInspectingId] = useState(null)
  const [detailVisit, setDetailVisit] = useState(0)
  const [returnToId, setReturnToId] = useState(null)
  const detailsRef = useRef(null)
  const inspectButtons = useRef(new Map())
  const requestSequence = useRef(0)
  const [search, setSearch] = useState('')
  const [flagged, setFlagged] = useState(false)
  const [filters, setFilters] = useState({ status:'', academic_level:'', domain:'', project_type:'', attention:false, sort:'updated' })
  const [pending, setPending] = useState(true)
  const [error, setError] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')

  const logout = () => {
    requestSequence.current += 1
    clearAdminToken(); setToken(null); setProfile(null); setSelected(null); setInspectingId(null); setReturnToId(null)
  }
  const load = useCallback(async (authToken = token, term = search, flaggedOnly = flagged) => {
    if (!authToken) { setPending(false); return }
    setPending(true); setError('')
    try {
      const user = await adminApi.profile(authToken)
      if (user.role !== 'admin') throw Object.assign(new Error('This page requires an administrator account.'), { status: 403 })
      const [totals, studentRows, projectRows, evaluationRows] = await Promise.all([
        adminApi.studioSummary(authToken), adminApi.studioStudents(authToken, term),
        adminApi.studioProjects(authToken, { q: term, ...filters, attention: filters.attention || '' }), adminApi.studioEvaluations(authToken, flaggedOnly),
      ])
      setProfile(user); setSummary(totals); setStudents(studentRows); setProjects(projectRows); setEvaluations(evaluationRows)
    } catch (err) {
      setError(err.message || 'Project Studio oversight data could not be loaded.')
      if (err.status === 401 || err.status === 403) logout()
    } finally { setPending(false) }
  }, [token, search, flagged, filters])

  useEffect(() => { if (token) load(token); else setPending(false) }, [token])

  const signIn = async (event) => {
    event.preventDefault(); setPending(true); setError('')
    try {
      const result = await adminApi.login(email.trim(), password)
      const user = await adminApi.profile(result.access_token)
      if (user.role !== 'admin') { clearAdminToken(); throw new Error('This page requires an administrator account.') }
      setPassword(''); setProfile(user); setToken(result.access_token); await load(result.access_token)
    } catch (err) { setError(getAuthErrorMessage(err, 'Administrator sign-in failed.')) }
    finally { setPending(false) }
  }

  useEffect(() => {
    if (!selected || !detailsRef.current) return
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    detailsRef.current.focus({ preventScroll: true })
    detailsRef.current.scrollIntoView({ behavior: reduced ? 'instant' : 'smooth', block: 'start' })
  }, [selected, detailVisit])

  useEffect(() => {
    if (returnToId == null) return
    const button = inspectButtons.current.get(returnToId)
    if (button) {
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      button.focus({ preventScroll: true })
      button.scrollIntoView({ behavior: reduced ? 'instant' : 'smooth', block: 'center' })
    }
    setReturnToId(null)
  }, [returnToId])

  const inspect = async (row) => {
    const sequence = ++requestSequence.current
    const id = row.evaluation.id
    setSelected(null); setInspectingId(id); setError(''); setReturnToId(null)
    try {
      const result = await adminApi.studioEvaluation(token, id)
      if (sequence !== requestSequence.current) return
      setSelected({ ...result, inspectedId: id })
      setDetailVisit((visit) => visit + 1)
    } catch (err) {
      if (sequence === requestSequence.current) setError(err.message || 'Evaluation details could not be loaded.')
    } finally {
      if (sequence === requestSequence.current) setInspectingId(null)
    }
  }

  const closeDetails = () => {
    requestSequence.current += 1
    setReturnToId(selected?.inspectedId ?? inspectingId)
    setSelected(null); setInspectingId(null)
  }

  return <main className="ps-page"><header className="ps-topbar"><Link to="/" className="ps-brand"><span className="ps-seal">学</span><span><b>PROJECT STUDIO</b><small>ADMIN OVERSIGHT</small></span></Link><div className="ps-top-actions">{profile&&<><span>{profile.full_name}</span><button className="ps-button" onClick={logout}><LogOut size={15}/> Sign out</button></>}</div></header>
    {!profile ? <section className="ps-shell"><Link className="ps-back" to="/"><ArrowLeft size={15}/> Return to Project Studio</Link><div className="ps-panel" style={{maxWidth:520,margin:'50px auto'}}><p className="ps-kicker">Authorized staff</p><h1>Studio <em>oversight.</em></h1><p className="ps-muted">Sign in with an Admin account to inspect Studio activity.</p>{error&&<p className="ps-notice ps-notice--error" role="alert">{error}</p>}<form className="ps-form" onSubmit={signIn}><div className="ps-form-grid"><label className="ps-form-wide">Email<input type="email" autoComplete="username" required value={email} onChange={(e)=>setEmail(e.target.value)}/></label><div className="ps-form-wide"><PasswordField id="studio-admin-password" value={password} onChange={(e)=>setPassword(e.target.value)} autoComplete="current-password" maxLength={128}/></div></div><button className="ps-button ps-button--gold" disabled={pending}><ShieldCheck size={16}/> {pending?'Signing in…':'Open oversight'}</button></form></div></section> : <section className="ps-shell"><div className="ps-heading"><div><p className="ps-kicker">Read-only Project Studio oversight</p><h1>Platform <em>overview.</em></h1><p>Monitor student workspaces and advisory assessments while preserving project ownership boundaries.</p></div><button className="ps-button" disabled={pending} onClick={()=>load()}><RefreshCw size={15}/> Refresh</button></div>{error&&<p className="ps-notice ps-notice--error" role="alert">{error}</p>}
      <div className="ps-stat-row"><Metric label="Total students" value={summary?.total_students}/><Metric label="Active students" value={summary?.active_students}/><Metric label="Projects" value={summary?.projects}/><Metric label="Active projects" value={summary?.active_projects}/><Metric label="Archived projects" value={summary?.archived_projects}/><Metric label="Evaluations" value={summary?.evaluations}/><Metric label="Flagged assessments" value={summary?.flagged_evaluations}/><Metric label="Recommendations" value={summary?.recommendations}/><Metric label="Open tasks" value={summary?.open_tasks}/></div>
      <div className="ps-toolbar"><label className="ps-search"><Search size={16}/><input aria-label="Search students and projects" placeholder="Search students and projects" value={search} onChange={(e)=>setSearch(e.target.value)}/></label><button className="ps-button" onClick={()=>load(token,search,flagged)} disabled={pending}>Search</button><label className="ps-select"><input type="checkbox" checked={flagged} onChange={(e)=>{setFlagged(e.target.checked);load(token,search,e.target.checked)}}/> Flagged only</label></div>
      <div className="ps-toolbar">
        <label className="ps-select">Status <select value={filters.status} onChange={e=>setFilters({...filters,status:e.target.value})}><option value="">All</option><option value="active">Active</option><option value="archived">Archived</option></select></label>
        <label className="ps-select">Level <select value={filters.academic_level} onChange={e=>setFilters({...filters,academic_level:e.target.value})}><option value="">All</option>{academicLevels.map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>
        <label className="ps-select">Domain <input value={filters.domain} onChange={e=>setFilters({...filters,domain:e.target.value})}/></label>
        <label className="ps-select">Type <input value={filters.project_type} onChange={e=>setFilters({...filters,project_type:e.target.value})}/></label>
        <label className="ps-select">Sort <select value={filters.sort} onChange={e=>setFilters({...filters,sort:e.target.value})}><option value="updated">Recently updated</option><option value="title">Title</option></select></label>
        <label className="ps-select"><input type="checkbox" checked={filters.attention} onChange={e=>setFilters({...filters,attention:e.target.checked})}/> Needs attention</label>
      </div>
      {pending&&<div className="ps-panel ps-loading" role="status"><LoaderCircle className="ps-spin"/> Loading oversight data…</div>}
      <section className="ps-panel"><div className="ps-section-title"><div><p className="ps-kicker">Accounts</p><h2>Students</h2></div></div><div className="ps-list">{students.map((s)=><article className="ps-item ps-member" key={s.id}><div><b>{s.full_name}</b><small>{s.email} · {s.is_active?'Active':'Inactive'} · email {s.email_verified?'verified':'unverified'}</small></div><span className="ps-tag">{s.project_count} owned projects</span></article>)}</div>{!pending&&!students.length&&<p className="ps-muted">No matching students.</p>}</section>
      <section className="ps-panel"><div className="ps-section-title"><div><p className="ps-kicker">Workspaces</p><h2>Projects</h2></div></div><div className="ps-list">{projects.map((p)=><article className="ps-item" key={p.id}><div className="ps-item-head"><span className="ps-tag">{p.status}</span><span className="ps-tag ps-tag--gold">{p.academic_level||'Level not set'}</span></div><h3>{p.title}</h3><p>{p.domain||'Domain not set'} · {p.project_type||'Type not set'}</p><small>Owner: {p.owner.full_name} · {p.owner.email} · {p.version_count} versions</small><ProjectInspection projectId={p.id} token={token}/></article>)}</div>{!pending&&!projects.length&&<p className="ps-muted">No matching projects.</p>}</section>
      <section className="ps-panel"><div className="ps-section-title"><div><p className="ps-kicker">Advisory output</p><h2>AI assessments</h2></div></div><div className="ps-list">{evaluations.map((row)=><article className="ps-item ps-assessment-card" key={row.evaluation.id}><div className="ps-item-head"><span className="ps-tag">{row.evaluation.status}</span>{row.requires_review&&<span className="ps-tag ps-priority--high">Review attention</span>}<span className="ps-muted">{row.project_title} · Version {row.version_number}</span></div><p>{row.evaluation.weighted_score==null?'Score unavailable':`Weighted score ${row.evaluation.weighted_score}`} · {row.evaluator_name}</p><button className="ps-button" ref={(node)=>{if(node)inspectButtons.current.set(row.evaluation.id,node);else inspectButtons.current.delete(row.evaluation.id)}} aria-controls="admin-assessment-details" aria-expanded={selected?.inspectedId===row.evaluation.id} disabled={inspectingId===row.evaluation.id} onClick={()=>inspect(row)}>{inspectingId===row.evaluation.id?<><LoaderCircle className="ps-spin" size={15}/> Loading assessment…</>:'Inspect evidence and criteria'}</button></article>)}</div>{!pending&&!evaluations.length&&<p className="ps-muted">No assessments match this filter.</p>}</section>
      {inspectingId!=null&&<section className="ps-panel" id="admin-assessment-details"><div className="ps-loading" role="status"><LoaderCircle className="ps-spin"/> Loading assessment details…</div><button className="ps-button" onClick={closeDetails}>Close</button></section>}
      {selected&&<section className="ps-panel ps-assessment-details" id="admin-assessment-details" ref={detailsRef} tabIndex={-1} aria-labelledby="admin-assessment-heading"><div className="ps-section-title"><div><p className="ps-kicker">Project version {selected.version_number}</p><h2 id="admin-assessment-heading">Assessment details</h2></div><button className="ps-button" onClick={closeDetails}>Close</button></div><p>{selected.overall_feedback}</p>{selected.criteria?.map((c)=><article className="ps-item" key={c.id}><div className="ps-item-head"><b>{c.criterion_name}</b><span className="ps-tag">{c.rating_status==='not_assessable'?'Not assessable':`${c.score} / 4`} · Weight {c.weight}</span></div><p>{c.explanation}</p>{c.strengths?.map(x=><p className="ps-muted" key={x}>Strength: {x}</p>)}{c.weaknesses?.map(x=><p className="ps-muted" key={x}>Area to improve: {x}</p>)}{c.missing_evidence?.map((x)=><p className="ps-muted" key={x}>Missing evidence: {x}</p>)}{c.evidence?.map((e)=><p className="ps-muted" key={e.id}>Evidence: {e.original_filename}{e.page_number?` · page ${e.page_number}`:''}{e.section_reference?` · ${e.section_reference}`:''}{e.source_start!=null?` · offsets ${e.source_start}–${e.source_end}`:''}</p>)}</article>)}</section>}
      <footer className="ps-footer"><Link to="/admin/legacy">Legacy hackathon history</Link><span>Historical Judge records remain in the legacy admin console.</span></footer></section>}
  </main>
}
