#!/usr/bin/env python3
"""Local page listing every Codex, Muse and Claude session by usage or last update, with timelines.

Reads the session logs those agents already write. No hooks, no agent, zero model
tokens; the server listens on 127.0.0.1 only and stops after 2 idle hours.

Usage
  agent-sessions.py                 start (or reuse) the server and open the page
  agent-sessions.py --no-open       start without opening a browser
  agent-sessions.py --example       open a trace from bundled sample logs
  agent-sessions.py --port 8765 --days 30
"""
import argparse
import bisect
import collections
from contextlib import closing
import glob
import http.server
import importlib.util
import json
import os
import socketserver
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("codex_trace", os.path.join(HERE, "codex-trace.py"))
ct = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ct)

CLAUDE = os.path.expanduser(os.environ.get("CLAUDE_PROJECTS", "~/.claude/projects"))
PI_SESSIONS = os.path.expanduser(
    os.environ.get("PI_SESSIONS")
    or (os.path.join(os.environ["PI_CODING_AGENT_DIR"], "sessions") if os.environ.get("PI_CODING_AGENT_DIR") else "~/.pi/agent/sessions")
)
ANTIGRAVITY_BRAIN = os.path.expanduser(os.environ.get("ANTIGRAVITY_BRAIN", "~/.gemini/antigravity-cli/brain"))
CACHE = os.path.expanduser(os.environ.get("AGENT_SESSIONS_CACHE", "~/.agents/token-usage/sessions-cache.json"))
PAGE = os.path.join(HERE, "agent-sessions.html")
EXAMPLE_LOGS = ("example-lead.jsonl.example", "example-worker.jsonl.example")
WEB_API_VERSION = 2
DEFAULT_PORT = 8765
IDLE_SECONDS = 2 * 3600
NON_TOOL = ("startup prefix", "restart after compaction", "model output", "unattributed")
BIG = ct.BIG_CONTEXT


def roots():
    return {"codex": ct.SESSIONS, "muse": ct.MUSE_SESSIONS, "claude": CLAUDE,
            "pi": PI_SESSIONS, "antigravity": ANTIGRAVITY_BRAIN}


def session_files(days):
    cutoff = time.time() - days * 86400
    out = [("codex", f) for f in ct.rollouts(days)]
    out += [("muse", f) for f in glob.glob(os.path.join(ct.MUSE_SESSIONS, "*", "*", "*", "*", "session.jsonl"))]
    out += [("claude", f) for f in glob.glob(os.path.join(CLAUDE, "*", "*.jsonl"))]
    out += [("claude", f) for f in glob.glob(os.path.join(CLAUDE, "*", "*", "subagents", "*.jsonl"))]
    out += [("pi", f) for f in glob.glob(os.path.join(PI_SESSIONS, "*", "*.jsonl"))]
    out += [("antigravity", f) for f in glob.glob(os.path.join(ANTIGRAVITY_BRAIN, "*", ".system_generated", "logs", "transcript.jsonl"))]
    recent = []
    for agent, path in out:
        try:
            if os.path.getmtime(path) >= cutoff:
                recent.append((agent, path))
        except FileNotFoundError:
            continue
    return recent


def stats(reqs):
    r = sorted(reqs) or [0]
    tot = sum(reqs) or 1
    return {"requests": len(reqs), "ctx_max": r[-1], "ctx_p90": r[int(len(r) * 0.9)],
            "over200": round(sum(x for x in reqs if x > BIG) / tot, 3)}


# ---- per-agent parsers: summary + timeline points -------------------------------------------

def codex_summary(path):
    return codex_session_summary(ct.parse(path))


def request_output(session):
    return sum(sp["out"] for sp in session["spans"] if sp["kind"] == "model")


def codex_session_summary(s):
    t = s["totals"] or {}
    inp = t.get("input_tokens") or sum(s["reqs"])
    out = t.get("output_tokens")
    return dict(stats(s["reqs"]), agent="codex", id=s["id"], recorded_id=s["recorded_id"], parent=s["parent"], nick=s["nick"],
                project=s["cwd"], model=s["model"], title=s["title"] or (f"subagent {s['nick']}" if s["nick"] else ""),
                start=(ct.to_us(s["start"]) or 0) // 1000, input=inp,
                cached=t.get("cached_input_tokens", 0), output=request_output(s) if out is None else out,
                compactions=len(s["compactions"]), followups=s["followups"])


