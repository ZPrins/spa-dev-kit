/** One waiting landing: a line of the queue. */
export type Entry = {
  pid: number
  branch: string
  sha: string
  fullSha: string
  /** --solo, --dry-run, a revert: never stacked with anything. */
  alone: boolean
  /** Its land.sh is still running: the lock on its `.alive` file is held. */
  alive: boolean
  since: number
  result: string | null
  resultDetail: string | null
  /** From land.sh's attempt record while a train runs; null when no train is running. */
  inTrain: boolean | null
  suspect: boolean | null
}
export type Gate = {
  name: string
  state: 'pass' | 'fail' | 'run' | 'wait' | 'stopped'
  secs: number | null
  /** Median of this gate's last five measured times on this host. */
  typical: number | null
  startedAt: number | null
}
export type Attempt = {
  attempt: number
  kind: string | null
  outcome: string | null
  riders: string[]
  landed: string[]
  refused: string[]
}
export type Train = {
  lead: number
  attempt: number
  running: boolean
  /** full, halving, blame, solo, revert, dry-run, approved. */
  kind: string | null
  startedAt: number
  endedAt: number | null
  outcome: string | null
  /** The one branch a blame run carries alone, and why it was picked. */
  blameRun: string | null
  blameWhy: string | null
  revertsOk: boolean
  gates: Gate[]
  attempts: Attempt[]
}
export type PreQueue = { pid: number; branch: string; since: number; stage: string }
export type Refusal = {
  branch: string
  sha: string
  outcome: string
  at: number
  gates: string[]
  tests: string[]
  moreTests: number
  log: string | null
  next: string
  culprit: string
  status: string
}
export type Landing = {
  label: string
  branch: string
  sha: string
  outcome: string
  endedAt: number | null
  queuedAt: number | null
  trains: number | null
  tries: number
}
export type MainCommit = { sha: string; at: number; subject: string; outcome: 'pass' | 'fail' | 'running' | 'none'; push: number }
export type MainCi = { state: 'pass' | 'fail' | 'running' | 'none' | 'unknown'; sha: string | null; commits: MainCommit[] }
/** The machine. Linux reports all of it; Windows all but `load`. A figure a machine does not report is null. */
export type Host = {
  /** The share of the processors that is busy, 0 to 1. */
  cpu?: number | null
  /** The load average over 1, 5 and 15 minutes. Null on Windows, which keeps none. */
  load?: number[] | null
  cores: number
  memTotalMb: number
  memAvailMb: number
  /** How full the disk the repository is on is, and megabytes a second over every disk since the last look. */
  disk?: { totalGb: number; freeGb: number; readMbps: number | null; writeMbps: number | null } | null
  /** Megabytes a second on the busiest interface since the last look. */
  net?: { downMbps: number | null; upMbps: number | null } | null
  /**
   * Who is using the machine: the containers by group, and HOST (last in `order`) for what no container
   * accounts for. Processors, gigabytes, and megabytes a second. Null without Docker, with no container
   * running, or before the first background reading has arrived.
   */
  groups?: { order: string[]; cpu: Record<string, number>; mem: Record<string, number>; disk: Record<string, number>; net: Record<string, number> } | null
}

/** What the keep-warm plugin's sessions are doing, summed. Times are seconds since the epoch. */
export type KeepWarm = {
  /** Open sessions: each rewrote its status within eleven minutes. */
  sessions: number
  /** How many of them needed a ping in the last hour. */
  pinged: number
  sent: number
  replied: number
  lastAt: number | null
  /** When the next ping is due if the session nearest its limit stays idle. */
  nextAt: number | null
}

/** What bin/snapshot.py prints. */
export type Snapshot = {
  now: number
  installed: boolean
  why?: string
  repo?: string
  queue?: string
  /** The branch changes land on (`main_branch`). */
  branch?: string
  halving?: number
  limit?: number
  entries?: Entry[]
  train?: Train | null
  prequeue?: PreQueue[]
  needsFixing?: Refusal[]
  landings?: Landing[]
  /** null when the repository has no hosted CI to ask ("land_main_ci": false). */
  mainCi?: MainCi | null
  host?: Host
  /** Null when the keep-warm plugin is not in use. */
  keepWarm?: KeepWarm | null
  error?: string
}

declare module 'claude-code' {
  interface PluginState {
    'land-train-panel': { snap: Shaped<Snapshot | null>; frame: number }
  }
}
