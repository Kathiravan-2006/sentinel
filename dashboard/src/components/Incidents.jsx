import { useState } from 'react'
import { post, fmtTime, label } from '../api.js'

const STATUS = {
  investigating: ['🧠', 'Investigating'], awaiting_approval: ['⏸', 'Needs approval'], healing: ['🔧', 'Healing'],
  verifying: ['🔍', 'Verifying'], resolved: ['✅', 'Resolved'], failed: ['🛑', 'Failed'], rejected: ['✋', 'Rejected'],
  watching: ['👁', 'Watching'], closed: ['⚙', 'Closed'], open: ['🚨', 'Open'],
}

export function StatusBadge({ s }) {
  const [icon, text] = STATUS[s] || ['•', s]
  return <span className={`status st-${s}`}>{icon} {text}</span>
}

function Row({ inc, selected, onSelect, ranked }) {
  return (
    <div className={`inc-row ${selected ? 'sel' : ''}`} onClick={() => onSelect(inc.id)}>
      {ranked && <div className="prio" title="Priority score (severity + business impact + blast radius + duration + urgency)">{Math.round(inc.priority)}</div>}
      <div className="inc-main">
        <div><b>#{inc.id}</b> {inc.service} · {label(inc.failure_type)}
          {inc.kind === 'predicted' && <span className="tag pred">🔮 PREDICTED</span>}
          {inc.victims?.length > 0 && <span className="tag corr">🔗 +{inc.victims.length} correlated</span>}
        </div>
        <div className="muted">{fmtTime(inc.started_at)} · {inc.severity} · {(inc.diagnosis || {}).source || 'analysing...'}</div>
      </div>
      <StatusBadge s={inc.status} />
    </div>
  )
}

export default function Incidents({ data, selectedId, onSelect }) {
  const [tab, setTab] = useState('active')
  const ranked = data?.ranked || []
  const history = data?.history || []
  const list = tab === 'active' ? ranked : history
  return (
    <div className="panel">
      <h2>INCIDENTS <small>ranked by priority</small></h2>
      <p className="hint">Every problem Sentinel found, most urgent first. The circle is the priority score (0-100). Click a row to see its full story.</p>
      <div className="tabs">
        <button className={tab === 'active' ? 'on' : ''} onClick={() => setTab('active')}>Active ({ranked.length})</button>
        <button className={tab === 'history' ? 'on' : ''} onClick={() => setTab('history')}>History ({history.length})</button>
      </div>
      <div className="inc-list">
        {list.map((i) => <Row key={i.id} inc={i} ranked={tab === 'active'} selected={i.id === selectedId} onSelect={onSelect} />)}
        {!list.length && <div className="muted pad">{tab === 'active' ? 'No active incidents. All quiet, Sir.' : 'No history yet.'}</div>}
      </div>
    </div>
  )
}