def muse_parse(path):
    pts, owners, cached, out, comps, ws, first = [], collections.Counter(), 0, 0, [], "", None
    for line in ct.read_lines(path):
        if not ws and "workspace_root" in line:
            try:
                ws = _find(json.loads(line), "workspace_root")
            except ValueError:
                pass
        if "goal_usage_attribution" not in line and "compact" not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        ts = (d.get("recorded_at") or 0) // 1000
        first = first or ts
        ev = (d.get("payload") or {}).get("event") or {}
        kind = str(ev.get("kind") or "")
        if "compact" in kind:
            comps.append(ts)
        if kind != "goal_usage_attribution":
            continue
        rec = ev.get("record") or {}
        q = rec.get("quantity") or {}
        i = q.get("input_tokens") or 0
        if not i:
            continue
        owner = (rec.get("owner") or {}).get("owner_type") or "?"
        pts.append((ts, i, owner))
        owners[owner] += i
        cached += q.get("cached_tokens") or 0
        out += q.get("output_tokens") or 0
    return pts, owners, cached, out, comps, ws, first


def _find(obj, key):
    if isinstance(obj, dict):
        if isinstance(obj.get(key), str):
            return obj[key]
        for v in obj.values():
            r = _find(v, key)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find(v, key)
            if r:
                return r
    return ""


def muse_summary(path):
    pts, owners, cached, out, comps, ws, first = muse_parse(path)
    reqs = [p[1] for p in pts]
    return dict(stats(reqs), agent="muse", id=os.path.basename(os.path.dirname(path)), parent=None, nick=None,
                project=os.path.basename(ws), model="muse", title=", ".join(f"{k} {v/1e6:.1f}M" for k, v in owners.most_common(2)),
                start=first or 0, input=sum(reqs), cached=cached, output=out, compactions=len(comps), followups=0)


def claude_parse(path):
    seen, pts, comps = {}, [], []
    title = cwd = model = sid = ""
    for line in ct.read_lines(path):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("type")
        sid = sid or d.get("sessionId") or ""
        cwd = cwd or d.get("cwd") or ""
        if t == "ai-title":
            title = d.get("aiTitle") or title
        elif (t == "system" and d.get("subtype") == "compact_boundary") or d.get("isCompactSummary"):
            comps.append(ct.to_us(d.get("timestamp")) // 1000 if d.get("timestamp") else 0)
        elif t == "assistant":
            m = d.get("message") or {}
            u = m.get("usage") or {}
            ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
            if not ctx or m.get("id") in seen:
                continue
            seen[m.get("id")] = 1
            model = m.get("model") or model
            pts.append(((ct.to_us(d.get("timestamp")) or 0) // 1000, ctx, u.get("cache_read_input_tokens") or 0,
                        u.get("output_tokens") or 0))
    return pts, comps, title, cwd, model, sid


def claude_summary(path):
    pts, comps, title, cwd, model, sid = claude_parse(path)
    parent = nick = None
    if os.path.basename(os.path.dirname(path)) == "subagents":
        parent = os.path.basename(os.path.dirname(os.path.dirname(path)))
        nick = os.path.basename(path)[:-6].replace("agent-", "")[:12]
    reqs = [p[1] for p in pts]
    return dict(stats(reqs), agent="claude", id=(nick and f"{parent}/{nick}") or sid or os.path.basename(path)[:-6],
                parent=parent, nick=nick, project=os.path.basename(cwd), model=model, title=title,
                start=pts[0][0] if pts else 0, input=sum(reqs), cached=sum(p[2] for p in pts),
                output=sum(p[3] for p in pts), compactions=len(comps), followups=0)


def _ts_ms(val):
    if isinstance(val, (int, float)) and val > 0:
        return int(val)
    if isinstance(val, str):
        return (ct.to_us(val) or 0) // 1000
    return 0


def pi_parse(path):
    pts, comps = [], []
    title = cwd = model = sid = ""
    for line in ct.read_lines(path):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("type")
        if t == "session":
            sid = sid or d.get("id") or ""
            cwd = cwd or d.get("cwd") or ""
        elif t == "session_info":
            name = d.get("name")
            if isinstance(name, str) and name.strip():
                title = name.strip()
        elif t == "model_change":
            model = d.get("modelId") or model
        elif t == "compaction":
            comps.append(_ts_ms(d.get("timestamp")))
        elif t == "message":
            m = d.get("message") or {}
            if m.get("role") != "assistant":
                continue
            u = m.get("usage") or {}
            inp = u.get("input") or 0
            cache_read = u.get("cacheRead") or 0
            cache_write = u.get("cacheWrite") or 0
            out = u.get("output") or 0
            ctx = inp + cache_read + cache_write
            if not ctx and (u.get("totalTokens") or 0) > out:
                ctx = (u.get("totalTokens") or 0) - out
            if not ctx:
                continue
            model = m.get("model") or model
            ts = _ts_ms(m.get("timestamp")) or _ts_ms(d.get("timestamp"))
            pts.append((ts, ctx, cache_read, out))
    return pts, comps, title, cwd, model, sid


def pi_summary(path):
    pts, comps, title, cwd, model, sid = pi_parse(path)
    reqs = [p[1] for p in pts]
    return dict(stats(reqs), agent="pi", id=sid or os.path.basename(path)[:-6], parent=None, nick=None,
                project=os.path.basename(cwd.rstrip("/\\")), model=model, title=title,
                start=pts[0][0] if pts else 0, input=sum(reqs), cached=sum(p[2] for p in pts),
                output=sum(p[3] for p in pts), compactions=len(comps), followups=0)


def antigravity_meta(sid):
    if not sid:
        return "", "", None
    db_path = os.path.join(os.path.dirname(os.path.abspath(ANTIGRAVITY_BRAIN)), "conversation_summaries.db")
    if not os.path.isfile(db_path):
        return "", "", None
    try:
        uri = "file:" + urllib.parse.quote(db_path) + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
            row = db.execute(
                "SELECT title, workspace_uris, parent_conversation_id FROM conversation_summaries WHERE conversation_id = ?",
                (sid,),
            ).fetchone()
    except (sqlite3.Error, OSError):
        return "", "", None
    if not row:
        return "", "", None
    title = " ".join((row[0] or "").split()) if isinstance(row[0], str) else ""
    project = ""
    if isinstance(row[1], str) and row[1]:
        try:
            uris = json.loads(row[1])
            if isinstance(uris, list):
                for item in uris:
                    if isinstance(item, str) and item:
                        parsed = urllib.parse.unquote(urllib.parse.urlparse(item).path).rstrip("/\\")
                        base = os.path.basename(parsed)
                        if base:
                            project = base
                            break
        except ValueError:
            pass
    parent = row[2] if isinstance(row[2], str) and row[2] else None
    return title, project, parent


def antigravity_parse(path):
    pts, comps = [], []
    model = ""
    sid = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(path))))
    for line in ct.read_lines(path):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        inp = d.get("input_tokens") or 0
        cache_read = d.get("cache_read_tokens") or 0
        out = d.get("output_tokens") or 0
        ctx = inp + cache_read
        if not ctx:
            continue
        model = d.get("model") or model
        pts.append((_ts_ms(d.get("created_at")), ctx, cache_read, out))
    title, project, parent = antigravity_meta(sid)
    return pts, comps, title, project, model, sid, parent


