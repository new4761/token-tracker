import { execFile } from 'node:child_process'
import { accessSync, constants } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const runFile = promisify(execFile)
const dataScript = fileURLToPath(new URL('./data.py', import.meta.url))
const daysAllowed = [1, 7, 30]
const sortAllowed = ['updated', 'input', 'output']

function pythonCommand() {
  if (process.env.TOKEN_TRACKER_PYTHON) return process.env.TOKEN_TRACKER_PYTHON
  if (process.platform === 'win32') return 'python'
  if (process.platform === 'darwin') {
    for (const path of ['/opt/homebrew/bin/python3', '/usr/local/bin/python3']) {
      try {
        accessSync(path, constants.X_OK)
        return path
      } catch {
        // Continue to the next common desktop installation path.
      }
    }
  }
  return 'python3'
}

async function runData(args, signal) {
  try {
    const { stdout } = await runFile(pythonCommand(), ['-B', dataScript, ...args], {
      signal, timeout: 110_000, maxBuffer: 256 * 1024, windowsHide: true,
    })
    return JSON.parse(stdout)
  } catch (error) {
    if (error.code === 'ENOENT' || error.code === 3) {
      return { error: 'Install Python 3.9 or newer on the Orca host and try again.' }
    }
    if (error.killed || error.code === 'ABORT_ERR') {
      return { error: args[0] === 'trace' ? 'Reading the Codex trace timed out.' : 'Reading local sessions timed out.' }
    }
    if (error.code === 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER') {
      return { error: 'The local reader returned more data than Orca can display.' }
    }
    if (error instanceof SyntaxError) return { error: 'The Python reader returned invalid JSON.' }
    return { error: 'The Python reader exited before it could return data.' }
  }
}

export default function activate(orca) {
  orca.panels.handle('usage.summary', (input, { signal }) => {
    if (!daysAllowed.includes(input?.days) || !sortAllowed.includes(input?.sort)) {
      return { error: 'Choose a valid time range and sort order.' }
    }
    return runData(['summary', String(input.days), input.sort], signal)
  })

  orca.panels.handle('usage.trace', (input, { signal }) => {
    if (![input?.key, input?.sessionRef].every(value => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value))) {
      return { error: 'Choose a Codex session from the list.' }
    }
    return runData(['trace', input.key, input.sessionRef], signal)
  })

  orca.panels.handle('usage.openWeb', (_, { signal }) => runData(['open-web'], signal))
}
