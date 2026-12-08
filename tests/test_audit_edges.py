"""Edge tests for src/audit.py — the direct log_event / get_events API.

The lifecycle suites (test_v03, test_v04) pin that accepted transitions
EMIT audit events; they do not pin audit.log_event's own validation.
This file pins that direct API:

  * a well-formed log_event returns a new event_id and stores every
    field exactly as given (entity, prev/new state, actor, note);
  * actor_id=None is accepted (the event's actor is None);
  * prev_state is not validated: logging with prev_state=None succeeds
    and stores None (current behavior, pinned as-is);
  * an unknown entity_type, an empty entity_id, and an empty new_state
    are each refused with ValueError and write NO event;
  * logging against a nonexistent entity is refused, naming the id,
    and logging with an unknown actor is refused, naming the actor —
    both write NO event;
  * log_event is NOT idempotent: two identical calls append two events
    with distinct event_ids (append-only means append, never dedupe);
  * get_events filters by entity_type alone, by entity_id alone, and
    by both together (a mismatched pair returns []); an unknown
    entity_type filter raises; results are oldest first;
  * count_events on an empty trail is 0 and get_events returns [].

Local tree only; temp SQLite database; stdlib unittest only;
synthetic data only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, db, milestones, people, projects, tasks


class AuditEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.manager = people.add_person(
            self.db_path, "Jane Doe", "Manager", "jane@example.com")
        self.worker = people.add_person(
            self.db_path, "Sam Lee", "Employee", "sam@example.com")
        self.project = projects.add_project(
            self.db_path, "Edge Project", owner_id=self.manager)
        self.task = tasks.add_task(self.db_path, self.project, "Edge task")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_empty_trail_counts_zero_and_lists_empty(self):
        self.assertEqual(audit.count_events(self.db_path), 0)
        self.assertEqual(audit.get_events(self.db_path), [])
        self.assertEqual(audit.get_events(self.db_path, "task", self.task), [])

    def test_log_event_stores_all_fields_exactly(self):
        event_id = audit.log_event(
            self.db_path, "task", self.task, "Proposed", "Assigned",
            actor_id=self.manager, note="assigned by manager")
        self.assertTrue(event_id)
        self.assertEqual(audit.count_events(self.db_path), 1)
        ev = audit.get_events(self.db_path, "task", self.task)[0]
        self.assertEqual(ev["event_id"], event_id)
        self.assertEqual(ev["entity_type"], "task")
        self.assertEqual(ev["entity_id"], self.task)
        self.assertEqual(ev["prev_state"], "Proposed")
        self.assertEqual(ev["new_state"], "Assigned")
        self.assertEqual(ev["actor_id"], self.manager)
        self.assertEqual(ev["note"], "assigned by manager")
        self.assertTrue(ev["timestamp"])

    def test_log_event_without_actor_is_accepted(self):
        audit.log_event(self.db_path, "project", self.project,
                        "Proposed", "In Progress")
        ev = audit.get_events(self.db_path, "project", self.project)[0]
        self.assertIsNone(ev["actor_id"])
        self.assertIsNone(ev["note"])

    def test_log_event_with_none_prev_state_is_accepted_as_is(self):
        # prev_state carries no validation in audit.log_event; pin the
        # current behavior rather than assuming it is refused.
        audit.log_event(self.db_path, "task", self.task, None, "Assigned",
                        actor_id=self.worker)
        ev = audit.get_events(self.db_path, "task", self.task)[0]
        self.assertIsNone(ev["prev_state"])
        self.assertEqual(ev["new_state"], "Assigned")

    def test_unknown_entity_type_refused_and_writes_nothing(self):
        with self.assertRaisesRegex(ValueError, "Unknown entity_type"):
            audit.log_event(self.db_path, "widget", self.task,
                            "Proposed", "Assigned")
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_empty_entity_id_and_empty_new_state_refused(self):
        with self.assertRaisesRegex(ValueError, "entity_id is required"):
            audit.log_event(self.db_path, "task", "", "Proposed", "Assigned")
        with self.assertRaisesRegex(ValueError, "new_state is required"):
            audit.log_event(self.db_path, "task", self.task, "Proposed", "")
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_missing_referenced_entity_refused_naming_id(self):
        with self.assertRaisesRegex(ValueError, "no-such-task"):
            audit.log_event(self.db_path, "task", "no-such-task",
                            "Proposed", "Assigned")
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_unknown_actor_refused_naming_actor(self):
        with self.assertRaisesRegex(ValueError, "unknown actor 'ghost'"):
            audit.log_event(self.db_path, "task", self.task,
                            "Proposed", "Assigned", actor_id="ghost")
        self.assertEqual(audit.count_events(self.db_path), 0)

    def test_repeated_identical_log_event_appends_distinct_events(self):
        first = audit.log_event(self.db_path, "task", self.task,
                                "Proposed", "Assigned",
                                actor_id=self.manager)
        second = audit.log_event(self.db_path, "task", self.task,
                                 "Proposed", "Assigned",
                                 actor_id=self.manager)
        self.assertNotEqual(first, second)
        self.assertEqual(audit.count_events(self.db_path), 2)

    def test_get_events_filters_and_oldest_first(self):
        ms = milestones.add_milestone(self.db_path, self.project, "M1")
        audit.log_event(self.db_path, "task", self.task,
                        "Proposed", "Assigned", actor_id=self.manager)
        audit.log_event(self.db_path, "milestone", ms,
                        "Proposed", "Assigned", actor_id=self.manager)
        audit.log_event(self.db_path, "task", self.task,
                        "Assigned", "In Progress", actor_id=self.worker)

        by_type = audit.get_events(self.db_path, entity_type="task")
        self.assertEqual([e["new_state"] for e in by_type],
                         ["Assigned", "In Progress"])
        by_id = audit.get_events(self.db_path, entity_id=ms)
        self.assertEqual(len(by_id), 1)
        self.assertEqual(by_id[0]["entity_type"], "milestone")
        both = audit.get_events(self.db_path, "task", self.task)
        self.assertEqual(len(both), 2)
        mismatched = audit.get_events(self.db_path, "milestone", self.task)
        self.assertEqual(mismatched, [])
        everything = audit.get_events(self.db_path)
        self.assertEqual(len(everything), 3)
        self.assertEqual(
            [e["entity_type"] for e in everything],
            ["task", "milestone", "task"])

    def test_get_events_unknown_entity_type_raises(self):
        with self.assertRaisesRegex(ValueError, "Unknown entity_type"):
            audit.get_events(self.db_path, entity_type="widget")


if __name__ == "__main__":
    unittest.main()
