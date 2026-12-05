// JUDGE MODE: one screen where a judge can use the ShopEase store, break it with one click,
// and watch Sentinel's four agents detect, diagnose, heal and verify, explained in plain English.
import { useEffect, useMemo, useState } from 'react'
import { usePoll, post, label } from '../api.js'
// judge.css is imported in main.jsx (after theme.css) so its large-type rules win

const SCENARIOS = [
  {
    key: 'crash', icon: '💥', title: 'Payments crashes', path: '/api/chaos/payments/crash', service: 'payments',
    story: 'We kill the payments container, like a real production crash. Every checkout in ShopEase starts failing.',
    watch: ['ShopEase turns red: "Payment failed"', 'payments, orders and frontend all alert, Sentinel merges them into ONE incident',
      'Root cause = payments (orders and frontend are only victims)', 'Healer restarts payments, Verifier confirms, store turns green'],
  },
  {
    key: 'memory', icon: '💧', title: 'Memory leak, predicted', path: '/api/chaos/orders/memory', service: 'orders',
    story: 'orders starts leaking memory. Nothing is broken yet, but it will crash in a few seconds.',
    watch: ['orders memory climbs on the architecture map', 'Sentinel fits a trend line and PREDICTS the crash before it happens',
      'Healer restarts orders before it dies, customers never notice'],
  },
  {
    key: 'deploy', icon: '🚀', title: 'Bad deploy + rollback', path: '/api/deploy/orders/v2', service: 'orders',
    story: 'A developer ships orders v2 with a bug. About half of all orders now fail.',
    watch: ['Some checkouts fail with "error in the new orders release"', 'Sentinel links the errors to the deploy and recommends a ROLLBACK',
      'Rollback is risky, so Sentinel asks a human: press ✔ Approve in the live pipeline', 'orders is back on v1, errors drop to zero'],
  },
  {
    key: 'traffic', icon: '🌊', title: 'Black Friday traffic', path: '/api/chaos/frontend/traffic', service: 'orders',
    story: 'Traffic jumps 15x for 60 seconds. One orders container cannot keep up.',
    watch: ['orders latency and CPU climb', 'Sentinel SCALES OUT orders to 3 containers', 'After the surge, the cost panel suggests scaling back to save money'],
  },
  {
    key: 'kb', icon: '📚', title: 'It learns: repeat crash', path: '/api/chaos/payments/crash', service: 'payments',
    story: 'Run this after scenario 1. The same crash happens again.',
    watch: ['Knowledge base: "seen before, restart worked every time"', 'Sentinel SKIPS the AI call: faster and cheaper',
      'Recovery time is shorter than the first time'],
  },
]

const AGENTS = [
  ['watcher', '👁', 'Watcher', 'Reads /metrics of every service every 3 s. Spots anomalies with statistics, predicts failures from trends, and merges cascading alerts into one incident.'],
  ['investigator', '🧠', 'Investigator', 'Reads the logs and metrics and finds the root cause with AI (Gemini or our fine-tuned Sentinel-RCA). Checks its own answer against real evidence before acting.'],
  ['healer', '🔧', 'Healer', 'Runs only allow-listed fixes: restart, rollback, scale out. Risky fixes wait for a human to approve.'],
  ['verifier', '✅', 'Verifier', 'Checks that the fix really worked (2 healthy readings in a row). If not, it tells the Healer to try the next strategy.'],
]

const now = () => Date.now() / 1000
const secs = (a, b) => (a && b ? `${Math.max(0, b - a).toFixed(1)}s` : '')

