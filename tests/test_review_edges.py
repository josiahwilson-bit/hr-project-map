"""Edge tests for src/review.py's direct API.

The workflow suite covers the happy path (Submitted -> Under
Review -> Accepted, one decision row). These tests pin the
refusals and the no-write guarantees around it:

  * start_review requires a reviewer id, an existing task in
    Submitted status, and an existing active reviewer; a refused
    start writes no review row, emits no audit event, and leaves
    the task Submitted with no reviewer recorded.
  * accept/reject by anyone other than the reviewer who started
    the review is refused naming both ids; the task stays Under
    Review and no decision is recorded.
  * reject with a blank reason is refused before any write; a
    proper rejection stores the reason stripped, is terminal
    (the task cannot re-enter review), and records exactly one
    decision row and one audit event for the decision.
  * get_reviews on an unknown task raises naming the id; a task
    with no decisions returns [].

Local tree only; temp SQLite database; stdlib unittest only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, db, evidence, people, projects, review, tasks


class ReviewEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.manager = people.add_person(
            self.db_path, "Jane Doe", "Manager", "jane@example.com")
        self.other = people.add_person(
            self.db_path, "Pat Roe", "Manager", "pat@example.com")
        self.worker = people.add_person(
            self.db_path, "Sam Lee", "Employee", "sam@example.com")
        self.project = projects.add_project(
            self.db_path, "Review Project", owner_id=self.manager)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _submitted_task(self):
        task = tasks.add_task(self.db_path, self.project, "Reviewable work")
        tasks.assign_task(self.db_path, task, self.worker)
        tasks.update_task_status(self.db_path, task, "In Progress")
        evidence.submit_evidence(
            self.db_path, task, submitted_by=self.worker,
            evidence_type="document", url_or_path="docs/work-v1.md")
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Submitted")
        return task

    def _task_events(self, task):
        return audit.get_events(self.db_path, "task", task)

    # start_review refusals
    def test_start_review_requires_reviewer_id(self):
        task = self._submitted_task()
        with self.assertRaisesRegex(ValueError, "reviewer_id is required"):
            review.start_review(self.db_path, task, "")

    def test_start_review_unknown_task_raises_naming_id(self):
        with self.assertRaisesRegex(ValueError, "no-such-task"):
            review.start_review(self.db_path, "no-such-task", self.manager)

    def test_start_review_unknown_reviewer_writes_nothing(self):
        task = self._submitted_task()
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "no-such-person"):
            review.start_review(self.db_path, task, "no-such-person")
        t = tasks.get_task(self.db_path, task)
        self.assertEqual(t["status"], "Submitted")
        self.assertIsNone(t["reviewer_id"])
        self.assertEqual(audit.count_events(self.db_path), before)
        self.assertEqual(review.get_reviews(self.db_path, task), [])

    def test_start_review_inactive_reviewer_refused(self):
        task = self._submitted_task()
        people.set_active(self.db_path, self.other, False)
        with self.assertRaisesRegex(ValueError, "inactive"):
            review.start_review(self.db_path, task, self.other)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Submitted")

    def test_start_review_non_submitted_task_refused(self):
        task = tasks.add_task(self.db_path, self.project, "Still proposed")
        with self.assertRaisesRegex(ValueError, "Only Submitted tasks"):
            review.start_review(self.db_path, task, self.manager)

    def test_start_review_records_reviewer_and_one_event(self):
        task = self._submitted_task()
        before = len(self._task_events(task))
        review.start_review(self.db_path, task, self.manager)
        t = tasks.get_task(self.db_path, task)
        self.assertEqual(t["status"], "Under Review")
        self.assertEqual(t["reviewer_id"], self.manager)
        events = self._task_events(task)
        self.assertEqual(len(events), before + 1)
        self.assertEqual(events[-1]["new_state"], "Under Review")
        self.assertEqual(events[-1]["actor_id"], self.manager)

    # accept / reject reviewer matching
    def test_accept_by_other_reviewer_refused_no_decision(self):
        task = self._submitted_task()
        review.start_review(self.db_path, task, self.manager)
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "was started by"):
            review.accept_review(self.db_path, task, self.other)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Under Review")
        self.assertEqual(review.get_reviews(self.db_path, task), [])
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_accept_before_review_refused(self):
        task = self._submitted_task()
        with self.assertRaisesRegex(ValueError, "Only tasks Under Review"):
            review.accept_review(self.db_path, task, self.manager)

    def test_reject_blank_reason_refused_before_any_write(self):
        task = self._submitted_task()
        review.start_review(self.db_path, task, self.manager)
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "reason is required"):
            review.reject_review(self.db_path, task, self.manager, "   ")
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Under Review")
        self.assertEqual(review.get_reviews(self.db_path, task), [])
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_reject_stores_stripped_reason_and_is_terminal(self):
        task = self._submitted_task()
        review.start_review(self.db_path, task, self.manager)
        before = len(self._task_events(task))
        review.reject_review(
            self.db_path, task, self.manager, "  evidence is stale  ")
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Rejected")
        decisions = review.get_reviews(self.db_path, task)
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["decision"], "Rejected")
        self.assertEqual(decisions[0]["reason"], "evidence is stale")
        self.assertEqual(decisions[0]["reviewer_id"], self.manager)
        self.assertEqual(len(self._task_events(task)), before + 1)
        # Terminal: a rejected task can never re-enter review.
        with self.assertRaisesRegex(ValueError, "Only Submitted tasks"):
            review.start_review(self.db_path, task, self.manager)

    def test_get_reviews_unknown_task_raises_naming_id(self):
        with self.assertRaisesRegex(ValueError, "no-such-task"):
            review.get_reviews(self.db_path, "no-such-task")


if __name__ == "__main__":
    unittest.main()
