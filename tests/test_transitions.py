"""Direct tests for db.validate_transition (added 2026-10-27, off-hours).

The transition table was previously exercised only indirectly through
tasks.update_task_status. These tests pin the table itself: every
allowed pair passes, every other ordered pair of known statuses is
refused, Rejected and Verified are terminal, and unknown statuses on
either side raise ValueError.
"""

import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.db import ALLOWED_TRANSITIONS, TASK_STATUSES, validate_transition


class TestValidateTransition(unittest.TestCase):
    def test_every_allowed_pair_passes(self):
        allowed = [(c, n) for c, targets in ALLOWED_TRANSITIONS.items()
                   for n in targets]
        self.assertEqual(len(allowed), 9)  # pin the table's size too
        for current, new in allowed:
            validate_transition(current, new)  # must not raise

    def test_every_other_known_pair_is_refused(self):
        refused = 0
        for current, new in itertools.product(TASK_STATUSES, repeat=2):
            if new in ALLOWED_TRANSITIONS.get(current, set()):
                continue
            refused += 1
            with self.assertRaises(ValueError, msg=f"{current} -> {new}"):
                validate_transition(current, new)
        # 9x9 pairs minus the 9 allowed ones.
        self.assertEqual(refused, 81 - 9)

    def test_self_transitions_are_refused(self):
        for status in TASK_STATUSES:
            with self.assertRaises(ValueError):
                validate_transition(status, status)

    def test_rejected_and_verified_are_terminal(self):
        for terminal in ("Rejected", "Verified"):
            self.assertEqual(ALLOWED_TRANSITIONS[terminal], set())
            for new in TASK_STATUSES:
                with self.assertRaises(ValueError):
                    validate_transition(terminal, new)

    def test_skipping_a_step_is_refused(self):
        with self.assertRaises(ValueError):
            validate_transition("Proposed", "In Progress")
        with self.assertRaises(ValueError):
            validate_transition("Submitted", "Accepted")

    def test_only_backward_move_is_unassigning(self):
        validate_transition("Assigned", "Proposed")  # must not raise
        with self.assertRaises(ValueError):
            validate_transition("In Progress", "Assigned")
        with self.assertRaises(ValueError):
            validate_transition("Completed", "Accepted")

    def test_unknown_new_status_names_itself_in_error(self):
        with self.assertRaisesRegex(ValueError, "Unknown status 'Doing'"):
            validate_transition("Proposed", "Doing")

    def test_unknown_current_status_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Invalid status transition"):
            validate_transition("Doing", "Assigned")


if __name__ == "__main__":
    unittest.main()
