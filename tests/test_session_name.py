#!/usr/bin/env python3
"""Offline checks for the session-name parser in inject-system-prompts.py.

Run: python3 tests/test_session_name.py
No network and no sign-in: the loader is imported, never run.
"""
import importlib.util
import unittest
from pathlib import Path

LOADER = Path(__file__).resolve().parent.parent / "skills" / "initialize-devjock" / "inject-system-prompts.py"
spec = importlib.util.spec_from_file_location("inject_system_prompts", LOADER)
loader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loader)
parse = loader.parse_session_name


class ParseSessionName(unittest.TestCase):
    def test_standard_form(self):
        self.assertEqual(parse("devjock_51-150_notifications-iris"),
                         {"task_id": "51-150", "name": "notifications-iris", "legacy": False,
                          "date": None, "agent_type": None})

    def test_legacy_long_form_resolves_to_the_same_task(self):
        self.assertEqual(parse("devjock_48-42257_2026-12-12_maintainer_notifications-maintainer"),
                         {"task_id": "48-42257", "name": "notifications-maintainer", "legacy": True,
                          "date": "2026-12-12", "agent_type": "maintainer"})

    def test_legacy_task_name_may_hold_underscores(self):
        p = parse("devjock_48-12234_2026-10-11_software-engineer_fix_login_redirect")
        self.assertEqual((p["task_id"], p["agent_type"], p["name"], p["legacy"]),
                         ("48-12234", "software-engineer", "fix_login_redirect", True))

    def test_name_with_hyphens_and_dots(self):
        p = parse("devjock_51-150_ea.iris-local-2")
        self.assertEqual((p["task_id"], p["name"], p["legacy"]), ("51-150", "ea.iris-local-2", False))

    def test_name_that_starts_like_a_date_is_not_legacy(self):
        for name, rest in (("devjock_51-150_2026-12-12", "2026-12-12"),
                           ("devjock_51-150_2026-12-12-review", "2026-12-12-review"),
                           ("devjock_51-150_2026-12-12_review", "2026-12-12_review")):
            p = parse(name)
            self.assertEqual((p["task_id"], p["name"], p["legacy"], p["date"], p["agent_type"]),
                             ("51-150", rest, False, None, None), name)

    def test_surrounding_whitespace_is_ignored(self):
        self.assertEqual(parse(" devjock_51-150_notifications-iris\n")["task_id"], "51-150")

    def test_names_that_do_not_match(self):
        for name in (None, "", "sprint-379", "notifications-iris", "devjock_notifications-iris",
                     "devjock_51-150", "devjock_51-150_", "devjock_51_notifications-iris",
                     "DevJock_51-150_notifications-iris", "my-devjock_51-150_notifications-iris",
                     "devjock_ea_mcp_prod"):
            self.assertIsNone(parse(name), name)

    def test_dj_prefix_standard_form(self):
        self.assertEqual(parse("dj_51-150_notifications-iris"),
                         {"task_id": "51-150", "name": "notifications-iris", "legacy": False,
                          "date": None, "agent_type": None})

    def test_dj_prefix_handle_with_dots_and_hyphens(self):
        self.assertEqual(parse("dj_51-520_local-infra.lindy"),
                         {"task_id": "51-520", "name": "local-infra.lindy", "legacy": False,
                          "date": None, "agent_type": None})

    def test_dj_prefix_parses_the_same_as_devjock_prefix(self):
        for rest in ("51-520_local-infra.lindy", "51-150_ea.iris-local-2", "51-150_2026-12-12-review",
                     "48-42257_2026-12-12_maintainer_notifications-maintainer",
                     "48-12234_2026-10-11_software-engineer_fix_login_redirect"):
            self.assertIsNotNone(parse("dj_" + rest), rest)
            self.assertEqual(parse("dj_" + rest), parse("devjock_" + rest), rest)

    def test_dj_prefix_legacy_long_form(self):
        self.assertEqual(parse("dj_48-42257_2026-12-12_maintainer_notifications-maintainer"),
                         {"task_id": "48-42257", "name": "notifications-maintainer", "legacy": True,
                          "date": "2026-12-12", "agent_type": "maintainer"})

    def test_dj_prefix_surrounding_whitespace_is_ignored(self):
        self.assertEqual(parse(" dj_51-520_local-infra.lindy\n")["task_id"], "51-520")

    def test_dj_prefix_names_that_do_not_match(self):
        for name in ("dj_ea_mcp_prod", "dj_51-520", "dj_51-520_", "dj_local-infra.lindy",
                     "dj_51_local-infra.lindy", "DJ_51-520_local-infra.lindy",
                     "Dj_51-520_local-infra.lindy", "my-dj_51-520_local-infra.lindy",
                     "adj_51-520_local-infra.lindy", "dj-51-520_local-infra.lindy",
                     "dj51-520_local-infra.lindy", "djx_51-520_local-infra.lindy",
                     "devjockdj_51-520_local-infra.lindy", "dj_devjock_51-520_local-infra.lindy"):
            self.assertIsNone(parse(name), name)

    def test_documented_format(self):
        self.assertEqual(loader.SESSION_NAME_FORMAT, "devjock_{task_id}_{name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
