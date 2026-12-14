"""Offline checks enforcing late-2026 coding-agent readiness and license compliance."""

from __future__ import annotations

from pathlib import Path
import unittest

from scripts.sync_skills import check_sync

ROOT = Path(__file__).resolve().parent.parent


class TestAgentReadiness(unittest.TestCase):
    def test_claude_and_agents_md_constraints(self) -> None:
        claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8").strip()
        self.assertEqual(claude, "@AGENTS.md")

        agents_path = ROOT / "AGENTS.md"
        agents_bytes = agents_path.read_bytes()
        agents_lines = agents_path.read_text(encoding="utf-8").splitlines()
        self.assertLess(len(agents_lines), 100)
        self.assertLess(len(agents_bytes), 24_000)

        agents_text = agents_path.read_text(encoding="utf-8")
        self.assertIn("python -m unittest tests.<module> -v", agents_text)
        self.assertIn("THIRD_PARTY_NOTICES.md", agents_text)
        self.assertIn("hpprime mcp", agents_text)

    def test_progressive_disclosure_skills_and_claude_mirror(self) -> None:
        skill_dir = ROOT / ".agents" / "skills" / "hp-prime-ppl-dev"
        self.assertTrue((skill_dir / "SKILL.md").is_file())
        self.assertTrue((skill_dir / "references" / "ppl-cas-rules.md").is_file())
        self.assertTrue((skill_dir / "references" / "emu-automation.md").is_file())
        self.assertEqual(check_sync(), [])

    def test_third_party_notices_attributions(self) -> None:
        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("JordiRigau/hp-prime-kit", notices)
        self.assertIn("golba98/hp-prime-emulator", notices)
        self.assertIn("BeatSkip/PrimeDev", notices)
        self.assertIn("Copyright (c) 2024 golba98", notices)
        self.assertIn("Copyright (c) 2022 Oscar Spierings", notices)


if __name__ == "__main__":
    unittest.main()
