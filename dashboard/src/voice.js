// JARVIS voice: browser speech synthesis (talk) and speech recognition (listen).
let enabled = localStorage.getItem('sentinel-voice') !== 'off'

export const voice = {
  get enabled() { return enabled },
  set(on) { enabled = on; localStorage.setItem('sentinel-voice', on ? 'on' : 'off'); if (!on) speechSynthesis.cancel() },
  say(text) {
    if (!enabled || !text || !('speechSynthesis' in window)) return
    const u = new SpeechSynthesisUtterance(text.replace(/[#*_`]/g, ''))
    const voices = speechSynthesis.getVoices()
    u.voice = voices.find(v => /en-GB/.test(v.lang) && /male|daniel|george|ryan/i.test(v.name))
      || voices.find(v => /en-GB/.test(v.lang)) || voices.find(v => /^en/.test(v.lang)) || null
    u.rate = 1.02; u.pitch = 0.9
    speechSynthesis.speak(u)
  },
}

export function listen(onText, onEnd) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition
  if (!SR) { alertless('Voice input needs Chrome or Edge'); onEnd?.(); return null }
  const r = new SR()
  r.lang = 'en-US'; r.interimResults = false
  r.onresult = (e) => onText(e.results[0][0].transcript)
  r.onend = () => onEnd?.()
  r.onerror = () => onEnd?.()
  r.start()
  return r
}

function alertless(msg) { console.warn(msg) }
