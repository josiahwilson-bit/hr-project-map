"""Read-only web view for the HR-PM Map (v0.5).

Standard library only (http.server). This module renders three screens
over the existing read-only dashboard queries (src/queries.py), the
review workflow state, and the append-only audit trail (src/audit.py):

  /            Overview        - per-project summary + outstanding tasks
  /review      Review queue    - tasks Submitted / Under Review
  /evidence    Evidence        - Completed / Verified / Rejected tasks,
                                 each linking to /evidence/task?id=...
                                 with its evidence records and audit trail
  /intakes     Intake list     - staged project requests, optionally
                                 filtered with ?status=Pending|Approved|
                                 Rejected (the `hrpm intake list` view)

Safety shape (by construction, not by convention):

  * The database is opened READ-ONLY (SQLite URI ``mode=ro``). The
    query modules used here imported ``connect`` from src.db; this
    module replaces those references with a read-only variant before
    serving, so the web process holds no write path at all. Any stray
    write attempt raises sqlite3.OperationalError instead of landing.
  * The server binds 127.0.0.1 only. ``serve()`` refuses any other host.
  * Only GET is implemented; every other method returns 405.
  * No new queries and no schema changes: rendering calls the existing
    functions in src/queries.py, src/audit.py, src/evidence.py,
    src/projects.py and src/intake.py and nothing else.

Run it with:

    python -m src.web --db hrpm.db [--port 8765]
"""

import argparse
import html
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import audit as _audit
from . import evidence as _evidence
from . import intake as _intake
from . import projects as _projects
from . import queries as _queries

LOCALHOST_HOSTS = ("127.0.0.1", "localhost", "::1")


def _readonly_connect(path):
    """Open SQLite strictly read-only (mode=ro), rows as sqlite3.Row."""
    uri = "file:" + quote(str(path)) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _force_readonly():
    """Point every data module this layer calls at the read-only connect."""
    for module in (_queries, _audit, _evidence, _projects, _intake):
        module.connect = _readonly_connect


# ---------------------------------------------------------------------------
# Rendering (pure functions of the database state - directly testable)
# ---------------------------------------------------------------------------

def _esc(value):
    return html.escape("" if value is None else str(value))


def _page(title, body):
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{_esc(title)} - HR-PM Map</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:2rem;max-width:60rem}"
        "table{border-collapse:collapse;margin:1rem 0}td,th{border:1px solid #ccc;"
        "padding:.3rem .6rem;text-align:left}nav a{margin-right:1rem}</style>"
        "</head><body>"
        "<nav><a href=\"/\">Overview</a><a href=\"/review\">Review queue</a>"
        "<a href=\"/evidence\">Evidence &amp; audit</a>"
        "<a href=\"/intakes\">Intakes</a></nav>"
        f"<h1>{_esc(title)}</h1>{body}</body></html>"
    )


def _task_rows(tasks, link_evidence=False):
    if not tasks:
        return "<p>None.</p>"
    rows = []
    for t in tasks:
        title = _esc(t["title"])
        if link_evidence:
            title = f"<a href=\"/evidence/task?id={_esc(t['id'])}\">{title}</a>"
        rows.append(
            "<tr>"
            f"<td>{title}</td>"
            f"<td>{_esc(t.get('project_name'))}</td>"
            f"<td>{_esc(t['status'])}</td>"
            f"<td>{_esc(t.get('assignee_id'))}</td>"
            f"<td>{_esc(t.get('due_date'))}</td>"
            "</tr>"
        )
    return (
        "<table><tr><th>Task</th><th>Project</th><th>Status</th>"
        "<th>Assignee</th><th>Due</th></tr>" + "".join(rows) + "</table>"
    )


