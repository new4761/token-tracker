# Agent Token Tracker

See how much context your coding agents use and where it goes. Agent Token Tracker reads the session logs that Codex, Muse, and Claude Code already write and displays them in a local browser dashboard.

- Sort runs by input tokens, output tokens, or last update. Review context size, cache use, compactions, and related subagent sessions.
- Open a Codex run to see its span trace and which tool calls and file reads contributed to repeated input.
- Inspect Codex and Muse runs from the terminal with the included reporting script.

## Interactive examples

From the repository folder, run the command below and keep the terminal open. Both examples use bundled synthetic logs.

```sh
python3 -B scripts/agent-sessions.py --example
```

- [Open the dashboard example](http://127.0.0.1:8765/example/dashboard) to compare input and output totals, search sessions, and expand the lead run to see its subagent.
- [Open the trace example](http://127.0.0.1:8765/example) to follow the same run in the flame graph and compare per-request tokens in **Span list**. The command opens this page by default.

### Dashboard example

![Agent Token Tracker dashboard with separate input and output totals and grouped runs](docs/screenshots/token-tracker-example.png)

### Trace example

![Trace example flame graph showing the lead and subagent, with separate run input and output totals](docs/screenshots/token-tracker-trace.png)

## Install and run

You need Python 3.9 or later and a modern browser for the dashboard. The tracker uses Python's standard library and runs from a terminal. Orca is optional. The source checkout is the installation.

1. On GitHub, choose **Code → Download ZIP** and extract it. For a Git checkout, run `git clone https://github.com/new4761/token-tracker.git`.
2. Open a terminal in the extracted folder or clone.
3. Start the tracker.

   ```sh
   python3 -B scripts/agent-sessions.py
   ```

The dashboard opens at `http://127.0.0.1:8765/`. The first scan can take a minute or longer for large log directories. Press **Ctrl+C** in the terminal to stop the server. It also stops after two hours without a request.

To start without opening a browser, use `--no-open`. If another app uses port 8765, use `--port 8766` and open `http://127.0.0.1:8766/`. Use `--days N` to set the initial scan window.

## Optional Orca launcher

In Orca, open the run-command dropdown next to the terminal and choose **+ Command**. Name it **Token Tracker** and enter the command below with the absolute path to your checkout.

```sh
python3 -B "/path/to/token-tracker/scripts/agent-sessions.py"
```

The Run Command opens the same local dashboard you can launch from any terminal.

## Ask an AI to install it

Send your AI assistant the [copy-paste install prompt](INSTALL-FOR-AI.md), which includes the repository URL. The prompt covers local setup, verification, and how to start the dashboard.

## Session data

| Agent | Default location | Environment override |
| --- | --- | --- |
| Codex | `~/.codex/sessions` | `CODEX_SESSIONS` |
| Muse | `~/.local/share/muse/sessions` | `MUSE_SESSIONS` |
| Claude Code | `~/.claude/projects` | `CLAUDE_PROJECTS` |

Set the corresponding environment variable before launching if your agent stores its sessions elsewhere. An empty list is expected on a fresh install without compatible logs. The date filter selects sessions by when their logs last changed. Token totals cover those sessions' full logs. Codex per-tool attribution is an estimate based on recorded token usage.

For terminal reports, run:

```sh
python3 -B scripts/codex-trace.py --list --days 7
python3 -B scripts/codex-trace.py --muse --days 7
```

## Privacy

Running the tracker consumes zero model tokens. It reports token usage already recorded in the logs and makes zero model API calls. The server listens on `127.0.0.1`. It reads existing logs locally without hooks, agent extensions, API keys, or uploads. Dashboard data and reports can contain session titles, command labels, file paths, and session identifiers. Keep the dashboard local and review reports and screenshots before sharing them.

The tracker stores summary data in `~/.agents/token-usage/sessions-cache.json`. Set `AGENT_SESSIONS_CACHE` to use a different private path. To remove the tracker, stop it and delete its checkout. To remove the summary cache too, delete the cache file separately. Your agent logs live in the locations listed above.

## Verify the installation

Run these commands from the repository folder. The tests use synthetic sessions.

```sh
python3 -B scripts/agent-sessions.py --help
python3 -B -m unittest discover -s scripts -p 'test_*.py'
```
