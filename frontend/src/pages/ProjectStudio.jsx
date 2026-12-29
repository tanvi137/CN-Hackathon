import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Archive, ArrowLeft, ArrowUpRight, BookOpen, Check, ChevronDown, CircleAlert, Download, FileText, LoaderCircle, LogOut, Plus, RefreshCw, Search, Send, Sparkles, Upload } from 'lucide-react'
import { useStudentSession } from '../components/StudentSession.jsx'
import { participantApi, readParticipantToken } from '../services/participantApi.js'
import { studioApi, studioDocumentAccept } from '../services/studioApi.js'
import { recommendationActions, recommendationText, recommendationTitle } from '../services/studioRecommendationDisplay.js'
import {
  academicLevels as levels, emptyProjectForm as empty, projectFormFromRecord as fromProject,
  projectPayload, validateProjectForm, projectFieldErrors,
} from '../services/studioProjectForm.js'
import './project-studio.css'

const tabs = ['Overview','Versions & Documents','AI Evaluation','Recommendations','Improvement Tasks','Progress','Collaborators']
const levelName = (v) => levels.find((x) => x[0] === v)?.[1] || 'Academic level not set'
const dateLabel = (v) => v ? new Date(v).toLocaleDateString() : 'Not recorded'

function Notice({ error, children }) {
 return error ? <p className="ps-notice ps-notice--error" role="alert"><CircleAlert size={17}/>{error}</p>
   : children ? <p className="ps-notice" role="status"><Check size={17}/>{children}</p> : null
}

function RecommendationDetail({ text }) {
 if(!text)return null
 if(text.length<=320)return <p>{text}</p>
 const excerpt=text.slice(0,280).replace(/\s+\S*$/,'')
 return <details className="ps-recommendation-detail"><summary>{excerpt}… <span>Read more</span></summary><p>{text}</p></details>
}

function RecommendationCard({ item: r, criterion, task, pending, error, canEdit, onAdd, onView, onEvidence }) {
 const actions=recommendationActions(r.action)
 const rationale=recommendationText(r.rationale)
 return <article className="ps-item ps-recommendation">
   <div className="ps-item-head"><span className="ps-tag">{r.priority} priority</span><span className="ps-tag">{criterion?.criterion_name||r.criterion_key||'Project improvement'}</span></div>
   <h3>{recommendationTitle(r,r.criterion_key,criterion?.criterion_name)}{/^provide the missing evidence$/i.test(r.title)&&r.recommendation_order>1? ` · ${r.recommendation_order}`:''}</h3>
   {rationale&&<><h4>Why this matters</h4><RecommendationDetail text={rationale}/></>}
   {!!actions.length&&<><h4>Recommended actions</h4><ul>{actions.map((a,i)=><li key={i}><RecommendationDetail text={a}/></li>)}</ul></>}
   {r.expected_outcome&&<><h4>Expected outcome</h4><RecommendationDetail text={recommendationText(r.expected_outcome)}/></>}
   {!!r.evidence?.length&&<><h4>Supporting evidence</h4>{r.evidence.map((e)=><Evidence key={e.evaluation_evidence_id||e.block_id} item={e} onDownload={(item)=>onEvidence(item,r.project_version_id)}/>)}</>}
   <div className="ps-recommendation-actions">
     {task?<><span className="ps-notice" role="status"><Check size={16}/> Task added ✓</span><button className="ps-button" onClick={()=>onView(task.id)}>View task</button></>
       :canEdit&&<button className="ps-button" disabled={pending} onClick={()=>onAdd(r)}>{pending?<><LoaderCircle className="ps-spin" size={15}/> Adding task…</>:'Add as task'}</button>}
   </div>
   {error&&<Notice error={error}/>}
 </article>
}

