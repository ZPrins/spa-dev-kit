import { expect, mock, test } from 'claude-code/testing'

import type { On } from 'claude-code'

import type { Snapshot } from '../types'

const NOW = 1_800_000_000

const IDLE: Snapshot = {
  now: NOW, installed: true, repo: 'shop', queue: '/tmp/land-queue-1', halving: 0, limit: 6,
  entries: [], train: null, prequeue: [], needsFixing: [], landings: [], mainCi: null,
  host: { cpu: 0.25, load: [1.5, 1, 1], cores: 8, memTotalMb: 16000, memAvailMb: 8000 },
}

const entry = (pid: number, branch: string, inTrain: boolean | null) => ({
  pid, branch, sha: 'abcdef12', fullSha: 'abcdef1234', alone: false, alive: true, since: NOW - 300,
  result: null, resultDetail: null, inTrain, suspect: false,
})

const RUNNING: Snapshot = {
  ...IDLE,
  entries: [entry(11, 'feat/invoices', true), entry(12, 'fix/login', true), entry(13, 'docs/readme', false)],
  train: {
    lead: 11, attempt: 2, running: true, kind: 'full', startedAt: NOW - 90, endedAt: null, outcome: null,
    blameRun: null, blameWhy: null, revertsOk: true,
    gates: [
      { name: 'format', state: 'pass', secs: 12, typical: 10, startedAt: NOW - 88 },
      { name: 'backend', state: 'run', secs: null, typical: 120, startedAt: NOW - 60 },
      { name: 'frontend', state: 'wait', secs: null, typical: 40, startedAt: null },
    ],
    attempts: [],
  },
  mainCi: { state: 'pass', sha: '1234567890', commits: [] },
}

