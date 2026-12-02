"""Read tracker data for Orca and launch the standalone dashboard on request."""
import argparse
from collections import defaultdict, deque
from contextlib import closing
import glob
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import webbrowser


tracker_path = Path(__file__).resolve().parents[1] / "scripts" / "agent-sessions.py"
spec = importlib.util.spec_from_file_location("agent_sessions", tracker_path)
tracker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tracker)

SESSION_LIMIT = 50
REQUEST_LIMIT = 100
SPAN_LIMIT = 160
SORT_FIELDS = {"updated": "updated", "input": "input", "output": "output"}


def session_key(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def session_reference(session_id):
    return hashlib.sha256(session_id.encode()).hexdigest() if isinstance(session_id, str) and session_id else None


def recent_files(days):
    return [(kind, path) for kind, path in tracker.session_files(days) if tracker.allowed(path)]


def orca_session_database():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "orca" / "agent-session-domain.db"
    return None


def orca_conversation_titles(session_ids):
    database = orca_session_database()
    if not session_ids or database is None:
        return {}

    # The newest provider handle identifies the current conversation. Older
    # handles can belong to different sessions after a chat is cleared.
    placeholders = ", ".join("?" for _ in session_ids)
    query = f"""
        WITH chats AS (
            SELECT CASE WHEN json_valid(record_json) THEN record_json END AS record
            FROM agent_session_records
        )
        SELECT json_extract(record, '$.providerHandleChain[#-1].handle.threadId') AS thread_id,
               json_extract(record, '$.conversationName') AS title
        FROM chats
        WHERE json_extract(record, '$.providerHandleChain[#-1].handle.provider') = 'codex'
          AND thread_id IN ({placeholders})
    """
    matches = defaultdict(set)
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
            for session_id, title in db.execute(query, tuple(session_ids)):
                if isinstance(title, str) and title.strip():
                    matches[session_id].add(" ".join(title.split()))
    except sqlite3.Error:
        return {}
    return {session_id: next(iter(titles)) for session_id, titles in matches.items() if len(titles) == 1}


def codex_saved_titles(session_ids):
    if not session_ids:
        return {}
    titles = {}
    index = Path(tracker.ct.SESSIONS).parent / "session_index.jsonl"
    try:
        with index.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                session_id, title = entry.get("id"), entry.get("thread_name")
                if isinstance(session_id, str) and session_id in session_ids and isinstance(title, str):
                    titles[session_id] = " ".join(title.split())
    except OSError:
        pass
    return titles


def session_summary(row, codex_titles):
    project = os.path.basename((row.get("project") or "").rstrip("/\\"))[:80]
    if row["agent"] == "codex":
        title = codex_titles.get(row["id"]) or project or "Codex session"
    elif row["agent"] == "antigravity":
        title = " ".join((row.get("title") or "").split()) or row.get("model") or (row.get("id") or "")[:8] or "Antigravity session"
    else:
        title = " ".join((row.get("title") or "").split())
    reference = session_reference(row.get("id")) if (row.get("recorded_id") or row["agent"] in ("pi", "antigravity")) else None
    return {"key": session_key(row["path"]), "sessionRef": reference, "agent": row["agent"],
            "title": (title or project or "Untitled session")[:140], "project": project,
            "input": row.get("input") or 0, "output": row.get("output") or 0,
            "updated": row["updated"]}


def local_summary(days, sort):
    files = recent_files(days)
    paths = {path for _, path in files}
    scanner = tracker.Scanner(read_cache=False)
    scanner.scan(days, files=files, persist=False)
    rows = [row for row in scanner.sessions(days) if row["path"] in paths]
    sessions = [row for row in rows if not row.get("error")]
    sessions.sort(key=lambda row: (row.get(SORT_FIELDS[sort]) or 0, row["updated"]), reverse=True)
    visible = sessions[:SESSION_LIMIT]
    codex_ids = {row["id"] for row in visible if row["agent"] == "codex" and row.get("recorded_id")}
    titles = codex_saved_titles(codex_ids)
    titles.update(orca_conversation_titles(codex_ids))
    return {"sessions": [session_summary(row, titles) for row in visible],
            "count": len(sessions), "unreadable": len(rows) - len(sessions),
            **{field: sum(row.get(field) or 0 for row in sessions)
               for field in ("input", "output", "cached")}}


def trace_spans(rows):
    """Keep recent operations and their recorded ancestors together."""
    by_id = {row["id"]: row for row in rows}
    timed = [row for row in rows if row["offsetMs"] is not None]
    elapsed = max((row["offsetMs"] + (row["durationMs"] or 0) for row in timed), default=None)
    chosen = set()
    for row in sorted(rows, key=lambda row: (row["offsetMs"] is not None, row["offsetMs"] or 0, row["id"]), reverse=True):
        chain = set()
        while row is not None and row["id"] not in chosen:
            if row["id"] in chain:
                break
            chain.add(row["id"])
            row = by_id.get(row["parentId"])
        if row is not None and row["id"] in chain:
            continue
        if len(chosen) + len(chain) <= SPAN_LIMIT:
            chosen.update(chain)
        if len(chosen) == SPAN_LIMIT:
            break
    return {"spanCount": len(rows), "elapsedMs": elapsed, "spans": [row for row in rows if row["id"] in chosen]}


def grouped_sessions(path, selected, files):
    """Resolve only unique metadata IDs. Follow the full recorded lineage from the selection."""
    ct = tracker.ct
    by_id = defaultdict(list)
    children = defaultdict(list)
    for file in files:
        meta = ct.first_meta(file) if file != path else {
            "id": selected["id"], "parent_thread_id": selected["parent"],
        }
        if isinstance(meta.get("id"), str) and meta["id"]:
            by_id[meta["id"]].append(file)
            parent, _ = ct.parent_of(meta)
            if isinstance(parent, str) and parent:
                children[parent].append(meta["id"])

    root = selected["id"]
    ancestors = {root}
    parent = selected["parent"]
    incomplete = len(by_id[root]) != 1
    while parent:
        if parent in ancestors or len(by_id[parent]) != 1:
            incomplete = True
            break
        root = parent
        ancestors.add(root)
        parent, _ = ct.parent_of(ct.first_meta(by_id[root][0]))
    if incomplete:
        return [selected], True

    sessions = []
    seen = set()
    queue = deque([root])
    while queue:
        session_id = queue.popleft()
        if session_id in seen or len(by_id[session_id]) != 1:
            incomplete = True
            continue
        seen.add(session_id)
        file = by_id[session_id][0]
        try:
            session = selected if file == path else ct.parse(file)
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            incomplete = True
            continue
        if session["id"] != session_id:
            incomplete = True
            continue
        sessions.append(session)
        queue.extend(children[session_id])
    return sessions, incomplete


def trace_details(sessions, key, reference, lineage_incomplete):
    rows = []
    requests = []
    turns = {}
    turn_parents = []
    stamps = []

    def add(kind, group, label, start, end=None, parent=None, **usage):
        duration = (end - start) // 1000 if start is not None and end is not None and end >= start else None
        row = {"id": len(rows) + 1, "parentId": parent, "kind": kind, "group": group, "label": label,
               "offsetMs": None, "durationMs": duration, **usage}
        rows.append(row)
        stamps.append(start)
        return row

    for index, session in enumerate(sessions):
        group = f"Subagent {index + int(bool(sessions[0]['parent']))}" if session["parent"] else "Lead"
        for number, turn in enumerate(session["turns"], 1):
            row = add("turn", group, f"Turn {number}", turn["start"], turn["recorded_end"])
            turns[(session["id"], turn["id"])] = row["id"]
            if session["parent"] and turn["parent"]:
                turn_parents.append((row, (session["parent"], turn["parent"])))
        for span in session["spans"]:
            if span["kind"] not in {"model", "tool"}:
                continue
            parent = turns.get((session["id"], span["turn"]))
            if span["kind"] == "model":
                # token_count is recorded after work in many Codex logs. Plot the
                # observation itself. The next response is not its end time.
                label = f"model request {span['n']}"
                usage = {"input": span["ctx"], "output": span["recorded_output"], "cached": span["cached"]}
                row = add("model", group, label, span["start"], parent=parent, **usage)
                requests.append((row, f"{group} · {label}", usage))
            else:
                label = span["tool"] if span["tool"] in tracker.ct.COORD_TOOLS else span["cat"]
                start = span["logged_start"]
                add("tool", group, label, start if start is not None else span["end"],
                    span["end"] if start is not None else None, parent,
                    added=(span["item"] or {}).get("tok"), resent=(span["item"] or {}).get("carry"))

    for row, parent in turn_parents:
        # Both the worker's parent session and its parent turn must agree.
        row["parentId"] = turns.get(parent)
    origin = min((stamp for stamp in stamps if stamp is not None), default=0)
    for row, stamp in zip(rows, stamps):
        if stamp is not None:
            row["offsetMs"] = (stamp - origin) // 1000
    requests = [{"label": label, "offsetMs": row["offsetMs"], **usage} for row, label, usage in requests]
    requests.sort(key=lambda row: (row["offsetMs"] is not None, row["offsetMs"] or 0))
    timeline = tracker.codex_timeline(sessions)

    def total(field):
        values = [request[field] for request in requests]
        return sum(values) if all(type(value) is int and value >= 0 for value in values) else None

    return {"key": key, "sessionRef": reference, "lineageIncomplete": lineage_incomplete,
            **{field: total(field) for field in ("input", "output", "cached")},
            "requestCount": len(requests), "requests": requests[-REQUEST_LIMIT:],
            "categories": [{"name": row["cat"], "added": row["added"], "resent": row["resent"]}
                           for row in timeline["categories"]], **trace_spans(rows)}


def simple_trace_details(data, agent, key, reference):
    rows = []
    requests = []
    turns = {}
    stamps = []
    group = "Pi" if agent == "pi" else "Antigravity"

    def add(kind, label, start, end=None, parent=None, **usage):
        duration = (end - start) if start is not None and end is not None and end >= start else None
        row = {"id": len(rows) + 1, "parentId": parent, "kind": kind, "group": group, "label": label,
               "offsetMs": None, "durationMs": duration, **usage}
        rows.append(row)
        stamps.append(start)
        return row

    for number, turn in enumerate(data["turns"], 1):
        row = add("turn", f"Turn {number}", turn["start"], turn["end"])
        turns[turn["id"]] = row["id"]
    for span in data["spans"]:
        parent = turns.get(span["turn"])
        if span["kind"] == "model":
            label = f"model request {span['n']}"
            usage = {"input": span["ctx"], "output": span["out"], "cached": span["cached"]}
            row = add("model", label, span["start"], parent=parent, **usage)
            requests.append((row, f"{group} · {label}", usage))
        else:
            add("tool", span["cat"], span["start"], span["end"], parent)

    origin = min((stamp for stamp in stamps if stamp is not None), default=0)
    for row, stamp in zip(rows, stamps):
        if stamp is not None:
            row["offsetMs"] = stamp - origin
    requests = [{"label": label, "offsetMs": row["offsetMs"], **usage} for row, label, usage in requests]
    requests.sort(key=lambda row: (row["offsetMs"] is not None, row["offsetMs"] or 0))

    def total(field):
        values = [request[field] for request in requests]
        return sum(values) if all(type(value) is int and value >= 0 for value in values) else None

    return {"key": key, "sessionRef": reference, "lineageIncomplete": False,
            **{field: total(field) for field in ("input", "output", "cached")},
            "requestCount": len(requests), "requests": requests[-REQUEST_LIMIT:],
            "categories": [], **trace_spans(rows)}


def local_trace(key, reference):
    for agent, root_raw, pattern, parser in (
        ("pi", tracker.PI_SESSIONS, os.path.join(tracker.PI_SESSIONS, "*", "*.jsonl"), tracker.pi_trace_data),
        ("antigravity", tracker.ANTIGRAVITY_BRAIN,
         os.path.join(tracker.ANTIGRAVITY_BRAIN, "*", ".system_generated", "logs", "transcript.jsonl"),
         tracker.antigravity_trace_data),
    ):
        root = os.path.realpath(root_raw)
        path = next((file for file in glob.glob(pattern) if session_key(file) == key), None)
        if path is None:
            continue
        if not Path(os.path.realpath(path)).is_relative_to(root):
            return {"error": f"The selected log resolves outside the configured {agent} sessions folder."}
        try:
            data = parser(path)
        except OSError:
            return {"error": f"The selected {agent} log could not be opened."}
        except (ValueError, TypeError, AttributeError, KeyError):
            return {"error": f"The selected {agent} log has an unsupported or damaged record."}
        if session_reference(data["id"]) != reference:
            return {"error": "The session in this file changed. Return to Sessions and refresh."}
        if not data["turns"] and not data["spans"]:
            return {"error": "The selected log contains no readable turn, model usage, or tool events."}
        return {"data": simple_trace_details(data, agent, key, reference)}

    ct = tracker.ct
    root = os.path.realpath(ct.SESSIONS)
    try:
        with os.scandir(root):
            pass
    except FileNotFoundError:
        return {"error": "The Codex sessions folder was not found. Check CODEX_SESSIONS or CODEX_HOME."}
    except OSError:
        return {"error": "Orca could not read the Codex sessions folder. Check its permissions."}

    files = ct.rollouts()
    path = next((file for file in files if session_key(file) == key), None)
    if path is None:
        return {"error": "The selected Codex log was moved or removed. Return to Sessions and refresh."}

    def within_root(file):
        return Path(os.path.realpath(file)).is_relative_to(root)

    if not within_root(path):
        return {"error": "The selected log resolves outside the configured Codex sessions folder."}
    try:
        selected = ct.parse(path)
    except FileNotFoundError:
        return {"error": "The selected Codex log was moved or removed. Return to Sessions and refresh."}
    except PermissionError:
        return {"error": "Orca does not have permission to read the selected Codex log."}
    except OSError:
        return {"error": "The selected Codex log could not be opened by the operating system."}
    except (ValueError, TypeError, AttributeError, KeyError):
        return {"error": "The selected Codex log has an unsupported or damaged record."}
    if not selected["recorded_id"]:
        return {"error": "The selected log has no readable Codex session ID."}
    if session_reference(selected["id"]) != reference:
        return {"error": "The Codex session in this file changed. Return to Sessions and refresh."}

    if not selected["turns"] and not any(span["kind"] in {"model", "tool"} for span in selected["spans"]):
        return {"error": "The selected Codex log contains no readable turn, model usage, or tool events."}
    sessions, incomplete = grouped_sessions(path, selected, [file for file in files if within_root(file)])
    return {"data": trace_details(sessions, key, reference, incomplete)}


def open_web_dashboard():
    try:
        port = int(os.environ.get("AGENT_SESSIONS_PORT", tracker.DEFAULT_PORT))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        return {"error": "Set AGENT_SESSIONS_PORT to a port between 1 and 65535."}

    url = f"http://127.0.0.1:{port}/"
    version = tracker.running_version(port)
    if version is not None and version != tracker.WEB_API_VERSION:
        return {"error": f"An older dashboard is running on port {port}. Stop it or set another AGENT_SESSIONS_PORT."}
    if version is None:
        detached = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                    if os.name == "nt" else {"start_new_session": True})
        try:
            server = subprocess.Popen(
                [sys.executable, "-B", str(tracker_path), "--port", str(port), "--no-open"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                **detached,
            )
        except OSError:
            return {"error": "Could not start the local dashboard."}

        deadline = time.monotonic() + 5
        while tracker.running_version(port) != tracker.WEB_API_VERSION:
            if server.poll() is not None:
                return {"error": f"Could not start the dashboard on port {port}. Check whether the port is in use."}
            if time.monotonic() >= deadline:
                server.terminate()
                return {"error": "The local dashboard did not start in time. Try again."}
            time.sleep(0.1)

    try:
        if webbrowser.open(url):
            return {"data": None}
    except OSError:
        pass
    return {"error": f"Could not open your browser. Open {url} manually."}


def main():
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="command", required=True)
    summary = subcommands.add_parser("summary")
    summary.add_argument("days", type=int, choices=(1, 7, 30))
    summary.add_argument("sort", choices=SORT_FIELDS)
    trace = subcommands.add_parser("trace")
    trace.add_argument("key")
    trace.add_argument("reference")
    subcommands.add_parser("open-web")
    args = parser.parse_args()
    if sys.version_info < (3, 9):
        return 3
    if args.command == "summary":
        result = {"data": local_summary(args.days, args.sort)}
    elif args.command == "trace":
        if not all(re.fullmatch(r"[0-9a-f]{64}", value) for value in (args.key, args.reference)):
            parser.error("invalid session reference")
        result = local_trace(args.key, args.reference)
    else:
        result = open_web_dashboard()
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
