"""Edge tests for src/queries.py buckets and src/evidence.py lookups.

Pins behavior the bucket/lifecycle suites cover only indirectly:
  * project_summary on a nonexistent project raises ValueError
    naming the id, while the bucket queries filtered by that same
    unknown project simply return [] — the asymmetry is deliberate
    (a summary asserts the project exists; a filter does not).
  * project_summary on a project with no tasks/milestones reports
    empty counts and zero outstanding, not a crash or None fields.
  * get_evidence for an unknown id returns None; listing evidence
    for an unknown task returns [].
  * verify_evidence refuses a second verification of the same
    record ("already verified") and leaves the first stamp intact.

Local tree only; temp SQLite database; stdlib unittest only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import db, evidence, people, projects, queries, tasks


class QueriesEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.manager = people.add_person(
            self.db_path, "Jane Doe", "Manager", "jane@example.com")
        self.worker = people.add_person(
            self.db_path, "Sam Lee", "Employee", "sam@example.com")
        self.project = projects.add_project(
            self.db_path, "Empty Project", owner_id=self.manager)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_project_summary_unknown_project_raises_naming_id(self):
        with self.assertRaisesRegex(ValueError, "no-such-project"):
            queries.project_summary(self.db_path, "no-such-project")

    def test_bucket_filter_by_unknown_project_returns_empty(self):
        self.assertEqual(
            queries.outstanding_tasks(self.db_path,
                                      project_id="no-such-project"), [])
        self.assertEqual(
            queries.verified_tasks(self.db_path,
                                   project_id="no-such-project"), [])

    def test_project_summary_empty_project_is_zeroed_not_null(self):
        summary = queries.project_summary(self.db_path, self.project)
        self.assertEqual(summary["task_counts"], {})
        self.assertEqual(summary["milestone_count"], 0)
        self.assertEqual(summary["outstanding"], 0)
        self.assertEqual(summary["project_name"], "Empty Project")

    def test_get_evidence_unknown_id_returns_none(self):
        self.assertIsNone(evidence.get_evidence(self.db_path, "no-such-ev"))

    def test_list_evidence_for_unknown_task_returns_empty(self):
        self.assertEqual(
            evidence.list_evidence_for_task(self.db_path, "no-such-task"), [])

    def test_verify_evidence_twice_is_refused_and_first_stamp_stands(self):
        task = tasks.add_task(self.db_path, self.project, "Write docs")
        tasks.assign_task(self.db_path, task, self.worker)
        tasks.update_task_status(self.db_path, task, "In Progress")
        ev = evidence.submit_evidence(
            self.db_path, task, submitted_by=self.worker,
            evidence_type="document", url_or_path="docs/draft.md")
        evidence.verify_evidence(self.db_path, ev, verified_by=self.manager)
        with self.assertRaisesRegex(ValueError, "already verified"):
            evidence.verify_evidence(self.db_path, ev, verified_by=self.manager)
        record = evidence.get_evidence(self.db_path, ev)
        self.assertEqual(record["verified_by"], self.manager)
        self.assertIsNotNone(record["verified_at"])


if __name__ == "__main__":
    unittest.main()
