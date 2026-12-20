import unittest

from backend.orders.state_machine import TRANSITIONS, transition


class StateMachineTest(unittest.TestCase):
    def test_all_state_pairs(self):
        allowed = {
            ("accepted", "processing"), ("processing", "completed"),
            ("processing", "pending_retry"), ("pending_retry", "processing"),
            ("processing", "failed"), ("pending_retry", "failed"),
        }
        for source in TRANSITIONS:
            for target in TRANSITIONS:
                with self.subTest(source=source, target=target):
                    if (source, target) in allowed:
                        self.assertEqual(transition(source, target), target)
                    else:
                        with self.assertRaises(ValueError):
                            transition(source, target)

    def test_unknown_state_is_rejected(self):
        with self.assertRaises(ValueError):
            transition("unknown", "processing")