def render_overview(db_path):
    """Screen 1: per-project summary + outstanding tasks. Read-only."""
    _force_readonly()
    parts = []
    for project in _projects.list_projects(db_path):
        summary = _queries.project_summary(db_path, project["id"])
        counts = summary["task_counts"]
        count_rows = "".join(
            f"<tr><td>{_esc(status)}</td><td>{n}</td></tr>"
            for status, n in sorted(counts.items())
        )
        parts.append(
            f"<h2>{_esc(summary['project_name'])}</h2>"
            f"<p>Status: {_esc(summary['project_status'])} &middot; "
            f"Milestones: {summary['milestone_count']} &middot; "
            f"Outstanding: {summary['outstanding']}</p>"
            "<table><tr><th>Task status</th><th>Count</th></tr>"
            + count_rows + "</table>"
        )
    parts.append("<h2>Outstanding tasks (all projects)</h2>")
    parts.append(_task_rows(_queries.outstanding_tasks(db_path)))
    return _page("Overview", "".join(parts))


def render_review_queue(db_path):
    """Screen 2: tasks awaiting a human review decision. Read-only."""
    _force_readonly()
    tasks = _queries.submitted_tasks(db_path)
    body = (
        "<p>Tasks in Submitted or Under Review. Decisions are made in "
        "the CLI review workflow; this screen only reports them.</p>"
        + _task_rows(tasks)
    )
    return _page("Review queue", body)


def render_evidence_index(db_path):
    """Screen 3 (index): Completed / Verified / Rejected tasks. Read-only."""
    _force_readonly()
    parts = []
    for label, fn in (
        ("Completed", _queries.completed_tasks),
        ("Verified", _queries.verified_tasks),
        ("Rejected", _queries.rejected_tasks),
    ):
        parts.append(f"<h2>{label}</h2>")
        parts.append(_task_rows(fn(db_path), link_evidence=True))
    return _page("Evidence & audit", "".join(parts))


def render_evidence_task(db_path, task_id):
    """Screen 3 (detail): one task's evidence records + audit trail."""
    _force_readonly()
    matches = _queries.semantic_search(db_path, {})
    task = next((t for t in matches if t["id"] == task_id), None)
    if task is None:
        return None
    ev_rows = _evidence.list_evidence_for_task(db_path, task_id)
    if ev_rows:
        ev_html = (
            "<table><tr><th>Type</th><th>Reference</th><th>Submitted by</th>"
            "<th>Submitted at</th><th>Verified by</th><th>Verified at</th></tr>"
            + "".join(
                "<tr>"
                f"<td>{_esc(e['evidence_type'])}</td>"
                f"<td>{_esc(e.get('url_or_path'))}</td>"
                f"<td>{_esc(e['submitted_by'])}</td>"
                f"<td>{_esc(e['submitted_at'])}</td>"
                f"<td>{_esc(e.get('verified_by'))}</td>"
                f"<td>{_esc(e.get('verified_at'))}</td>"
                "</tr>"
                for e in ev_rows
            )
            + "</table>"
        )
    else:
        ev_html = "<p>No evidence records.</p>"
    events = _audit.get_events(db_path, entity_type="task", entity_id=task_id)
    if events:
        audit_html = (
            "<table><tr><th>Timestamp</th><th>From</th><th>To</th>"
            "<th>Actor</th><th>Note</th></tr>"
            + "".join(
                "<tr>"
                f"<td>{_esc(ev['timestamp'])}</td>"
                f"<td>{_esc(ev.get('prev_state'))}</td>"
                f"<td>{_esc(ev['new_state'])}</td>"
                f"<td>{_esc(ev.get('actor_id'))}</td>"
                f"<td>{_esc(ev.get('note'))}</td>"
                "</tr>"
                for ev in events
            )
            + "</table>"
        )
    else:
        audit_html = "<p>No audit events.</p>"
    body = (
        f"<p>Project: {_esc(task.get('project_name'))} &middot; "
        f"Status: {_esc(task['status'])}</p>"
        f"<h2>Evidence</h2>{ev_html}<h2>Audit trail</h2>{audit_html}"
    )
    return _page(f"Task: {task['title']}", body)


