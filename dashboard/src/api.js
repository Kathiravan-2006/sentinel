// Small helpers for talking to the Sentinel backend (same origin, /api/...)
import { useEffect, useRef, useState } from 'react'

export async function get(path) {
  const r = await fetch(path)
  if (!r.ok) throw new Error(`${path} -> ${r.status}`)
  return r.json()
}

export async function post(path, body) {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  })
  return r.json().catch(() => ({}))
}

// Poll an endpoint every `ms` milliseconds. Keeps the last good value if the backend blips.
export function usePoll(path, ms, initial = null) {
  const [data, setData] = useState(initial)
  const [online, setOnline] = useState(true)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    let timer
    const tick = async () => {
      try {
        const d = await get(path)
        if (alive.current) { setData(d); setOnline(true) }
      } catch {
        if (alive.current) setOnline(false)
      }
      if (alive.current) timer = setTimeout(tick, ms)
    }
    tick()
    return () => { alive.current = false; clearTimeout(timer) }
  }, [path, ms])
  return [data, online]
}

export const SERVICE_COLORS = { frontend: '#0fa8bb', orders: '#c97d16', payments: '#a76df0' }
export const SERVICES = ['frontend', 'orders', 'payments']

export const fmtTime = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString([], { hour12: false }) : '-')
export const label = (s) => (s || '').replaceAll('_', ' ')
