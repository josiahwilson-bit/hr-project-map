"""Edge tests for src/intake.py — the direct intake API.

test_v04 pins the intake lifecycle happy paths (creation, approval
creating exactly one project, rejection, list filters). This file
pins the direct-API edges that suite covers only indirectly:

  * get_intake on an unknown id returns None (it does not raise);
  * list_intakes with a status outside INTAKE_STATUSES raises,
    naming the offending status;
  * create_intake stores title/scope stripped of surrounding
    whitespace and defaults description to None;
  * approve/reject on an unknown intake raise, naming the id;
  * approve/reject by an unknown or inactive person raise and
    leave the intake Pending — and a failed approval creates
    NO project;
  * decided intakes are terminal in both directions: a rejected
    intake cannot be rejected again, and an approved intake
    cannot be rejected;
  * reject_intake stores the reason stripped.

Local tree only; temp SQLite database; stdlib unittest only;
synthetic data only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import db, intake, people, projects


class IntakeEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.manager = people.add_person(
            self.db_path, "Jane Doe", "Manager", "jane@example.com")
        self.worker = people.add_person(
            self.db_path, "Sam Lee", "Employee", "sam@example.com")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _intake(self, title="Portal refresh", scope="Redesign login"):
        return intake.create_intake(self.db_path, title, scope, self.worker)

    def test_get_intake_unknown_id_returns_none(self):
        self.assertIsNone(intake.get_intake(self.db_path, "no-such-intake"))

    def test_list_intakes_invalid_status_raises_naming_it(self):
        with self.assertRaises(ValueError) as cm:
            intake.list_intakes(self.db_path, "Archived")
        self.assertIn("Archived", str(cm.exception))

    def test_create_strips_title_and_scope_and_defaults_description(self):
        iid = intake.create_intake(
            self.db_path, "  Portal refresh  ", "  Redesign login  ",
            self.worker)
        row = intake.get_intake(self.db_path, iid)
        self.assertEqual(row["title"], "Portal refresh")
        self.assertEqual(row["scope"], "Redesign login")
        self.assertIsNone(row["description"])
        self.assertIsNone(row["decided_by"])
        self.assertIsNone(row["decided_at"])

    def test_approve_unknown_intake_raises_naming_id(self):
        with self.assertRaises(ValueError) as cm:
            intake.approve_intake(self.db_path, "no-such-intake", self.manager)
        self.assertIn("no-such-intake", str(cm.exception))

    def test_reject_unknown_intake_raises_naming_id(self):
        with self.assertRaises(ValueError) as cm:
            intake.reject_intake(
                self.db_path, "no-such-intake", self.manager, "reason")
        self.assertIn("no-such-intake", str(cm.exception))

    def test_approve_by_unknown_approver_leaves_pending_no_project(self):
        iid = self._intake()
        before = len(projects.list_projects(self.db_path))
        with self.assertRaises(ValueError):
            intake.approve_intake(self.db_path, iid, "no-such-person")
        self.assertEqual(intake.get_intake(self.db_path, iid)["status"],
                         "Pending")
        self.assertEqual(len(projects.list_projects(self.db_path)), before)

    def test_approve_by_inactive_approver_leaves_pending_no_project(self):
        people.set_active(self.db_path, self.manager, False)
        iid = self._intake()
        before = len(projects.list_projects(self.db_path))
        with self.assertRaises(ValueError):
            intake.approve_intake(self.db_path, iid, self.manager)
        self.assertEqual(intake.get_intake(self.db_path, iid)["status"],
                         "Pending")
        self.assertEqual(len(projects.list_projects(self.db_path)), before)

    def test_reject_by_unknown_decider_leaves_pending(self):
        iid = self._intake()
        with self.assertRaises(ValueError):
            intake.reject_intake(self.db_path, iid, "no-such-person", "no")
        self.assertEqual(intake.get_intake(self.db_path, iid)["status"],
                         "Pending")

    def test_rejected_intake_cannot_be_rejected_again(self):
        iid = self._intake()
        intake.reject_intake(self.db_path, iid, self.manager, "Out of scope")
        with self.assertRaises(ValueError):
            intake.reject_intake(self.db_path, iid, self.manager, "Again")
        row = intake.get_intake(self.db_path, iid)
        self.assertEqual(row["decision_reason"], "Out of scope")

    def test_approved_intake_cannot_be_rejected(self):
        iid = self._intake()
        intake.approve_intake(self.db_path, iid, self.manager)
        with self.assertRaises(ValueError):
            intake.reject_intake(self.db_path, iid, self.manager, "Too late")
        self.assertEqual(intake.get_intake(self.db_path, iid)["status"],
                         "Approved")

    def test_reject_stores_reason_stripped(self):
        iid = self._intake()
        intake.reject_intake(
            self.db_path, iid, self.manager, "  Out of scope  ")
        self.assertEqual(
            intake.get_intake(self.db_path, iid)["decision_reason"],
            "Out of scope")


if __name__ == "__main__":
    unittest.main()
