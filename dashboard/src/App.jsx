import { useEffect, useRef, useState } from 'react'
import { usePoll, get } from './api.js'
import { voice } from './voice.js'
import ServiceCards from './components/ServiceCards.jsx'
import DependencyMap from './components/DependencyMap.jsx'
import AgentsPanel from './components/AgentsPanel.jsx'
import Charts from './components/Charts.jsx'
import Incidents, { IncidentDetail } from './components/Incidents.jsx'
import { DemoControls, AskSentinel, KnowledgeBase, CostPanel } from './components/Side.jsx'
import JudgeMode from './components/JudgeMode.jsx'

export default function App() {
  // http://localhost:9000/judge opens the guided Judge Mode
  if (window.location.pathname.startsWith('/judge')) return <JudgeMode />
  return <Ops />
}

function Ops() {
  const [status, online] = usePoll('/api/status', 1500)
  const [incidents] = usePoll('/api/incidents', 2000)
  const [agentData] = usePoll('/api/agents', 1500)
  const [series] = usePoll('/api/series', 3000)
  const [kb] = usePoll('/api/knowledge', 5000)
  const [cost] = usePoll('/api/cost', 6000)
  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [toast, setToast] = useState('')
  const [voiceOn, setVoiceOn] = useState(voice.enabled)
  const spoken = useRef(new Set())

  const notify = (m) => { setToast(m || 'Done'); setTimeout(() => setToast(''), 3500) }

  // auto-select the top priority incident when nothing is selected
  useEffect(() => {
    const top = incidents?.ranked?.[0]
    if (!selectedId && top) setSelectedId(top.id)
  }, [incidents, selectedId])

  // keep the selected incident fresh
  useEffect(() => {
    if (!selectedId) return
    let alive = true
    const load = () => get(`/api/incidents/${selectedId}`).then((d) => alive && setDetail(d)).catch(() => {})
    load()
    const t = setInterval(load, 1500)
    return () => { alive = false; clearInterval(t) }
  }, [selectedId])

  // JARVIS voice: speak each new diagnosis and each recovery once
  useEffect(() => {
    const all = [...(incidents?.ranked || []), ...(incidents?.history || [])]
    for (const i of all) {
      const line = i.diagnosis?.jarvis_line
      if (line && !spoken.current.has(`d${i.id}`)) {
        spoken.current.add(`d${i.id}`)
        if (Date.now() / 1000 - i.started_at < 120) voice.say(line)
      }
      if (i.status === 'resolved' && !spoken.current.has(`r${i.id}`)) {
        spoken.current.add(`r${i.id}`)
        if (i.resolved_at && Date.now() / 1000 - i.resolved_at < 30) voice.say(`Sir, ${i.service} is healthy again. Recovery verified.`)
      }
    }
  }, [incidents])

  const sum = status?.summary || {}
  const allOk = online && sum.open === 0 && sum.healthy === sum.total
  return (
    <div className="app">
      <header>
        <div className="brand">
          <div className="reactor"><i /><i /><i /></div>
          <div>
            <h1>SENTINEL</h1>
            <div className="sub">AUTONOMOUS OPERATIONS · DETECT · DIAGNOSE · HEAL · VERIFY</div>
          </div>
        </div>
        <div className={`sys ${!online ? 'off' : allOk ? 'ok' : 'bad'}`}>
          {!online ? '✖ BACKEND OFFLINE' : allOk ? '● ALL SYSTEMS NOMINAL' : `▲ ${sum.open} ACTIVE INCIDENT${sum.open === 1 ? '' : 'S'}`}
        </div>
        <div className="head-right">
          <a className="btn judge-link" href="/judge">🎓 Judge Mode</a>
          <span className="ai-chip">{sum.ai_enabled ? `🧠 Gemini · ${sum.model}` : '🧠 Rules mode (no API key)'}</span>
          <button onClick={() => { voice.set(!voiceOn); setVoiceOn(!voiceOn) }}>{voiceOn ? '🔊 Voice on' : '🔇 Voice off'}</button>
          <a className="btn" href="/api/report.md" download>⬇ Full report</a>
        </div>
      </header>

      <div className="stats">
        <div title="services that pass health checks"><b>{sum.healthy ?? '-'}/{sum.total ?? 3}</b><span>services healthy</span></div>
        <div title="incidents being handled right now"><b>{sum.open ?? 0}</b><span>active incidents</span></div>
        <div title="incidents fixed and verified with no human"><b>{sum.auto_healed ?? 0}</b><span>healed & verified</span></div>
        <div title="failures predicted before they happened"><b>{sum.predicted ?? 0}</b><span>predicted early</span></div>
        <div title="extra alerts merged into their root incident (less noise)"><b>{sum.correlated ?? 0}</b><span>alerts correlated</span></div>
        <div title="AI calls skipped because Sentinel already knew the fix"><b>{sum.kb_skips ?? 0}</b><span>AI calls saved</span></div>
      </div>

      <main>
        <section className="left">
          <div className="section-head"><h2>LIVE SERVICES</h2><p className="hint">Each card is one real microservice of the ShopEase store. Green = healthy, amber = something unusual, red = down. Hover a number to see what it means.</p></div>
          <ServiceCards services={status?.services} notify={notify} />
          <div className="row2">
            <DependencyMap graph={status?.graph} />
            <AgentsPanel data={agentData} />
          </div>
          <Charts series={series} />
          <div className="row2 inc">
            <Incidents data={incidents} selectedId={selectedId} onSelect={setSelectedId} />
            <IncidentDetail inc={detail && detail.id === selectedId ? detail : null} notify={notify} />
          </div>
        </section>
        <aside className="right">
          <DemoControls status={status} notify={notify} />
          <AskSentinel />
          <KnowledgeBase rows={kb} />
          <CostPanel cost={cost} notify={notify} />
        </aside>
      </main>
      {toast && <div className="toast">{toast}</div>}
    </div>
  )
}
