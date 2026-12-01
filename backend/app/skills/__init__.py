"""Credon skills package — skills as packages (agentskills.io shape).

Each skill is a folder ``backend/app/skills/<name>/`` holding a ``SKILL.md``
with YAML frontmatter (name, description, when_to_use, inputs, outputs,
route, mode) plus short instructions for the agent. The agent sees only
names + descriptions (progressive disclosure) and loads the full
instructions only when a skill matches the user's intent.

Only the registry and the CSV summariser are Python; everything else in a
skill package is the SKILL.md itself. No new dependencies: the frontmatter
parser here is stdlib-only (PyYAML is NOT in backend/requirements.txt).
"""

from app.skills.registry import Skill, SkillMatch, get_skill, list_skills, match_skill

__all__ = ["Skill", "SkillMatch", "get_skill", "list_skills", "match_skill"]
