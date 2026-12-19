"""Shared loader for next-theme-dev SKILL.md and its mode-loaded references."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "SKILL.md"
MODE_SECTIONS = (
    ("## Implementation-Handoff Entry Contract", "references/handoff-entry.md"),
    ("## From an Empty Store (Greenfield Path)", "references/greenfield-path.md"),
    ("## Theme Media in Storefront > Assets", "references/storefront-media-library.md"),
    ("## Design to Theme Workflow", "references/design-to-theme.md"),
    ("## Task Recipes", "references/task-recipes.md"),
    ("## Deployment Workflow", "references/deployment-workflow.md"),
)


def read_skill_corpus() -> str:
    """Return SKILL.md with each mode-loaded reference expanded in place.

    Every mode reference must exist and be linked from SKILL.md so guidance
    tests never pass on unreachable files, while preserving section order and
    unique headings for section-slicing tests.
    """
    text = SKILL.read_text(encoding="utf-8")
    for heading, rel in MODE_SECTIONS:
        ref_text = (ROOT / rel).read_text(encoding="utf-8")
        idx = ref_text.find(heading)
        assert idx != -1, f"{rel} must contain {heading}"
        section_body = ref_text[idx:].rstrip() + "\n\n---\n\n"
        pattern = re.compile(
            rf"(?ms)^{re.escape(heading)}\n.*?(?=^## |\Z)"
        )
        m = pattern.search(text)
        assert m is not None, f"Expected stub heading {heading} in SKILL.md"
        stub = m.group(0)
        assert f"]({rel})" in stub, f"Stub {heading} in SKILL.md must link ({rel})"
        text = text[: m.start()] + section_body + text[m.end() :]
    return text
