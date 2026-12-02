"""Exercise agent-sessions.py against synthetic Codex, Muse and Claude logs without touching HOME."""
import importlib.util
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse
import urllib.request

SCRIPT = Path(__file__).with_name("agent-sessions.py")
FIXTURES = SCRIPT.with_name("test_fixtures")
spec = importlib.util.spec_from_file_location("agent_sessions", SCRIPT)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
native_spec = importlib.util.spec_from_file_location("orca_data", SCRIPT.parents[1] / "orca-plugin" / "data.py")
native = importlib.util.module_from_spec(native_spec)
native_spec.loader.exec_module(native)


def write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class AgentSessionsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agent-sessions-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        orca_database = patch.object(native, "orca_session_database", return_value=None)
        orca_database.start()
        self.addCleanup(orca_database.stop)
        app.ct.SESSIONS = str(root / "codex")
        app.ct.MUSE_SESSIONS = str(root / "muse")
        app.CLAUDE = str(root / "claude")
        app.PI_SESSIONS = str(root / "pi")
        app.ANTIGRAVITY_BRAIN = str(root / "ag/brain")
        app.CACHE = str(root / "cache.json")
        tc = lambda ts, i: {"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": {
            "last_token_usage": {"input_tokens": i, "output_tokens": 10}, "total_token_usage": {"input_tokens": i}}}}
        self.codex = root / "codex/2026/11/21/rollout-a.jsonl"
        write(self.codex, [
            {"timestamp": "2026-11-21T10:00:00Z", "type": "session_meta", "payload": {"id": "lead", "cwd": "/w/pos", "timestamp": "2026-11-21T10:00:00Z"}},
            {"timestamp": "2026-11-21T10:00:00Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix the login page"}]}},
            tc("2026-11-21T10:00:01Z", 1000), tc("2026-11-21T10:00:05Z", 250000)])
        self.muse = root / "muse/2026/11/23/sess-9/session.jsonl"
        rec = lambda i: {"recorded_at": 1795370000000000, "payload": {"event": {"kind": "goal_usage_attribution", "record": {
            "quantity": {"input_tokens": i, "cached_tokens": 0, "output_tokens": 3}, "owner": {"owner_type": "main_root"}}}}}
        write(self.muse, [{"payload": {"event": {"kind": "session_started", "workspace_root": "/w/feedback"}}}, rec(500), rec(700)])
        cl = lambda mid, ctx: {"type": "assistant", "sessionId": "s1", "cwd": "/w/murre", "timestamp": "2026-11-23T01:00:00Z",
                              "message": {"id": mid, "model": "claude-x", "usage": {"input_tokens": 10, "cache_read_input_tokens": ctx,
                                                                                    "cache_creation_input_tokens": 0, "output_tokens": 5}}}
        self.claude = root / "claude/proj/s1.jsonl"
        write(self.claude, [{"type": "ai-title", "aiTitle": "Token review"}, cl("m1", 90), cl("m1", 90), cl("m2", 190)])
        write(root / "claude/proj/s1/subagents/agent-abc.jsonl", [cl("m9", 40)])
        self.pi = root / "pi/--w-deepseek-app--/2026-11-23T02-00-00-000Z_pi-1.jsonl"
        write(self.pi, [
            {"type": "session", "version": 3, "id": "pi-1", "timestamp": "2026-11-23T02:00:00.000Z", "cwd": "/w/deepseek-app"},
            {"type": "session_info", "name": "DeepSeek debug"},
            {"type": "model_change", "provider": "deepseek", "modelId": "deepseek-chat"},
            {"type": "message", "timestamp": "2026-11-23T02:00:00.500Z", "message": {
                "role": "user", "timestamp": 1795399200500, "content": [{"type": "text", "text": "check bug"}]}},
            {"type": "message", "timestamp": "2026-11-23T02:00:01.000Z", "message": {
                "role": "assistant", "provider": "deepseek", "model": "deepseek-chat", "timestamp": 1795399201000,
                "content": [{"type": "toolCall", "id": "tc1", "name": "read", "arguments": {"path": "a.py"}}],
                "usage": {"input": 100, "cacheRead": 200, "cacheWrite": 50, "output": 8, "totalTokens": 358}}},
            {"type": "message", "timestamp": "2026-11-23T02:00:01.800Z", "message": {
                "role": "toolResult", "toolCallId": "tc1", "toolName": "read", "timestamp": 1795399201800}},
            {"type": "message", "timestamp": "2026-11-23T02:00:02.000Z", "message": {
                "role": "assistant", "provider": "deepseek", "model": "deepseek-chat", "timestamp": 1795399202000,
                "usage": {"input": 0, "cacheRead": 0, "cacheWrite": 0, "output": 0, "totalTokens": 0}}},
            {"type": "compaction", "timestamp": "2026-11-23T02:00:03.000Z", "tokensBefore": 350},
            {"type": "message", "timestamp": "2026-11-23T02:00:04.000Z", "message": {
                "role": "assistant", "provider": "deepseek", "model": "deepseek-reasoner", "timestamp": 1795399204000,
                "usage": {"input": 0, "cacheRead": 0, "cacheWrite": 0, "output": 7, "totalTokens": 157}}},
        ])
        self.antigravity = root / "ag/brain/conv-1234/.system_generated/logs/transcript.jsonl"
        write(self.antigravity, [
            {"step_index": 0, "source": "USER", "type": "USER_INPUT", "created_at": "2026-11-23T03:00:00Z"},
            {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": "2026-11-23T03:00:01Z",
             "model": "gemini-4-neon-medium", "input_tokens": 100, "cache_read_tokens": 300, "output_tokens": 12,
             "tool_calls": [{"name": "run_command", "id": None}]},
            {"step_index": 2, "source": "MODEL", "type": "GENERIC", "created_at": "2026-11-23T03:00:04Z"},
            {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": "2026-11-23T03:00:05Z",
             "model": "gemini-4-neon-medium", "input_tokens": 50, "cache_read_tokens": 450, "output_tokens": 6},
        ])
        ag_db = root / "ag/conversation_summaries.db"
        ag_db.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(ag_db) as db:
            db.execute("create table conversation_summaries (conversation_id text, title text, workspace_uris text, parent_conversation_id text)")
            db.execute("insert into conversation_summaries values (?, ?, ?, ?)",
                       ("conv-1234", "Fix Antigravity tracking", json.dumps(["file:///w/token-tracker"]), ""))
        self.outside = root / "elsewhere.jsonl"
        self.outside.write_text("{}\n")

    def test_summaries(self):
        c = app.codex_summary(str(self.codex))
        self.assertEqual((c["title"], c["project"], c["requests"], c["ctx_max"], c["over200"]),
                         ("Fix the login page", "pos", 2, 250000, round(250000 / 251000, 3)))
        self.assertEqual(c["output"], 20)  # older records only have per-request output
        m = app.muse_summary(str(self.muse))
        self.assertEqual((m["id"], m["project"], m["input"], m["requests"]), ("sess-9", "feedback", 1200, 2))
        self.assertEqual(m["output"], 6)
        cl = app.claude_summary(str(self.claude))
        self.assertEqual((cl["title"], cl["requests"], cl["input"], cl["cached"]), ("Token review", 2, 300, 280))
        self.assertEqual(cl["output"], 10)
        sub = app.claude_summary(str(Path(app.CLAUDE) / "proj/s1/subagents/agent-abc.jsonl"))
        self.assertEqual((sub["parent"], sub["nick"]), ("s1", "abc"))
        pi = app.pi_summary(str(self.pi))
        self.assertEqual((pi["agent"], pi["id"], pi["project"], pi["title"], pi["model"]),
                         ("pi", "pi-1", "deepseek-app", "DeepSeek debug", "deepseek-reasoner"))
        self.assertEqual((pi["requests"], pi["input"], pi["cached"], pi["output"], pi["compactions"]),
                         (2, 500, 200, 15, 1))
        ag = app.antigravity_summary(str(self.antigravity))
        self.assertEqual((ag["agent"], ag["id"], ag["title"], ag["project"], ag["model"]),
                         ("antigravity", "conv-1234", "Fix Antigravity tracking", "token-tracker", "gemini-4-neon-medium"))
        self.assertEqual((ag["requests"], ag["input"], ag["cached"], ag["output"]), (2, 900, 750, 18))

    def test_native_summary_and_trace_use_read_only_scoped_data(self):
        with patch.object(native, "tracker", app):
            discovered = app.session_files(7) + [("codex", str(self.outside))]
            with patch.object(app, "session_files", return_value=discovered):
                summary = native.local_summary(7, "output")
                self.assertIn("moved or removed", native.local_trace(
                    native.session_key(str(self.outside)), "a" * 64)["error"])
            self.assertEqual((summary["count"], summary["input"], summary["output"]), (6, 252950, 74))
            self.assertEqual([s["agent"] for s in summary["sessions"]], ["codex", "antigravity", "pi", "claude", "muse", "claude"])
            row = summary["sessions"][0]
            self.assertNotIn("path", row)
            self.assertEqual(row["project"], "pos")
            self.assertEqual(row["title"], "pos")
            self.assertEqual(summary["sessions"][1]["title"], "Fix Antigravity tracking")
            self.assertEqual(summary["sessions"][1]["project"], "token-tracker")
            self.assertEqual(summary["sessions"][2]["title"], "DeepSeek debug")
            self.assertEqual(summary["sessions"][3]["title"], "Token review")
            ag_trace = native.local_trace(summary["sessions"][1]["key"], summary["sessions"][1]["sessionRef"])["data"]
            self.assertEqual((ag_trace["input"], ag_trace["output"], ag_trace["cached"], ag_trace["requestCount"]),
                             (900, 18, 750, 2))
            ag_tool = next(s for s in ag_trace["spans"] if s["kind"] == "tool")
            self.assertEqual((ag_tool["label"], ag_tool["durationMs"]), ("run_command", 3000))
            pi_trace = native.local_trace(summary["sessions"][2]["key"], summary["sessions"][2]["sessionRef"])["data"]
            self.assertEqual((pi_trace["input"], pi_trace["output"], pi_trace["cached"], pi_trace["requestCount"]),
                             (500, 15, 200, 2))
            pi_tool = next(s for s in pi_trace["spans"] if s["kind"] == "tool")
            self.assertEqual((pi_tool["label"], pi_tool["durationMs"]), ("read", 800))
            self.assertNotIn("Fix the login page", json.dumps(summary))
            self.assertIn("changed", native.local_trace(row["key"], "1" * 64)["error"])
            reply = native.local_trace(row["key"], row["sessionRef"])
            self.assertEqual(reply["data"]["sessionRef"], row["sessionRef"])
            self.assertEqual(reply["data"]["key"], row["key"])
            self.codex.unlink()
            self.assertIn("moved or removed", native.local_trace(row["key"], row["sessionRef"])["error"])
        self.assertFalse(Path(app.CACHE).exists())

    def test_native_summary_uses_saved_titles_for_the_matching_session(self):
        home = self.codex.parents[4]
        index = home / "session_index.jsonl"
        write(index, [
            {"id": "lead", "thread_name": "Old Codex title"},
            {"id": "another", "thread_name": "Unrelated title"},
            {"id": "lead", "thread_name": " Latest Codex title "},
        ])
        with index.open("a") as stream:
            stream.write("{partial\n")
        database = home / "agent-session-domain.db"
        with sqlite3.connect(database) as db:
            db.execute("create table agent_session_records (record_json text)")
            db.executemany("insert into agent_session_records values (?)", [
                ("{malformed",),
                (json.dumps({
                    "conversationName": "Saved\nOrca chat",
                    "providerHandleChain": [{"handle": {"provider": "codex", "threadId": "lead"}}],
                }),),
                (json.dumps({
                    "conversationName": "A different active thread",
                    "providerHandleChain": [
                        {"handle": {"provider": "codex", "threadId": "lead"}},
                        {"handle": {"provider": "codex", "threadId": "another"}},
                    ],
                }),),
            ])
        with patch.object(native, "tracker", app), patch.object(native, "orca_session_database", return_value=database):
            row = next(row for row in native.local_summary(7, "input")["sessions"] if row["agent"] == "codex")
            self.assertEqual(row["title"], "Saved Orca chat")
        with patch.object(native, "tracker", app):
            row = next(row for row in native.local_summary(7, "input")["sessions"] if row["agent"] == "codex")
            self.assertEqual(row["title"], "Latest Codex title")

    def test_native_worker_trace_has_recorded_timing_parent_and_cache(self):
        for agent in ("lead", "worker"):
            file = self.codex.with_name(f"rollout-example-{agent}.jsonl")
            file.write_bytes((FIXTURES / f"example-{agent}.jsonl.example").read_bytes())
        # Refreshing usage counters can repeat the last request snapshot.
        lines = file.read_text().splitlines(keepends=True)
        lines.insert(-1, next(line for line in reversed(lines) if '"token_count"' in line))
        lines.insert(-1, json.dumps({"timestamp": "2026-11-20T15:00:37.500Z", "type": "response_item",
                                     "payload": {"type": "function_call_output", "call_id": "unmatched", "output": "done"}}) + "\n")
        file.write_text("".join(lines))
        with patch.object(native, "tracker", app):
            args = (native.session_key(str(file)), native.session_reference("example-worker"))
            trace = native.local_trace(*args)["data"]
            with patch.object(native, "SPAN_LIMIT", 5):
                partial = native.local_trace(*args)["data"]
        self.assertEqual((trace["input"], trace["output"], trace["cached"], trace["requestCount"]),
                         (65000, 2220, 37500, 7))
        self.assertEqual((trace["spanCount"], trace["elapsedMs"]), (15, 43000))
        rows = {s["id"]: s for s in trace["spans"]}
        worker_turn = next(s for s in rows.values() if s["group"] == "Subagent 1" and s["kind"] == "turn")
        self.assertEqual(rows[worker_turn["parentId"]]["label"], "Turn 1")
        self.assertEqual(rows[worker_turn["parentId"]]["group"], "Lead")
        self.assertEqual((worker_turn["offsetMs"], worker_turn["durationMs"]), (15000, 23000))
        models = [s for s in rows.values() if s["kind"] == "model"]
        self.assertTrue(all(s["durationMs"] is None for s in models))
        self.assertEqual((sum(s["input"] for s in models), sum(s["output"] for s in models)), (65000, 2220))
        tool = next(s for s in rows.values() if s["label"] == "spawn_agent")
        self.assertEqual((tool["offsetMs"], tool["durationMs"]), (13000, 3000))
        unmatched = next(s for s in rows.values() if s["label"] == "unknown")
        self.assertIsNone(unmatched["durationMs"])
        self.assertIsNone(unmatched["parentId"])
        self.assertNotIn("src/reading-list.ts", json.dumps(trace))
        self.assertNotIn("Add keyboard navigation", json.dumps(trace))
        self.assertNotIn("npm test", json.dumps(trace))
        self.assertEqual((partial["spanCount"], len(partial["spans"])), (15, 5))
        ids = {s["id"] for s in partial["spans"]}
        self.assertTrue(all(s["parentId"] is None or s["parentId"] in ids for s in partial["spans"]))

    def test_native_span_projection_keeps_newest_with_ancestors_at_large_cap(self):
        rows = [{"id": 0, "parentId": None, "offsetMs": 0, "durationMs": 1000}]
        rows.extend({"id": i, "parentId": 0, "offsetMs": i, "durationMs": 1} for i in range(1, 302))
        projected = native.trace_spans(rows)
        ids = {s["id"] for s in projected["spans"]}
        self.assertEqual((projected["spanCount"], len(ids)), (302, native.SPAN_LIMIT))
        self.assertIn(0, ids)
        self.assertIn(301, ids)
        self.assertNotIn(1, ids)
        self.assertEqual(native.trace_spans([]), {"spanCount": 0, "elapsedMs": None, "spans": []})

    def test_native_web_launcher_starts_and_reuses_the_loopback_dashboard(self):
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
        root = self.outside.parent
        env = {"AGENT_SESSIONS_PORT": str(port), "AGENT_SESSIONS_CACHE": str(root / "web-cache.json"),
               "CODEX_SESSIONS": str(root / "codex"), "MUSE_SESSIONS": str(root / "muse"),
               "CLAUDE_PROJECTS": str(root / "claude"), "PI_SESSIONS": str(root / "pi"),
               "ANTIGRAVITY_BRAIN": str(root / "ag/brain")}
        children = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            child = popen(*args, **kwargs)
            children.append(child)
            self.addCleanup(child.wait, timeout=5)
            self.addCleanup(child.terminate)
            return child

        with patch.dict("os.environ", env), patch.object(native, "tracker", app), \
             patch.object(native.subprocess, "Popen", side_effect=start), \
             patch.object(native.webbrowser, "open", return_value=True) as browser:
            url = f"http://127.0.0.1:{port}/"
            self.assertEqual(native.open_web_dashboard(), {"data": None})
            self.assertEqual(native.open_web_dashboard(), {"data": None})
            self.assertEqual(len(children), 1)
            self.assertEqual(browser.call_count, 2)
            browser.assert_called_with(url)
            with urllib.request.urlopen(url, timeout=5) as response:
                self.assertIn(b"Agent sessions", response.read())
            with urllib.request.urlopen(url + "api/ping", timeout=5) as response:
                self.assertEqual(json.load(response)["version"], app.WEB_API_VERSION)

    def test_trace_links_worker_turn_to_lead_call(self):
        ev = lambda ts, t, p: {"timestamp": ts, "type": t, "payload": p}
        tc = lambda ts, i: ev(ts, "event_msg", {"type": "token_count", "info": {
            "last_token_usage": {"input_tokens": i, "output_tokens": 5}, "total_token_usage": {"input_tokens": i}}})
        lead = Path(app.ct.SESSIONS) / "2026/11/22/rollout-lead.jsonl"
        write(lead, [
            ev("2026-11-22T10:00:00Z", "session_meta", {"id": "L", "cwd": "/w/r"}),
            ev("2026-11-22T10:00:00Z", "event_msg", {"type": "task_started", "turn_attribution": {"turn_id": "lt"}}),
            tc("2026-11-22T10:00:01Z", 1000),
            ev("2026-11-22T10:00:02Z", "response_item", {"type": "function_call", "name": "followup_task", "call_id": "c1",
                                                          "arguments": json.dumps({"target": "catalog", "message": "x"})}),
            ev("2026-11-22T10:00:03Z", "response_item", {"type": "function_call_output", "call_id": "c1", "output": "ok"}),
            tc("2026-11-22T10:00:04Z", 1100),
            ev("2026-11-22T10:05:00Z", "event_msg", {"type": "task_complete", "turn_id": "lt"})])
        sub = Path(app.ct.SESSIONS) / "2026/11/22/rollout-sub.jsonl"
        write(sub, [
            ev("2026-11-22T10:00:03Z", "session_meta", {"id": "W", "cwd": "/w/r", "source": {"subagent": {"thread_spawn": {
                "parent_thread_id": "L", "agent_nickname": "Ada", "agent_path": "/root/catalog"}}}}),
            ev("2026-11-22T10:00:03Z", "event_msg", {"type": "task_started", "turn_attribution": {"turn_id": "wt", "parent_turn_id": "lt"}}),
            tc("2026-11-22T10:00:05Z", 900), tc("2026-11-22T10:00:09Z", 950),
            ev("2026-11-22T10:01:00Z", "event_msg", {"type": "task_complete", "turn_id": "wt"})])
        tr = app.codex_trace(app.codex_run(str(sub)))
        spans = {s[0]: s for s in tr["spans"]}
        kinds = [tr["kinds"][s[3]] for s in tr["spans"]]
        self.assertEqual(kinds.count("run"), 1)
        self.assertEqual(kinds.count("turn"), 2)
        wturn = next(s for s in tr["spans"] if tr["kinds"][s[3]] == "turn" and s[2] == 1)
        parent = spans[wturn[1]]
        self.assertEqual((tr["kinds"][parent[3]], parent[2]), ("tool", 0))  # the lead's followup_task call
        self.assertTrue(wturn[7].endswith("← lead"))
        run = spans[0]
        self.assertTrue(all(run[4] <= s[4] and s[5] <= run[5] for s in tr["spans"]))

    def test_scan_cache_and_http(self):
        st = self.codex.stat()
        Path(app.CACHE).write_text(json.dumps({
            str(self.codex): {"key": f"{st.st_mtime}:{st.st_size}", "s": {"output": 0}}
        }))
        scanner = app.Scanner()
        scanner.scan(3650)
        rows = scanner.sessions(3650)
        agents = sorted(r["agent"] for r in rows)
        self.assertEqual(agents, ["antigravity", "claude", "claude", "codex", "muse", "pi"])
        self.assertEqual(next(r["output"] for r in rows if r["agent"] == "codex"), 20)
        self.assertTrue(Path(app.CACHE).exists())
        app.Handler.scanner = scanner
        srv = app.Server(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def get(p):
            with urllib.request.urlopen(base + p, timeout=10) as r:
                return json.load(r)
        self.assertEqual(get("/api/ping")["app"], "agent-sessions")
        self.assertEqual(len(get("/api/sessions?days=3650")["sessions"]), 6)
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.codex)))
        self.assertEqual([a["name"] for a in tl["agents"]], ["lead"])
        self.assertEqual((tl["total"], tl["output"]), (251000, 20))
        self.assertTrue(any("200K" in f for f in tl["flags"]))
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.claude)))
        self.assertEqual(len(tl["agents"][0]["points"]), 2)
        self.assertEqual((tl["total"], tl["output"]), (300, 10))
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.muse)))
        self.assertEqual((tl["total"], tl["output"]), (1200, 6))
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.pi)))
        self.assertEqual(len(tl["agents"][0]["points"]), 2)
        self.assertEqual((tl["total"], tl["output"]), (500, 15))
        self.assertEqual(len(tl["agents"][0]["compactions"]), 1)
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.antigravity)))
        self.assertEqual(len(tl["agents"][0]["points"]), 2)
        self.assertEqual((tl["total"], tl["output"]), (900, 18))
        pi_tr = get("/api/trace?path=" + urllib.parse.quote(str(self.pi)))
        self.assertEqual(pi_tr["agents"][0]["name"], "pi")
        self.assertTrue(any(pi_tr["kinds"][s[3]] == "tool" and s[7] == "read" for s in pi_tr["spans"]))
        ag_tr = get("/api/trace?path=" + urllib.parse.quote(str(self.antigravity)))
        self.assertEqual(ag_tr["agents"][0]["name"], "antigravity")
        self.assertTrue(any(ag_tr["kinds"][s[3]] == "tool" and s[7] == "run_command" for s in ag_tr["spans"]))
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(base + "/api/timeline?path=" + urllib.parse.quote(str(self.outside)), timeout=10)
        self.assertEqual(err.exception.code, 400)
        err.exception.close()
        with urllib.request.urlopen(base + "/", timeout=10) as page:
            self.assertIn(b"Agent sessions", page.read())

        before = scanner.progress.copy()
        for path in ("/example", "/example/dashboard"):
            with self.subTest(path=path), urllib.request.urlopen(base + path, timeout=10) as page:
                self.assertEqual(page.headers.get_content_type(), "text/html")
                html = page.read()
                self.assertIn(b"Dashboard example", html)
                self.assertIn(b"Trace example", html)
        sample = get("/api/example")
        self.assertEqual(scanner.progress, before)
        self.assertEqual({s["id"] for s in sample["sessions"]}, {"example-lead", "example-worker"})
        self.assertTrue(all("path" not in s for s in sample["sessions"]))
        self.assertEqual((sample["timeline"]["total"], sample["timeline"]["output"]), (65000, 2220))
        trace = sample["trace"]
        model_spans = [s for s in trace["spans"] if trace["kinds"][s[3]] == "model"]
        self.assertEqual((sum(s[10] for s in model_spans), sum(s[11] for s in model_spans)), (65000, 2220))


if __name__ == "__main__":
    unittest.main()
