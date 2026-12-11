"""`scrub check`: the read-only audit. Also the engine of the pre-push hook.

Scope:
  no range   -> messages of every commit reachable from HEAD; paths = tracked files (ls-files);
                text = those files as they are on disk (what `scrub docs` would edit)
  a range    -> messages of the commits in the range; paths = files added or modified by them;
                text = those files as they are in the newest commit of the range (pre-push:
                the commit being pushed)
Text = the chars engine on every text file plus the [docs] boilerplate on the include files
(textfiles.clean_file, the same pipeline `scrub docs` and the hooks run). A `noted` character
(NBSP by the nbsp setting, an odd space inside a string literal) is listed, not a finding.
Media = the paths in scope that match [media] include, read from the working tree in the
[media] mode (scrub/media/check.py; ASSUMED there: ffprobe needs a file, so even in a range
the working-tree copy is read). An unreadable media file is listed as skipped, not an error.
Exit: 0 clean, 1 findings, 2 error (a remove_paths rule hits a protected licence file).
"""

from __future__ import annotations

from pathlib import Path

from collections import defaultdict

from scrub import __version__, audit, chars, docs_cmd, textfiles
from scrub.config import Config
from scrub.media import check as media_check
from scrub.report import Report

FIX_HINTS = [
    "check is read-only; it changed nothing.",
    "Fix tracked paths:   scrub git --apply            (untrack + .gitignore, files stay on disk)",
    "Fix past commits:    scrub git --history --apply  (rewrites history after a verified backup)",
    "Fix text files:      scrub docs --apply           (hidden characters + docs boilerplate)",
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
    if not in_range:
        ts = textfiles.scan(root, cfg, "worktree")
        text_scope = "tracked text files on disk"
    elif shas:
        ts = textfiles.scan(root, cfg, "commit", rev=shas[0], only=set(candidates))
        ts.results += textfiles.blocking_in_history(root, rev_args, ts.blobs)
        text_scope = (f"those files at {shas[0][:10]}; bidi/tag also in every blob the range "
                      "adds")
    else:
        ts = textfiles.TextScan("commit")
        text_scope = "no commits in range"
    media_findings, media_skipped = media_check.scan(root, cfg, candidates)

    findings, protected, errors = [], [], []
    for (kind, rule), commits in msgs.by_rule.items():
        findings.append({"kind": kind, "rule": rule, "commits": commits})
    for rule, ps in plan.removed.items():
        findings.append({"kind": "path", "rule": rule, "paths": ps})
    findings += _text_findings(ts)
    findings += media_findings
    protected += media_skipped
    for reason, commits in msgs.kept.items():
        protected.append({"what": reason, "why": "protected in code", "commits": commits})
    for rule, ps in plan.kept.items():
        protected.append({"what": f"keep_paths {rule}", "why": "keep_paths wins", "paths": ps})
    for what, why in docs_cmd.protected_rows(ts):
        protected.append({"what": what, "why": why})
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
                  "text": text_scope, "text_files_scanned": ts.scanned,
                  "text_files_skipped": ts.skipped,
                  "media": media_check.SCOPE},
        "findings": findings,
        "chars": [f.as_dict(r.path) for r in ts.results for f in r.findings],
        "docs": [{"path": r.path, "line": n, "pattern": p, "action": action,
                  "text": chars.escape(line)}
                 for r in ts.results
                 for action, rows in (("removed", r.removed), ("refused", r.refused))
                 for p, n, line in rows],
        "protected": protected,
        "errors": errors,
        "exit_code": code,
    }

    r = Report(f"scrub {__version__} check | repo {root.name} | config: {cfg.source}")
    r.lines.append(f"Scanned {_n(msgs.scanned, 'commit')} ({data['scope']['messages']}) and "
                   f"{_n(len(candidates), 'path')} ({path_scope}).")
    r.lines.append(docs_cmd.scope_line(ts, text_scope))
    for e in errors:
        r.lines.append(f"ERROR: {e['message']}")
    for sha, (before, after) in list(msgs.examples.items())[:1]:
        r.lines.append(f"Example {sha[:10]}:")
        r.lines += _diff_lines(before, after)
    r.lines += docs_cmd.detail_lines(ts, include_noted=False)
    for f in findings:
        if f["kind"] in ("chars", "docs"):
            continue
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
    r.changed += docs_cmd.changed_rows(ts)
    for p in protected:
        if "commits" not in p and "paths" not in p:
            r.protected.append((p["what"], p["why"]))
            continue
        n = _n(len(p["commits"]), "commit") if "commits" in p else _n(len(p["paths"]), "path")
        r.protected.append((p["what"], f"kept in {n} ({p['why']})"))
    for e in errors:
        r.protected.append((f"{', '.join(e['paths'])}", f"PROTECTED licence file; rule {e['rule']!r} refused"))
    r.undo = list(FIX_HINTS) + ([media_check.HINT] if media_findings else [])
    r.changed_heading = "-- Findings --"
    return code, data, r


def _text_findings(ts: textfiles.TextScan) -> list[dict]:
    """One entry per chars class and per docs pattern, with the paths and the count."""
    by_class: dict[str, dict[str, int]] = defaultdict(dict)
    by_pattern: dict[str, dict[str, int]] = defaultdict(dict)
    for r in ts.results:
        for f in r.counting:
            by_class[f.cls][r.path] = by_class[f.cls].get(r.path, 0) + 1
        for p, _n_, _l in r.removed:
            by_pattern[p][r.path] = by_pattern[p].get(r.path, 0) + 1
    out = [{"kind": "chars", "rule": cls, "blocking": cls in chars.BLOCKING,
            "paths": sorted(c), "count": sum(c.values())} for cls, c in sorted(by_class.items())]
    out += [{"kind": "docs", "rule": p, "paths": sorted(c), "count": sum(c.values())}
            for p, c in by_pattern.items()]
    return out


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