function ProjectForm({ initial, onCancel, onSave }) {
 const [form,setForm]=useState(initial||empty),[busy,setBusy]=useState(false)
 const [error,setError]=useState(''),[errors,setErrors]=useState({})
 const formRef=useRef(null)
 const clearError=(name)=>setErrors((previous)=>{
   if(!previous[name]) return previous
   const next={...previous};delete next[name];return next
 })
 const change=(event)=>{
   const {name,value}=event.currentTarget
   setForm((previous)=>({...previous,[name]:value}))
   clearError(name)
 }
 const focusFirst=(issues)=>{
   const name=Object.keys(issues)[0]
   if(!name)return
   requestAnimationFrame(()=>{
     const input=formRef.current?.elements.namedItem(name==='objectives'?'objectives.0.text':name)
     if(input?.focus){input.focus({preventScroll:true});input.scrollIntoView({block:'nearest',behavior:'instant'})}
   })
 }
 const submit=async(event)=>{
   event.preventDefault()
   if(busy)return
   setError('')
   const issues=validateProjectForm(form)
   setErrors(issues)
   if(Object.keys(issues).length){focusFirst(issues);return}
   setBusy(true)
   try{await onSave(projectPayload(form))}
   catch(err){
     const fields=projectFieldErrors(err.issues)
     setErrors(fields)
     if(Object.keys(fields).length)focusFirst(fields)
     else setError(err.message||'The project could not be saved.')
   }finally{setBusy(false)}
 }
 const errorId=(name)=>'ps-error-'+name.replaceAll('.','-')
 const accessibility=(name)=>({'aria-invalid':Boolean(errors[name]),'aria-describedby':errors[name]?errorId(name):undefined})
 const message=(name)=>errors[name]&&<small id={errorId(name)} className="ps-field-error" role="alert">{errors[name]}</small>
 const field=(name,label,wide=false,area=false,required=false)=> <label className={wide?'ps-form-wide':''}>
   {label}{area
     ? <textarea name={name} value={form[name]} onChange={change} required={required} {...accessibility(name)}/>
     : <input name={name} value={form[name]} onChange={change} required={required} {...accessibility(name)}/>}
   {message(name)}
 </label>
 const changeObjective=(index,key,value)=>{
   setForm((previous)=>({...previous,objectives:previous.objectives.map((item,i)=>i===index?{...item,[key]:value}:item)}))
   clearError('objectives.'+index+'.'+key)
 }
 const removeObjective=(index)=>{
   setForm((previous)=>({...previous,objectives:previous.objectives.filter((_,i)=>i!==index)}))
   setErrors((previous)=>Object.fromEntries(Object.entries(previous).filter(([key])=>!key.startsWith('objectives'))))
 }
 return <form ref={formRef} className="ps-form" noValidate onSubmit={submit}>
  <Notice error={error}/><div className="ps-form-grid">
   {field('title','Project title',false,false,true)}
   <label>Academic level<select name="academic_level" required value={form.academic_level}
     onChange={change} {...accessibility('academic_level')}>
     <option value="" disabled>Select academic level</option>
     {levels.map(([value,label])=><option key={value} value={value}>{label}</option>)}
   </select>{message('academic_level')}</label>
   {field('domain','Domain / field',false,false,true)}{field('project_type','Project type',false,false,true)}
   {field('academic_period','Academic year / period')}{field('semester','Semester / term')}{field('category','Category')}{field('description','Description')}
   {field('problem_statement','Problem statement',true,true,true)}
   <fieldset className="ps-form-wide ps-objectives"><legend>Objectives</legend>
     {message('objectives')}
     {form.objectives.map((objective,index)=>{
       const textName='objectives.'+index+'.text',criteriaName='objectives.'+index+'.criteria'
       return <div className="ps-form-grid" key={index}>
         <label>Objective {index+1}<input name={textName} value={objective.text} required maxLength={500}
           onChange={(event)=>changeObjective(index,'text',event.currentTarget.value)} {...accessibility(textName)}/>{message(textName)}</label>
         <label>Success criteria <small>One per line</small><textarea name={criteriaName} value={objective.criteria}
           onChange={(event)=>changeObjective(index,'criteria',event.currentTarget.value)} {...accessibility(criteriaName)}/>{message(criteriaName)}</label>
         {form.objectives.length>1&&<button type="button" className="ps-button" onClick={()=>removeObjective(index)}>Remove objective</button>}
       </div>
     })}
     {form.objectives.length<20&&<button type="button" className="ps-button" onClick={()=>setForm((previous)=>({...previous,objectives:[...previous.objectives,{text:'',criteria:''}]}))}><Plus size={14}/> Add objective</button>}
   </fieldset>
   {field('proposed_solution','Proposed solution',true,true,true)}{field('technical_approach','Technical approach',true,true)}
   <label>Constraints <small>One per line</small><textarea name="constraints" value={form.constraints} onChange={change} {...accessibility('constraints')}/>{message('constraints')}</label>
   <label>Evaluation expectations <small>One per line</small><textarea name="evaluation_expectations" value={form.evaluation_expectations} onChange={change} {...accessibility('evaluation_expectations')}/>{message('evaluation_expectations')}</label>
   {field('additional_context','Additional context',true,true)}
  </div><div className="ps-actions"><button type="submit" className="ps-button ps-button--gold" disabled={busy}>{busy?'Saving…':'Save project'}</button><button type="button" className="ps-button" onClick={onCancel} disabled={busy}>Cancel</button></div>
 </form>
}

