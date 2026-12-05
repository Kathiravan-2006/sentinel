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

const tipStyle = { background: '#0a1220', border: '1px solid #1d3a55', borderRadius: 8, color: '#cfe8ff', fontSize: 12 }

function Chart({ title, data, limit, unit }) {
  return (
    <div className="chart">
      <div className="chart-title">{title} <small>limit {limit} {unit}</small></div>
      <ResponsiveContainer width="100%" height={190}>
        <LineChart data={data} margin={{ top: 8, right: 16, left: -8, bottom: 0 }}>
          <CartesianGrid stroke="#13263a" vertical={false} />
          <XAxis dataKey="time" tick={{ fill: '#6f93b3', fontSize: 10 }} minTickGap={40} stroke="#1d3a55" />
          <YAxis tick={{ fill: '#6f93b3', fontSize: 10 }} stroke="#1d3a55" />
          <Tooltip contentStyle={tipStyle} formatter={(v, n) => [`${v} ${unit}`, n]} />
          <Legend wrapperStyle={{ fontSize: 12, color: '#cfe8ff' }} iconType="plainline" />
          <ReferenceLine y={limit} stroke="#ff4d6d" strokeDasharray="5 4"
            label={{ value: `limit ${limit}`, fill: '#ff8fa3', fontSize: 10, position: 'insideTopRight' }} />
          {SERVICES.map((s) => (
            <Line key={s} type="monotone" dataKey={s} stroke={SERVICE_COLORS[s]} strokeWidth={2}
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
      <div className="charts">
        <Chart title="Memory (MB)" data={merge(series, 'mem')} limit={300} unit="MB" />
        <Chart title="Latency (ms)" data={merge(series, 'lat')} limit={500} unit="ms" />
      </div>
    </div>
  )
}
