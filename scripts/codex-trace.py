#!/usr/bin/env python3
"""Trace where a Codex run's input tokens went: per agent, per tool call, per file read.

Reads Codex rollout files (~/.codex/sessions/**/rollout-*.jsonl) only; zero model
tokens, nothing leaves the machine, no tool output text is printed.

How attribution works
  Every model request re-sends the whole conversation, so the request's input is
  startup prefix + everything added since. The growth between two requests is
  split across the items added in between (tool outputs, images, the model's own
  turn) by their estimated size and scaled to match the measured growth. An
  item's cost is its size times the number of later requests that re-sent it,
  up to the next compaction. Startup prefix and compaction summaries are counted
  the same way. The total reconciles with Codex's own input total.

Usage
  codex-trace.py                     biggest run (lead + subagents) of the last 2 days
  codex-trace.py --days 7 --list     one line per session, biggest first
  codex-trace.py ROLLOUT_OR_ID ...   trace these sessions and their subagents
  codex-trace.py ... --top 15 --json out.json
  codex-trace.py --muse --days 1     Muse sessions: context size, owners, compactions
"""
import argparse
import collections
import datetime
import glob
import json
import os
import re
import statistics
import sys
import time

SESSIONS = os.path.expanduser(os.environ.get("CODEX_SESSIONS", os.path.join(
    os.environ.get("CODEX_HOME", "~/.codex"), "sessions")))
IMAGE_TOKENS = 1500  # size guess for one image; scaled to measured growth anyway
BIG_CONTEXT = 200_000
READ_CMDS = ("cat", "sed", "head", "tail", "nl", "bat", "less", "jq")
SEARCH_CMDS = ("rg", "grep", "find", "ls", "fd", "tree", "wc")
TEST_RE = re.compile(r"\b(flutter test|cargo (test|build|clippy)|npm (test|run)|pnpm|yarn|pytest|"
                     r"playwright|vitest|jest|dart (test|analyze)|flutter (analyze|build)|make)\b")
PATH_RE = re.compile(r"(?:~|\.{0,2})?/?[\w@.+-]+(?:/[\w@.+-]+)+|[\w@+-]+\.(?:md|ts|tsx|js|mjs|json|"
                     r"dart|rs|py|sh|toml|ya?ml|sql|html|css|txt|log)\b")
