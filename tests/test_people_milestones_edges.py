"""Edge tests for src/people.py and src/milestones.py.

Pins behavior the lifecycle suites cover only indirectly:
  * add_person refuses a blank name and an unknown role (naming it);
    get_person on an unknown id returns None.
  * list_people is name-ordered; active_only excludes a person
    after set_active(False); set_active on an unknown id raises
    naming the id.
  * add_milestone refuses an unknown project (naming it) and a
    blank name; get_milestone on an unknown id returns None and
    listing milestones for an unknown project returns [].
  * update_milestone_status to the CURRENT status is idempotent:
    no change and NO audit event; a backward move is refused and
    also emits no audit event; an unknown status raises.

Local tree only; temp SQLite database; stdlib unittest only.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src import audit, db, milestones, people, projects


class PeopleMilestonesEdgesTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        db.init_db(self.db_path)
        self.manager = people.add_person(
            self.db_path, "Jane Doe", "Manager", "jane@example.com")
        self.project = projects.add_project(
            self.db_path, "Edge Project", owner_id=self.manager)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    # people
    def test_add_person_blank_name_refused(self):
        with self.assertRaisesRegex(ValueError, "name is required"):
            people.add_person(self.db_path, "  ", "Employee")

    def test_add_person_unknown_role_refused_naming_role(self):
        with self.assertRaisesRegex(ValueError, "Wizard"):
            people.add_person(self.db_path, "New Person", "Wizard")

    def test_get_person_unknown_id_returns_none(self):
        self.assertIsNone(people.get_person(self.db_path, "no-such-person"))

    def test_list_people_ordered_and_active_only(self):
        people.add_person(self.db_path, "Aaron A", "Employee")
        worker = people.add_person(self.db_path, "Zoe Z", "Employee")
        names = [p["name"] for p in people.list_people(self.db_path)]
        self.assertEqual(names, sorted(names))
        people.set_active(self.db_path, worker, False)
        active_names = [p["name"] for p in
                        people.list_people(self.db_path, active_only=True)]
        self.assertNotIn("Zoe Z", active_names)
        self.assertIn("Zoe Z",
                      [p["name"] for p in people.list_people(self.db_path)])

    def test_set_active_unknown_id_raises_naming_id(self):
        with self.assertRaisesRegex(ValueError, "no-such-person"):
            people.set_active(self.db_path, "no-such-person", False)

    # milestones
    def test_add_milestone_unknown_project_raises_naming_id(self):
        with self.assertRaisesRegex(ValueError, "no-such-project"):
            milestones.add_milestone(self.db_path, "no-such-project", "M1")

    def test_add_milestone_blank_name_refused(self):
        with self.assertRaisesRegex(ValueError, "name is required"):
            milestones.add_milestone(self.db_path, self.project, " ")

    def test_get_milestone_unknown_returns_none_and_list_empty(self):
        self.assertIsNone(
            milestones.get_milestone(self.db_path, "no-such-milestone"))
        self.assertEqual(
            milestones.list_milestones_by_project(
                self.db_path, "no-such-project"), [])

    def test_same_status_update_is_idempotent_with_no_audit_event(self):
        m = milestones.add_milestone(self.db_path, self.project, "M1")
        before = audit.count_events(self.db_path)
        milestones.update_milestone_status(self.db_path, m, "Proposed")
        self.assertEqual(audit.count_events(self.db_path), before)
        self.assertEqual(
            milestones.get_milestone(self.db_path, m)["status"], "Proposed")

    def test_backward_move_refused_with_no_audit_event(self):
        m = milestones.add_milestone(self.db_path, self.project, "M1")
        milestones.update_milestone_status(self.db_path, m, "Assigned")
        before = audit.count_events(self.db_path)
        with self.assertRaisesRegex(ValueError, "Invalid milestone"):
            milestones.update_milestone_status(self.db_path, m, "Proposed")
        self.assertEqual(audit.count_events(self.db_path), before)
        self.assertEqual(
            milestones.get_milestone(self.db_path, m)["status"], "Assigned")

    def test_unknown_status_raises(self):
        m = milestones.add_milestone(self.db_path, self.project, "M1")
        with self.assertRaisesRegex(ValueError, "Unknown status"):
            milestones.update_milestone_status(self.db_path, m, "Done")


if __name__ == "__main__":
    unittest.main()