def antigravity_summary(path):
    pts, comps, title, project, model, sid, parent = antigravity_parse(path)
    reqs = [p[1] for p in pts]
    return dict(stats(reqs), agent="antigravity", id=sid or os.path.basename(path)[:-6], parent=parent, nick=None,
                project=project, model=model, title=title,
                start=pts[0][0] if pts else 0, input=sum(reqs), cached=sum(p[2] for p in pts),
                output=sum(p[3] for p in pts), compactions=len(comps), followups=0)


def pi_trace_data(path):
    turns, spans, pending = [], [], {}
    title = cwd = model = sid = ""
    cur_turn = None
    req_n = 0

    def ensure_turn(ts):
        nonlocal cur_turn
        if cur_turn is None:
            cur_turn = {"id": len(turns) + 1, "start": ts or None, "end": ts or None}
            turns.append(cur_turn)
        elif ts:
            if cur_turn["start"] is None:
                cur_turn["start"] = ts
            cur_turn["end"] = max(cur_turn["end"] or ts, ts)
        return cur_turn

    for line in ct.read_lines(path):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("type")
        if t == "session":
            sid = sid or d.get("id") or ""
            cwd = cwd or d.get("cwd") or ""
        elif t == "session_info":
            name = d.get("name")
            if isinstance(name, str) and name.strip():
                title = name.strip()
        elif t == "model_change":
            model = d.get("modelId") or model
        elif t == "message":
            m = d.get("message") or {}
            role = m.get("role")
            ts = _ts_ms(m.get("timestamp")) or _ts_ms(d.get("timestamp"))
            if role == "user":
                cur_turn = {"id": len(turns) + 1, "start": ts or None, "end": ts or None}
                turns.append(cur_turn)
            elif role == "assistant":
                turn = ensure_turn(ts)
                model = m.get("model") or model
                u = m.get("usage") or {}
                inp = u.get("input") or 0
                cache_read = u.get("cacheRead") or 0
                cache_write = u.get("cacheWrite") or 0
                out = u.get("output") or 0
                ctx = inp + cache_read + cache_write
                if not ctx and (u.get("totalTokens") or 0) > out:
                    ctx = (u.get("totalTokens") or 0) - out
                if ctx:
                    req_n += 1
                    spans.append({"kind": "model", "turn": turn["id"], "n": req_n, "start": ts or None,
                                  "end": None, "ctx": ctx, "cached": cache_read, "out": out})
                content = m.get("content")
                if isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "toolCall":
                            cid = block.get("id")
                            name = str(block.get("name") or "tool")
                            if cid:
                                pending[cid] = (ts or None, name, turn["id"])
                            else:
                                spans.append({"kind": "tool", "turn": turn["id"], "start": ts or None,
                                              "end": None, "tool": name, "cat": name, "label": name})
            elif role == "toolResult":
                turn = ensure_turn(ts)
                cid = m.get("toolCallId")
                name = str(m.get("toolName") or "tool")
                started = pending.pop(cid, None) if cid else None
                if started:
                    st_ms, st_name, st_turn = started
                    spans.append({"kind": "tool", "turn": st_turn, "start": st_ms,
                                  "end": ts if ts and st_ms and ts >= st_ms else None,
                                  "tool": st_name or name, "cat": st_name or name, "label": st_name or name})
                else:
                    spans.append({"kind": "tool", "turn": turn["id"], "start": ts or None,
                                  "end": None, "tool": name, "cat": name, "label": name})
    for st_ms, st_name, st_turn in pending.values():
        spans.append({"kind": "tool", "turn": st_turn, "start": st_ms, "end": None,
                      "tool": st_name, "cat": st_name, "label": st_name})
    return {"id": sid or os.path.basename(path)[:-6], "title": title,
            "project": os.path.basename(cwd.rstrip("/\\")), "model": model, "turns": turns, "spans": spans}


