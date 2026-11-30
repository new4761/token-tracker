import { defineCheck } from 'orca/testing'
import type { Summary } from './protocol'

const sample: Summary = {
  input: 1_984_500_000, output: 8_240_000, cached: 1_895_000_000, count: 128, unreadable: 0,
  sessions: [
    { key: 'a'.repeat(64), agent: 'codex', sessionRef: 'e'.repeat(64), title: 'Review deployment readback', project: 'release-dashboard',
      updated: Date.now() - 60_000, input: 62_100_000, output: 254_000 },
    { key: 'b'.repeat(64), agent: 'codex', sessionRef: 'f'.repeat(64), title: 'release-dashboard', project: 'release-dashboard',
      updated: Date.now() - 360_000, input: 18_520_000, output: 84_200 },
    { key: 'c'.repeat(64), agent: 'claude', sessionRef: null, title: 'Review release notes', project: 'release-dashboard',
      updated: Date.now() - 720_000, input: 6_480_000, output: 2_480 },
    { key: 'd'.repeat(64), agent: 'codex', sessionRef: 'd'.repeat(64), title: 'ตรวจสอบการนับโทเคนและชื่อเซสชันของแดชบอร์ด', project: 'local-dashboard-prototype-and-rendering',
      updated: Date.now() - 1_560_000, input: 9_180_000, output: 102_600 },
  ],
}

export default defineCheck({
  overview: { requests: { 'usage.summary': { data: sample } } },
  empty: { requests: { 'usage.summary': { data: { ...sample, input: 0, output: 0, cached: 0, count: 0, sessions: [] } } } },
  error: { requests: { 'usage.summary': { error: 'Could not read the local session logs.' } } },
})
