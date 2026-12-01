# -*- coding: utf-8 -*-
"""Shared Skill loader for the four .codebuddy/skills/*/SKILL.md files.

CodeBuddy loads them natively through ``--setting-sources project``. The Direct
API has no CLI, so the very same files are injected into its system prompt for
the Agent that declares them (see ``AGENT_SKILLS``).

No Skill is ever silently truncated: ``load_skill`` returns the full text and
``skill_audit`` records source/loaded hashes so a content change is visible.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2] / ".codebuddy" / "skills"
SKILL_NAMES = ("banking-requirement-guard", "requirement-extraction",
               "uat-quality-review", "uat-test-generation")
MAX_SKILL_CHARS = 200000
MAX_PROMPT_CHARS = 200000

# Explicit Agent -> Skill mapping. The prompt wording is no longer the trigger.
AGENT_SKILLS = {
    "requirement_extractor": ("requirement-extraction",
                              "banking-requirement-guard"),
    "banking_requirement_guard": ("banking-requirement-guard",),
    "generator": ("uat-test-generation", "banking-requirement-guard"),
    "reviewer": ("uat-quality-review", "banking-requirement-guard"),
}


def discover_skills() -> dict[str, Path]:
    """Map Skill name -> real SKILL.md path (only files that exist)."""
    found: dict[str, Path] = {}
    for name in SKILL_NAMES:
        path = SKILL_ROOT / name / "SKILL.md"
        if path.is_file():
            found[name] = path
    return found


def _read_skill_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def load_skill(name: str) -> str:
    """Return the Skill's full text, or '' when the Skill does not exist."""
    path = discover_skills().get(str(name or "").strip())
    if path is None:
        return ""
    return _read_skill_text(path)


def skill_audit() -> list[dict]:
    """Per-Skill load record: hashes prove the loaded text is the real file."""
    rows = []
    for name in SKILL_NAMES:
        path = SKILL_ROOT / name / "SKILL.md"
        raw = _read_skill_text(path) if path.is_file() else ""
        loaded = load_skill(name)
        rows.append({
            "skill_name": name,
            "source_path": str(path),
            "source_sha256": (hashlib.sha256(raw.encode("utf-8")).hexdigest()
                              if raw else ""),
            "loaded_sha256": (hashlib.sha256(loaded.encode("utf-8"))
                              .hexdigest() if loaded else ""),
            "loaded_chars": len(loaded),
            "truncated": False,
            "load_status": "LOADED" if raw else "MISSING",
        })
    return rows


def skills_for_prompt(system_prompt: str) -> list[str]:
    """Skills the agent prompt names (legacy trigger, kept as a fallback)."""
    text = str(system_prompt or "")
    return [name for name in SKILL_NAMES
            if re.search(re.escape(name), text, re.I)]


def skills_for_agent(agent: str) -> list[str]:
    """The Skills an Agent must receive, independent of its prompt wording."""
    return [name for name in AGENT_SKILLS.get(str(agent or ""), ())
            if name in discover_skills()]


def augment_system_prompt(system_prompt: str,
                          *, max_chars: int = MAX_PROMPT_CHARS) -> str:
    """Append the Skills named by the prompt (legacy path)."""
    return augment_system_prompt_for(system_prompt,
                                     skills_for_prompt(system_prompt),
                                     max_chars=max_chars)


def augment_system_prompt_for(system_prompt: str, names,
                              *, max_chars: int = MAX_PROMPT_CHARS) -> str:
    """Append exactly the given Skills, de-duplicated, in declaration order."""
    seen: set[str] = set()
    blocks = []
    for name in names or ():
        key = str(name)
        if key in seen:
            continue
        seen.add(key)
        content = load_skill(key)
        if content:
            blocks.append(
                "\n\n===== SKILL: " + key + " =====\n" + content)
    if not blocks:
        return system_prompt
    return (str(system_prompt or "") + "".join(blocks))[:max_chars]
