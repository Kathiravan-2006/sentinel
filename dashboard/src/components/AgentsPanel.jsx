const ICON = { watcher: '👁', investigator: '🧠', healer: '🔧', verifier: '✅', human: '👤', system: '⚙' }

export default function AgentsPanel({ data }) {
  const agents = data?.agents || {}
  const feed = data?.feed || []
  return (
    <div className="panel">
      <h2>AGENT SQUAD <small>4 specialised agents · live</small></h2>
      <p className="hint">Four AI agents work as a team. The busy one glows. The feed below lists every step they take, newest first.</p>
      <div className="agents">
        {['watcher', 'investigator', 'healer', 'verifier'].map((k) => {
          const a = agents[k] || {}
          return (
            <div key={k} className={`agent ${a.state || 'idle'}`}>
              <div className="agent-icon">{ICON[k]}</div>
              <div className="agent-body">
                <div className="agent-name">{a.name || k} <span className="agent-state">{(a.state || 'idle').toUpperCase()}</span></div>
                <div className="agent-task">{a.task}</div>
                <div className="agent-role">{a.role}</div>
              </div>
            </div>
          )
        })}
      </div>
      <div className="feed">
        {feed.slice(0, 14).map((f, i) => (
          <div key={i} className={`feed-row ag-${f.agent}`}>
            <span className="t">{f.time}</span>
            <span className="who">{ICON[f.agent] || '•'} {f.agent}</span>
            <span className="txt">{f.incident ? <b>#{f.incident} </b> : null}{f.text}</span>
          </div>
        ))}
        {!feed.length && <div className="muted">Agents are standing by.</div>}
      </div>
    </div>
  )
}