def antigravity_trace_data(path):
    turns, spans = [], []
    pending_tools = collections.deque()
    model = ""
    sid = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(path))))
    cur_turn = None
    req_n = 0

    def flush_pending():
        while pending_tools:
            st_ms, name, tid = pending_tools.popleft()
            spans.append({"kind": "tool", "turn": tid, "start": st_ms, "end": None,
                          "tool": name, "cat": name, "label": name})

    def ensure_turn(ts):
        nonlocal cur_turn
        if cur_turn is None:
            cur_turn = {"id": len(turns) + 1, "start": ts or None, "end": ts or None}
            turns.append(cur_turn)
        elif ts:
            if cur_turn["start"] is None:
                cur_turn["start"] = ts
            cur_turn["end"] = max(cur_turn["end"] or ts, ts)
        return cur_turn

    for line in ct.read_lines(path):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("type")
        ts = _ts_ms(d.get("created_at"))
        if t == "USER_INPUT":
            flush_pending()
            cur_turn = {"id": len(turns) + 1, "start": ts or None, "end": ts or None}
            turns.append(cur_turn)
        elif t == "PLANNER_RESPONSE":
            flush_pending()
            turn = ensure_turn(ts)
            inp = d.get("input_tokens") or 0
            cache_read = d.get("cache_read_tokens") or 0
            out = d.get("output_tokens") or 0
            ctx = inp + cache_read
            if d.get("model"):
                model = d["model"]
            if ctx:
                req_n += 1
                spans.append({"kind": "model", "turn": turn["id"], "n": req_n, "start": ts or None,
                              "end": None, "ctx": ctx, "cached": cache_read, "out": out})
            for tc in (d.get("tool_calls") or []):
                if isinstance(tc, dict):
                    name = str(tc.get("name") or "tool")
                    pending_tools.append((ts or None, name, turn["id"]))
        elif t == "GENERIC" and pending_tools:
            ensure_turn(ts)
            st_ms, name, tid = pending_tools.popleft()
            spans.append({"kind": "tool", "turn": tid, "start": st_ms,
                          "end": ts if ts and st_ms and ts >= st_ms else None,
                          "tool": name, "cat": name, "label": name})
    flush_pending()
    title, project, _ = antigravity_meta(sid)
    return {"id": sid or os.path.basename(path)[:-6], "title": title, "project": project,
            "model": model, "turns": turns, "spans": spans}


