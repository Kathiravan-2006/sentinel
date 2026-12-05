import { SERVICE_COLORS, post } from '../api.js'

function Metric({ name, value, unit, bad, tip }) {
  return (
    <div className={`metric ${bad ? 'bad' : ''}`} title={tip}>
      <span>{name}</span><b>{value ?? '-'}<small>{unit}</small></b>
    </div>
  )
}

export default function ServiceCards({ services, notify }) {
  const chaos = async (svc, kind) => notify((await post(`/api/chaos/${svc}/${kind}`)).message)
  return (
    <div className="services">
      {['frontend', 'orders', 'payments'].map((s) => {
        const v = services?.[s] || {}
        const state = !v.up ? 'down' : v.healthy ? 'ok' : 'bad'
        const p = v.prediction
        return (
          <div key={s} className={`svc ${state}`}>
            <div className="svc-head">
              <i className="dot" style={{ background: SERVICE_COLORS[s] }} />
              <h3>{s}</h3>
              <span className={`pill ${state}`}>{state === 'ok' ? '● HEALTHY' : state === 'down' ? '✖ DOWN' : '▲ ANOMALY'}</span>
            </div>
            <div className="svc-sub">
              version <b>{v.version || '?'}</b> · containers <b>{v.replicas || 1}</b> · impact <b>{v.impact}</b>/30
            </div>
            <div className="metrics">
              <Metric name="CPU" tip="Processor use" value={v.cpu} unit="%" bad={v.cpu > 85} />
              <Metric name="MEMORY" tip="Memory used (safe limit 300 MB)" value={v.mem} unit="MB" bad={v.mem > 300} />
              <Metric name="LATENCY" tip="Average response time (limit 500 ms)" value={v.lat} unit="ms" bad={v.lat > 500} />
              <Metric name="REQUESTS/S" tip="Requests per second" value={v.rps} unit="" />
              <Metric name="ERRORS" tip="Requests that failed inside this service" value={v.error_rate != null ? Math.round(v.error_rate * 100) : '-'} unit="%" bad={v.error_rate > 0.2} />
              <Metric name="DEP. FAIL" tip="Calls to the next service that failed" value={v.dep_error_rate != null ? Math.round(v.dep_error_rate * 100) : '-'} unit="%" bad={v.dep_error_rate > 0.2} />
            </div>
            {p && p.alert ? (
              <div className="predict alert">🔮 {p.label} hits {p.limit}{p.unit} in ~{Math.round(p.eta_s)}s</div>
            ) : p && p.slope > 0.5 && p.eta_s ? (
              <div className="predict">📈 {p.label} trend +{p.slope}{p.unit}/s</div>
            ) : (
              <div className="predict calm">📉 No dangerous trend</div>
            )}
            {v.signals?.length > 0 && <div className="signals">{v.signals.map((t, i) => <div key={i}>⚠ {t}</div>)}</div>}
            <div className="chaos-row">
              <button onClick={() => chaos(s, 'memory')}>💧 Leak</button>
              <button onClick={() => chaos(s, 'cpu')}>🔥 CPU</button>
              <button className="danger" onClick={() => chaos(s, 'crash')}>💥 Crash</button>
            </div>
          </div>
        )
      })}
    </div>
  )
}
