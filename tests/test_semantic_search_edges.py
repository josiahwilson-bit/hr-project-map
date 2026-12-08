"""Edge tests for queries.semantic_search reviewer/milestone filters.

Pins behavior test_semantic_search.py does not cover:
  * the ``reviewer_id`` and ``milestone_id`` allowlisted keys — the
    semantic-search suite exercises status, project_id and assignee_id
    only, so these two columns were never filtered on;
  * None -> IS NULL for those two keys (only unreviewed / unlinked
    tasks match, not every task);
  * reviewer + milestone combined filters intersect (AND), they do
    not union;
  * an unknown filter key raises even when mixed with valid keys, and
    multiple unknown keys are all named in the error;
  * unknown reviewer/milestone *values* are plain filters that match
    nothing ([]), unlike the keys themselves which raise;
  * semantic_search is read-only: it writes no audit events and
    changes no task rows.

Local tree only; temp SQLite database; stdlib unittest only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, db, milestones, people, projects, queries, tasks


class SemanticSearchEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.owner = people.add_person(
            self.db_path, "Owner", "Manager", "owner@example.com")
        self.rev_one = people.add_person(
            self.db_path, "Rita One", "Manager", "rita@example.com")
        self.rev_two = people.add_person(
            self.db_path, "Ross Two", "Manager", "ross@example.com")
        self.proj_a = projects.add_project(
            self.db_path, "Alpha", owner_id=self.owner)
        self.proj_b = projects.add_project(
            self.db_path, "Beta", owner_id=self.owner)
        self.ms_a = milestones.add_milestone(self.db_path, self.proj_a, "A-1")
        self.ms_b = milestones.add_milestone(self.db_path, self.proj_b, "B-1")
        # t1: milestone A, reviewer one. t2: neither. t3: milestone B,
        # reviewer two. t4: milestone A, reviewer two.
        self.t1 = tasks.add_task(
            self.db_path, self.proj_a, "Spec", milestone_id=self.ms_a)
        self.t2 = tasks.add_task(self.db_path, self.proj_a, "Loose task")
        self.t3 = tasks.add_task(
            self.db_path, self.proj_b, "Deploy", milestone_id=self.ms_b)
        self.t4 = tasks.add_task(
            self.db_path, self.proj_a, "Audit", milestone_id=self.ms_a)
        conn = db.connect(self.db_path)
        try:
            for task_id, reviewer_id in (
                (self.t1, self.rev_one),
                (self.t3, self.rev_two),
                (self.t4, self.rev_two),
            ):
                conn.execute(
                    "UPDATE tasks SET reviewer_id = ? WHERE id = ?",
                    (reviewer_id, task_id),
                )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_milestone_id_filter_returns_linked_tasks_in_creation_order(self):
        rows = queries.semantic_search(
            self.db_path, {"milestone_id": self.ms_a})
        self.assertEqual([r["id"] for r in rows], [self.t1, self.t4])
        self.assertEqual(
            [r["project_name"] for r in rows], ["Alpha", "Alpha"])

    def test_milestone_id_none_matches_only_unlinked_tasks(self):
        rows = queries.semantic_search(self.db_path, {"milestone_id": None})
        self.assertEqual([r["id"] for r in rows], [self.t2])

    def test_reviewer_id_filter_returns_only_that_reviewers_tasks(self):
        rows = queries.semantic_search(
            self.db_path, {"reviewer_id": self.rev_two})
        self.assertEqual([r["id"] for r in rows], [self.t3, self.t4])
        rows = queries.semantic_search(
            self.db_path, {"reviewer_id": self.rev_one})
        self.assertEqual([r["id"] for r in rows], [self.t1])

    def test_reviewer_id_none_matches_only_unreviewed_tasks(self):
        rows = queries.semantic_search(self.db_path, {"reviewer_id": None})
        self.assertEqual([r["id"] for r in rows], [self.t2])

    def test_reviewer_and_milestone_filters_intersect(self):
        rows = queries.semantic_search(
            self.db_path,
            {"milestone_id": self.ms_a, "reviewer_id": self.rev_two},
        )
        self.assertEqual([r["id"] for r in rows], [self.t4])

    def test_unknown_key_mixed_with_valid_key_still_raises(self):
        with self.assertRaisesRegex(ValueError, "bogus"):
            queries.semantic_search(
                self.db_path,
                {"milestone_id": self.ms_a, "bogus": "x"},
            )

    def test_multiple_unknown_keys_are_all_named_in_error(self):
        with self.assertRaises(ValueError) as ctx:
            queries.semantic_search(
                self.db_path, {"zzz": "1", "bogus": "2"})
        message = str(ctx.exception)
        self.assertIn("bogus", message)
        self.assertIn("zzz", message)
        self.assertIn("milestone_id", message)
        self.assertIn("reviewer_id", message)

    def test_unknown_reviewer_and_milestone_values_match_nothing(self):
        self.assertEqual(
            queries.semantic_search(
                self.db_path, {"reviewer_id": "no-such-person"}), [])
        self.assertEqual(
            queries.semantic_search(
                self.db_path, {"milestone_id": "no-such-milestone"}), [])

    def test_semantic_search_is_read_only(self):
        events_before = audit.count_events(self.db_path)
        rows_before = queries.semantic_search(self.db_path, {})
        queries.semantic_search(self.db_path, {"reviewer_id": self.rev_one})
        queries.semantic_search(self.db_path, {"milestone_id": None})
        self.assertEqual(audit.count_events(self.db_path), events_before)
        self.assertEqual(
            queries.semantic_search(self.db_path, {}), rows_before)


if __name__ == "__main__":
    unittest.main()