def simple_trace(agent, path):
    data = pi_trace_data(path) if agent == "pi" else antigravity_trace_data(path)
    spans, cats, cat_ix = [], [], {}

    def cat(name):
        if name not in cat_ix:
            cat_ix[name] = len(cats)
            cats.append(name)
        return cat_ix[name]

    def add(parent, kind, start, end, category, name, ctx=0, out=0):
        spans.append([len(spans), parent, 0, KINDS.index(kind), start, max(end, start + 1),
                      cat(category), name[:160], 0, 0, ctx, out])
        return len(spans) - 1

    stamps = [t["start"] for t in data["turns"] if t["start"]] + [t["end"] for t in data["turns"] if t["end"]]
    stamps += [sp["start"] for sp in data["spans"] if sp["start"]] + [sp["end"] for sp in data["spans"] if sp["end"]]
    if not stamps:
        return {"agents": [], "cats": [], "kinds": KINDS, "spans": []}
    root = add(-1, "run", min(stamps), max(stamps), "run", data["title"] or data["project"] or data["model"] or "run")
    tids = {}
    for t in data["turns"]:
        st = t["start"] or min(stamps)
        en = t["end"] or st
        tids[t["id"]] = add(root, "turn", st, en, "agent turn", f"{agent} turn {t['id']}")
    for sp in data["spans"]:
        if not sp["start"]:
            continue
        parent = tids.get(sp["turn"], root)
        if sp["kind"] == "model":
            add(parent, "model", sp["start"], sp["start"] + 1, "model request",
                f"model request {sp['n']}", ctx=sp["ctx"], out=sp["out"])
        else:
            add(parent, "tool", sp["start"], sp["end"] or (sp["start"] + 1), sp["cat"], sp["label"])
    return {"agents": [{"name": agent, "model": data["model"], "path": ""}], "cats": cats, "kinds": KINDS, "spans": spans}


SUMMARIZERS = {"codex": codex_summary, "muse": muse_summary, "claude": claude_summary,
               "pi": pi_summary, "antigravity": antigravity_summary}


# ---- cache + background scan ----------------------------------------------------------------

class Scanner:
    def __init__(self, *, read_cache=True):
        self.lock = threading.Lock()
        self.cache = {}
        if read_cache:
            try:
                with open(CACHE) as fh:
                    self.cache = json.load(fh)
            except (OSError, ValueError):
                pass
        self.progress = {"done": 0, "total": 0, "running": False}

    def scan(self, days, *, files=None, persist=True):
        if files is None:
            files = session_files(days)
        with self.lock:
            if self.progress["running"]:
                return
            self.progress = {"done": 0, "total": len(files), "running": True}
        dirty = False
        for index, (agent, f) in enumerate(files, 1):
            try:
                st = os.stat(f)
            except FileNotFoundError:
                with self.lock:
                    self.progress["done"] = index
                continue
            key = f"{st.st_mtime}:{st.st_size}"
            if agent == "codex":
                key = f"codex-v3:{key}"
            if self.cache.get(f, {}).get("key") != key:
                try:
                    summ = SUMMARIZERS[agent](f)
                except Exception as exc:  # one bad log must not hide the rest
                    summ = {"agent": agent, "id": os.path.basename(f), "error": str(exc)[:200], "input": 0,
                            "requests": 0}
                summ.update(path=f, updated=int(st.st_mtime * 1000))
                with self.lock:
                    self.cache[f] = {"key": key, "s": summ}
                dirty = True
            with self.lock:
                self.progress["done"] = index
        with self.lock:
            self.progress["running"] = False
        if dirty and persist:
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            tmp = CACHE + ".tmp"
            with self.lock, open(tmp, "w") as fh:
                json.dump(self.cache, fh)
            os.replace(tmp, CACHE)

    def sessions(self, days):
        cutoff = (time.time() - days * 86400) * 1000
        with self.lock:
            rows = [v["s"] for f, v in self.cache.items() if v["s"].get("updated", 0) >= cutoff and os.path.exists(f)]
        return [r for r in rows if r.get("requests") or r.get("error")]


# ---- timeline -----------------------------------------------------------------------------

def agent_of(path):
    real = os.path.realpath(path)
    for agent, root in roots().items():
        if real.startswith(os.path.realpath(root) + os.sep):
            return agent
    return "claude"


def codex_run(path):
    """All sessions of the Codex run containing path: the lead first, then its subagents."""
    meta = ct.first_meta(path)
    lead = path
    pid = ct.parent_of(meta)[0]
    if pid:  # show the whole run: walk up to the lead
        for f in ct.rollouts(3650):
            if ct.first_meta(f).get("id") == pid:
                lead = f
                break
    files = ct.tree_for([lead], 3650)
    sess = [s for s in (ct.parse(f) for f in files) if s["reqs"]]
    sess.sort(key=lambda s: (bool(s["parent"]), s["start"] or ""))
    return sess


