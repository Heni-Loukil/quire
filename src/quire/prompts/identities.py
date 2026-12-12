"""Prompt for grouping committer names that belong to one person."""

GROUP_IDENTITIES = """These names committed to a set of software repositories.

{names}

Some are the same person: an abbreviation, initials, a username, or a name
written with a different capitalisation or separator. Group those together.

Rules:
- Only group names that are clearly the same person.
- When unsure, leave a name in a group of its own.
- Two different people may share a first name. Do not merge on that alone.
- Every name above must appear exactly once across all groups.
- canonical must be the most complete, human readable form of the group.

Reply with JSON only.
"""
