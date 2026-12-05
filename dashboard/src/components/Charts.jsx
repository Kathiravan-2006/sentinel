import { LineChart, Line, XAxis, YAxis, Tooltip, ReferenceLine, ResponsiveContainer, CartesianGrid, Legend } from 'recharts'
import { SERVICE_COLORS, SERVICES } from '../api.js'

function merge(series, key) {
  const rows = {}
  SERVICES.forEach((s) => (series?.[s] || []).forEach((p) => {
    rows[p.time] = rows[p.time] || { time: p.time, ts: p.ts }
    rows[p.time][s] = p.up ? p[key] : null
  }))
  return Object.values(rows).sort((a, b) => a.ts - b.ts).slice(-60)
}

const tipStyle = { background: '#0a1220', border: '1px solid #1d3a55', borderRadius: 8, color: '#eaf6ff', fontSize: 13 }

function Chart({ title, data, limit, unit }) {
  return (
    <div className="chart">
      <div className="chart-title">{title} <small>limit {limit} {unit}</small></div>
      <ResponsiveContainer width="100%" height={190}>
        <LineChart data={data} margin={{ top: 8, right: 16, left: -8, bottom: 0 }}>
          <CartesianGrid stroke="#1a3350" vertical={false} />
          <XAxis dataKey="time" tick={{ fill: '#b4cbe0', fontSize: 12 }} minTickGap={40} stroke="#1d3a55" />
          <YAxis tick={{ fill: '#b4cbe0', fontSize: 12 }} stroke="#1d3a55" />
          <Tooltip contentStyle={tipStyle} formatter={(v, n) => [`${v} ${unit}`, n]} />
          <Legend wrapperStyle={{ fontSize: 13, color: '#eaf6ff' }} iconType="plainline" />
          <ReferenceLine y={limit} stroke="#ff4d6d" strokeDasharray="5 4"
            label={{ value: `limit ${limit}`, fill: '#ff9fb0', fontSize: 12, position: 'insideTopRight' }} />
          {SERVICES.map((s) => (
            <Line key={s} type="monotone" dataKey={s} stroke={SERVICE_COLORS[s]} strokeWidth={2.5}
              dot={false} activeDot={{ r: 4 }} isAnimationActive={false} connectNulls={false} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

export default function Charts({ series }) {
  return (
    <div className="panel">
      <h2>TELEMETRY <small>last 3 minutes · gaps = service down</small></h2>
      <p className="hint">Memory and response time of each service. The red dashed line is the safe limit; a gap means the service was down.</p>
      <div className="charts">
        <Chart title="Memory (MB)" data={merge(series, 'mem')} limit={300} unit="MB" />
        <Chart title="Latency (ms)" data={merge(series, 'lat')} limit={500} unit="ms" />
      </div>
    </div>
  )
}
