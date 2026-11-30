# Install with an AI assistant

Paste the prompt below into your AI assistant.

```text
Install Agent Token Tracker locally from https://github.com/new4761/token-tracker.

1. Use the checkout or ZIP I provided if available. Otherwise, clone https://github.com/new4761/token-tracker.git into a directory I can access. Read the repository README.md before running its scripts.
2. Check that python3 is available and is version 3.9 or newer. The checkout is the installation. Orca is optional. Keep setup local and leave my agent settings, hooks, and session logs alone.
3. From the repository directory, run:
   python3 -B scripts/agent-sessions.py --help
   python3 -B -m unittest discover -s scripts -p 'test_*.py'
   Run these checks with the bundled synthetic fixtures. Keep real session contents, titles, commands, paths, and token totals out of your response.
4. Report the checkout path, Python version, and test result. Give me the exact launch command with the absolute path to scripts/agent-sessions.py and the local dashboard address (http://127.0.0.1:8765/ by default). Start the dashboard only if I ask you to open it.
5. If I ask for the native Orca sidebar, use a checkout or extracted ZIP with `orca-plugin.json`. Verify Orca is at least 1.4.248. Run `orca plugin inspect . --json`, `orca plugin validate . --json`, `orca plugin test . --json`, and `orca plugin check . --json` from that folder. Show me the trusted-worker access from inspect and ask before installing or approving the plugin. The sidebar loads the latest seven days of local sessions when opened. In the installed sidebar, click two real Codex session rows and verify each native waterfall against its source log. Check Back, a selected span, and trace error recovery.
```
