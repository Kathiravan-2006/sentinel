// Live dependency graph: frontend -> orders -> payments. Root cause pulses red, victims amber.
const POS = { frontend: [80, 110], orders: [260, 110], payments: [440, 110] }

export default function DependencyMap({ graph }) {
  const nodes = graph?.nodes || []
  const edges = graph?.edges || []
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]))
  return (
    <div className="panel">
      <h2>DEPENDENCY MAP <small>live · arrows show who calls whom</small></h2>
      <p className="hint">When one service breaks, the services that call it fail too. Sentinel finds the real cause (red) and fixes only that one.</p>
      <svg viewBox="0 0 520 220" className="depmap" role="img" aria-label="Service dependency map">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M0,0 L10,5 L0,10 z" fill="#3df2ff" />
          </marker>
          <marker id="arrowbad" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M0,0 L10,5 L0,10 z" fill="#ff4d6d" />
          </marker>
        </defs>
        {edges.map((e) => {
          const [x1, y1] = POS[e.from], [x2, y2] = POS[e.to]
          return (
            <line key={e.from + e.to} x1={x1 + 52} y1={y1} x2={x2 - 54} y2={y2}
              className={`edge ${e.broken ? 'broken' : ''}`} markerEnd={`url(#${e.broken ? 'arrowbad' : 'arrow'})`} />
          )
        })}
        {Object.entries(POS).map(([id, [x, y]]) => {
          const n = byId[id] || {}
          const cls = n.role === 'root' ? 'root' : n.role === 'victim' ? 'victim' : !n.up ? 'root' : n.healthy ? 'ok' : 'victim'
          return (
            <g key={id} className={`node ${cls}`} transform={`translate(${x},${y})`}>
              {n.role === 'root' && <circle r="62" className="halo" />}
              <circle r="50" />
              <text y="-6" className="n-name">{id.toUpperCase()}</text>
              <text y="12" className="n-sub">{n.version || '?'} · ×{n.replicas || 1}</text>
              <text y="78" className="n-role">
                {n.role === 'root' ? '⦿ ROOT CAUSE' : n.role === 'victim' ? '↯ VICTIM' : n.healthy ? '✓ OK' : '…'}
              </text>
            </g>
          )
        })}
      </svg>
      <div className="legend-row">
        <span><i className="sw ok" /> healthy</span>
        <span><i className="sw root" /> root cause (healed)</span>
        <span><i className="sw victim" /> victim (not touched)</span>
      </div>
    </div>
  )
}