def _intake_rows(rows):
    """Render intake rows with exactly the fields `hrpm intake list`
    prints: short id, title, status, short requester id.

    A record that cannot be rendered (missing or malformed fields) is
    surfaced as an explicit notice row naming the record - it is never
    silently omitted from the list.
    """
    rendered = []
    for r in rows:
        try:
            rendered.append(
                "<tr>"
                f"<td>{_esc(r['id'][:8])}</td>"
                f"<td>{_esc(r['title'])}</td>"
                f"<td>{_esc(r['status'])}</td>"
                f"<td>{_esc(r['requester_id'][:8])}</td>"
                "</tr>"
            )
        except Exception as exc:  # noqa: BLE001 -- malformed record: say so, do not skip it
            rid = r.get("id") if isinstance(r, dict) else None
            rendered.append(
                "<tr><td colspan=\"4\">"
                f"Intake record {_esc(rid) if rid else '(unknown id)'} "
                f"could not be displayed: {_esc(exc)}"
                "</td></tr>"
            )
    return (
        "<table><tr><th>Intake</th><th>Title</th><th>Status</th>"
        "<th>Requester</th></tr>" + "".join(rendered) + "</table>"
    )


def render_intakes(db_path, status=None):
    """Screen 4: staged project requests (the `hrpm intake list` view).

    Same data, ordering (oldest first), and status filtering as the
    CLI: both call src/intake.py:list_intakes. An invalid status raises
    the same ValueError list_intakes raises for the CLI; the HTTP layer
    turns it into a controlled 400. Read-only.
    """
    _force_readonly()
    rows = _intake.list_intakes(db_path, status=status)
    parts = [
        ("<p>Staged project requests. Intake decisions are made in the "
         "CLI intake workflow; this screen only reports them.</p>")
    ]
    if status is not None:
        parts.append(f"<p>Status filter: {_esc(status)}</p>")
    if not rows:
        parts.append("<p>No intakes.</p>")
    else:
        parts.append(_intake_rows(rows))
    return _page("Intakes", "".join(parts))


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------

def make_handler(db_path):
    """Build a request handler class bound to one database path."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/":
                    body = render_overview(db_path)
                elif parsed.path == "/review":
                    body = render_review_queue(db_path)
                elif parsed.path == "/evidence":
                    body = render_evidence_index(db_path)
                elif parsed.path == "/evidence/task":
                    task_id = parse_qs(parsed.query).get("id", [None])[0]
                    body = (
                        render_evidence_task(db_path, task_id)
                        if task_id
                        else None
                    )
                elif parsed.path == "/intakes":
                    status = parse_qs(parsed.query).get("status", [None])[0]
                    body = render_intakes(db_path, status=status)
                else:
                    body = None
            except sqlite3.OperationalError:
                self._send(500, "Database unavailable or unreadable.")
                return
            except ValueError as exc:
                self._send(400, f"Invalid request: {html.escape(str(exc))}")
                return
            if body is None:
                self._send(404, "Not found.")
            else:
                self._send(200, body)

        def _reject(self):
            self._send(405, "Method not allowed: this view is read-only.")

        do_POST = _reject
        do_PUT = _reject
        do_DELETE = _reject
        do_PATCH = _reject

        def _send(self, code, text):
            payload = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass  # keep the console quiet

    return Handler


def serve(db_path, host="127.0.0.1", port=8765):
    """Serve the read-only view. Refuses any non-localhost bind."""
    if host not in LOCALHOST_HOSTS:
        raise ValueError(
            f"Refusing to bind {host!r}: the v0.5 web view is localhost-only."
        )
    _force_readonly()
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"HR-PM Map read-only view: http://{host}:{port}/ (db: {db_path})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="HR-PM Map v0.5 read-only web view (localhost only)."
    )
    parser.add_argument("--db", default="./hrpm.db", help="SQLite database path")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    serve(args.db, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
