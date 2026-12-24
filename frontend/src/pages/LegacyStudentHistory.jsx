import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, Download } from 'lucide-react'
import { apiRequest } from '../services/apiRequest.js'
import { participantApi, readParticipantToken } from '../services/participantApi.js'
import './project-studio.css'

export default function LegacyStudentHistory() {
  const [rows, setRows] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    const token = readParticipantToken()
    participantApi.legacyHistory(token)
      .then((submissions) => { if (active) setRows(submissions) })
      .catch((err) => { if (active) setError(err.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  const download = async (item) => {
    setError('')
    try {
      const blob = await apiRequest(item.document_url, { token: readParticipantToken(), blob: true })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url; link.download = item.document_url.split('/').pop(); link.click()
      URL.revokeObjectURL(url)
    } catch (err) { setError(err.message) }
  }

  return <main className="ps-page"><section className="ps-shell">
    <Link className="ps-back" to="/studio"><ArrowLeft size={15}/> My projects</Link>
    <div className="ps-heading"><div><p className="ps-kicker">Historical records</p><h1>Legacy <em>submissions.</em></h1><p>Read-only records from your former project groups.</p></div></div>
    {error&&<p className="ps-notice ps-notice--error" role="alert">{error}</p>}
    {loading?<p role="status">Loading historical records…</p>:<section className="ps-panel"><div className="ps-list">{rows.map((item)=><article className="ps-item" key={item.id}>
      <div className="ps-item-head"><span className="ps-tag">{item.status}</span><span className="ps-muted">{item.team_name}</span></div>
      <h2>{item.title}</h2><p>{item.tagline}</p><p>{item.description}</p>
      {item.document_url&&<button className="ps-button" onClick={()=>download(item)}><Download size={15}/> Download document</button>}
    </article>)}</div>{!rows.length&&<p className="ps-muted">No historical submissions are available for your groups.</p>}</section>}
  </section></main>
}