function stagesOf(inc) {
  if (!inc) return []
  const tl = inc.timeline || []
  const find = (agent, re) => tl.find((t) => t.agent === agent && re.test(t.event))
  const d = inc.diagnosis || {}
  const rootT = find('investigator', /Root cause|skipping the AI/)
  const human = tl.find((t) => t.agent === 'human')
  const waiting = inc.status === 'awaiting_approval'
  const act = (inc.actions || [])[0]
  const done = inc.status === 'resolved'
  const st = inc.started_at
  const list = [
    { k: 'detect', icon: inc.kind === 'predicted' ? '🔮' : '🚨', title: inc.kind === 'predicted' ? 'Predicted' : 'Detected',
      t: st, done: true, text: (inc.reasons || [])[0] || 'Anomaly found' },
    { k: 'corr', icon: '🔗', title: 'Correlated', t: st, done: true,
      text: inc.victims?.length ? `${inc.victims.length + 1} alerts → 1 incident. Root: ${inc.service}. Victims: ${inc.victims.join(', ')}`
        : `Only ${inc.service} affected. Type: ${label(inc.failure_type)}` },
    { k: 'rca', icon: '🧠', title: 'Root cause', t: rootT?.ts, done: !!d.root_cause, active: !d.root_cause,
      text: d.root_cause ? `${d.root_cause}` : 'Investigator is reading logs and metrics…',
      sub: d.root_cause ? `${inc.kb?.confident ? '📚 Known issue, AI call skipped' : `source: ${d.source || 'AI'}`} · confidence ${d.confidence ?? '-'}%` : '' },
  ]
  if (waiting || human) {
    list.push({ k: 'human', icon: '👤', title: 'Human approval', t: human?.ts, done: !!human, active: waiting, warn: waiting,
      text: human ? human.event.replace('👤 ', '') : `Sentinel wants to ${d.recommended_action || 'act'} ${inc.service}${inc.rollback_to ? ` (back to ${inc.rollback_to})` : ''}. Approve?` })
  }
  list.push({ k: 'heal', icon: '🔧', title: 'Healed', t: act?.ts, done: !!act, active: !act && !!d.root_cause && !waiting,
    text: act ? `${act.action} → ${act.target} ${act.success ? '(command ok)' : '(command failed)'}` : `Next: ${d.recommended_action || 'choose a fix'}` })
  list.push({ k: 'verify', icon: '✅', title: 'Verified', t: inc.resolved_at, done, active: !!act && !done,
    bad: inc.status === 'failed',
    text: done ? `Healthy again. Recovered in ${inc.mttr_s || Math.round(inc.resolved_at - st)}s` : inc.status === 'failed' ? 'Fixes failed, human needed' : 'Waiting for 2 healthy readings…' })
  return list
}

function narration(inc, agents, sum) {
  if (!inc || ['resolved', 'closed', 'rejected'].includes(inc.status)) {
    if (sum && sum.open === 0) return ['ok', 'All services are healthy. The Watcher is checking every service every 3 seconds. Pick a scenario on the right to break something.']
  }
  if (!inc) return ['info', 'Something is unhealthy. The Watcher needs two bad readings in a row before it raises an incident (noise filter).']
  const s = inc.status
  if (s === 'investigating') return ['busy', `The Investigator is reading ${inc.service}'s logs and metrics to find out WHY it failed.`]
  if (s === 'awaiting_approval') return ['warn', `Sentinel recommends "${inc.diagnosis?.recommended_action}" on ${inc.service}. This is a sensitive action, so it waits for a human. Press ✔ Approve below.`]
  if (s === 'healing') return ['busy', `The Healer is fixing ${inc.service} now: ${inc.diagnosis?.recommended_action || 'restart'}. Only the root cause is touched, not the victims.`]
  if (s === 'verifying' || s === 'watching') return ['busy', `The Verifier is checking that ${inc.service} is really healthy again before closing the incident.`]
  if (s === 'failed') return ['bad', 'Automatic fixes did not work, so Sentinel escalates to a human engineer.']
  if (s === 'resolved') return ['ok', `Fixed! ${inc.service} recovered in ${inc.mttr_s}s with no engineer involved.`]
  return ['info', agents?.watcher?.task || 'Watching…']
}

