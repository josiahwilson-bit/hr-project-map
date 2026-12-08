"""Edge tests for src/completion.py's direct API.

The workflow / v0.2 / v0.4 suites cover the happy path
(Accepted -> Completed -> Verified) and the basic evidence gates.
These tests pin the refusals and the no-write guarantees of the
direct ``complete_task`` / ``verify_task`` API itself:

  * an unknown task id raises naming the id, for both calls, and
    emits no audit event;
  * completing a task that is not Accepted, or verifying a task
    that is not Completed, is refused with the status unchanged
    and no audit event;
  * completing an Accepted task with no evidence fails with the
    exact message "cannot complete task without evidence";
  * a proper completion records exactly one audit event
    (Accepted -> Completed) with the passed-through actor, and a
    second completion attempt is refused with nothing more recorded;
  * verify_task requires the verifier to be an existing, active
    person who is the person recorded as verifying the evidence:
    an unknown verifier, an inactive verifier, and an active
    person who did not verify the evidence are all refused with
    the task left Completed and no audit event;
  * a proper verification records exactly one audit event
    (Completed -> Verified) with the verifier as actor, and
    Verified is terminal: neither call can move it again.

Local tree only; temp SQLite database; stdlib unittest only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, completion, db, evidence, people, projects, review, tasks


class CompletionEdgesTest(unittest.TestCase):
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
            self.db_path, "Completion Project", owner_id=self.manager)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _accepted_task(self):
        """Drive a task to Accepted via the public API; return (task, ev_id)."""
        task = tasks.add_task(self.db_path, self.project, "Completable work")
        tasks.assign_task(self.db_path, task, self.worker)
        tasks.update_task_status(self.db_path, task, "In Progress")
        ev_id = evidence.submit_evidence(
            self.db_path, task, submitted_by=self.worker,
            evidence_type="document", url_or_path="docs/work-v1.md")
        review.start_review(self.db_path, task, self.manager)
        review.accept_review(self.db_path, task, self.manager)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Accepted")
        return task, ev_id

    def _completed_task(self):
        task, ev_id = self._accepted_task()
        completion.complete_task(self.db_path, task, actor_id=self.worker)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Completed")
        return task, ev_id

    def _task_events(self, task):
        return audit.get_events(self.db_path, "task", task)

    # complete_task refusals
    def test_complete_unknown_task_raises_naming_id_no_event(self):
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "no-such-task"):
            completion.complete_task(self.db_path, "no-such-task")
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_complete_non_accepted_task_refused_no_event(self):
        task = tasks.add_task(self.db_path, self.project, "Still proposed")
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "Only Accepted tasks"):
            completion.complete_task(self.db_path, task)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Proposed")
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_complete_accepted_without_evidence_exact_message_no_event(self):
        task, _ev_id = self._accepted_task()
        # Remove the evidence row directly to isolate the completion
        # gate on an otherwise properly Accepted task.
        conn = db.connect(self.db_path)
        try:
            conn.execute("DELETE FROM evidence WHERE task_id = ?", (task,))
            conn.commit()
        finally:
            conn.close()
        before = audit.count_events(self.db_path)
        with self.assertRaises(ValueError) as cm:
            completion.complete_task(self.db_path, task)
        self.assertEqual(
            str(cm.exception), "cannot complete task without evidence")
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Accepted")
        self.assertEqual(audit.count_events(self.db_path), before)

    # complete_task success + repeat refusal
    def test_complete_success_records_exactly_one_event_with_actor(self):
        task, _ev_id = self._accepted_task()
        before = len(self._task_events(task))
        completion.complete_task(self.db_path, task, actor_id=self.worker)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Completed")
        events = self._task_events(task)
        self.assertEqual(len(events), before + 1)
        self.assertEqual(events[-1]["prev_state"], "Accepted")
        self.assertEqual(events[-1]["new_state"], "Completed")
        self.assertEqual(events[-1]["actor_id"], self.worker)

    def test_complete_already_completed_refused_no_event(self):
        task, _ev_id = self._completed_task()
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "Only Accepted tasks"):
            completion.complete_task(self.db_path, task)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Completed")
        self.assertEqual(audit.count_events(self.db_path), before)

    # verify_task refusals
    def test_verify_unknown_task_raises_naming_id_no_event(self):
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "no-such-task"):
            completion.verify_task(self.db_path, "no-such-task", self.manager)
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_verify_non_completed_task_refused_no_event(self):
        task, _ev_id = self._accepted_task()
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "Only Completed tasks"):
            completion.verify_task(self.db_path, task, self.manager)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Accepted")
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_verify_unknown_verifier_refused_no_event(self):
        task, ev_id = self._completed_task()
        evidence.verify_evidence(self.db_path, ev_id, verified_by=self.manager)
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "no-such-person"):
            completion.verify_task(self.db_path, task, "no-such-person")
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Completed")
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_verify_inactive_verifier_refused_no_event(self):
        task, ev_id = self._completed_task()
        evidence.verify_evidence(self.db_path, ev_id, verified_by=self.manager)
        people.set_active(self.db_path, self.manager, False)
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "inactive"):
            completion.verify_task(self.db_path, task, self.manager)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Completed")
        self.assertEqual(audit.count_events(self.db_path), before)

    def test_verify_by_person_who_did_not_verify_evidence_refused(self):
        task, ev_id = self._completed_task()
        # The evidence was independently verified by the manager only;
        # another active manager who verified nothing cannot verify
        # the task.
        evidence.verify_evidence(self.db_path, ev_id, verified_by=self.manager)
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(
                ValueError, "cannot verify task without independent verification"):
            completion.verify_task(self.db_path, task, self.other)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Completed")
        self.assertEqual(audit.count_events(self.db_path), before)

    # verify_task success + Verified terminality
    def test_verify_success_one_event_actor_is_verifier_and_terminal(self):
        task, ev_id = self._completed_task()
        evidence.verify_evidence(self.db_path, ev_id, verified_by=self.manager)
        before = len(self._task_events(task))
        completion.verify_task(self.db_path, task, self.manager)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Verified")
        events = self._task_events(task)
        self.assertEqual(len(events), before + 1)
        self.assertEqual(events[-1]["prev_state"], "Completed")
        self.assertEqual(events[-1]["new_state"], "Verified")
        self.assertEqual(events[-1]["actor_id"], self.manager)
        # Terminal: neither completion nor verification can move it again.
        total = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "Only Accepted tasks"):
            completion.complete_task(self.db_path, task)
        with self.assertRaisesRegex(ValueError, "Only Completed tasks"):
            completion.verify_task(self.db_path, task, self.manager)
        self.assertEqual(
            tasks.get_task(self.db_path, task)["status"], "Verified")
        self.assertEqual(audit.count_events(self.db_path), total)


if __name__ == "__main__":
    unittest.main()
