"""v0.5 tests: the read-only web view (src/web.py).

Covers the v0.5 acceptance criteria:
  PARITY   - every screen renders the same state the dashboard queries
             return for the same database (no new data logic).
  READ-ONLY- the web layer cannot modify the database: the file hash is
             identical before/after rendering every screen and after a
             full HTTP click-through, and a write attempted through the
             web layer's own connection raises OperationalError.
  LOCALHOST- serve() refuses any non-localhost bind.
  METHODS  - non-GET requests are refused (405); unknown paths 404.

Seeding uses only the public v0.2-v0.4 API, mirroring test_v04's flows.
Note: src.web points the data modules' ``connect`` at a read-only
variant while serving; these tests save and restore the originals so
other test modules in the same process are unaffected.

Temp SQLite database; stdlib unittest only.
"""

import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import (
    audit,
    completion,
    db,
    evidence,
    intake,
    people,
    projects,
    queries,
    review,
    tasks,
    web,
)


def _hash(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class WebViewTest(unittest.TestCase):
    def setUp(self):
        # Save the data modules' real connect() before web replaces it.
        self._real_connects = {
            mod: mod.connect
            for mod in (queries, audit, evidence, projects, intake)
        }
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.manager = people.add_person(
            self.db_path, "Jane Doe", "Manager", "jane@example.com"
        )
        self.worker = people.add_person(
            self.db_path, "Sam Lee", "Employee", "sam@example.com"
        )
        self.project = projects.add_project(
            self.db_path, "Web View Demo", owner_id=self.manager
        )

        # One task per bucket the screens render.
        self.outstanding = tasks.add_task(
            self.db_path, self.project, "Outstanding task"
        )
        tasks.assign_task(
            self.db_path, self.outstanding, self.worker, actor_id=self.manager
        )
        self.in_review, _ = self._submitted("Review task")
        review.start_review(self.db_path, self.in_review, self.manager)

        self.completed, _ = self._submitted("Completed task")
        review.start_review(self.db_path, self.completed, self.manager)
        review.accept_review(self.db_path, self.completed, self.manager)
        completion.complete_task(
            self.db_path, self.completed, actor_id=self.worker
        )

        self.verified, ev = self._submitted("Verified task")
        review.start_review(self.db_path, self.verified, self.manager)
        review.accept_review(self.db_path, self.verified, self.manager)
        completion.complete_task(self.db_path, self.verified, actor_id=self.worker)
        evidence.verify_evidence(self.db_path, ev, verified_by=self.manager)
        completion.verify_task(self.db_path, self.verified, self.manager)

        self.rejected, _ = self._submitted("Rejected task")
        review.start_review(self.db_path, self.rejected, self.manager)
        review.reject_review(
            self.db_path, self.rejected, self.manager, "does not meet spec"
        )

    def _submitted(self, title):
        task = tasks.add_task(self.db_path, self.project, title)
        tasks.assign_task(self.db_path, task, self.worker, actor_id=self.manager)
        tasks.update_task_status(
            self.db_path, task, "In Progress", actor_id=self.worker
        )
        eid = evidence.submit_evidence(
            self.db_path, task, submitted_by=self.worker,
            evidence_type="document", url_or_path="/tmp/docs.pdf",
        )
        return task, eid

    def tearDown(self):
        for mod, fn in self._real_connects.items():
            mod.connect = fn
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    # -- parity ------------------------------------------------------------

    def test_overview_matches_project_summary(self):
        summary = queries.project_summary(self.db_path, self.project)
        page = web.render_overview(self.db_path)
        self.assertIn("Web View Demo", page)
        for status, n in summary["task_counts"].items():
            self.assertIn(f"<td>{status}</td><td>{n}</td>", page)
        self.assertIn("Outstanding task", page)

    def test_review_queue_matches_submitted_query(self):
        expected = {t["title"] for t in queries.submitted_tasks(self.db_path)}
        self.assertEqual(expected, {"Review task"})
        page = web.render_review_queue(self.db_path)
        self.assertIn("Review task", page)
        self.assertNotIn("Outstanding task", page)
        self.assertNotIn("Completed task", page)

    def test_evidence_index_matches_bucket_queries(self):
        page = web.render_evidence_index(self.db_path)
        for title in ("Completed task", "Verified task", "Rejected task"):
            self.assertIn(title, page)
        self.assertNotIn("Outstanding task", page)
        self.assertNotIn("Review task", page)

    def test_evidence_detail_shows_evidence_and_audit(self):
        page = web.render_evidence_task(self.db_path, self.verified)
        self.assertIsNotNone(page)
        self.assertIn("document", page)
        self.assertIn("/tmp/docs.pdf", page)
        self.assertIn("Verified", page)  # audit trail reaches Verified
        self.assertIsNone(web.render_evidence_task(self.db_path, "no-such-id"))

    # -- read-only ---------------------------------------------------------

    def test_rendering_never_modifies_database(self):
        before = _hash(self.db_path)
        web.render_overview(self.db_path)
        web.render_review_queue(self.db_path)
        web.render_evidence_index(self.db_path)
        web.render_evidence_task(self.db_path, self.verified)
        self.assertEqual(_hash(self.db_path), before)

    def test_web_connection_refuses_writes(self):
        conn = web._readonly_connect(self.db_path)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute(
                    "INSERT INTO people (id, name, role) VALUES ('x', 'X', 'Employee')"
                )
        finally:
            conn.close()

    # -- HTTP layer --------------------------------------------------------

    def test_http_round_trip_and_guards(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), web.make_handler(self.db_path)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        before = _hash(self.db_path)
        try:
            for path in ("/", "/review", "/evidence",
                         f"/evidence/task?id={self.verified}"):
                with urllib.request.urlopen(base + path, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(base + "/nope", timeout=5)
            self.assertEqual(ctx.exception.code, 404)
            req = urllib.request.Request(base + "/", data=b"x", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 405)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(_hash(self.db_path), before)

    def test_serve_refuses_non_localhost(self):
        with self.assertRaises(ValueError):
            web.serve(self.db_path, host="0.0.0.0", port=0)


if __name__ == "__main__":
    unittest.main()
