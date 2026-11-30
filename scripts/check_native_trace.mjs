// Independent smoke check: real worker + Python on temporary synthetic logs,
// then pure TypeScript trace geometry. No Orca renderer or real logs required.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import activate from '../orca-plugin/worker.mjs'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const scratch = mkdtempSync(join(tmpdir(), 'token-tracker-worker-check-'))
const env = { CODEX_SESSIONS: join(scratch, 'codex'), MUSE_SESSIONS: join(scratch, 'muse'),
  CLAUDE_PROJECTS: join(scratch, 'claude'), AGENT_SESSIONS_CACHE: join(scratch, 'cache.json') }
const old = Object.fromEntries(Object.keys(env).map(key => [key, process.env[key]]))
try {
  Object.assign(process.env, env)
  const logs = join(env.CODEX_SESSIONS, '2026', '11', '20')
  mkdirSync(logs, { recursive: true })
  for (const agent of ['lead', 'worker']) {
    copyFileSync(join(root, 'scripts', 'test_fixtures', `example-${agent}.jsonl.example`), join(logs, `rollout-${agent}.jsonl`))
  }
  const handlers = new Map()
  activate({ panels: { handle(name, fn) { handlers.set(name, fn) } } })
  const request = (name, input) => handlers.get(name)(input, { signal: new AbortController().signal })
  const summary = await request('usage.summary', { days: 7, sort: 'updated' })
  assert.equal(summary.data?.sessions.length, 2)
  const { key, sessionRef } = summary.data.sessions[0]
  const real = await request('usage.trace', { key, sessionRef })
  assert.equal(real.data.key, key)
  assert.equal(real.data.sessionRef, sessionRef)
  assert.equal(real.data.spanCount, 14)
  assert.equal(real.data.elapsedMs, 43000)
  assert.equal(real.data.input, 65000)
  assert.equal(real.data.output, 2220)
  assert.equal(real.data.cached, 37500)
  assert.equal(real.data.requestCount, 7)
  assert.equal(existsSync(env.AGENT_SESSIONS_CACHE), false)
  assert.equal(handlers.has('usage.traceExample'), false)
  assert.ok((await request('usage.trace', { sessionRef, key: '../../secret' })).error)
  assert.match((await request('usage.trace', { key, sessionRef: 'f'.repeat(64) })).error, /changed/)
  for (const agent of ['lead', 'worker']) rmSync(join(logs, `rollout-${agent}.jsonl`))
  assert.match((await request('usage.trace', { key, sessionRef })).error, /moved or removed/)
  console.log('PASS: worker and Python trace identity, counts, missing log, no fixture handler or cache write')

  // Only the pure helper is compiled here; the local Orca SDK is the authority
  // for full panel type checks. This shim supplies a module to augment, nothing more.
  const shim = join(scratch, 'orca.d.ts')
  writeFileSync(shim, "declare module 'orca' { interface PluginRequests {} }\n")
  const out = join(scratch, 'compiled')
  execFileSync('tsc', ['--target', 'ES2022', '--module', 'commonjs', '--strict', '--skipLibCheck', '--outDir', out,
    shim, ...['protocol.ts', 'trace-view.ts', 'span-view.ts'].map(name => join(root, 'orca-plugin', name))], { stdio: 'inherit' })
  const require = createRequire(import.meta.url)
  const { inspectSpans, waterfallGeometry } = require(join(out, 'span-view.js'))
  const trace = real.data
  const time = inspectSpans(trace, 'time')
  const tree = inspectSpans(trace, 'tree')
  assert.equal(time.rows.length, 14)
  assert.equal(time.skipped, 0)
  const worker = tree.rows.find(row => row.span.group === 'Subagent 1' && row.span.kind === 'turn')
  assert.equal(worker.parent.group, 'Lead')
  assert.equal(worker.parent.label, 'Turn 1')
  assert.equal(worker.depth, 1)
  assert.ok(time.rows.every((row, i, list) => i === 0 || row.span.offsetMs >= list[i - 1].span.offsetMs))
  assert.deepEqual(waterfallGeometry(trace.spans.find(s => s.label === 'spawn_agent'), 43000), { start: 30, width: 8 })
  assert.deepEqual(waterfallGeometry(worker.span, 43000), { start: 34, width: 55 })
  assert.ok(time.rows.every(row => {
    const geom = waterfallGeometry(row.span, time.elapsed)
    return geom && geom.start >= 0 && geom.width >= 1 && geom.start + geom.width <= 100
  }))
  assert.equal(waterfallGeometry({ offsetMs: 1, durationMs: 100 }, 100), null)
  assert.equal(waterfallGeometry({ offsetMs: -1, durationMs: 1 }, 100), null)
  assert.equal(waterfallGeometry({ offsetMs: 1, durationMs: 1 }, null), null)
  assert.deepEqual(waterfallGeometry({ offsetMs: 999999, durationMs: 1 }, 1000000), { start: 99, width: 1 })
  const invalid = { ...trace, spans: [...trace.spans, { ...trace.spans[0], id: 99, parentId: 99 },
    { ...trace.spans[0], id: 100, parentId: 999 }, trace.spans[0]], spanCount: 17 }
  assert.equal(inspectSpans(invalid).skipped, 3)
  assert.equal(inspectSpans({ ...trace, spans: undefined }).rows.length, 0)
  console.log('PASS: TypeScript span validation, chronological/tree order, parent link, geometry, invalid data and minimum marker')
} finally {
  for (const [key, value] of Object.entries(old)) {
    if (value === undefined) delete process.env[key]
    else process.env[key] = value
  }
  rmSync(scratch, { recursive: true, force: true })
}