STRING_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|`((?:[^`\\]|\\.)*)`')
COORD_TOOLS = {"send_message", "wait_agent", "followup_task", "spawn_agent", "list_agents",
               "close_agent", "wait", "sleep", "request_user_input_async", "send_message_to_user_async"}


def read_lines(path):
    with open(path, errors="ignore") as fh:
        yield from fh


def est_tokens(chars):
    return max(1, chars // 4)


def first_meta(path):
    try:
        with open(path, errors="ignore") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                if d.get("type") == "session_meta":
                    meta = d.get("payload")
                    return meta if isinstance(meta, dict) else {}
                if d.get("type") not in ("event_msg", "turn_context"):
                    break
    except (OSError, ValueError):
        pass
    return {}


def rollouts(days=None):
    files = glob.glob(os.path.join(SESSIONS, "*", "*", "*", "rollout-*.jsonl"))
    if days is None:
        return files
    cutoff = time.time() - days * 86400
    recent = []
    for path in files:
        try:
            if os.path.getmtime(path) >= cutoff:
                recent.append(path)
        except FileNotFoundError:
            continue
    return recent


def _spawn(meta):
    src = meta.get("source")
    sub = src.get("subagent") if isinstance(src, dict) else None
    spawn = (sub.get("thread_spawn") if isinstance(sub, dict) else None) or {}
    return spawn if isinstance(spawn, dict) else {}


def parent_of(meta):
    spawn = _spawn(meta)
    if spawn.get("parent_thread_id"):
        return spawn["parent_thread_id"], spawn.get("agent_nickname") or spawn.get("agent_path")
    return meta.get("parent_thread_id"), meta.get("agent_nickname")


def shell_commands(text):
    """Shell commands inside a Codex exec call (JS that calls tools.exec_command)."""
    cmds = []
    for a, b in STRING_RE.findall(text):
        s = (a or b).replace('\\"', '"').replace("\\n", "\n").strip()
        word = s.split()[0] if s.split() else ""
        if word and (word in READ_CMDS + SEARCH_CMDS or re.match(r"^(git|gh|orca|cd|python3?|node|bash|"
                                                                    r"flutter|cargo|npm|pnpm|curl|rm|mkdir|cp|mv|"
                                                                    r"diff|test|\w+=)", word)):
            cmds.append(s)
    return cmds


def classify(name, text):
    """Return (category, label, files_read) for one tool call."""
    if name in COORD_TOOLS:
        return "agent coordination", name, []
    if name != "exec" and name not in ("shell", "exec_command", "local_shell"):
        return "tool:" + name, name, []
    if "view_image" in text:
        n = text.count("view_image(")
        return "screenshots/images", f"view_image x{n}", []
    cmds = shell_commands(text) or [text]
    files, cats = [], []
    for c in cmds:
        for part in re.split(r"\s*(?:&&|;|\|\|)\s*", c):
            words = part.split()
            if not words:
                continue
            w = words[0]
            if w in READ_CMDS:
                found = [p for p in PATH_RE.findall(part) if not p.startswith(("-", "/dev/"))]
                files += found
                cats.append("instructions (rules/skills)" if any(
                    ("/rules/" in p or "/skills/" in p or p.endswith("AGENTS.md")) for p in found) else "file reads")
            elif w in SEARCH_CMDS:
                cats.append("search/list")
            elif TEST_RE.search(part):
                cats.append("tests/builds")
            elif w in ("git", "gh"):
                cats.append("git/github")
            elif w == "orca":
                cats.append("agent coordination")
            elif w not in ("cd",):
                cats.append("other shell")
    for pref in ("tests/builds", "screenshots/images", "instructions (rules/skills)", "file reads",
                 "git/github", "agent coordination", "search/list", "other shell"):
        if pref in cats:
            cat = pref
            break
    else:
        cat = "other shell"
    label = " ; ".join(cmds)[:90].replace("\n", " ")
    return cat, label, files


def parse(path):
    """One session -> per-request contexts and attributed items."""
    meta, model = {}, None
    reqs, compactions = [], []          # reqs: context tokens per request
    items, live = [], []                # items: dict(cat,label,tok,start,end,files)
    pending = []
    calls = {}
    base = None
    skills_tok = 0
    totals = {}
    followups = 0
    prev_out = 0
    spans, call_ts = [], {}             # timeline spans (used by agent-sessions.py)
    mark = req_ts = None
    title = ""
    last_ts = None
    turns, call_meta = {}, {}
    model_open = None
    current_turn = None
    last_usage = None
    for line in read_lines(path):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or not isinstance(d.get("payload"), dict):
            continue
        t, p = d.get("type"), d["payload"]
        ts = to_us(d.get("timestamp"))
        last_ts = ts or last_ts
        if mark is None:
            mark = req_ts = ts
        if t == "session_meta":
            meta = p
        elif t == "turn_context":
            model = p.get("model") or model
            if p.get("turn_id") in turns:
                current_turn = p["turn_id"]
        elif t == "compacted":
            for it in live:
                it["end"] = len(reqs)
            live, pending, base = [], [], None
            compactions.append(len(reqs))
            if model_open is not None:
                model_open["end"] = ts
                model_open = None
            spans.append({"kind": "compaction", "start": ts, "end": ts, "n": len(compactions)})
        elif t == "response_item":
            pt = p.get("type")
            if model_open is not None and (pt in ("reasoning", "function_call", "custom_tool_call", "local_shell_call")
                                           or (pt == "message" and p.get("role") == "assistant")):
                model_open["end"] = ts
                model_open = None
            if pt == "message" and p.get("role") == "developer" and not skills_tok:
                txt = "".join(c.get("text", "") for c in p.get("content", []) if isinstance(c, dict))
                m = re.search(r"<skills_instructions>(.*?)</skills_instructions>", txt, re.S)
                if m:
                    skills_tok = est_tokens(len(m.group(1)))
            if pt == "message" and p.get("role") == "user" and not title:
                txt = "".join(c.get("text", "") for c in p.get("content", []) if isinstance(c, dict)).strip()
                if txt and not txt.startswith(("# AGENTS.md", "<")):
                    title = txt[:160]
            if pt == "agent_message" or (pt == "message" and p.get("role") in ("user", "developer") and reqs):
                txt = json.dumps(p.get("content") or p.get("message") or "")
                pending.append({"cat": "agent messages / injected context", "label": pt, "files": [],
                                "w": est_tokens(len(txt))})
            elif pt in ("function_call", "custom_tool_call"):
                text = p.get("arguments") or p.get("input") or ""
                text = text if isinstance(text, str) else json.dumps(text)
                calls[p.get("call_id")] = classify(p.get("name") or "", text)
                call_ts[p.get("call_id")] = ts
                target = ""
                if p.get("name") in ("spawn_agent", "followup_task", "send_message"):
                    try:
                        args = json.loads(text)
                        target = str(args.get("target") or args.get("task_name") or "")
                    except (ValueError, AttributeError):
                        pass
                call_meta[p.get("call_id")] = (p.get("name") or "", target, current_turn)
                if p.get("name") == "followup_task":
                    followups += 1
            elif pt in ("function_call_output", "custom_tool_call_output"):
                out = p.get("output")
                parts = out if isinstance(out, list) else [{"type": "text", "text": out if isinstance(out, str) else json.dumps(out)}]
                chars = sum(len(x.get("text", "")) for x in parts if isinstance(x, dict))
                imgs = sum(1 for x in parts if isinstance(x, dict) and "image" in str(x.get("type")))
                cat, label, files = calls.get(p.get("call_id"), ("unknown", "?", []))
                cat = "screenshots/images" if imgs else cat
                start = max(call_ts.get(p.get("call_id")) or ts or 0, req_ts or 0)
                tool, target, turn = call_meta.get(p.get("call_id"), ("", "", None))
                logged_start = call_ts.get(p.get("call_id"))
                span = {"kind": "tool", "start": start, "end": ts, "cat": cat, "label": label,
                        "files": files[:8], "tok": 0, "item": None, "tool": tool, "target": target,
                        "logged_start": logged_start, "turn": turn}
                spans.append(span)
                mark = ts
                pending.append({"cat": cat, "label": label, "files": files, "span": span,
                                "w": est_tokens(chars) + imgs * IMAGE_TOKENS})
        elif t == "event_msg" and p.get("type") == "task_started":
            att = p.get("turn_attribution") or {}
            tid = att.get("turn_id") or p.get("turn_id") or f"turn-{len(turns)}"
            turns[tid] = {"id": tid, "start": ts, "end": None, "parent": att.get("parent_turn_id"),
                          "from": att.get("initiating_agent_path")}
            current_turn = tid
        elif t == "event_msg" and p.get("type") == "task_complete":
            tid = p.get("turn_id")
            if tid in turns:
                turns[tid]["end"] = ts
            if tid == current_turn:
                current_turn = None
        elif t == "event_msg" and p.get("type") == "token_count" and p.get("info"):
            info = p["info"]
            last = info.get("last_token_usage") or {}
            ctx = last.get("input_tokens") or 0
            cumulative = info.get("total_token_usage") or {}
            # Codex can repeat its latest counters at turn boundaries. A complete
            # unchanged snapshot with the same last usage is one observation.
            if all(type(cumulative.get(key)) is int for key in (
                    "input_tokens", "output_tokens", "cached_input_tokens")) and cumulative.get("input_tokens"):
                if cumulative == totals and last == last_usage:
                    continue
            totals = cumulative or totals
            last_usage = last
            if not ctx:  # compaction bookkeeping records carry no request
                continue
            if base is None:
                base = ctx
                if not reqs:
                    items.append({"cat": "startup prefix (instructions, skills, tools, brief)",
                                  "label": "first request", "tok": ctx, "start": 0, "end": None, "files": []})
                else:
                    items.append({"cat": "restart after compaction (prefix + summary)", "label": f"after compaction {len(compactions)}",
                                  "tok": ctx, "start": len(reqs), "end": None, "files": []})
                live = [items[-1]]
            else:
                delta = max(0, ctx - sum(i["tok"] for i in live))
                own = min(delta, prev_out)  # the model's own turn is known exactly; tools get the rest
                rest = delta - own
                pend = [dict(x, tok=int(rest * x["w"] / (sum(y["w"] for y in pending) or 1))) for x in pending]
                if not pending and rest:
                    pend.append({"cat": "unattributed growth", "label": "growth with no new item",
                                 "files": [], "tok": rest})
                pend.append({"cat": "model output + reasoning (resent)", "label": "model turn",
                             "files": [], "tok": own})
                for x in pend:
                    tok = x["tok"]
                    if tok:
                        it = {"cat": x["cat"], "label": x["label"], "tok": tok, "start": len(reqs),
                              "end": None, "files": x["files"]}
                        items.append(it)
                        live.append(it)
                        if x.get("span"):
                            x["span"]["tok"], x["span"]["item"] = tok, it
            pending = []
            prev_out = last.get("output_tokens") or 0
            # Codex writes token_count right after the previous tool output; the model then works
            # until its next response item arrives, which closes this span (see response_item).
            if model_open is not None:  # back-to-back requests: the previous one ended here
                model_open["end"] = ts
            model_open = {"kind": "model", "start": ts, "end": None, "ctx": ctx, "out": prev_out,
                          "n": len(reqs) + 1, "turn": current_turn,
                          "recorded_output": last.get("output_tokens"), "cached": last.get("cached_input_tokens")}
            spans.append(model_open)
            mark = req_ts = ts
            reqs.append(ctx)
    if model_open is not None:
        model_open["end"] = last_ts
    for it in items:
        if it["end"] is None:
            it["end"] = len(reqs)
        it["carry"] = it["tok"] * (it["end"] - it["start"])
    parent, nick = parent_of(meta)
    return {"id": meta.get("id") or os.path.basename(path), "recorded_id": bool(meta.get("id")),
            "path": path, "model": model,
            "cwd": os.path.basename(meta.get("cwd") or ""), "parent": parent, "nick": nick,
            "start": meta.get("timestamp"), "reqs": reqs, "compactions": compactions, "items": items,
            "skills_tok": skills_tok, "totals": totals, "followups": followups, "spans": spans,
            "title": title, "last_ts": last_ts,
            "turns": [dict(v, end=v["end"] or last_ts, recorded_end=v["end"]) for v in turns.values()],
            "agent_path": parent_path(meta)}


def parent_path(meta):
    """A subagent's path such as /root/catalog (the lead addresses it by the last part)."""
    return _spawn(meta).get("agent_path") or meta.get("agent_path") or ""


def to_us(stamp):
    """ISO timestamp -> microseconds since epoch (None if missing)."""
    if not stamp:
        return None
    try:
        return int(datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1e6)
    except ValueError:
        return None


def session_line(s):
    r = sorted(s["reqs"]) or [0]
    total = (s["totals"] or {}).get("input_tokens") or sum(s["reqs"])
    big = sum(x for x in s["reqs"] if x > BIG_CONTEXT)
    role = f"sub:{s['nick']}" if s["parent"] else "lead"
    return (f"{role:<16} {s['model'] or '?':<14} req={len(s['reqs']):>5} in={total/1e6:7.1f}M "
            f"cached={(s['totals'] or {}).get('cached_input_tokens', 0)/max(total,1):4.0%} "
            f"ctx med={r[len(r)//2]/1e3:4.0f}K p90={r[int(len(r)*.9)]/1e3:4.0f}K "
            f">200K={big/max(sum(s['reqs']),1):4.0%} compact={len(s['compactions'])}")


def report(sessions, top):
    allreq = sum(sum(s["reqs"]) for s in sessions)
    print(f"== Agent tree ({len(sessions)} sessions, {allreq/1e6:.1f}M input tokens re-sent in total)")
    for s in sessions:
        print("  " + session_line(s), "| cwd=" + s["cwd"])
        if s["followups"]:
            print(f"  {'':16} sent {s['followups']} follow-up tasks into existing workers")
    items = [dict(it, who=("sub:" + str(s["nick"])) if s["parent"] else "lead") for s in sessions for it in s["items"]]
    attributed = sum(i["carry"] for i in items)
    print(f"\n== Where input tokens went (attributed {attributed/max(allreq,1):.0%} of measured input)")
    bycat = collections.defaultdict(lambda: [0, 0, 0])
    for i in items:
        b = bycat[i["cat"]]
        b[0] += 1
        b[1] += i["tok"]
        b[2] += i["carry"]
    print(f"  {'category':<46} {'items':>6} {'added':>9} {'re-sent':>9} share")
    for cat, (n, tok, carry) in sorted(bycat.items(), key=lambda kv: -kv[1][2]):
        print(f"  {cat:<46} {n:>6} {tok/1e3:>8.0f}K {carry/1e6:>8.1f}M {carry/max(allreq,1):5.0%}")
    skills = [(s["skills_tok"], len(s["reqs"])) for s in sessions if s["skills_tok"]]
    if skills:
        sk = sum(a * b for a, b in skills)
        print(f"  (skills list alone: ~{skills[0][0]/1e3:.0f}K tokens per request -> {sk/1e6:.1f}M, "
              f"{sk/max(allreq,1):.0%}; part of startup prefix)")
    print(f"\n== Top {top} single items by re-sent tokens")
    for i in sorted(items, key=lambda x: -x["carry"])[:top]:
        print(f"  {i['carry']/1e6:6.1f}M  {i['tok']/1e3:5.1f}K x{i['end']-i['start']:<5} {i['who']:<12} "
              f"{i['cat'][:22]:<22} {i['label'][:70]}")
    reads = collections.defaultdict(lambda: [0, 0])
    for i in items:
        for f in set(i["files"]):
            reads[f][0] += 1
            reads[f][1] += i["carry"] // max(len(set(i["files"])), 1)
    if reads:
        print(f"\n== Most re-read files (reads, re-sent tokens)")
        for f, (n, carry) in sorted(reads.items(), key=lambda kv: -kv[1][1])[:top]:
            print(f"  {n:>4}x {carry/1e6:6.1f}M  {f[-90:]}")
    print("\n== Flags")
    flags = 0
    for s in sessions:
        who = f"sub:{s['nick']}" if s["parent"] else "lead"
        share = sum(x for x in s["reqs"] if x > BIG_CONTEXT) / max(sum(s["reqs"]), 1)
        if share > 0.25:
            flags += 1
            print(f"  {who}: {share:.0%} of its input came from requests above 200K context")
        if len(s["compactions"]) >= 2:
            flags += 1
            print(f"  {who}: compacted {len(s['compactions'])} times; it should have handed off after the first")
    img = bycat.get("screenshots/images", [0, 0, 0])[2]
    if img / max(allreq, 1) > 0.05:
        flags += 1
        print(f"  screenshots/images re-sent {img/1e6:.1f}M tokens ({img/max(allreq,1):.0%})")
    reread = [(f, n) for f, (n, _) in reads.items() if n >= 4]
    if reread:
        flags += 1
        print(f"  {len(reread)} files read 4+ times, e.g. " + ", ".join(f"{os.path.basename(f)} x{n}" for f, n in sorted(reread, key=lambda x: -x[1])[:5]))
    if not flags:
        print("  none")
    return {"sessions": [dict({k: s[k] for k in ("id", "model", "cwd", "parent", "nick", "start", "followups")},
                              requests=len(s["reqs"]), compactions=len(s["compactions"]), input=sum(s["reqs"]))
                         for s in sessions],
            "categories": {k: {"items": v[0], "added": v[1], "resent": v[2]} for k, v in bycat.items()},
            "total_input": allreq}


def tree_for(ids_or_paths, days):
    pool = rollouts(days)
    metas = {f: first_meta(f) for f in pool}
    chosen = []
    for x in ids_or_paths:
        if os.path.exists(x):
            chosen.append(x)
        else:
            chosen += [f for f, m in metas.items() if m.get("id") == x or x in os.path.basename(f)]
    ids = {first_meta(f).get("id") for f in chosen}
    changed = True
    while changed:  # pull in subagents, recursively
        changed = False
        for f, m in metas.items():
            if f not in chosen and parent_of(m)[0] in ids:
                chosen.append(f)
                ids.add(m.get("id"))
                changed = True
    return chosen


MUSE_SESSIONS = os.path.expanduser(os.environ.get("MUSE_SESSIONS", "~/.local/share/muse/sessions"))


def parse_muse(path):
    """Muse session.jsonl -> per-request input, owner split and compaction events."""
    reqs, owners, cached, out, compactions = [], collections.Counter(), 0, 0, 0
    started = None
    for line in read_lines(path):
        if "goal_usage_attribution" not in line and "compact" not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        ev = (d.get("payload") or {}).get("event") or {}
        kind = str(ev.get("kind") or "")
        if "compact" in kind:
            compactions += 1
        if kind != "goal_usage_attribution":
            continue
        rec = ev.get("record") or {}
        q = rec.get("quantity") or {}
        i = q.get("input_tokens") or 0
        if not i:
            continue
        started = started or d.get("recorded_at")
        reqs.append(i)
        cached += q.get("cached_tokens") or 0
        out += q.get("output_tokens") or 0
        owners[(rec.get("owner") or {}).get("owner_type") or "?"] += i
    return {"id": os.path.basename(os.path.dirname(path)), "reqs": reqs, "owners": owners,
            "cached": cached, "out": out, "compactions": compactions, "mtime": os.path.getmtime(path)}


def muse_report(days, top):
    cutoff = time.time() - days * 86400
    files = [f for f in glob.glob(os.path.join(MUSE_SESSIONS, "*", "*", "*", "*", "session.jsonl"))
             if os.path.getmtime(f) >= cutoff]
    rows = [s for s in (parse_muse(f) for f in files) if s["reqs"]]
    if not rows:
        print("no Muse sessions with usage in range")
        return 0
    total = sum(sum(s["reqs"]) for s in rows)
    print(f"== Muse: {len(rows)} sessions, {sum(len(s['reqs']) for s in rows)} requests, {total/1e6:.1f}M input")
    for s in sorted(rows, key=lambda s: -sum(s["reqs"]))[:top]:
        r = sorted(s["reqs"])
        tot = sum(r)
        big = sum(x for x in r if x > BIG_CONTEXT) / tot
        own = ", ".join(f"{k}={v/1e6:.1f}M" for k, v in s["owners"].most_common(3))
        flag = "  <- over 200K; should have compacted/handed off" if big > 0.25 else ""
        print(f"  {time.strftime('%m-%d %H:%M', time.localtime(s['mtime']))} {s['id'][:13]} req={len(r):>5} "
              f"in={tot/1e6:6.1f}M cached={s['cached']/tot:4.0%} p90={r[int(len(r)*.9)]/1e3:4.0f}K "
              f"max={r[-1]/1e3:4.0f}K >200K={big:4.0%} compactions={s['compactions']} | {own}{flag}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--muse", action="store_true", help="summarize Muse sessions instead of Codex")
    ap.add_argument("sessions", nargs="*", help="rollout files or session ids (default: biggest lead of --days)")
    ap.add_argument("--days", type=float, default=2)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--list", action="store_true", help="one line per session, biggest first")
    ap.add_argument("--json", help="also write a summary JSON here")
    a = ap.parse_args(argv)
    if a.muse:
        return muse_report(a.days, a.top)
    if a.list:
        rows = []
        for f in rollouts(a.days):
            s = parse(f)
            if s["reqs"]:
                rows.append(s)
        for s in sorted(rows, key=lambda s: -sum(s["reqs"]))[: max(a.top, 20)]:
            print(session_line(s), "|", s["id"])
        return 0
    targets = a.sessions
    if not targets:
        leads = [(os.path.getsize(f), f) for f in rollouts(a.days) if not parent_of(first_meta(f))[0]]
        if not leads:
            print("no Codex sessions in range", file=sys.stderr)
            return 1
        # biggest lead by its file plus its subagents' files
        targets = [max(leads)[1]]
    files = tree_for(targets, max(a.days, 7))
    sessions = [s for s in (parse(f) for f in files) if s["reqs"]]
    sessions.sort(key=lambda s: (bool(s["parent"]), s["start"] or ""))
    summary = report(sessions, a.top)
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(summary, fh, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