export function StudentHome() {
 const {profile,logout}=useStudentSession(),navigate=useNavigate(),token=readParticipantToken()
 const [projects,setProjects]=useState([]),[loading,setLoading]=useState(true),[error,setError]=useState(''),[notice,setNotice]=useState('')
 const [search,setSearch]=useState(''),[filter,setFilter]=useState('all'),[creating,setCreating]=useState(false),[editing,setEditing]=useState(null)
 const [verify,setVerify]=useState(''),[verifyError,setVerifyError]=useState(''),[verifyBusy,setVerifyBusy]=useState(false)
 const [emailStatus,setEmailStatus]=useState('loading'),[emailStatusError,setEmailStatusError]=useState('')
 const [emailRefresh,setEmailRefresh]=useState(0)
 useEffect(()=>{
   let active=true,requestNumber=0
   const refresh=async()=>{
     const current=++requestNumber
     setEmailStatus('loading');setEmailStatusError('')
     try{
       const user=await participantApi.profile(token)
       if(!Object.hasOwn(user,'email_verified_at'))throw new Error('Email verification status is unavailable.')
       if(active&&current===requestNumber)setEmailStatus(user.email_verified_at?'verified':'unverified')
     }catch(e){
       if(active&&current===requestNumber){setEmailStatus('error');setEmailStatusError(e.message||'Could not check email verification status.')}
     }
   }
   const onVisible=()=>{if(document.visibilityState==='visible')refresh()}
   refresh()
   window.addEventListener('focus',refresh)
   document.addEventListener('visibilitychange',onVisible)
   return()=>{active=false;window.removeEventListener('focus',refresh);document.removeEventListener('visibilitychange',onVisible)}
 },[token,emailRefresh])
 const load=useCallback(async()=>{setLoading(true);setError('');try{setProjects(await studioApi.listProjects())}catch(e){setError(e.message)}finally{setLoading(false)}},[])
 useEffect(()=>{load()},[load])
 const shown=useMemo(()=>projects.filter((p)=>((p.title+' '+(p.domain||'')+' '+(p.project_type||'')).toLowerCase().includes(search.toLowerCase()))&&(filter==='all'||p.status===filter)),[projects,search,filter])
 const saveNew=async(data)=>{const p=await studioApi.createProject(data,token);setCreating(false);await load();navigate('/studio/projects/'+p.id)}
 const saveEdit=async(data)=>{await studioApi.updateProject(editing.id,data,token);setEditing(null);setNotice('Project details updated.');await load()}
 const archive=async(p)=>{if(!window.confirm('Archive “'+p.title+'”? Project history will remain available.'))return;try{await studioApi.archiveProject(p.id,token);setNotice('Project archived.');await load()}catch(e){setError(e.message)}}
 const requestVerification=async()=>{setVerifyBusy(true);setVerifyError('');setVerify('');try{const r=await studioApi.requestEmailVerification(token);setVerify(r.message);if(r.email_verified)setEmailRefresh(n=>n+1)}catch(e){setVerifyError(e.status===503?'Email delivery is unavailable. Please try again or contact an administrator.':e.message)}finally{setVerifyBusy(false)}}
 return <main className="ps-page"><header className="ps-topbar"><Link to="/" className="ps-brand"><span className="ps-seal">学</span><span><b>PROJECT STUDIO</b><small>STUDENT WORKSPACE</small></span></Link><div className="ps-top-actions"><span>{profile.full_name}</span><button className="ps-button" onClick={()=>{logout();navigate('/participant')}}><LogOut size={16}/> Sign out</button></div></header>
 <section className="ps-shell"><div className="ps-heading"><div><p className="ps-kicker">Your learning journey</p><h1>My <em>projects.</em></h1><p>Develop an idea, gather evidence, and improve it one version at a time.</p></div><button className="ps-button ps-button--gold" onClick={()=>{setCreating(true);setEditing(null)}}><Plus size={17}/> Create project</button></div>
 <div className="ps-panel ps-email-note">
   {emailStatus==='loading'&&<p role="status"><LoaderCircle className="ps-spin" size={16}/> Checking email verification…</p>}
   {emailStatus==='verified'&&<div className="ps-email-verified" role="status"><Check size={20}/> <b>Email verified</b></div>}
   {emailStatus==='unverified'&&<><div><b>Email not verified</b><p>Verify your email to accept project invitations.</p></div><button className="ps-button" disabled={verifyBusy} onClick={requestVerification}>{verifyBusy?'Sending…':'Send verification email'}</button></>}
   {emailStatus==='error'&&<><p role="alert">{emailStatusError}</p><button className="ps-button" onClick={()=>setEmailRefresh(n=>n+1)}>Retry</button></>}
 </div>
 <Notice error={error}/><Notice error={verifyError}/><Notice>{verify}</Notice><Notice>{notice}</Notice>
 {(creating||editing)&&<section className="ps-panel"><h2>{editing?'Edit project':'Create a project workspace'}</h2><ProjectForm key={editing?.id||'new'} initial={editing?fromProject(editing):empty} onCancel={()=>{setCreating(false);setEditing(null)}} onSave={editing?saveEdit:saveNew}/></section>}
 <div className="ps-toolbar"><label className="ps-search"><Search size={17}/><input aria-label="Search projects" placeholder="Search title, domain or type" value={search} onChange={(e)=>setSearch(e.target.value)}/></label><label className="ps-select"><ChevronDown size={15}/><select aria-label="Filter projects" value={filter} onChange={(e)=>setFilter(e.target.value)}><option value="all">All projects</option><option value="active">Active</option><option value="archived">Archived</option></select></label><button className="ps-button" disabled={loading} onClick={load}><RefreshCw size={15}/> Refresh</button></div>
 {loading?<div className="ps-panel ps-loading" role="status"><LoaderCircle className="ps-spin"/> Loading projects…</div>:shown.length?<div className="ps-project-grid">{shown.map((p)=><article className="ps-panel ps-project-card" key={p.id}><div className="ps-card-head"><span className="ps-tag">{p.status}</span><span className="ps-tag ps-tag--gold">{p.permission}</span></div><h2>{p.title}</h2><p>{p.domain||'Domain not set'} · {p.project_type||'Type not set'}</p><p className="ps-muted">{levelName(p.academic_level)}</p><small>Updated {dateLabel(p.updated_at)}</small><div className="ps-actions"><Link className="ps-button ps-button--gold" to={'/studio/projects/'+p.id}>Open workspace <ArrowUpRight size={15}/></Link>{['owner','editor'].includes(p.permission)&&p.status==='active'&&<button className="ps-button" onClick={()=>{setEditing(p);setCreating(false)}}>Edit</button>}{p.permission==='owner'&&p.status==='active'&&<button className="ps-button" aria-label={'Archive '+p.title} onClick={()=>archive(p)}><Archive size={15}/></button>}</div></article>)}</div>:<div className="ps-panel ps-empty"><BookOpen size={27}/><h2>{projects.length?'No projects match this view.':'Your first project starts here.'}</h2><p>Create an individual workspace and invite collaborators when you are ready.</p>{!projects.length&&<button className="ps-button ps-button--gold" onClick={()=>setCreating(true)}>Create project</button>}</div>}
 <footer className="ps-footer"><Link to="/">Return to Project Studio</Link><Link to="/participant/legacy">Historical submissions</Link><span>Academic projects · Feedback · Continuous growth</span></footer></section></main>
}