KINDS = ["run", "turn", "model", "tool"]


def codex_trace(sess):
    """Span tree for a Datadog-style trace view.

    run → each agent's turns → that turn's model requests and tool calls. A worker's
    turn hangs under the lead's spawn_agent / followup_task / send_message call that
    targeted it (latest one at or before the turn start), else under the lead turn
    running at that time. Span row: [id, parent, agent, kind, start_ms, end_ms,
    category, name, tokens_added, tokens_resent, input_tokens, output_tokens].
    """
    spans, cats, cat_ix = [], [], {}

    def cat(name):
        if name not in cat_ix:
            cat_ix[name] = len(cats)
            cats.append(name)
        return cat_ix[name]

    def add(parent, agent, kind, start, end, category, name, tok=0, resent=0, ctx=0, out=0):
        spans.append([len(spans), parent, agent, KINDS.index(kind), start, max(end, start + 1), cat(category),
                      name[:160], tok, resent, ctx, out])
        return len(spans) - 1

    def ms(us):
        return (us or 0) // 1000

    bounds = [(ms(sp["start"]), ms(sp["end"])) for s in sess for sp in s["spans"] if sp["start"] and sp["end"]]
    bounds += [(ms(t["start"]), ms(t["end"])) for s in sess for t in s["turns"] if t["start"] and t["end"]]
    if not bounds:
        return {"agents": [], "cats": [], "kinds": KINDS, "spans": []}
    root = add(-1, 0, "run", min(b[0] for b in bounds), max(b[1] for b in bounds), "run",
               sess[0]["title"] or "run")
    agents, coord, lead_turns = [], [], []
    for ai, s in enumerate(sess):
        who = f"sub:{s['nick']}" if s["parent"] else "lead"
        agents.append({"name": who, "model": s["model"], "path": s["agent_path"]})
        mine = [(ms(sp["start"]), ms(sp["end"])) for sp in s["spans"] if sp["start"] and sp["end"]]
        turns = sorted(s["turns"], key=lambda t: t["start"] or 0) or \
            [{"start": min(m[0] for m in mine) * 1000, "end": max(m[1] for m in mine) * 1000, "from": None}]
        tids, tstarts = [], []
        for k, t in enumerate(turns, 1):
            start, end = ms(t["start"]), ms(t["end"])
            parent, how = root, ""
            if ai and s["agent_path"]:
                target = s["agent_path"].rsplit("/", 1)[-1]
                cands = [c for c in coord if c[1] == target and c[0] <= start + 2000]
                if cands:
                    parent, how = max(cands)[2], " ← lead"
                else:
                    host = [lt for lt in lead_turns if lt[0] <= start <= lt[1]]
                    parent = host[-1][2] if host else root
            tid = add(parent, ai, "turn", start, end, "agent turn", f"{who} turn {k}{how}")
            tids.append(tid)
            tstarts.append(start)
            if not ai:
                lead_turns.append((start, end, tid))
        n = 0
        for sp in s["spans"]:
            if not sp["start"] or not sp["end"] or sp["kind"] == "compaction":
                continue
            start, end = ms(sp["start"]), ms(sp["end"])
            parent = tids[max(0, bisect.bisect_right(tstarts, start) - 1)]
            if sp["kind"] == "model":
                n += 1
                add(parent, ai, "model", start, end, "model request", f"model request {n}", ctx=sp["ctx"], out=sp["out"])
            else:
                it = sp["item"] or {}
                sid = add(parent, ai, "tool", start, end, sp["cat"], sp["label"] or sp.get("tool") or "tool",
                          tok=sp["tok"], resent=it.get("carry", 0))
                if not ai and sp.get("target"):
                    coord.append((start, sp["target"], sid))
    return {"agents": agents, "cats": cats, "kinds": KINDS, "spans": spans}


