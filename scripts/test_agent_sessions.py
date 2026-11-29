"""Exercise agent-sessions.py against synthetic Codex, Muse and Claude logs without touching HOME."""
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request

SCRIPT = Path(__file__).with_name("agent-sessions.py")
spec = importlib.util.spec_from_file_location("agent_sessions", SCRIPT)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


def write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class AgentSessionsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agent-sessions-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        app.ct.SESSIONS = str(root / "codex")
        app.ct.MUSE_SESSIONS = str(root / "muse")
        app.CLAUDE = str(root / "claude")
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
        self.assertEqual(agents, ["claude", "claude", "codex", "muse"])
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
        self.assertEqual(len(get("/api/sessions?days=3650")["sessions"]), 4)
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.codex)))
        self.assertEqual([a["name"] for a in tl["agents"]], ["lead"])
        self.assertEqual((tl["total"], tl["output"]), (251000, 20))
        self.assertTrue(any("200K" in f for f in tl["flags"]))
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.claude)))
        self.assertEqual(len(tl["agents"][0]["points"]), 2)
        self.assertEqual((tl["total"], tl["output"]), (300, 10))
        tl = get("/api/timeline?path=" + urllib.parse.quote(str(self.muse)))
        self.assertEqual((tl["total"], tl["output"]), (1200, 6))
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