function Architecture({ status, agents, inc }) {
  const nodes = Object.fromEntries((status?.graph?.nodes || []).map((n) => [n.id, n]))
  const svc = status?.services || {}
  const cls = (id) => {
    const n = nodes[id] || {}
    if (n.role === 'root' || n.up === false) return 'bad'
    if (n.role === 'victim' || n.healthy === false) return 'warn'
    return 'ok'
  }
  const active = (k) => (agents?.[k]?.state && agents[k].state !== 'idle') ? 'on' : ''
  const X = { customer: 70, frontend: 250, orders: 430, payments: 610 }
  const svcBox = (id, title, sub) => {
    const s = svc[id] || {}
    return (
      <g key={id} className={`j-node ${cls(id)} ${inc && inc.service === id && !['resolved', 'closed'].includes(inc.status) ? 'target' : ''}`} transform={`translate(${X[id] - 70},40)`}>
        <rect width="140" height="78" rx="14" />
        <text x="70" y="26" className="t1">{title}</text>
        <text x="70" y="45" className="t2">{sub}</text>
        <text x="70" y="64" className="t3">{s.up === false ? 'DOWN' : `${Math.round(s.mem || 0)} MB · ${Math.round(s.lat || 0)} ms${s.replicas > 1 ? ` · x${s.replicas}` : ''}`}</text>
      </g>
    )
  }
  const edge = (a, b) => {
    const bad = cls(b) === 'bad'
    return <line key={a + b} x1={X[a] + 72} y1="79" x2={X[b] - 74} y2="79" className={`j-edge ${bad ? 'broken' : ''}`} markerEnd="url(#jarrow)" />
  }
  const AG = [['watcher', '👁', 145], ['investigator', '🧠', 295], ['healer', '🔧', 445], ['verifier', '✅', 595]]
  return (
    <svg viewBox="0 0 700 300" className="j-arch" role="img" aria-label="Live architecture">
      <defs>
        <marker id="jarrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#3df2ff" /></marker>
      </defs>
      <text x="10" y="22" className="lbl">CUSTOMER REQUEST PATH</text>
      <g className="j-node cust" transform="translate(0,40)">
        <rect width="140" height="78" rx="14" />
        <text x="70" y="30" className="t1">🛒 ShopEase</text>
        <text x="70" y="50" className="t2">customers</text>
      </g>
      {edge('customer', 'frontend')}{edge('frontend', 'orders')}{edge('orders', 'payments')}
      {svcBox('frontend', '🏬 frontend', ':8001 store')}
      {svcBox('orders', '📦 orders', `:8002 ${svc.orders?.version || 'v1'}`)}
      {svcBox('payments', '💳 payments', ':8003')}
      <line x1="40" y1="150" x2="660" y2="150" className="j-sep" />
      <text x="10" y="172" className="lbl">SENTINEL AGENT LOOP</text>
      {[250, 430, 610].map((x) => <line key={x} x1={x} y1="118" x2={x} y2="196" className="j-probe" />)}
      <path d="M 200 238 L 238 238 M 350 238 L 388 238 M 500 238 L 538 238" className="j-loop" markerEnd="url(#jarrow)" />
      {AG.map(([k, ic, x]) => (
        <g key={k} className={`j-agent ${active(k)}`} transform={`translate(${x - 55},200)`}>
          <rect width="110" height="76" rx="14" />
          <text x="55" y="34" className="ic">{ic}</text>
          <text x="55" y="60" className="t2">{k}</text>
        </g>
      ))}
      <path d="M 595 276 Q 595 296 370 296 Q 145 296 145 276" className="j-loop back" />
    </svg>
  )
}

