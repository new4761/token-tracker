"""Check codex-trace.py attribution against tiny synthetic Codex and Muse logs (no HOME access)."""
import importlib.util
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("codex-trace.py")
spec = importlib.util.spec_from_file_location("codex_trace", SCRIPT)
trace = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trace)


def tc(inp, out=0):
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "last_token_usage": {"input_tokens": inp, "output_tokens": out},
        "total_token_usage": {"input_tokens": 0}}}}


def call(cid, cmd):
    return {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "call_id": cid,
                                                 "input": 'await tools.exec_command({cmd:"%s"})' % cmd}}


def output(cid, chars):
    return {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": cid,
                                                 "output": [{"type": "input_text", "text": "x" * chars}]}}


def write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class CodexTraceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="codex-trace-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lead = self.root / "2026/11/21/rollout-lead.jsonl"
        write(self.lead, [
            {"type": "session_meta", "payload": {"id": "lead-1", "cwd": "/w/repo", "source": "vscode"}},
            {"type": "response_item", "payload": {"type": "message", "role": "developer", "content": [
                {"type": "input_text", "text": "<skills_instructions>" + "s" * 400 + "</skills_instructions>"}]}},
            tc(1000, 50),
            call("c1", "cat ~/.agents/rules/workflows.md"),
            output("c1", 400),
            tc(1150, 20),                       # +150 = 50 model turn + 100 rule read
            call("c2", "sed -n 1,80p src/app.ts"),
            output("c2", 800),
            tc(1370, 10),                       # +220 = 20 model turn + 200 file read
            {"type": "compacted", "payload": {}},
            tc(0),                              # bookkeeping record: must be ignored
            tc(900, 10),
            tc(910, 10),
        ])
        write(self.root / "2026/11/21/rollout-sub.jsonl", [
            {"type": "session_meta", "payload": {"id": "sub-1", "cwd": "/w/repo", "source": {
                "subagent": {"thread_spawn": {"parent_thread_id": "lead-1", "agent_nickname": "Ada"}}}}},
            tc(500, 5),
        ])
        trace.SESSIONS = str(self.root)

    def test_attribution_reconciles_with_measured_input(self):
        s = trace.parse(str(self.lead))
        self.assertEqual(s["reqs"], [1000, 1150, 1370, 900, 910])
        self.assertEqual(sum(i["carry"] for i in s["items"]), sum(s["reqs"]))
        cats = {}
        for i in s["items"]:
            cats.setdefault(i["cat"], []).append(i)
        rule = cats["instructions (rules/skills)"][0]
        self.assertEqual((rule["tok"], rule["end"] - rule["start"]), (100, 2))  # re-sent until compaction
        self.assertEqual(cats["file reads"][0]["tok"], 200)
        self.assertEqual(cats["file reads"][0]["files"], ["src/app.ts"])
        self.assertEqual(sum(i["tok"] for i in cats["model output + reasoning (resent)"]), 50 + 20 + 10)
        self.assertEqual(cats["restart after compaction (prefix + summary)"][0]["tok"], 900)
        self.assertEqual(len(s["compactions"]), 1)
        self.assertEqual(s["skills_tok"], 100)

    def test_tree_pulls_in_subagents(self):
        files = trace.tree_for(["lead-1"], 3650)
        self.assertEqual(sorted(os.path.basename(f) for f in files), ["rollout-lead.jsonl", "rollout-sub.jsonl"])
        with redirect_stdout(io.StringIO()) as out:
            trace.main(["lead-1", "--days", "3650"])
        self.assertIn("sub:Ada", out.getvalue())
        self.assertIn("attributed 100%", out.getvalue())

    def test_string_subagent_source_does_not_break_tree(self):
        review = self.root / "2026/11/21/rollout-review.jsonl"
        write(review, [
            {"type": "session_meta", "payload": {"id": "review-1", "cwd": "/w/repo",
                                                   "source": {"subagent": "review"},
                                                   "parent_thread_id": "lead-1"}},
            tc(300, 5),
        ])
        self.assertEqual(trace.parent_of(trace.first_meta(str(review))), ("lead-1", None))
        self.assertEqual(trace.parent_path(trace.first_meta(str(review))), "")
        files = trace.tree_for(["lead-1"], 3650)
        self.assertIn("rollout-review.jsonl", [os.path.basename(f) for f in files])
        self.assertEqual(trace.parse(str(review))["parent"], "lead-1")

    def test_muse_usage_and_owners(self):
        log = self.root / "muse/2026/11/23/sess-1/session.jsonl"
        rec = lambda i, owner: {"payload": {"event": {"kind": "goal_usage_attribution", "record": {
            "quantity": {"input_tokens": i, "cached_tokens": i // 2, "output_tokens": 5},
            "owner": {"owner_type": owner}}}}}
        write(log, [rec(100, "main_root"), rec(0, "main_root"), rec(250000, "main_root"),
                    rec(300, "reminder_child"), {"payload": {"event": {"kind": "context_compaction_applied"}}}])
        s = trace.parse_muse(str(log))
        self.assertEqual(s["reqs"], [100, 250000, 300])
        self.assertEqual(s["owners"]["main_root"], 250100)
        self.assertEqual(s["compactions"], 1)


if __name__ == "__main__":
    unittest.main()
