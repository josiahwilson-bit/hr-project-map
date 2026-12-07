"""Edge tests for src/evidence.py (direct API).

The lifecycle suites cover the happy path (submit -> task Submitted,
independent verify stamps the record) and queries_edges touches
get/list/verify refusals incidentally. These tests pin the direct
submit_evidence / verify_evidence API itself:

  * submit refuses a blank evidence_type, an unknown task (naming
    the id), an unknown submitter, and a task that is neither
    In Progress nor Submitted — each refusal writes no evidence row
    and moves nothing.
  * A successful submit strips the evidence_type, stores the
    url_or_path verbatim, leaves verified_by/verified_at null, and
    moves an In Progress task to Submitted with exactly one audit
    event (In Progress -> Submitted, actor = submitter).
  * A second submit on the now-Submitted task is accepted as
    additional evidence and records NO further audit event (the
    task does not transition again); list order is oldest first.
  * verify refuses self-verification (naming the submitter) and an
    unknown verifier, leaving the record unstamped; a proper
    independent verify stamps verifier + timestamp, leaves the
    task status untouched, and records exactly one audit event
    (prev == new == task status, actor = verifier, note naming the
    evidence id prefix).

Local tree only; temp SQLite database; stdlib unittest only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, db, evidence, people, projects, tasks


class EvidenceEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.manager = people.add_person(
            self.db_path, "Mia Manager", "Manager", "mia@example.com")
        self.worker = people.add_person(
            self.db_path, "Will Worker", "Employee", "will@example.com")
        self.verifier = people.add_person(
            self.db_path, "Vera Verifier", "Manager", "vera@example.com")
        self.project = projects.add_project(
            self.db_path, "Evidence Project", owner_id=self.manager)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _in_progress_task(self):
        task = tasks.add_task(self.db_path, self.project, "Evidence work")
        tasks.assign_task(self.db_path, task, self.worker)
        tasks.update_task_status(self.db_path, task, "In Progress")
        return task

    def _submitted(self):
        task = self._in_progress_task()
        ev_id = evidence.submit_evidence(
            self.db_path, task, submitted_by=self.worker,
            evidence_type=" document ", url_or_path="docs/work-v1.md")
        return task, ev_id

    # submit_evidence: refusal paths write nothing and move nothing
    def test_submit_blank_type_refused_writes_nothing(self):
        task = self._in_progress_task()
        with self.assertRaisesRegex(ValueError, "evidence_type is required"):
            evidence.submit_evidence(
                self.db_path, task, submitted_by=self.worker,
                evidence_type="   ")
        self.assertEqual(evidence.list_evidence_for_task(self.db_path, task),
                         [])
        self.assertEqual(tasks.get_task(self.db_path, task)["status"],
                         "In Progress")

    def test_submit_unknown_task_refused_naming_id(self):
        with self.assertRaisesRegex(ValueError, "no-such-task"):
            evidence.submit_evidence(
                self.db_path, "no-such-task", submitted_by=self.worker,
                evidence_type="document")

    def test_submit_unknown_submitter_refused_writes_nothing(self):
        task = self._in_progress_task()
        with self.assertRaisesRegex(ValueError, "no-such-person"):
            evidence.submit_evidence(
                self.db_path, task, submitted_by="no-such-person",
                evidence_type="document")
        self.assertEqual(evidence.list_evidence_for_task(self.db_path, task),
                         [])

    def test_submit_wrong_status_task_refused(self):
        task = tasks.add_task(self.db_path, self.project, "Proposed work")
        with self.assertRaisesRegex(ValueError, "Cannot submit evidence"):
            evidence.submit_evidence(
                self.db_path, task, submitted_by=self.worker,
                evidence_type="document")
        self.assertEqual(evidence.list_evidence_for_task(self.db_path, task),
                         [])
        self.assertEqual(tasks.get_task(self.db_path, task)["status"],
                         "Proposed")

    # submit_evidence: success paths
    def test_submit_success_strips_type_moves_task_one_audit_event(self):
        task, ev_id = self._submitted()
        row = evidence.get_evidence(self.db_path, ev_id)
        self.assertEqual(row["evidence_type"], "document")
        self.assertEqual(row["url_or_path"], "docs/work-v1.md")
        self.assertEqual(row["submitted_by"], self.worker)
        self.assertIsNone(row["verified_by"])
        self.assertIsNone(row["verified_at"])
        self.assertEqual(tasks.get_task(self.db_path, task)["status"],
                         "Submitted")
        events = [e for e in audit.get_events(self.db_path, "task", task)
                  if e["new_state"] == "Submitted"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["prev_state"], "In Progress")
        self.assertEqual(events[0]["actor_id"], self.worker)

    def test_second_submit_is_additional_with_no_new_audit_event(self):
        task, ev_id = self._submitted()
        before = audit.count_events(self.db_path)
        ev2 = evidence.submit_evidence(
            self.db_path, task, submitted_by=self.worker,
            evidence_type="photo")
        self.assertNotEqual(ev2, ev_id)
        self.assertEqual(audit.count_events(self.db_path), before)
        rows = evidence.list_evidence_for_task(self.db_path, task)
        self.assertEqual([r["id"] for r in rows], [ev_id, ev2])
        self.assertEqual(tasks.get_task(self.db_path, task)["status"],
                         "Submitted")

    # verify_evidence: refusal paths leave the record unstamped
    def test_verify_self_verification_refused_naming_submitter(self):
        _task, ev_id = self._submitted()
        with self.assertRaisesRegex(ValueError, "Self-verification"):
            evidence.verify_evidence(self.db_path, ev_id, self.worker)
        self.assertIsNone(
            evidence.get_evidence(self.db_path, ev_id)["verified_by"])

    def test_verify_unknown_verifier_refused_unstamped(self):
        _task, ev_id = self._submitted()
        with self.assertRaisesRegex(ValueError, "no-such-person"):
            evidence.verify_evidence(
                self.db_path, ev_id, "no-such-person")
        self.assertIsNone(
            evidence.get_evidence(self.db_path, ev_id)["verified_by"])

    # verify_evidence: success stamps, moves nothing, one audit event
    def test_verify_success_stamps_and_records_one_audit_event(self):
        task, ev_id = self._submitted()
        before = audit.count_events(self.db_path)
        evidence.verify_evidence(self.db_path, ev_id, self.verifier)
        row = evidence.get_evidence(self.db_path, ev_id)
        self.assertEqual(row["verified_by"], self.verifier)
        self.assertTrue(row["verified_at"])
        self.assertEqual(tasks.get_task(self.db_path, task)["status"],
                         "Submitted")
        events = audit.get_events(self.db_path, "task", task)
        self.assertEqual(audit.count_events(self.db_path), before + 1)
        ev = events[-1]
        self.assertEqual(ev["prev_state"], "Submitted")
        self.assertEqual(ev["new_state"], "Submitted")
        self.assertEqual(ev["actor_id"], self.verifier)
        self.assertIn(ev_id[:8], ev["note"])


if __name__ == "__main__":
    unittest.main()
