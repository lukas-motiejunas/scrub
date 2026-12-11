"""Third-party code shipped inside scrub. See THIRD_PARTY.md at the repo root.

Rulebook for this folder: upstream files are copied byte for byte from a pinned commit; the only
edits allowed are import adaptations, and each one carries a `# scrub: local change (upstream
<file>)` comment on the changed line. tests/test_vendor.py holds that contract.
"""
