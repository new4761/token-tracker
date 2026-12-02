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

## Orca native plugin

The **Token Tracker** plugin appears as a chart icon in Orca’s right sidebar after installation. **Open web dashboard** starts or reuses the bundled Python dashboard on the Orca host and opens it in that host’s default browser. It listens on `127.0.0.1:8765` by default, just like running `python3 -B scripts/agent-sessions.py` from the checkout.

Opening **Token Tracker** loads the last seven days of local sessions. Use the range and sort controls to narrow the list. Input, output and cache hit rate appear together. The gear opens the exact-count setting. The external-link icon opens the local dashboard. The range selects sessions by their last update and totals cover full sessions, including those beyond the 50 shown.

Codex rows show the saved Orca chat name when it can be matched on macOS, then the saved Codex title from the local session index, with the workspace name as the fallback. The row and its trace share the short session reference. The native list uses saved title metadata and keeps opening messages out of the sidebar.

Select a Codex session row to open its **Waterfall** inside Orca. **By parent** shows recorded turn relationships and **By time** orders spans by timestamp. Use **Agent groups** to hide or show an agent, and select a turn to collapse or expand its children. Select a span for its timestamps, parent and recorded token usage. Model usage markers report when Codex recorded the counts. Provider request duration is typically unavailable. Tool intervals use matched call and result timestamps, and per-tool context attribution is estimated.

The panel renders 24 spans initially and retains up to 160 recent spans with their recorded ancestors. **Agents**, **Requests**, and **Context** provide further detail, with up to 100 model request records. A trace read failure shows the reason and a retry action. Pi and Antigravity sessions also open their native Waterfall, Agents, and Requests views; Muse and Claude Code remain summary-only in Orca.

You need Orca 1.4.248 or later and Python 3.9 or later on the host running Orca. From the checkout containing `orca-plugin.json`, run:

```sh
orca plugin inspect . --json
orca plugin install . --json
```

Review the access Orca lists before approving the command it prints. The plugin needs Orca’s **trusted worker** access because its local Node worker starts the bundled Python reader with your account’s filesystem access. It requests zero additional Orca capabilities. The Python reader uses the same log locations as the standalone tracker and reads them without using its summary cache and makes zero model calls. Set `TOKEN_TRACKER_PYTHON` in Orca’s environment to the absolute path to Python if Orca cannot find it.

Open the chart icon in the right sidebar, or run `orca plugin open local.token-tracker --panel usage --json`. To check the plugin from the checkout without installing it, run `orca plugin validate . --json`, `orca plugin test . --json`, and `orca plugin check . --json`.

### Optional Orca Run Command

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
| Codex | `~/.codex/sessions` | `CODEX_SESSIONS` or `CODEX_HOME` |
| Muse | `~/.local/share/muse/sessions` | `MUSE_SESSIONS` |
| Claude Code | `~/.claude/projects` | `CLAUDE_PROJECTS` |
| Pi | `~/.pi/agent/sessions` | `PI_SESSIONS` or `PI_CODING_AGENT_DIR` |
| Antigravity | `~/.gemini/antigravity-cli/brain` | `ANTIGRAVITY_BRAIN` |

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