const PANE = {
  plugin: 'land-train-panel', component: 'Pane', requestId: 'landing-train',
  props: { title: 'Landing train', isFocused: false, bodyColumns: 80, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

// Stands for the engine: the snapshot script answers `snapshot`, and every pane the mod opens is counted.
function engine(on: On, snapshot: Snapshot, opens: string[] = []) {
  on('command.register', () => ({ value: { command: 'landing-train' } }))
  on('ui.open', (_, e) => { opens.push(e.id); return { value: { isPlaced: true } } })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.cwd', () => ({ value: '/work/shop' }))
  on('process.run', () => ({ value: { exitCode: 0, stdout: JSON.stringify(snapshot), stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
  // The mod's timers are held: only its first poll runs, and `settle` lets that poll finish.
  const clock = mock.clock(on, { now: NOW * 1000 })
  return { opens, clock }
}

test('an idle repository draws the queue and the landings, and does not open the pane by itself', async ($, on) => {
  const { opens, clock } = engine(on, IDLE)
  await $.session.start({ cwd: '/work/shop', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(opens).toEqual([])
  for (const surface of ['terminal', 'vscode', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Text', text: /Queue/ }))?.text ?? 'NOTHING').toContain('Queue (0)')
    expect((await ui.find({ type: 'Text', text: /Nobody waiting/ }))?.text ?? 'NOTHING').toContain('Nobody waiting')
    expect((await ui.find({ type: 'Text', text: /Last landings/ }))?.text ?? 'NOTHING').toContain('Last landings')
    expect((await ui.find({ type: 'Text', text: /main CI/ }))?.text ?? 'NOTHING').toContain('lands without hosted CI')
    await ui.unmount()
  }
})

test('a running train opens the pane once and shows its riders, its gates and who waits', async ($, on) => {
  const { opens, clock } = engine(on, RUNNING)
  await $.session.start({ cwd: '/work/shop', surface: 'vscode', isInteractive: true })
  await clock.settle()
  expect(opens).toEqual(['landing-train'])
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect((await ui.find({ type: 'Text', text: /Train attempt/ }))?.text ?? 'NOTHING').toContain('Train attempt 2 (full)')
  expect((await ui.find({ type: 'Text', text: /riding ·/ }))?.text ?? 'NOTHING').toContain('2 riding · 3 queued')
  expect((await ui.find({ type: 'Text', text: /backend/ }))?.text ?? 'NOTHING').toContain('backend')
  expect((await ui.find({ type: 'Text', text: /docs\/readme/ }))?.text ?? 'NOTHING').toContain('docs/readme')
  expect((await ui.find({ type: 'Text', text: /main CI/ }))?.text ?? 'NOTHING').toContain('main CI 1234567: green')
  await ui.unmount()
})

test('a refused branch is listed with its failing test and the next step', async ($, on) => {
  const { clock } = engine(on, {
    ...IDLE,
    needsFixing: [{
      branch: 'feat/pricing', sha: 'e42bf769', outcome: 'red', at: NOW - 42, gates: ['backend'],
      tests: ['Shop.Tests.PricingTests.Total_is_price_times_quantity'], moreTests: 2,
      log: '/tmp/land-queue-1/train-11-1.log', next: 'fix the failing tests on the branch and land again',
      culprit: 'yes (red alone)', status: 'not re-queued',
    }],
    landings: [{ label: 'feat/pricing · refused: gates red', branch: 'feat/pricing', sha: 'e42bf769', outcome: 'red', endedAt: NOW - 42, queuedAt: NOW - 400, trains: 2, tries: 1 }],
  })
  await $.session.start({ cwd: '/work/shop', surface: 'vscode', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect((await ui.find({ type: 'Text', text: /Needs fixing/ }))?.text ?? 'NOTHING').toContain('Needs fixing (1)')
  expect((await ui.find({ type: 'Text', text: /red in backend/ }))?.text ?? 'NOTHING').toContain('not re-queued')
  expect((await ui.find({ type: 'Text', text: /Total_is_price/ }))?.text ?? 'NOTHING').toContain('PricingTests')
  expect((await ui.find({ type: 'Text', text: /\+2 more/ }))?.text ?? 'NOTHING').toContain('+2 more')
  expect((await ui.find({ type: 'Text', text: /next:/ }))?.text ?? 'NOTHING').toContain('land again')
  await ui.unmount()
})

test('a red main and a split train are said in words', async ($, on) => {
  const { clock } = engine(on, { ...RUNNING, halving: 4, limit: 2, mainCi: { state: 'fail', sha: 'deadbeef00', commits: [] } })
  await $.session.start({ cwd: '/work/shop', surface: 'terminal', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /main CI is RED/ }))?.text ?? 'NOTHING').toContain('only a revert lands')
  expect((await ui.find({ type: 'Text', text: /Splitting a red train/ }))?.text ?? 'NOTHING').toContain('4 under suspicion, the next train carries 2')
  await ui.unmount()
})

test('a repository with no landing train says so and never opens the pane', async ($, on) => {
  const { opens, clock } = engine(on, { now: NOW, installed: false, why: 'no scripts/landing/land.sh here and no landing queue for this repository' })
  await $.session.start({ cwd: '/work/other', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(opens).toEqual([])
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /No landing train/ }))?.text ?? 'NOTHING').toContain('No landing train in this repository')
  await ui.unmount()
})

test('on Windows the host shows processor use and memory, with no load average', async ($, on) => {
  const { clock } = engine(on, { ...IDLE, host: { cpu: 0.37, load: null, cores: 12, memTotalMb: 32768, memAvailMb: 16384 } })
  await $.session.start({ cwd: 'C:\\work\\shop', surface: 'vscode', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect((await ui.find({ type: 'Text', text: /CPU/ }))?.text ?? 'NOTHING').toContain('37% of 12 cores')
  expect((await ui.find({ type: 'Text', text: /CPU/ }))?.text ?? 'NOTHING').not.toContain('load')
  expect((await ui.find({ type: 'Text', text: /RAM/ }))?.text ?? 'NOTHING').toContain('16 of 32 GB')
  await ui.unmount()
})

test('on Linux the host shows processor use with the load average beside it', async ($, on) => {
  const { clock } = engine(on, IDLE)
  await $.session.start({ cwd: '/work/shop', surface: 'terminal', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /CPU/ }))?.text ?? 'NOTHING').toContain('25% of 8 cores')
  expect((await ui.find({ type: 'Text', text: /CPU/ }))?.text ?? 'NOTHING').toContain('load 1.5')
  await ui.unmount()
})

test('the host shows how full the disk is, its speed, and the network', async ($, on) => {
  const { clock } = engine(on, {
    ...IDLE,
    host: { cpu: 0.5, load: null, cores: 8, memTotalMb: 16384, memAvailMb: 8192,
      disk: { totalGb: 931.5, freeGb: 412.2, readMbps: 0.4, writeMbps: 22.26 }, net: { downMbps: 1.65, upMbps: 0.03 } },
  })
  await $.session.start({ cwd: 'C:\\work\\shop', surface: 'vscode', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  const diskLine = (await ui.find({ type: 'Text', text: /DISK/ }))?.text ?? 'NOTHING'
  expect(diskLine).toContain('519 of 932 GB')
  expect(diskLine).toContain('read 0.4  write 22 MB/s')
  expect((await ui.find({ type: 'Text', text: /NET/ }))?.text ?? 'NOTHING').toContain('↓ 1.6  ↑ 0.0 MB/s')
  await ui.unmount()
})

test('a disk that reports no speed shows how full it is, and a machine with no network figure shows no network line', async ($, on) => {
  const { clock } = engine(on, {
    ...IDLE,
    host: { cpu: 0.5, load: null, cores: 8, memTotalMb: 16384, memAvailMb: 8192,
      disk: { totalGb: 500, freeGb: 100, readMbps: null, writeMbps: null }, net: null },
  })
  await $.session.start({ cwd: 'C:\\work\\shop', surface: 'vscode', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  const diskLine = (await ui.find({ type: 'Text', text: /DISK/ }))?.text ?? 'NOTHING'
  expect(diskLine).toContain('400 of 500 GB')
  expect(diskLine).not.toContain('MB/s')
  expect(await ui.find({ type: 'Text', text: /NET/ })).toBeUndefined()
  await ui.unmount()
})

test('a reader too old to report processor use still draws the host', async ($, on) => {
  const { clock } = engine(on, { ...IDLE, host: { load: null, cores: 4, memTotalMb: 8192, memAvailMb: 4096 } })
  await $.session.start({ cwd: 'C:\\work\\shop', surface: 'vscode', isInteractive: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect((await ui.find({ type: 'Text', text: /CPU/ }))?.text ?? 'NOTHING').toContain('not measured · 4 cores')
  await ui.unmount()
})

test('the data reader is started with whichever Python this machine has', async ($, on) => {
  // python3 is the Windows shortcut that fails; python works. Every other call is answered as usual.
  const started: string[] = []
  on('command.register', () => ({ value: { command: 'landing-train' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.cwd', () => ({ value: 'C:\\work\\shop' }))
  on('process.run', (_, e) => {
    started.push(e.argv.join(' '))
    const ok = e.argv[0] === 'python'
    const isProbe = e.argv.includes('-c')
    return { value: { exitCode: ok ? 0 : 9009, stdout: ok && !isProbe ? JSON.stringify(IDLE) : '', stderr: ok ? '' : 'Python was not found', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  const clock = mock.clock(on, { now: NOW * 1000 })
  await $.session.start({ cwd: 'C:\\work\\shop', surface: 'vscode', isInteractive: true })
  await clock.settle()
  expect(started[0]).toContain('python3 -c')
  expect(started[1]).toContain('python -c')
  expect(started[2]).toMatch(/^python -I .*snapshot\.py --repo C:\\work\\shop$/)
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })
  expect((await ui.find({ type: 'Text', text: /Queue/ }))?.text ?? 'NOTHING').toContain('Queue (0)')
  await ui.unmount()
})