function Stat({label,value}){return <article className="ps-stat"><small>{label}</small><strong>{value}</strong></article>}
function Evidence({item,onDownload}){return <button className="ps-evidence" onClick={()=>onDownload(item)}><FileText size={14}/>{item.original_filename}{item.page_number?' · page '+item.page_number:''}{item.section_reference?' · '+item.section_reference:''}</button>}
function EvalCard({item,onEvidence}){return <article className="ps-evaluation"><div className="ps-item-head"><span className="ps-tag">{item.status}</span>{item.weighted_score!=null&&<strong className="ps-score">{Number(item.weighted_score).toFixed(2)}</strong>}<span className="ps-muted">{item.provider_name==='local_checklist'?'Local checklist · advisory':'Advisory assessment'}</span></div><p>{item.overall_feedback||'No overall feedback.'}</p>{item.criteria?.map((c)=><section className="ps-criterion" key={c.id}><header><b>{c.criterion_name}</b><span>{c.rating_status==='not_assessable'?'Not assessable':c.score+' / 4'} · weight {c.weight}</span></header><p>{c.explanation}</p>{c.strengths?.length>0&&<p><b>Strengths</b> · {c.strengths.join(' · ')}</p>}{c.weaknesses?.length>0&&<p><b>Areas to improve</b> · {c.weaknesses.join(' · ')}</p>}{c.missing_evidence?.map((x)=><p className="ps-muted" key={x}>Missing evidence · {x}</p>)}{c.evidence?.map((x)=><Evidence key={x.id} item={x} onDownload={onEvidence}/>)}</section>)}</article>}
function DocumentRow({doc,editable,projectId,versionId,token,onReload,onDownload}) {
 const [extraction,setExtraction]=useState(null),[err,setErr]=useState('')
 useEffect(()=>{studioApi.getExtraction(projectId,versionId,doc.id,token).then(setExtraction).catch((e)=>{if(e.status!==404)setErr(e.message)})},[projectId,versionId,doc.id,token])
 const extract=async()=>{setErr('');try{const r=await studioApi.extractDocument(projectId,versionId,doc.id,token);setExtraction(r);onReload()}catch(e){setErr(e.message)}}
 return <article className="ps-item"><div className="ps-item-head"><b>{doc.original_filename}</b><span className="ps-tag">Scan {doc.scan_status}</span><span className="ps-tag">{extraction?.status||'Not extracted'}</span></div><div className="ps-actions"><button className="ps-button" onClick={()=>onDownload(doc)}><Download size={15}/> Download</button>{editable&&<button className="ps-button" onClick={extract}>Extract text</button>}</div>{err&&<p role="alert">{err}</p>}{extraction?.extracted_text&&<details><summary>View extracted source</summary><pre className="ps-extracted">{extraction.extracted_text}</pre></details>}{extraction?.error_summary&&<p className="ps-muted">{extraction.error_summary}</p>}</article>
}