def timeline(path):
    agent = agent_of(path)
    if agent == "codex":
        return codex_timeline(codex_run(path))
    if agent == "muse":
        pts, owners, cached, out, comps, ws, first = muse_parse(path)
        rows = collections.defaultdict(list)
        for ts, i, owner in pts:
            rows[owner].append([ts, i])
        agents = [{"name": k, "model": "muse", "points": v, "spans": [], "compactions": comps if k == "main_root" else []}
                  for k, v in rows.items()]
        return {"agents": agents, "cats": [], "categories": [], "top": [], "files": [],
                "flags": simple_flags([("main", [p[1] for p in pts], len(comps))]),
                "total": sum(p[1] for p in pts), "output": out}
    if agent == "pi":
        pts, comps, title, cwd, model, sid = pi_parse(path)
        return {"agents": [{"name": title or os.path.basename(cwd.rstrip("/\\")) or "session", "model": model,
                            "points": [[p[0], p[1]] for p in pts], "spans": [], "compactions": comps}],
                "cats": [], "categories": [], "top": [], "files": [],
                "flags": simple_flags([("session", [p[1] for p in pts], len(comps))]),
                "total": sum(p[1] for p in pts), "output": sum(p[3] for p in pts)}
    if agent == "antigravity":
        pts, comps, title, project, model, sid, _ = antigravity_parse(path)
        return {"agents": [{"name": title or project or model or sid[:8] or "session", "model": model,
                            "points": [[p[0], p[1]] for p in pts], "spans": [], "compactions": comps}],
                "cats": [], "categories": [], "top": [], "files": [],
                "flags": simple_flags([("session", [p[1] for p in pts], len(comps))]),
                "total": sum(p[1] for p in pts), "output": sum(p[3] for p in pts)}
    pts, comps, title, cwd, model, sid = claude_parse(path)
    return {"agents": [{"name": title or "session", "model": model, "points": [[p[0], p[1]] for p in pts],
                        "spans": [], "compactions": comps}],
            "cats": [], "categories": [], "top": [], "files": [],
            "flags": simple_flags([("session", [p[1] for p in pts], len(comps))]),
            "total": sum(p[1] for p in pts), "output": sum(p[3] for p in pts)}


def simple_flags(rows):
    flags = []
    for who, reqs, ncomp in rows:
        tot = sum(reqs) or 1
        share = sum(x for x in reqs if x > BIG) / tot
        if share > 0.25:
            flags.append(f"{who}: {share:.0%} of input came from requests above 200K context")
        if ncomp >= 2:
            flags.append(f"{who}: compacted {ncomp} times; should have handed off after the first")
    return flags


