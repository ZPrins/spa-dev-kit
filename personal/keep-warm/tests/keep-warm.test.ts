import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'

const MIN = 60 * 1000

// Stands for the engine: every fork is counted and answered with the usage given.
function engine(on: On, usage: { read: number; written: number } | 'nothing-to-fork' = { read: 90000, written: 0 }) {
  const forks: string[] = []
  on('command.register', () => ({ value: { command: 'keep-warm' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('model.fork', (_, e) => {
    forks.push(e.prompt)
    if (usage === 'nothing-to-fork') return { value: { isAnswered: false, reason: 'nothing-to-fork' } }
    return { value: { isAnswered: true, text: 'ok', usage: { input_tokens: 10, output_tokens: 1, cache_read_input_tokens: usage.read, cache_creation_input_tokens: usage.written } } }
  })
  const clock = mock.clock(on, { now: 1_800_000_000_000 })
  return { forks, clock }
}

const start = ($: Engine) => $.session.start({ cwd: '/work', surface: 'terminal', isInteractive: true })
// What /keep-warm answers, as text. The test names only the fields the mod reads.
const report = async ($: Engine) =>
  JSON.stringify(await $.command.run({ command: 'keep-warm', args: '' } as Parameters<Engine['command']['run']>[0]))

test('an idle session is pinged once fifty minutes have passed, and not before', async ($, on) => {
  const { forks, clock } = engine(on)
  await start($)
  await clock.advance(45 * MIN)
  expect(forks.length).toBe(0)
  await clock.advance(5 * MIN)
  expect(forks.length).toBe(1)
  expect(forks[0]).toContain('keep-alive')
  await clock.advance(45 * MIN)
  expect(forks.length).toBe(1)          // the ping itself restarted the fifty minutes
  await clock.advance(5 * MIN)
  expect(forks.length).toBe(2)
})

test('a ping that found the cache cold stops the pings', async ($, on) => {
  const { forks, clock } = engine(on, { read: 0, written: 90000 })
  await start($)
  await clock.advance(50 * MIN)
  expect(forks.length).toBe(1)
  await clock.advance(200 * MIN)
  expect(forks.length).toBe(1)
  expect(await report($)).toContain('already cold')
})

test('it stops after twelve pings in a row with no request', async ($, on) => {
  const { forks, clock } = engine(on)
  await start($)
  await clock.advance(20 * 50 * MIN)
  expect(forks.length).toBe(12)
  expect(await report($)).toContain('12 pings in a row')
})

test('a session with nothing to fork yet counts no ping', async ($, on) => {
  const { clock } = engine(on, 'nothing-to-fork')
  await start($)
  await clock.advance(120 * MIN)
  expect(await report($)).toContain('No ping has been needed yet')
})

test('a request from the person starts the fifty minutes again and lifts a stop', async ($, on) => {
  const { forks, clock } = engine(on, { read: 0, written: 90000 })
  on('turn.step', async function* (_, e) {
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [] } as never
  })
  const request = async () => {
    for await (const _chunk of $.turn.step({ turnId: 't1', index: 0, model: 'test', messageCount: 1 })) { /* drain */ }
  }
  await start($)
  await clock.advance(40 * MIN)
  await request()
  await clock.advance(45 * MIN)
  expect(forks.length).toBe(0)          // 85 minutes after the start, but only 45 after the request
  await clock.advance(5 * MIN)
  expect(forks.length).toBe(1)          // cold: the pings stop
  await clock.advance(120 * MIN)
  expect(forks.length).toBe(1)
  await request()
  await clock.advance(50 * MIN)
  expect(forks.length).toBe(2)          // the request lifted the stop
})
