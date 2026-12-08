"""Web intake list tests: the /intakes screen (src/web.py).

Covers the Web Intake List Spec v0.1 acceptance criteria:
  PARITY   - the web route returns the same record set, order, and
             fields as `hrpm intake list` for the same database, with
             and without the --status filter.
  EMPTY    - an empty intake list renders the CLI's "No intakes."
  ERRORS   - an invalid status filter is a controlled error (the same
             ValueError the CLI path raises; HTTP 400), never a crash
             or a silent empty list.
  MALFORMED- a record that cannot be rendered is surfaced as an
             explicit notice row, never silently omitted.
  READ-ONLY- rendering and HTTP reads never modify the database file;
             POST to /intakes is refused (405).

The CLI side of the parity checks runs the real `hrpm` script in a
subprocess against the same database file.

Note: src.web points the data modules' ``connect`` at a read-only
variant while rendering; these tests save and restore the originals
so other test modules in the same process are unaffected.

Temp SQLite database; stdlib unittest only.
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, evidence, intake, people, projects, queries, web

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HRPM = os.path.join(ROOT, "hrpm")

_CLI_LINE = re.compile(
    r"^(\S+)\s+(.*?)\s+(Pending|Approved|Rejected)\s+requester=(\S+)$"
)
_WEB_ROW = re.compile(
    r"<tr><td>([^<]+)</td><td>([^<]*)</td><td>([^<]+)</td><td>([^<]+)</td></tr>"
)


def _hash(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _cli_intake_list(db_path, status=None):
    """Run `hrpm intake list` and parse its lines into tuples."""
    cmd = [sys.executable, HRPM, "--db", db_path, "intake", "list"]
    if status is not None:
        cmd += ["--status", status]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    rows = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line or line == "No intakes.":
            continue
        m = _CLI_LINE.match(line)
        assert m, f"unparseable CLI line: {line!r}"
        rows.append((m.group(1), m.group(2), m.group(3), m.group(4)))
    return rows


def _web_intake_rows(page):
    """Parse the rendered /intakes table back into row tuples."""
    return _WEB_ROW.findall(page)


class WebIntakeListTest(unittest.TestCase):
    def setUp(self):
        # Save the data modules' real connect() before web replaces it.
        self._real_connects = {
            mod: mod.connect
            for mod in (queries, audit, evidence, projects, intake)
        }
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        from src import db

        db.init_db(self.db_path)
        self.requester = people.add_person(
            self.db_path, "Rita Requester", "Employee", "rita@example.com"
        )
        self.decider = people.add_person(
            self.db_path, "Dan Decider", "Manager", "dan@example.com"
        )
        # One intake per status, created in a known order (oldest first).
        self.pending = intake.create_intake(
            self.db_path, "Pending intake", "scope p", self.requester
        )
        self.approved = intake.create_intake(
            self.db_path, "Approved intake", "scope a", self.requester
        )
        intake.approve_intake(self.db_path, self.approved, self.decider)
        self.rejected = intake.create_intake(
            self.db_path, "Rejected intake", "scope r", self.requester
        )
        intake.reject_intake(
            self.db_path, self.rejected, self.decider, "out of scope"
        )
        # A title longer than the CLI's 28-char display truncation.
        self.long_title = "A very long intake title exceeding the CLI cut"
        self.long = intake.create_intake(
            self.db_path, self.long_title, "scope l", self.requester
        )

    def tearDown(self):
        for mod, fn in self._real_connects.items():
            mod.connect = fn
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    # -- parity ------------------------------------------------------------

    def test_web_matches_cli_unfiltered(self):
        cli_rows = _cli_intake_list(self.db_path)
        web_rows = _web_intake_rows(web.render_intakes(self.db_path))
        self.assertEqual(len(cli_rows), 4)
        self.assertEqual(len(web_rows), len(cli_rows))
        for (cid, ctitle, cstatus, creq), (wid, wtitle, wstatus, wreq) in zip(
            cli_rows, web_rows
        ):
            self.assertEqual(wid, cid)            # same records, same order
            self.assertEqual(wstatus, cstatus)    # same status
            self.assertEqual(wreq, creq)          # same requester
            self.assertTrue(wtitle.startswith(ctitle))  # CLI truncates at 28
        self.assertIn(self.long_title, web.render_intakes(self.db_path))

    def test_web_matches_cli_filtered(self):
        for status in ("Pending", "Approved", "Rejected"):
            cli_rows = _cli_intake_list(self.db_path, status=status)
            web_rows = _web_intake_rows(
                web.render_intakes(self.db_path, status=status)
            )
            self.assertEqual(
                [(r[0], r[2], r[3]) for r in web_rows],
                [(r[0], r[2], r[3]) for r in cli_rows],
                f"status={status}",
            )
            self.assertTrue(all(r[2] == status for r in web_rows))

    # -- empty / errors ------------------------------------------------------

    def test_empty_list(self):
        from src import db

        empty_db = os.path.join(self.tmpdir, "empty.db")
        db.init_db(empty_db)
        page = web.render_intakes(empty_db)
        self.assertIn("No intakes.", page)
        proc = subprocess.run(
            [sys.executable, HRPM, "--db", empty_db, "intake", "list"],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.stdout.strip(), "No intakes.")

    def test_invalid_status_is_controlled_error(self):
        with self.assertRaises(ValueError):
            intake.list_intakes(self.db_path, status="Bogus")
        with self.assertRaises(ValueError):
            web.render_intakes(self.db_path, status="Bogus")
        # The CLI rejects the same value before listing anything.
        proc = subprocess.run(
            [sys.executable, HRPM, "--db", self.db_path, "intake", "list",
             "--status", "Bogus"],
            check=False, capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(proc.returncode, 0)

    # -- malformed records ---------------------------------------------------

    def test_malformed_record_is_surfaced_not_omitted(self):
        good = {
            "id": "abcdef1234567890", "title": "Good intake",
            "status": "Pending", "requester_id": "fedcba9876543210",
        }
        broken = {  # no 'title' key: cannot be rendered as a record row
            "id": "12345678abcdef00",
            "status": "Pending", "requester_id": "fedcba9876543210",
        }
        html_out = web._intake_rows([good, broken])
        self.assertIn("Good intake", html_out)
        self.assertIn("12345678", html_out)  # named in the notice
        self.assertIn("could not be displayed", html_out)

    # -- read-only -----------------------------------------------------------

    def test_rendering_never_modifies_database(self):
        before = _hash(self.db_path)
        web.render_intakes(self.db_path)
        web.render_intakes(self.db_path, status="Pending")
        web.render_intakes(self.db_path, status="Approved")
        self.assertEqual(_hash(self.db_path), before)

    # -- HTTP layer ----------------------------------------------------------

    def test_http_round_trip_and_guards(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), web.make_handler(self.db_path)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        before = _hash(self.db_path)
        try:
            with urllib.request.urlopen(base + "/intakes", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                page = resp.read().decode("utf-8")
            self.assertIn("Pending intake", page)
            self.assertIn("Approved intake", page)
            with urllib.request.urlopen(
                base + "/intakes?status=Pending", timeout=5
            ) as resp:
                self.assertEqual(resp.status, 200)
                filtered = resp.read().decode("utf-8")
            self.assertIn("Pending intake", filtered)
            self.assertNotIn("Approved intake", filtered)
            # Invalid filter: controlled 400, not a crash or silent 200.
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(
                    base + "/intakes?status=Bogus", timeout=5
                )
            self.assertEqual(ctx.exception.code, 400)
            # No writes: POST is refused like every other route.
            req = urllib.request.Request(
                base + "/intakes", data=b"x", method="POST"
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 405)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(_hash(self.db_path), before)


if __name__ == "__main__":
    unittest.main()