def codex_timeline(sess):
    cats, cat_ix = [], {}
    agents, items = [], []
    for s in sess:
        who = f"sub:{s['nick']}" if s["parent"] else "lead"
        pts = [[sp["end"] // 1000, sp["ctx"]] for sp in s["spans"] if sp["kind"] == "model" and sp["end"]]
        spans = []
        for sp in s["spans"]:
            if sp["kind"] != "tool" or not sp["start"] or not sp["end"]:
                continue
            if sp["cat"] not in cat_ix:
                cat_ix[sp["cat"]] = len(cats)
                cats.append(sp["cat"])
            it = sp["item"] or {}
            spans.append([sp["start"] // 1000, max(sp["end"] // 1000, sp["start"] // 1000 + 1), cat_ix[sp["cat"]],
                          sp["label"][:120], sp["tok"], it.get("carry", 0)])
        comps = [sp["start"] // 1000 for sp in s["spans"] if sp["kind"] == "compaction" and sp["start"]]
        agents.append({"name": who, "model": s["model"], "points": pts, "spans": spans, "compactions": comps,
                       "followups": s["followups"]})
        items += [dict(it, who=who) for it in s["items"]]
    total = sum(sum(s["reqs"]) for s in sess)
    bycat = collections.defaultdict(lambda: [0, 0, 0])
    reads = collections.defaultdict(lambda: [0, 0])
    for i in items:
        b = bycat[i["cat"]]
        b[0] += 1
        b[1] += i["tok"]
        b[2] += i["carry"]
        uniq = set(i["files"])
        for f in uniq:
            reads[f][0] += 1
            reads[f][1] += i["carry"] // len(uniq)
    categories = [{"cat": k, "items": v[0], "added": v[1], "resent": v[2], "share": round(v[2] / max(total, 1), 4)}
                  for k, v in sorted(bycat.items(), key=lambda kv: -kv[1][2])]
    top = [{"who": i["who"], "cat": i["cat"], "label": i["label"][:120], "tok": i["tok"],
            "times": i["end"] - i["start"], "carry": i["carry"]}
           for i in sorted((i for i in items if not i["cat"].startswith(NON_TOOL)), key=lambda x: -x["carry"])[:15]]
    files = [{"file": f, "reads": n, "carry": c} for f, (n, c) in sorted(reads.items(), key=lambda kv: -kv[1][1])[:15]]
    flags = simple_flags([(f"sub:{s['nick']}" if s["parent"] else "lead", s["reqs"], len(s["compactions"]))
                          for s in sess])
    reread = sorted(((f, n) for f, (n, _) in reads.items() if n >= 4), key=lambda x: -x[1])
    if reread:
        flags.append(f"{len(reread)} files read 4+ times, e.g. " +
                     ", ".join(f"{os.path.basename(f)} x{n}" for f, n in reread[:5]))
    return {"agents": agents, "cats": cats, "categories": categories, "top": top, "files": files,
            "flags": flags, "total": total, "output": sum(request_output(s) for s in sess)}


def example_run():
    sessions = [ct.parse(os.path.join(HERE, "examples", name)) for name in EXAMPLE_LOGS]
    summaries = [dict(codex_session_summary(s), updated=s["last_ts"] // 1000) for s in sessions]
    return {"sessions": summaries, "timeline": codex_timeline(sessions), "trace": codex_trace(sessions)}


# ---- HTTP -----------------------------------------------------------------------------------

def allowed(path):
    real = os.path.realpath(path)
    return any(real.startswith(os.path.realpath(r) + os.sep) for r in roots().values()) and os.path.isfile(real)


class Handler(http.server.BaseHTTPRequestHandler):
    scanner = None
    last_hit = [time.time()]

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        Handler.last_hit[0] = time.time()
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        days = float(q.get("days") or 30)
        if url.path in ("/", "/example", "/example/dashboard"):
            with open(PAGE, "rb") as fh:
                return self.send(200, fh.read(), "text/html; charset=utf-8")
        if url.path == "/api/ping":
            return self.send(200, {"app": "agent-sessions", "version": WEB_API_VERSION})
        if url.path == "/api/example":
            return self.send(200, example_run())
        if url.path == "/api/sessions":
            if q.get("refresh") or not self.scanner.progress["total"]:
                threading.Thread(target=self.scanner.scan, args=(days,), daemon=True).start()
                time.sleep(0.05)
            return self.send(200, {"progress": self.scanner.progress, "sessions": self.scanner.sessions(days)})
        if url.path == "/api/trace":
            path = q.get("path", "")
            if not allowed(path):
                return self.send(400, {"error": "unknown session path"})
            real = os.path.realpath(path)
            agent = agent_of(real)
            if agent not in ("codex", "pi", "antigravity"):
                return self.send(200, {"agents": [], "cats": [], "kinds": KINDS, "spans": [],
                                       "note": "Span traces are available for Codex, Pi, and Antigravity runs."})
            try:
                return self.send(200, codex_trace(codex_run(real)) if agent == "codex" else simple_trace(agent, real))
            except Exception as exc:
                return self.send(500, {"error": str(exc)[:300]})
        if url.path == "/api/timeline":
            path = q.get("path", "")
            if not allowed(path):
                return self.send(400, {"error": "unknown session path"})
            try:
                tl = timeline(os.path.realpath(path))
            except Exception as exc:
                return self.send(500, {"error": str(exc)[:300]})
            return self.send(200, tl)
        return self.send(404, {"error": "not found"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def running_version(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            info = json.load(r)
            if isinstance(info, dict) and info.get("app") == "agent-sessions":
                return info.get("version", 1)
    except (OSError, ValueError):
        pass
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=int(os.environ.get("AGENT_SESSIONS_PORT", DEFAULT_PORT)))
    ap.add_argument("--days", type=float, default=30, help="initial scan window (the page can change it)")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--example", action="store_true", help="open the bundled synthetic trace")
    a = ap.parse_args(argv)
    url = f"http://127.0.0.1:{a.port}/{'example' if a.example else ''}"
    version = running_version(a.port)
    if version is not None and version != WEB_API_VERSION:
        print(f"An older Token Tracker dashboard is running on port {a.port}. Stop it or choose another port.", file=sys.stderr)
        return 1
    if version == WEB_API_VERSION:
        print(f"agent-sessions already running: {url}")
        if not a.no_open:
            webbrowser.open(url)
        return 0
    srv = Server(("127.0.0.1", a.port), Handler)
    Handler.scanner = Scanner()
    if not a.example:
        threading.Thread(target=Handler.scanner.scan, args=(a.days,), daemon=True).start()
    print(f"agent-sessions: {url}  (Ctrl-C to stop; stops itself after 2 idle hours)")
    if not a.no_open:
        webbrowser.open(url)

    def idle_watch():
        while True:
            time.sleep(60)
            if time.time() - Handler.last_hit[0] > IDLE_SECONDS:
                srv.shutdown()
                return
    threading.Thread(target=idle_watch, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
