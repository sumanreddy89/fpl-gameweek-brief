"""The safety promise reads the same everywhere: recommendations only, even if the manager asks.

Run: python3 -m unittest discover -s tests"""

import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
CLOSING = "Reply with what you want to go with, and I'll check it with you. You make the changes in the FPL app."


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class Promise(unittest.TestCase):
    def test_skill_has_no_exception_for_a_request(self):
        skill = read("SKILL.md")
        self.assertNotIn("unless the manager asks", skill)
        self.assertIn("Never sign in to FPL, make transfers, change the captain or play a chip, even if the manager asks.", skill)
        self.assertIn("make the change themselves in the FPL app", skill)

    def test_readme_says_the_same(self):
        self.assertIn("never signs in to FPL or changes your team, even if you ask", read("README.md"))

    def test_scheduled_prompt_never_changes_the_team(self):
        self.assertIn("Never sign in to FPL or change my team", read("docs", "SCHEDULING.md"))

    def test_closing_line_matches_everywhere(self):
        self.assertIn(CLOSING, read("SKILL.md"))
        self.assertIn(CLOSING, read("examples", "sample-brief.md"))
        self.assertIn(CLOSING, read("evals", "full-brief-injured-starter", "graders", "08-closing-line.md"))
        self.assertIn(CLOSING.replace("Reply with", "Reply in a chat with").replace("'", "\\'"),
                      read("scripts", "render_brief.py"))

    def test_no_copy_offers_to_make_the_changes(self):
        for path in (("SKILL.md",), ("README.md",), ("examples", "sample-brief.md"), ("scripts", "render_brief.py"),
                     ("docs", "SCHEDULING.md")):
            self.assertNotIn("help make the changes", read(*path), path)


if __name__ == "__main__":
    unittest.main()