export default function JudgeMode() {
  const [status, online] = usePoll('/api/status', 1500)
  const [incidents] = usePoll('/api/incidents', 1500)
  const [agentData] = usePoll('/api/agents', 1500)
  const [cost] = usePoll('/api/cost', 5000)
  const [kb] = usePoll('/api/knowledge', 5000)
  const [runs, setRuns] = useState({})
  const [focus, setFocus] = useState(null)   // scenario key the judge ran last
  const [open, setOpen] = useState('crash')
  const [toast, setToast] = useState('')
  const [, setTick] = useState(0)
  const [big, setBig] = useState(false)
  useEffect(() => { const t = setInterval(() => setTick((x) => x + 1), 1000); return () => clearInterval(t) }, [])

  const all = useMemo(() => [...(incidents?.ranked || []), ...(incidents?.history || [])], [incidents])
  const incFor = (key) => {
    const r = runs[key]; if (!r) return null
    const sc = SCENARIOS.find((s) => s.key === key)
    const after = all.filter((i) => i.started_at >= r.t0 - 3).sort((a, b) => a.started_at - b.started_at)
    return after.find((i) => i.service === sc.service || (i.victims || []).includes(sc.service)) || after[0] || null
  }
  const focusInc = (focus && incFor(focus)) || incidents?.ranked?.[0] || incidents?.history?.[0] || null
  const stages = stagesOf(focusInc)
  const sum = status?.summary || {}
  const agents = agentData?.agents || {}
  const [tone, story] = narration(focusInc, agents, sum)
  const allOk = online && sum.open === 0 && sum.healthy === sum.total

  const notify = (m) => { setToast(m); setTimeout(() => setToast(''), 3500) }
  const run = async (sc) => {
    setRuns((r) => ({ ...r, [sc.key]: { t0: now() } })); setFocus(sc.key); setOpen(sc.key)
    notify((await post(sc.path)).message || 'Started')
  }
  const act = async (what) => notify((await post(`/api/incidents/${focusInc.id}/${what}`)).message)

  // closing summary numbers
  const resolved = all.filter((i) => i.status === 'resolved')
  const mttrs = resolved.map((i) => i.mttr_s).filter(Boolean)
  const avgMttr = mttrs.length ? (mttrs.reduce((a, b) => a + b, 0) / mttrs.length).toFixed(1) : '-'
  const evals = all.map((i) => i.diagnosis?.evaluation).filter((e) => e && e.passed !== undefined)
  const selfCheck = evals.length ? `${Math.round(100 * evals.filter((e) => e.passed).length / evals.length)}%` : '-'
  const seen = (kb || []).reduce((a, k) => a + (k.seen || 0), 0)
  const worked = (kb || []).reduce((a, k) => a + (k.successes || 0), 0)
  const fixRate = seen ? `${Math.round((100 * worked) / seen)}%` : '-'

  const scState = (sc) => {
    const r = runs[sc.key]; if (!r) return ['idle', 'Not run yet']
    const inc = incFor(sc.key)
    if (!inc) return ['busy', `Waiting for detection… ${Math.round(now() - r.t0)}s`]
    if (inc.status === 'resolved') return ['ok', `✅ Healed in ${inc.mttr_s || Math.round(inc.resolved_at - inc.started_at)}s`]
    if (inc.status === 'awaiting_approval') return ['warn', '⏸ Needs your approval']
    if (inc.status === 'failed') return ['bad', '🛑 Needs a human']
    return ['busy', `${label(inc.status)}… ${Math.round(now() - inc.started_at)}s`]
  }

  return (
    <div className="app judge">
      <header>
        <div className="brand">
          <div className="reactor"><i /><i /><i /></div>
          <div>
            <h1>SENTINEL</h1>
            <div className="sub">JUDGE MODE · EXPLORE THE WHOLE SYSTEM END TO END</div>
          </div>
        </div>
        <div className={`sys ${!online ? 'off' : allOk ? 'ok' : 'bad'}`}>
          {!online ? '✖ BACKEND OFFLINE' : allOk ? '● ALL SYSTEMS NOMINAL' : `▲ ${sum.open} ACTIVE INCIDENT${sum.open === 1 ? '' : 'S'}`}
        </div>
        <div className="head-right">
          <span className="ai-chip">{sum.ai_enabled ? `🧠 ${sum.model}` : '🧠 Rules mode'}</span>
          <a className="btn" href="/store" target="_blank" rel="noreferrer">🛍️ Store in new tab</a>
          <a className="btn" href="/">⚙ Ops dashboard</a>
        </div>
      </header>

      <div className="j-intro">
        <div><b>1</b><span><strong>Shop</strong> in the LIVE STORE panel. Click <em>Buy now</em>: the order goes store → orders → payments.</span></div>
        <div><b>2</b><span><strong>Break</strong> something with a scenario on the right. Real containers fail, real customers see errors.</span></div>
        <div><b>3</b><span><strong>Watch</strong> Sentinel's 4 AI agents detect, diagnose, heal and verify. No engineer needed.</span></div>
      </div>

      <div className={`j-grid ${big ? 'bigstore' : ''}`}>
        <section className="panel j-store">
          <h2>LIVE STORE <small>a real customer's view</small>
            <button className="j-mini" onClick={() => setBig(!big)}>{big ? '↙ smaller' : '↗ bigger'}</button></h2>
          <div className="j-frame"><iframe src="/store" title="ShopEase store" /></div>
          <p className="muted small">Tip: in the store, switch on <b>Demo mode</b> (bottom left) so a customer orders every 2 s. You will see red bars when it breaks and green when Sentinel heals it.</p>
        </section>

        <section className="j-center">
          <div className={`j-narrate ${tone}`}>
            <span className="j-pulse" />
            <div><small>WHAT IS HAPPENING NOW</small>{story}</div>
          </div>

          <div className="panel">
            <h2>LIVE ARCHITECTURE <small>green healthy · amber victim · red root cause · glowing agent = working now</small></h2>
            <Architecture status={status} agents={agents} inc={focusInc} />
          </div>

          <div className="panel">
            <h2>INCIDENT PIPELINE {focusInc && <small>#{focusInc.id} · {focusInc.service} · {label(focusInc.failure_type)} · started {Math.round(now() - focusInc.started_at)}s ago</small>}</h2>
            {!focusInc && <div className="muted pad">No incidents yet. Run a scenario and the pipeline fills in live: detected → root cause → fix → verified.</div>}
            {focusInc && (
              <>
                <div className="j-pipe">
                  {stages.map((s) => (
                    <div key={s.k} className={`j-stage ${s.done ? 'done' : ''} ${s.active ? 'active' : ''} ${s.warn ? 'warn' : ''} ${s.bad ? 'bad' : ''}`}>
                      <div className="j-si">{s.icon}</div>
                      <div className="j-st">{s.title}</div>
                      <div className="j-sx">{s.t ? `+${secs(focusInc.started_at, s.t)}` : s.active ? '…' : ''}</div>
                    </div>
                  ))}
                </div>
                <div className="j-details">
                  {stages.map((s) => (s.done || s.active) && (
                    <div key={s.k} className="j-row"><span>{s.icon} {s.title}</span><div>{s.text}{s.sub && <small>{s.sub}</small>}</div></div>
                  ))}
                  {focusInc.status === 'awaiting_approval' && (
                    <div className="approve-box j-approve">
                      <div>⏸ Approve <b>{focusInc.diagnosis?.recommended_action}</b> on <b>{focusInc.service}</b>?</div>
                      <button className="ok" onClick={() => act('approve')}>✔ Approve</button>
                      <button className="danger" onClick={() => act('reject')}>✖ Reject</button>
                    </div>
                  )}
                  {(focusInc.diagnosis?.evidence || []).length > 0 && (
                    <details className="j-ev"><summary>🔎 Evidence the AI used ({focusInc.diagnosis.evidence.length}) and its self-check</summary>
                      <ul>{focusInc.diagnosis.evidence.slice(0, 6).map((e, i) => <li key={i}><code>{String(e)}</code></li>)}</ul>
                      {focusInc.diagnosis.evaluation && (
                        <div className="muted">Self-check: evidence grounded {focusInc.diagnosis.evaluation.evidence_grounded ?? '-'} ·
                          agrees with rules {String(focusInc.diagnosis.evaluation.agrees_with_rules ?? '-')} ·
                          {focusInc.diagnosis.evaluation.passed ? ' PASSED' : ' FAILED'}</div>
                      )}
                    </details>
                  )}
                  <a className="btn j-rep" href={`/api/incidents/${focusInc.id}/report.md`} download>⬇ Incident report</a>
                </div>
              </>
            )}
          </div>

          <div className="panel">
            <h2>THE 4 AGENTS <small>what each one does, and what it is doing right now</small></h2>
            <div className="j-agents">
              {AGENTS.map(([k, ic, name, role]) => {
                const a = agents[k] || {}
                return (
                  <div key={k} className={`j-ag ${a.state && a.state !== 'idle' ? 'on' : ''}`}>
                    <div className="j-agh"><span>{ic}</span><b>{name}</b><em>{(a.state || 'idle').toUpperCase()}</em></div>
                    <p>{role}</p>
                    <div className="j-now">▶ {a.task || 'Standing by'}</div>
                  </div>
                )
              })}
            </div>
          </div>
        </section>

        <aside className="j-side">
          <div className="panel">
            <h2>GUIDED SCENARIOS <small>click Run, then watch</small></h2>
            {SCENARIOS.map((sc, i) => {
              const [st, txt] = scState(sc)
              const isOpen = open === sc.key
              return (
                <div key={sc.key} className={`j-sc ${isOpen ? 'open' : ''} ${st}`}>
                  <div className="j-sch" onClick={() => setOpen(isOpen ? null : sc.key)}>
                    <span className="j-n">{i + 1}</span><span className="j-ic">{sc.icon}</span>
                    <div><b>{sc.title}</b><small className={`j-state ${st}`}>{txt}</small></div>
                  </div>
                  {isOpen && (
                    <div className="j-scb">
                      <p>{sc.story}</p>
                      <div className="j-watch">WATCH FOR</div>
                      <ol>{sc.watch.map((w) => <li key={w}>{w}</li>)}</ol>
                      <button className="j-run" onClick={() => run(sc)}
                        disabled={(sc.key === 'deploy' && status?.services?.orders?.version === 'v2') || (sc.key === 'traffic' && sum.surge)}>
                        ▶ Run scenario
                      </button>
                    </div>
                  )}
                </div>
              )
            })}
            <div className="j-reset">
              <span className="muted">Reset:</span>
              <button onClick={async () => notify((await post('/api/deploy/orders/v1')).message)}>orders → v1</button>
              <button onClick={async () => notify((await post('/api/scale/orders/0')).message)}>orders → 1 container</button>
            </div>
          </div>
        </aside>
      </div>

      <section className="panel j-summary">
        <h2>SCOREBOARD <small>everything Sentinel did in this session, measured live</small></h2>
        <div className="j-tiles">
          <div><b>{sum.auto_healed ?? 0}</b><span>incidents healed automatically</span></div>
          <div><b>{avgMttr}{avgMttr !== '-' && 's'}</b><span>average time to recover</span></div>
          <div><b>{sum.predicted ?? 0}</b><span>failures predicted early</span></div>
          <div><b>{sum.correlated ?? 0}</b><span>alerts merged (noise cut)</span></div>
          <div><b>{cost?.ai?.calls ?? 0}</b><span>AI diagnoses made</span></div>
          <div><b>{sum.kb_skips ?? 0}</b><span>AI calls saved by learning</span></div>
          <div><b>{selfCheck}</b><span>AI self-check pass rate</span></div>
          <div><b>{fixRate}</b><span>fixes verified as working</span></div>
          <div><b>${cost?.ai?.estimated_spend_usd ?? 0}</b><span>AI cost so far</span></div>
        </div>
        <div className="j-foot">
          <a className="btn" href="/api/report.md" download>⬇ Full operations report</a>
          <span className="muted">Safety: allow-listed actions only · confidence ≥ 80% to act alone · risky actions need a human · every step logged.</span>
        </div>
      </section>
      {toast && <div className="toast">{toast}</div>}
    </div>
  )
}
