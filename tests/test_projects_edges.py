"""Edge tests for src/projects.py (direct API).

Pins behavior the lifecycle suites cover only indirectly — projects.py
has no dedicated edge file, get_project is exercised only twice in the
whole suite and update_project_status only three times:

  * add_project refuses a blank name, a missing owner_id, and an
    unknown owner (naming the id); each refusal writes no project row
    and records no audit event.
  * add_project refuses a wholly unknown status (naming it), again
    writing nothing.
  * A successful add strips the name, defaults to "Proposed", stores
    description/owner verbatim, is readable back via get_project, and
    records NO audit event (creation is not a status transition).
  * get_project on an unknown id returns None; list_projects returns
    projects in creation order.
  * update_project_status on success changes the status and records
    exactly one audit event (entity_type "project", prev -> new, actor
    as passed); a same-status update is idempotent with NO audit
    event; an unknown project and an invalid status each raise naming
    the offending value, change nothing, and record no audit event.
  * Project statuses are the SIX lifecycle stages named in the
    projects.py docstrings and enforced by the projects table CHECK
    constraint in src/db.py ("Proposed", "Assigned", "In Progress",
    "Submitted", "Completed", "Verified"). Task-only stages from
    TASK_STATUSES ("Under Review", "Accepted", "Rejected") must
    therefore be refused with ValueError by both add_project and
    update_project_status.

Local tree only; temp SQLite database; stdlib unittest only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, db, people, projects


class ProjectsEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.owner = people.add_person(
            self.db_path, "Olivia Owner", "Manager", "olivia@example.com")
        self.actor = people.add_person(
            self.db_path, "Adam Actor", "Employee", "adam@example.com")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _add(self, name="Edge Project", **kwargs):
        kwargs.setdefault("owner_id", self.owner)
        return projects.add_project(self.db_path, name, **kwargs)

    # add_project: refusal paths write nothing and record no audit event
    def test_add_blank_name_refused_writes_nothing(self):
        with self.assertRaisesRegex(ValueError, "name is required"):
            self._add("   ")
        self.assertEqual(projects.list_projects(self.db_path), [])
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_add_missing_owner_refused_writes_nothing(self):
        with self.assertRaisesRegex(ValueError, "owner_id is required"):
            projects.add_project(self.db_path, "Orphan Project")
        self.assertEqual(projects.list_projects(self.db_path), [])
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_add_unknown_owner_refused_naming_id_writes_nothing(self):
        with self.assertRaisesRegex(ValueError, "no-such-person"):
            self._add(owner_id="no-such-person")
        self.assertEqual(projects.list_projects(self.db_path), [])
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_add_unknown_status_refused_naming_it_writes_nothing(self):
        with self.assertRaisesRegex(ValueError, "Archived"):
            self._add(status="Archived")
        self.assertEqual(projects.list_projects(self.db_path), [])
        self.assertEqual(audit.count_events(self.db_path), 0)

    # add_project / get_project / list_projects: success paths
    def test_add_success_defaults_strips_name_and_records_no_audit(self):
        pid = self._add("  Alpha Project  ", description="first project")
        row = projects.get_project(self.db_path, pid)
        self.assertEqual(row["id"], pid)
        self.assertEqual(row["name"], "Alpha Project")
        self.assertEqual(row["description"], "first project")
        self.assertEqual(row["owner_id"], self.owner)
        self.assertEqual(row["status"], "Proposed")
        self.assertTrue(row["created_at"])
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_list_projects_in_creation_order(self):
        self._add("First")
        self._add("Second")
        self._add("Third")
        names = [p["name"] for p in projects.list_projects(self.db_path)]
        self.assertEqual(names, ["First", "Second", "Third"])
        self.assertIsNone(projects.get_project(self.db_path, "no-such-project"))

    # update_project_status
    def test_update_success_records_exactly_one_audit_event(self):
        pid = self._add()
        projects.update_project_status(
            self.db_path, pid, "In Progress", actor_id=self.actor)
        self.assertEqual(
            projects.get_project(self.db_path, pid)["status"], "In Progress")
        events = audit.get_events(
            self.db_path, entity_type="project", entity_id=pid)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["prev_state"], "Proposed")
        self.assertEqual(events[0]["new_state"], "In Progress")
        self.assertEqual(events[0]["actor_id"], self.actor)

    def test_update_same_status_is_idempotent_with_no_audit_event(self):
        pid = self._add()
        before = audit.count_events(self.db_path)
        projects.update_project_status(
            self.db_path, pid, "Proposed", actor_id=self.actor)
        self.assertEqual(audit.count_events(self.db_path), before)
        self.assertEqual(
            projects.get_project(self.db_path, pid)["status"], "Proposed")

    def test_update_unknown_project_raises_naming_id_no_audit(self):
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "no-such-project"):
            projects.update_project_status(
                self.db_path, "no-such-project", "Assigned")
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_update_invalid_status_raises_and_changes_nothing(self):
        pid = self._add()
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "Archived"):
            projects.update_project_status(self.db_path, pid, "Archived")
        self.assertEqual(
            projects.get_project(self.db_path, pid)["status"], "Proposed")
        self.assertEqual(audit.count_events(self.db_path), before)

    # Project stages are the six in the docstring / table CHECK, not all
    # nine TASK_STATUSES: task-only stages must be refused with ValueError.
    def test_task_only_statuses_refused_with_value_error(self):
        pid = self._add()
        for status in ("Under Review", "Accepted", "Rejected"):
            with (
                self.subTest(api="add_project", status=status),
                self.assertRaisesRegex(ValueError, "Invalid status"),
            ):
                self._add(f"Bad {status}", status=status)
            with (
                self.subTest(api="update_project_status", status=status),
                self.assertRaisesRegex(ValueError, "Invalid status"),
            ):
                projects.update_project_status(self.db_path, pid, status)
        self.assertEqual(
            [p["name"] for p in projects.list_projects(self.db_path)],
            ["Edge Project"])
        self.assertEqual(
            projects.get_project(self.db_path, pid)["status"], "Proposed")
        self.assertEqual(audit.count_events(self.db_path), 0)


if __name__ == "__main__":
    unittest.main()
