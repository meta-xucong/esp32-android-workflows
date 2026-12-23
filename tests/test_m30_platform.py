"""Regression for platform-wide local-assistant draft budgets."""
import unittest
from types import SimpleNamespace
from phoneflow.console.one_shot import draft_budget

class DraftBudget(unittest.TestCase):
    def test_harness_has_enough_time_for_local_handoff_without_inflating_remote_requests(self):
        self.assertEqual(draft_budget(SimpleNamespace(provider="harness")),90)
        self.assertEqual(draft_budget(SimpleNamespace(provider="openai")),22)