export function IncidentDetail({ inc, notify }) {
  if (!inc) return (
    <div className="panel detail"><h2>INCIDENT DETAIL</h2><p className="hint">Why it broke, what Sentinel did, and proof that the fix worked.</p><div className="muted pad">Select an incident to see the AI diagnosis, timeline and report.</div></div>
  )
  const d = inc.diagnosis || {}
  const ev = d.evaluation || {}
  const act = async (what) => notify((await post(`/api/incidents/${inc.id}/${what}`)).message)
  const printPdf = () => { document.body.classList.add('print-incident'); window.print(); setTimeout(() => document.body.classList.remove('print-incident'), 500) }
  const mttr = inc.mttr_s || (inc.resolved_at ? Math.round(inc.resolved_at - inc.started_at) : null)
  return (
    <div className="panel detail printable">
      <h2>INCIDENT #{inc.id} <small>{inc.service} · {label(inc.failure_type)}</small></h2>
      <p className="hint">Why it broke (root cause), what Sentinel did (actions), and proof that the fix worked (verified + timeline).</p>
      <div className="detail-top">
        <StatusBadge s={inc.status} />
        <span className="chip">Priority {Math.round(inc.priority || 0)}/100</span>
        <span className="chip">Severity {inc.severity}</span>
        {inc.kind === 'predicted' && <span className="chip pred">🔮 Predicted before failure</span>}
        {mttr && <span className="chip ok">Recovered in {mttr}s</span>}
      </div>
      {inc.victims?.length > 0 && (
        <div className="corr-box">🔗 <b>Correlated:</b> root <b>{inc.service}</b>, victims <b>{inc.victims.join(', ')}</b>. Only the root is healed.</div>
      )}
      {inc.kb && (
        <div className={`kb-box ${inc.kb.confident ? 'hit' : ''}`}>📚 <b>Knowledge base:</b> {inc.kb.text}{inc.kb.confident ? ' → AI call skipped' : ''}</div>
      )}
      {inc.status === 'awaiting_approval' && (
        <div className="approve-box">
          <div>⏸ Sentinel wants to run <b>{d.recommended_action}</b> on <b>{inc.service}</b>
            {inc.rollback_to && d.recommended_action === 'rollback' ? ` (back to ${inc.rollback_to})` : ''}. Approve?</div>
          <button className="ok" onClick={() => act('approve')}>✔ Approve</button>
          <button className="danger" onClick={() => act('reject')}>✖ Reject</button>
        </div>
      )}
      {inc.status === 'failed' && (
        <div className="approve-box"><div>🛑 Automatic fixes failed.</div><button className="ok" onClick={() => act('approve')}>↻ Retry fix</button></div>
      )}
      <div className="grid2">
        <div>
          <h4>🧠 Root cause <small>{d.source || 'analysing...'}</small></h4>
          <p className="cause">{d.root_cause || 'Investigator is working...'}</p>
          {d.jarvis_line && <p className="jarvis">“{d.jarvis_line}”</p>}
          <div className="kv"><span>Recommended</span><b>{d.recommended_action || '-'}</b></div>
          <div className="kv"><span>Why</span><span>{d.action_reason || '-'}</span></div>
          <div className="kv"><span>Fallback</span><span>{d.alternative_action || '-'}</span></div>
          <div className="kv"><span>Confidence</span>
            <span className="conf"><i style={{ width: `${d.confidence || 0}%` }} /><em>{d.confidence ?? '-'}%</em></span></div>
        </div>
        <div>
          <h4>🧪 AI evaluation</h4>
          <div className="kv"><span>Evidence grounded</span><b>{ev.evidence_grounded ?? '-'}</b></div>
          <div className="kv"><span>Agrees with rules</span><b>{String(ev.agrees_with_rules ?? '-')}</b></div>
          <div className="kv"><span>Root inside incident</span><b>{String(ev.root_in_incident ?? '-')}</b></div>
          <div className="kv"><span>Self-check</span><b className={ev.passed ? 'good' : 'warn'}>{ev.passed === undefined ? '-' : ev.passed ? 'PASSED' : 'FAILED'}</b></div>
          {(d.guardrail_notes || []).map((n, i) => <div key={i} className="guard">🛡 {n}</div>)}
          <h4>Evidence</h4>
          <ul className="evidence">{(d.evidence || []).map((e, i) => <li key={i}><code>{String(e)}</code></li>)}</ul>
        </div>
      </div>
      <h4>🔧 Actions</h4>
      <table className="tbl">
        <thead><tr><th>Time</th><th>Action</th><th>Target</th><th>Command</th><th>Verified</th></tr></thead>
        <tbody>
          {(inc.actions || []).map((a, i) => (
            <tr key={i}><td>{fmtTime(a.ts)}</td><td>{a.action}</td><td>{a.target}</td>
              <td>{a.success ? '✔ ok' : '✖ failed'}</td><td>{a.verified === 1 ? '✅ yes' : a.verified === 0 ? '❌ no' : '…'}</td></tr>
          ))}
          {!inc.actions?.length && <tr><td colSpan="5" className="muted">No actions yet</td></tr>}
        </tbody>
      </table>
      <h4>🕒 Timeline</h4>
      <div className="timeline">
        {(inc.timeline || []).map((t, i) => (
          <div key={i} className={`tl ag-${t.agent}`}><span className="t">{fmtTime(t.ts)}</span><span className="who">{t.agent}</span><span>{t.event}</span></div>
        ))}
      </div>
      <div className="report-row noprint">
        <a className="btn" href={`/api/incidents/${inc.id}/report.md`} download>⬇ Report (Markdown)</a>
        <button onClick={printPdf}>🖨 Save as PDF</button>
      </div>
    </div>
  )
}
