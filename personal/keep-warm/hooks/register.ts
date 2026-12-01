import type { EngineInterface, Register } from 'claude-code'

// Keep-warm: an idle session keeps its own prompt cache alive.
//
// The cache of a conversation lapses about an hour after its last request. The next message after
// that pays for the whole conversation again, at the full price and slowly. So when this session's
// main thread has sent nothing for IDLE_MS, it sends one small request over its own conversation
// (`$.model.fork`): reading the cached prefix renews it. The fork has no tools, adds nothing to the
// transcript and starts no turn.
//
// IT COSTS TOKENS. Every ping reads the whole conversation at the cache-read price, for as long as
// the session sits open and idle. Three limits keep that bounded:
//   - a session that has not made a request yet is never pinged (there is nothing to keep);
//   - a ping that found the cache already cold stops the pings: the cache does not last long enough
//     here for keeping it to pay (a five-minute cache, a changed model), so each further ping would
//     buy the whole conversation again;
//   - after MAX_PINGS pings in a row with no request from the person, it stops.
// The next request from the person starts it again in every case.

const IDLE_MS = 50 * 60 * 1000      // ping once this long has passed without a request
const CHECK_MS = 5 * 60 * 1000      // how often the idle time is looked at
const MAX_PINGS = 12                // about ten hours of idling, then stop

const PROMPT = 'Cache keep-alive from the keep-warm plugin. You have no tools here; answer with the single word "ok" straight away, without thinking it over.'

type Ping = { at: number; ok: boolean; read: number; written: number; reason?: string }

let lastRequestAt = 0               // the main thread's last request, or the last ping
let pingsInARow = 0
let stopped = ''                    // why the pings stopped, until the next request
let started = false
const pings: Ping[] = []

async function check($: EngineInterface) {
  const now = await $.clock.now()
  if (stopped || now - lastRequestAt < IDLE_MS) return
  lastRequestAt = now
  const r = await $.model.fork({ prompt: PROMPT })
  if (!r.isAnswered && r.reason === 'nothing-to-fork') return     // no request was made: not a ping
  const read = r.usage?.cache_read_input_tokens ?? 0
  const written = r.usage?.cache_creation_input_tokens ?? 0
  pings.push({ at: now, ok: r.isAnswered, read, written, reason: r.isAnswered ? undefined : r.reason })
  if (pings.length > 50) pings.shift()
  pingsInARow += 1
  $.ui.log(r.isAnswered ? `keep-warm: cache read ${read}, written ${written}` : `keep-warm: the ping failed (${r.reason})`, { to: 'debug' })
  if (r.isAnswered && written > read) {
    stopped = 'the cache was already cold when the last ping arrived, so pings here would buy the conversation again each time'
  } else if (pingsInARow >= MAX_PINGS) {
    stopped = `${MAX_PINGS} pings in a row went out with no request from you`
  }
}

const clock = (ms: number) => {
  const d = new Date(ms)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'keep-warm', description: "Show this session's cache keep-alive pings" })
    // A (re)load starts the idle clock: a session already idle is pinged IDLE_MS from now, not never.
    lastRequestAt = await $.clock.now()
    if (!started) {
      started = true
      $.clock.every(CHECK_MS, () => { void check($).catch(() => {}) })
    }
    return next(e)
  })

  // `turn.step` streams, so its hook is a generator. Only the main thread's requests count: a
  // subagent's request does not touch the main conversation's cache entry.
  on('turn.step', async function* ($, e, next) {
    if (e.agentId === undefined) {
      lastRequestAt = await $.clock.now()
      pingsInARow = 0
      stopped = ''
    }
    return yield* next(e)
  })

  on('command.run', { command: 'keep-warm' }, async $ => {
    const now = await $.clock.now()
    const idleMin = Math.round((now - lastRequestAt) / 60000)
    const ok = pings.filter(p => p.ok).length
    const last = pings[pings.length - 1]
    const lines = [
      `Keep-warm pings this session after ${IDLE_MS / 60000} minutes without a request, checked every ${CHECK_MS / 60000} minutes.`,
      `Last request or ping: ${idleMin} minute${idleMin === 1 ? '' : 's'} ago.`,
      pings.length === 0
        ? 'No ping has been needed yet.'
        : `${pings.length} ping${pings.length === 1 ? '' : 's'} sent, ${ok} answered. Last at ${clock(last!.at)}: ${last!.ok ? `read ${last!.read} cached tokens, wrote ${last!.written}` : `failed (${last!.reason})`}.`,
      stopped ? `Stopped until your next request: ${stopped}.` : `Next ping in about ${Math.max(0, Math.round((IDLE_MS - (now - lastRequestAt)) / 60000))} minutes if the session stays idle.`,
    ]
    return { text: lines.join('\n') }
  })
}
