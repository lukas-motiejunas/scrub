"""`scrub check`: the read-only audit. Also the engine of the pre-push hook.

Scope:
  no range   -> messages of every commit reachable from HEAD; paths = tracked files (ls-files)
  a range    -> messages of the commits in the range; paths = files added or modified by them
Exit: 0 clean, 1 findings, 2 error (a remove_paths rule hits a protected licence file).
"""

from __future__ import annotations

from pathlib import Path

from scrub import __version__, audit
from scrub.config import Config
from scrub.media import check as media_check
from scrub.report import Report

FIX_HINTS = [
    "check is read-only; it changed nothing.",
    "Fix tracked paths:   scrub git --apply            (untrack + .gitignore, files stay on disk)",
    "Fix past commits:    scrub git --history --apply  (rewrites history after a verified backup)",
]


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def run_check(root: Path, cfg: Config, rev_args: list[str] | None = None,
              scope_label: str | None = None) -> tuple[int, dict, Report]:
    in_range = rev_args is not None
    rev_args = rev_args if in_range else ["HEAD"]
    shas = audit.rev_list(root, rev_args)
    msgs = audit.audit_messages(root, cfg.cleaner(), shas)
    if in_range:
        candidates = audit.paths_in_commits(root, rev_args, added_only=True)
        path_scope = "files added or modified in those commits"
    else:
        candidates = audit.tracked_paths(root)
        path_scope = "tracked files (git ls-files)"
    plan = audit.plan_paths(cfg, candidates)
    media_findings, media_skipped = media_check.scan(root, cfg, candidates)

    findings, protected, errors = [], [], []
    for (kind, rule), commits in msgs.by_rule.items():
        findings.append({"kind": kind, "rule": rule, "commits": commits})
    for rule, ps in plan.removed.items():
        findings.append({"kind": "path", "rule": rule, "paths": ps})
    findings += media_findings
    protected += media_skipped
    for reason, commits in msgs.kept.items():
        protected.append({"what": reason, "why": "protected in code", "commits": commits})
    for rule, ps in plan.kept.items():
        protected.append({"what": f"keep_paths {rule}", "why": "keep_paths wins", "paths": ps})
    for rule, ps in plan.protected.items():
        errors.append({
            "kind": "protected-path", "rule": rule, "paths": ps,
            "message": f"remove_paths rule {rule!r} matches protected licence file(s) "
                       f"{', '.join(ps)}; they are never removed. Narrow the rule.",
        })
    code = 2 if errors else (1 if findings else 0)
    data = {
        "scrub": __version__,
        "repo": str(root),
        "config": cfg.source,
        "scope": {"messages": scope_label or "HEAD", "commits_scanned": msgs.scanned,
                  "paths": path_scope, "paths_scanned": len(candidates),
                  "media": media_check.SCOPE},
        "findings": findings,
        "protected": protected,
        "errors": errors,
        "exit_code": code,
    }

    r = Report(f"scrub {__version__} check | repo {root.name} | config: {cfg.source}")
    r.lines.append(f"Scanned {_n(msgs.scanned, 'commit')} ({data['scope']['messages']}) and "
                   f"{_n(len(candidates), 'path')} ({path_scope}).")
    for e in errors:
        r.lines.append(f"ERROR: {e['message']}")
    for sha, (before, after) in list(msgs.examples.items())[:1]:
        r.lines.append(f"Example {sha[:10]}:")
        r.lines += _diff_lines(before, after)
    for f in findings:
        if f["kind"] == "path":
            r.changed.append((f["rule"], _n(len(f["paths"]), "path")))
            r.changed += [(f"    {p}", "") for p in f["paths"][:20]]
            if len(f["paths"]) > 20:
                r.changed.append((f"    ... and {len(f['paths']) - 20} more", ""))
        elif f["kind"] == "media":
            r.changed.append((f["rule"], _n(len(f["paths"]), "file")))
            r.changed += [(f"    {p}", ", ".join(f["fields"][p])) for p in f["paths"][:20]]
            if len(f["paths"]) > 20:
                r.changed.append((f"    ... and {len(f['paths']) - 20} more", ""))
        else:
            r.changed.append((f["rule"], _n(len(f["commits"]), "commit")))
    for p in protected:
        n = _n(len(p["commits"]), "commit") if "commits" in p else _n(len(p["paths"]), "path")
        r.protected.append((p["what"], f"kept in {n} ({p['why']})"))
    for e in errors:
        r.protected.append((f"{', '.join(e['paths'])}", f"PROTECTED licence file; rule {e['rule']!r} refused"))
    r.undo = list(FIX_HINTS) + ([media_check.HINT] if media_findings else [])
    r.changed_heading = "-- Findings --"
    return code, data, r


def _diff_lines(before: bytes, after: bytes) -> list[str]:
    """Show the message with removed lines marked '-'. Works because msgfilter only deletes."""
    b = before.decode("utf-8", "replace").rstrip("\n").split("\n")
    a = after.decode("utf-8", "replace").rstrip("\n").split("\n")
    out, j = [], 0
    for line in b:
        if j < len(a) and a[j] == line:
            out.append(f"  | {line}")
            j += 1
        elif line.strip():
            out.append(f"  |-{line}")
    return out