export function ProjectWorkspaceRoute(){
 const {projectId}=useParams(),token=readParticipantToken(),[project,setProject]=useState(null),[versions,setVersions]=useState([]),[versionId,setVersionId]=useState(''),[documents,setDocuments]=useState([]),[evaluations,setEvaluations]=useState([]),[recommendations,setRecommendations]=useState([]),[tasks,setTasks]=useState([]),[members,setMembers]=useState([]),[progress,setProgress]=useState(null),[tab,setTab]=useState(tabs[0]),[loading,setLoading]=useState(true),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[invite,setInvite]=useState({email:'',permission:'viewer'}),[invitation,setInvitation]=useState(null),[task,setTask]=useState({title:'',description:'',priority:'medium'})
 const [editing,setEditing]=useState(false),[taskFilter,setTaskFilter]=useState('all'),[recommendationEvalId,setRecommendationEvalId]=useState('')
 const [addingRecommendations,setAddingRecommendations]=useState(new Set()),[recommendationErrors,setRecommendationErrors]=useState({}),[focusedTask,setFocusedTask]=useState(null)
 const addingRef=useRef(new Set())
 const criterionById=new Map(evaluations.flatMap((ev)=>(ev.criteria||[]).map((c)=>[c.id,c])))
 useEffect(()=>{if(focusedTask==null||tab!=='Improvement Tasks')return;const el=document.getElementById('studio-task-'+focusedTask);if(el){el.focus();el.scrollIntoView({block:'nearest'});setFocusedTask(null)}},[focusedTask,tab,tasks])
 const viewTask=(id)=>{setTaskFilter('all');setTab('Improvement Tasks');setFocusedTask(id);setNotice('');setError('')}
 const addRecommendation=async(r)=>{
   if(addingRef.current.has(r.id)||tasks.some((t)=>t.recommendation_id===r.id))return
   addingRef.current.add(r.id);setAddingRecommendations(new Set(addingRef.current))
   setRecommendationErrors((old)=>({...old,[r.id]:''}))
   try{
     const created=await studioApi.createTaskFromRecommendation(projectId,r.id,{},token)
     setTasks((old)=>[created,...old.filter((t)=>t.id!==created.id&&(!created.recommendation_id||t.recommendation_id!==created.recommendation_id))])
     setNotice('Improvement task added successfully.')
     studioApi.getProgress(projectId,token).then(setProgress).catch(()=>{})
   }catch(e){setRecommendationErrors((old)=>({...old,[r.id]:e.message||'Could not add the task. Please try again.'}))}
   finally{addingRef.current.delete(r.id);setAddingRecommendations(new Set(addingRef.current))}
 }
 const canEdit=['owner','editor'].includes(project?.permission)&&project?.status==='active',owner=project?.permission==='owner',version=versions.find((x)=>String(x.id)===String(versionId))
 const load=useCallback(async()=>{setLoading(true);setError('');try{const [p,v,t,m,g]=await Promise.all([studioApi.getProject(projectId),studioApi.listVersions(projectId),studioApi.listTasks(projectId),studioApi.listMembers(projectId),studioApi.getProgress(projectId)]);setProject(p);setVersions(v);setTasks(t);setMembers(m);setProgress(g);const history=await Promise.all(v.map((item)=>studioApi.listEvaluations(projectId,item.id)));setEvaluations(history.flat().sort((a,b)=>b.id-a.id));setVersionId((old)=>v.some((x)=>String(x.id)===String(old))?old:String(v[0]?.id||''))}catch(e){setError(e.message)}finally{setLoading(false)}},[projectId])
 useEffect(()=>{load()},[load])
 const loadVersion=useCallback(async()=>{if(!versionId){setDocuments([]);return}try{const [d,e]=await Promise.all([studioApi.listDocuments(projectId,versionId),studioApi.listEvaluations(projectId,versionId)]);setDocuments(d);setEvaluations((old)=>[...old.filter((x)=>x.project_version_id!==Number(versionId)),...e].sort((a,b)=>b.id-a.id))}catch(e){setError(e.message)}},[projectId,versionId])
 useEffect(()=>{loadVersion()},[loadVersion])
 const selectedEvals=evaluations.filter((x)=>x.project_version_id===Number(versionId)),recommendationCandidates=evaluations.filter((x)=>['succeeded','partial'].includes(x.status))
 useEffect(()=>{const id=recommendationEvalId||evaluations.find((x)=>['succeeded','partial'].includes(x.status))?.id;if(!id){setRecommendations([]);return}studioApi.getRecommendations(projectId,id).then((r)=>setRecommendations(r.recommendations||[])).catch((e)=>{if(e.status!==404&&e.status!==409)setError(e.message)})},[projectId,recommendationEvalId,evaluations])
 const mutate=async(fn,msg,refresh=load)=>{setBusy(true);setError('');try{await fn();setNotice(msg);await refresh();return true}catch(e){setError(e.message);return false}finally{setBusy(false)}}
 const download=async(d,vid=versionId)=>{try{const blob=await studioApi.downloadDocument(projectId,vid,d.document_id||d.id,token);const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=d.original_filename;a.click();URL.revokeObjectURL(url)}catch(e){setError(e.message)}}
 const makeTask=async(e)=>{e.preventDefault();if(await mutate(()=>studioApi.createTask(projectId,{...task,status:'pending'},token),'Task created.'))setTask({title:'',description:'',priority:'medium'})}
 const onEvidence=(e,vid=versionId)=>download(e,vid)
 if(loading&&!project)return <main className="ps-page"><div className="ps-panel ps-loading" role="status"><LoaderCircle className="ps-spin"/> Opening project…</div></main>
 if(!project)return <main className="ps-page"><section className="ps-shell"><Notice error={error||'Project not found.'}/><Link to="/studio">Back to projects</Link></section></main>
 return <main className="ps-page"><header className="ps-topbar"><Link to="/studio" className="ps-brand"><span className="ps-seal">学</span><span><b>PROJECT STUDIO</b><small>PROJECT WORKSPACE</small></span></Link><div className="ps-top-actions"><span className="ps-tag">{project.permission}</span><Link to="/studio" className="ps-button">My projects</Link></div></header><section className="ps-shell ps-workspace"><Link to="/studio" className="ps-back"><ArrowLeft size={15}/> All projects</Link><div className="ps-heading"><div><p className="ps-kicker">{project.status} project · {levelName(project.academic_level)}</p><h1>{project.title}</h1><p>{project.domain} · {project.project_type}</p></div><span className="ps-tag ps-tag--gold">{project.permission}</span></div><Notice error={error}/><Notice>{notice}</Notice>{editing&&canEdit&&<section className="ps-panel"><h2>Edit project context</h2><ProjectForm initial={fromProject(project)} onCancel={()=>setEditing(false)} onSave={async(data)=>{await studioApi.updateProject(projectId,data,token);setEditing(false);setNotice('Project details updated.');await load()}}/></section>}<nav className="ps-tabs" aria-label="Project workspace">{tabs.map((x)=><button key={x} className={tab===x?'is-active':''} onClick={()=>{setTab(x);setError('');setNotice('')}}>{x}</button>)}</nav>
 {tab==='Overview'&&<section className="ps-panel"><div className="ps-section-title"><div><p className="ps-kicker">Project brief</p><h2>Context and objectives</h2></div>{canEdit&&<button className="ps-button" onClick={()=>setEditing(true)}>Edit project</button>}</div><dl className="ps-context"><dt>Academic period</dt><dd>{[project.academic_period?.year_label,project.academic_period?.semester_or_term].filter(Boolean).join(' · ')||'Not provided'}</dd><dt>Description</dt><dd>{project.additional_context?.description||'Not provided'}</dd><dt>Problem</dt><dd>{project.problem_statement}</dd><dt>Objectives</dt><dd>{Array.isArray(project.objectives)?project.objectives.map((x)=>x.text).join(' · '):project.objectives}</dd><dt>Proposed solution</dt><dd>{project.proposed_solution}</dd><dt>Technical approach</dt><dd>{project.technical_approach||'Not provided'}</dd><dt>Constraints</dt><dd>{project.constraints?.join(' · ')||'Not provided'}</dd><dt>Evaluation expectations</dt><dd>{project.evaluation_expectations?.join(' · ')||'Not provided'}</dd><dt>Additional context</dt><dd>{Object.values(project.additional_context||{}).join(' · ')||'Not provided'}</dd></dl><div className="ps-stat-row"><Stat label="Versions" value={versions.length}/><Stat label="Evaluations" value={evaluations.length}/><Stat label="Open tasks" value={(progress?.tasks_pending||0)+(progress?.tasks_in_progress||0)}/></div></section>}
 {tab==='Versions & Documents'&&<section className="ps-panel"><div className="ps-section-title"><div><p className="ps-kicker">Version history</p><h2>Work and evidence</h2></div>{canEdit&&<button className="ps-button ps-button--gold" disabled={busy} onClick={()=>mutate(async()=>{const v=await studioApi.createVersion(projectId,{change_summary:'New project iteration'},token);setVersionId(String(v.id))},'Version created. Add documents, then finalize.') }><Plus size={15}/> New version</button>}</div><label className="ps-inline-select">Version<select value={versionId} onChange={(e)=>setVersionId(e.target.value)}>{versions.map((v)=><option key={v.id} value={v.id}>v{v.version_number} · {v.is_finalized?'Finalized':'Draft'} · {dateLabel(v.created_at)}</option>)}</select></label>{version&&<p className="ps-muted">{version.change_summary||'Version snapshot'} · {version.is_finalized?'Finalized '+dateLabel(version.finalized_at):'Draft version'}</p>}{canEdit&&version&&!version.is_finalized&&<label className="ps-upload"><Upload size={16}/> Upload PDF (15 MB), DOCX (1 MB), TXT or Markdown (256 KB)<input type="file" accept={studioDocumentAccept} disabled={busy} onChange={async(e)=>{const f=e.target.files?.[0];if(!f)return;setBusy(true);try{await studioApi.uploadDocument(projectId,versionId,f,token);setNotice('Upload complete.');await loadVersion()}catch(x){setError(x.message)}finally{setBusy(false);e.target.value=''}}}/></label>}<div className="ps-list">{documents.map((d)=><DocumentRow key={d.id} doc={d} editable={canEdit} projectId={projectId} versionId={versionId} token={token} onReload={loadVersion} onDownload={download}/>)}</div>{!documents.length&&<p className="ps-muted">No documents on this version.</p>}{canEdit&&version&&!version.is_finalized&&<button className="ps-button ps-button--gold" disabled={busy} onClick={()=>mutate(()=>studioApi.finalizeVersion(projectId,versionId,token),'Version finalized. Create another version to continue editing.')}>Finalize version</button>}</section>}
 {tab==='AI Evaluation'&&<section className="ps-panel"><div className="ps-section-title"><div><p className="ps-kicker">Context adaptive assessment</p><h2>AI evaluation</h2></div><button className="ps-button ps-button--gold" disabled={!version?.is_finalized||!canEdit||busy} onClick={()=>mutate(()=>studioApi.requestEvaluation(projectId,versionId,{},token),'Evaluation request completed.',async()=>{await loadVersion();setProgress(await studioApi.getProgress(projectId,token))})}><Sparkles size={15}/> Request evaluation</button></div>{!version?.is_finalized&&<p className="ps-muted">Finalize this version before requesting an evaluation.</p>}<p className="ps-muted">Assessments are advisory. When no external AI provider is configured, a local checklist reviews documented indicators. A human reviewer should verify the results.</p>{selectedEvals.map((x)=><EvalCard key={x.id} item={x} onEvidence={onEvidence}/>)}{!selectedEvals.length&&<p className="ps-muted">No evaluation exists for this version yet.</p>}</section>}
 {tab==='Recommendations'&&<section className="ps-panel"><div className="ps-section-title"><div><p className="ps-kicker">Next steps</p><h2>Personalized recommendations</h2></div>{canEdit&&<button className="ps-button ps-button--gold" disabled={busy} onClick={()=>mutate(async()=>{const r=await studioApi.generateRecommendations(projectId,token);setRecommendationEvalId(String(r.evaluation_id));setRecommendations(r.recommendations||[])},'Recommendations refreshed.')}>Generate from latest evaluation</button>}</div>{recommendationCandidates.length>0&&<label className="ps-inline-select">Recommendation history<select value={recommendationEvalId||String(recommendationCandidates[0]?.id||'')} onChange={(e)=>setRecommendationEvalId(e.target.value)}>{recommendationCandidates.map((x)=><option key={x.id} value={x.id}>Evaluation #{x.id} · v{versions.find((v)=>v.id===x.project_version_id)?.version_number||'?'} · {x.status}</option>)}</select></label>}{recommendations.map((r)=><RecommendationCard key={r.id} item={r} criterion={criterionById.get(r.criterion_evaluation_id)} task={tasks.find((t)=>t.recommendation_id===r.id)} pending={addingRecommendations.has(r.id)} error={recommendationErrors[r.id]} canEdit={canEdit} onAdd={addRecommendation} onView={viewTask} onEvidence={onEvidence}/>)}{!recommendations.length&&<p className="ps-muted">Recommendations appear after an eligible evaluation.</p>}</section>}
 {tab==='Improvement Tasks'&&<section className="ps-panel"><p className="ps-kicker">Keep moving</p><h2>Improvement tasks</h2>{canEdit&&<form className="ps-task-form" onSubmit={makeTask}><label>Task title<input required minLength="3" value={task.title} onChange={(e)=>setTask({...task,title:e.target.value})}/></label><label>Description<textarea required minLength="3" value={task.description} onChange={(e)=>setTask({...task,description:e.target.value})}/></label><label>Priority<select value={task.priority} onChange={(e)=>setTask({...task,priority:e.target.value})}><option>low</option><option>medium</option><option>high</option></select></label><button className="ps-button ps-button--gold" disabled={busy}><Plus size={15}/> Add task</button></form>}<label className="ps-inline-select">Filter tasks<select value={taskFilter} onChange={(e)=>setTaskFilter(e.target.value)}><option value="all">All statuses ({tasks.length})</option><option value="pending">Pending ({tasks.filter((t)=>t.status==='pending').length})</option><option value="in_progress">In progress ({tasks.filter((t)=>t.status==='in_progress').length})</option><option value="completed">Completed ({tasks.filter((t)=>t.status==='completed').length})</option></select></label><div className="ps-list">{tasks.filter((t)=>taskFilter==='all'||t.status===taskFilter).map((t)=><article className="ps-item ps-task" key={t.id} id={'studio-task-'+t.id} tabIndex={-1}><div><h3>{recommendationTitle(t,criterionById.get(t.criterion_evaluation_id)?.criterion_key,criterionById.get(t.criterion_evaluation_id)?.criterion_name)}{t.recommendation_id&&/^(provide the missing evidence|strengthen the project evidence)$/i.test(t.title)? ` · #${t.recommendation_id}`:''}</h3><p>{recommendationText(t.description)}</p><small>{t.priority} priority · Created {dateLabel(t.created_at)}</small>{t.recommendation_id&&<small className="ps-history">Associated recommendation #{t.recommendation_id}</small>}{t.linked_record_count>1&&<small className="ps-history">{t.linked_record_count} linked records{t.status_conflict?' · Statuses differ. Updating status applies to all linked records.':' · Status updates apply to all linked records.'}</small>}{t.history?.map((h)=><small className="ps-history" key={h.id}>{h.source_task_id&&t.linked_record_count>1? `Record #${h.source_task_id} · `:''}{h.old_value||'Created'} → {h.new_value} · {dateLabel(h.created_at)}</small>)}</div><label>Status<select disabled={!canEdit||busy} value={t.status} onChange={(e)=>mutate(()=>studioApi.updateTask(projectId,t.id,{status:e.target.value},token),'Task status updated.')}><option value="pending">Pending</option><option value="in_progress">In progress</option><option value="completed">Completed</option></select></label></article>)}</div>{!tasks.filter((t)=>taskFilter==='all'||t.status===taskFilter).length&&<p className="ps-muted">No tasks in this view.</p>}</section>}
 {tab==='Progress'&&<section className="ps-panel"><p className="ps-kicker">Observed changes</p><h2>Project progress</h2>{progress&&<><div className="ps-stat-row"><Stat label="Evaluations" value={progress.evaluation_history?.length||0}/><Stat label="Latest score" value={progress.latest_score??'Unavailable'}/><Stat label="Completed tasks" value={progress.tasks_completed??0}/><Stat label="Open tasks" value={(progress.tasks_pending||0)+(progress.tasks_in_progress||0)}/><Stat label="Recommendations addressed" value={progress.recommendations_addressed??0}/><Stat label="Recommendations unresolved" value={progress.recommendations_unresolved??0}/></div>{progress.score_comparison_available&&<p className="ps-notice" role="status">Score change across available evaluations: {progress.score_change>0?'+':''}{progress.score_change}. Scores are advisory and compare completed evaluations only.</p>}{progress.evaluation_history?.map((x)=><article className="ps-item" key={x.evaluation_id}><b>Version {x.version_number} · {x.status}</b><p>Score {x.weighted_score??'not assessable'} · {dateLabel(x.created_at)}</p></article>)}<h3>Criterion trends</h3>{progress.criterion_progress?.map((x)=><article className="ps-item" key={x.criterion_key}><div className="ps-item-head"><b>{x.criterion_name}</b><span className="ps-tag">{x.trend}</span></div><p>{x.previous_score==null?'No comparable earlier score':`Previous ${x.previous_score} → latest ${x.latest_score} (${x.score_change>0?'+':''}${x.score_change})`}</p></article>)}<h3>Tasks</h3>{[...(progress.completed_tasks||[]),...(progress.outstanding_tasks||[])].map((x)=><article className="ps-item" key={x.task_id}><div className="ps-item-head"><b>{x.title}</b><span className="ps-tag">{x.status}</span><span className="ps-muted">{x.priority} priority · updated {dateLabel(x.updated_at)}</span></div></article>)}{progress.recurring_weak_criteria?.map((x)=><p className="ps-muted" key={x.criterion_key}>Recurring area: {x.criterion_name} · {x.weak_evaluation_count} evaluations</p>)}{progress.criteria_requiring_attention?.map((x)=><article className="ps-item" key={x.criterion_key}><b>Needs attention: {x.criterion_name}</b><p>{x.rating_status==='not_assessable'?'Not assessable':'Latest score '+x.score} · {x.missing_evidence?.join(' · ')||'See the latest assessment for supporting feedback.'}</p></article>)}{progress.recommendations?.map((x)=><p className="ps-muted" key={x.recommendation_id}>{x.title} · {x.addressed_by_completed_task?'Addressed by a completed task':'Still open'}</p>)}</>}{!progress&&<p className="ps-muted">Progress will appear as project history grows.</p>}</section>}
 {tab==='Collaborators'&&<section className="ps-panel"><p className="ps-kicker">Work together</p><h2>Collaborators</h2>{canEdit&&<form className="ps-invite-form" onSubmit={async(e)=>{e.preventDefault();setBusy(true);setError('');try{const result=await studioApi.createInvitation(projectId,invite,token);setInvitation(result);setNotice('Invitation created. Sending email…');setInvite({email:'',permission:'viewer'});try{const invitationToken=new URL(result.invitation_url).searchParams.get('token');await studioApi.sendInvitation(projectId,result.id,invitationToken,token);setInvitation({...result,email_sent:true});setNotice('Invitation email sent.')}catch{setNotice('Invitation created. Email delivery could not be confirmed. Open a Gmail draft or copy the link to share it.')}}catch(x){setError(x.status===403?'Verify your email before inviting collaborators.':x.message)}finally{setBusy(false)}}}><label>Student email<input type="email" required value={invite.email} onChange={(e)=>setInvite({...invite,email:e.target.value})}/></label><label>Permission<select value={invite.permission} onChange={(e)=>setInvite({...invite,permission:e.target.value})}><option value="viewer">Viewer</option>{owner&&<option value="editor">Editor</option>}</select></label><button className="ps-button ps-button--gold" disabled={busy}><Send size={15}/> Create invitation</button></form>}{invitation&&<div className="ps-invitation"><p>Expires {dateLabel(invitation.expires_at)}</p><code>{invitation.invitation_url}</code>{!invitation.email_sent&&<a className="ps-button" href={'https://mail.google.com/mail/?'+new URLSearchParams({view:'cm',fs:'1',to:invitation.email,su:'Project Studio collaboration invitation',body:'You have been invited to Project Studio. Sign in with this email and open the link to accept.\n\n'+invitation.invitation_url})} target="_blank" rel="noopener noreferrer">Open Gmail draft</a>}<button className="ps-button" onClick={()=>mutate(async()=>{await studioApi.revokeInvitation(projectId,invitation.id,token);setInvitation(null)},'Invitation revoked.')}>Revoke invitation</button><button className="ps-button" onClick={async()=>{try{await navigator.clipboard.writeText(invitation.invitation_url);setNotice('Invitation link copied.')}catch{setError('Copy failed. Select and copy the link.')}}}>Copy link</button></div>}<div className="ps-list">{members.map((m)=><article className="ps-item ps-member" key={m.id}><div><b>{m.full_name}</b><small>{m.email}</small></div><span className="ps-tag">{m.permission}</span>{owner&&<button className="ps-button" onClick={()=>{if(window.confirm('Remove '+m.full_name+' from this project?'))mutate(()=>studioApi.removeMember(projectId,m.id,token),'Collaborator removed.')}}>Remove</button>}</article>)}</div>{!members.length&&<p className="ps-muted">You are the only project member so far.</p>}</section>}
 </section></main>
}
export default function StudentHomeRoute(){return <StudentHome/>}
