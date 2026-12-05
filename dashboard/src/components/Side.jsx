import { useState, useRef, useEffect } from 'react'
import { post, label } from '../api.js'
import { voice, listen } from '../voice.js'

export function DemoControls({ status, notify }) {
  const s = status?.services || {}
  const sum = status?.summary || {}
  const ordersVer = s.orders?.version
  const call = async (path) => notify((await post(path)).message)
  return (
    <div className="panel">
      <h2>DEMO SCENARIOS</h2>
      <p className="hint">Break the system on purpose, then watch Sentinel heal it by itself. The small text says what will happen.</p>
      <div className="scen">
        <button onClick={() => call('/api/chaos/payments/crash')}>💥 Crash payments <small>cascade → 3 alerts, 1 incident</small></button>
        <button onClick={() => call('/api/chaos/orders/memory')}>💧 Memory leak in orders <small>prediction acts before the OOM crash</small></button>
        <button onClick={() => call('/api/deploy/orders/v2')} disabled={ordersVer === 'v2'}>🚀 Deploy buggy orders v2 <small>errors → rollback to v1</small></button>
        <button onClick={() => call('/api/chaos/frontend/traffic')} disabled={sum.surge}>🌊 Traffic surge {sum.surge ? `(${sum.surge_left_s}s left)` : ''}<small>overload → scale orders out</small></button>
        <button onClick={() => call('/api/chaos/orders/cpu')}>🔥 CPU spike in orders <small>runaway loop → restart</small></button>
      </div>
      <div className="manual">
        <span>orders containers: <b>{s.orders?.replicas || 1}</b></span>
        <button onClick={() => call('/api/scale/orders/2')}>Scale to 3</button>
        <button onClick={() => call('/api/scale/orders/0')}>Scale to 1</button>
        {ordersVer === 'v2' && <button onClick={() => call('/api/deploy/orders/v1')}>Manual rollback</button>}
      </div>
    </div>
  )
}

export function AskSentinel() {
  const [msgs, setMsgs] = useState([{ who: 'ai', text: 'Good day, Sir. Ask me about system health, incidents or costs.' }])
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [mic, setMic] = useState(false)
  const box = useRef(null)
  useEffect(() => { box.current && (box.current.scrollTop = box.current.scrollHeight) }, [msgs])

  const ask = async (text) => {
    const question = (text ?? q).trim()
    if (!question || busy) return
    setQ(''); setBusy(true)
    setMsgs((m) => [...m, { who: 'me', text: question }])
    const r = await post('/api/ask', { question }).catch(() => ({ answer: 'Sir, I cannot reach the backend.' }))
    setMsgs((m) => [...m, { who: 'ai', text: r.answer, src: r.source }])
    voice.say(r.answer)
    setBusy(false)
  }
  const talk = () => { setMic(true); listen((t) => ask(t), () => setMic(false)) }
  const quick = ['What is broken right now?', 'Summarise today\'s incidents', 'Which fix works best for payments?']
  return (
    <div className="panel">
      <h2>ASK SENTINEL <small>Gemini chat on live data</small></h2>
      <p className="hint">Ask in plain English, or press 🎙 and speak. Answers use the live system data.</p>
      <div className="chat" ref={box}>
        {msgs.map((m, i) => <div key={i} className={`msg ${m.who}`}>{m.text}{m.src && <small> · {m.src}</small>}</div>)}
        {busy && <div className="msg ai typing">thinking…</div>}
      </div>
      <div className="quick">{quick.map((x) => <button key={x} onClick={() => ask(x)}>{x}</button>)}</div>
      <div className="ask-row">
        <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && ask()} placeholder="Ask anything, Sir…" />
        <button onClick={talk} className={mic ? 'live' : ''} title="Speak (Chrome/Edge)">🎙</button>
        <button onClick={() => ask()}>Send</button>
      </div>
    </div>
  )
}

export function KnowledgeBase({ rows }) {
  return (
    <div className="panel">
      <h2>KNOWLEDGE BASE <small>learned from past incidents</small></h2>
      <p className="hint">Fixes Sentinel has learned. "Worked" shows how often each fix succeeded.</p>
      <table className="tbl">
        <thead><tr><th>Service</th><th>Failure</th><th>Fix</th><th>Worked</th><th>Avg</th></tr></thead>
        <tbody>
          {(rows || []).map((k, i) => (
            <tr key={i}><td>{k.service}</td><td>{label(k.failure_type)}</td><td>{k.action}</td>
              <td><span className={k.rate >= 0.8 ? 'good' : 'warn'}>{k.successes}/{k.seen}</span></td>
              <td>{k.avg_recovery_s ? `${k.avg_recovery_s}s` : '-'}</td></tr>
          ))}
          {!rows?.length && <tr><td colSpan="5" className="muted">Empty. Sentinel learns after the first fix.</td></tr>}
        </tbody>
      </table>
      <div className="muted small">After 2 successful fixes of the same kind, Sentinel skips the AI call and applies the known fix.</div>
    </div>
  )
}

export function CostPanel({ cost, notify }) {
  const ai = cost?.ai || {}
  const apply = async (a) => notify((await post(`/api/scale/${a.service}/${a.extra}`)).message)
  return (
    <div className="panel">
      <h2>COST OPTIMISATION</h2>
      <p className="hint">What the AI costs so far, and where Sentinel saves money.</p>
      <div className="cost-stats">
        <div><b>{ai.calls ?? 0}</b><span>AI calls</span></div>
        <div><b>{ai.skipped_by_kb ?? 0}</b><span>skipped by KB</span></div>
        <div><b>{((ai.tokens_in || 0) + (ai.tokens_out || 0)).toLocaleString()}</b><span>tokens</span></div>
        <div><b>${(ai.estimated_spend_usd || 0).toFixed(4)}</b><span>est. AI spend</span></div>
      </div>
      <div className="tips">
        {(cost?.tips || []).map((t, i) => (
          <div key={i} className="tip"><b>💡 {t.title}</b><div>{t.detail}</div>
            {t.action && <button onClick={() => apply(t.action)}>Apply: scale {t.action.service} to {1 + t.action.extra}</button>}
          </div>
        ))}
      </div>
      <div className="muted small">{ai.price_note}</div>
    </div>
  )
}
