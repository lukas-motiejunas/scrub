"""`scrub git --history`: rewrite every commit and tag with git-filter-repo.

The safety contract (CLAUDE.md rules 1, 4, 5), in the order the code enforces it:
  1. Dry run by default. The preview runs msgfilter over the raw message of every commit in
     `git rev-list --all` (and every annotated tag); --apply hands filter-repo a
     --message-callback that loads THAT SAME FILE and calls the same function. Paths are
     decided here too (paths.plan over every path in history) and passed to filter-repo as
     literal paths, so filter-repo makes no matching decision of its own.
  2. A remove_paths rule that hits a licence file aborts before anything else.
  3. --apply needs: filter-repo found, clean tracked tree, no merge/rebase/cherry-pick/revert
     in progress, and --yes or the repo name typed back.
  4. `git bundle create <backup_dir>/<repo>-<UTC>.bundle --all`, then `git bundle verify`;
     a failed verify aborts with history untouched.
  5. Personal files that the rewrite would delete from the working tree (filter-repo ends
     with `git reset --hard`; measured 2026-12-11) are copied aside and put back.
  6. Reports the commit count before and after: filter-repo drops a commit whose only change
     was a removed path (measured in the dogfood run, 2026-12-11).
  7. Never pushes. filter-repo removes `origin` itself; we print the commands to re-add it
     and force-push for a human to run.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from scrub import __version__, audit, gitx, msgfilter, paths
from scrub.config import Config
from scrub.report import Report
from scrub.worktree import ProtectedPathError, protected_error

# Spec order: `git filter-repo`, else Python 3.8's module (the owner's PC has it there).
# -I: filter-repo runs with cwd = the repo, and `-m` would otherwise import a
# git_filter_repo.py the repo itself ships. cmd[0] is resolved by gitx.which (never cwd).
FILTER_REPO_CANDIDATES = [["git", "filter-repo"], ["py", "-3.8", "-I", "-m", "git_filter_repo"]]
INSTALL_HINT = ("Install it with `uv tool install git-filter-repo` (or `pip install git-filter-repo`) "
                "so that `git filter-repo --version` works, then re-run.")
IN_PROGRESS = {"MERGE_HEAD": "merge", "rebase-merge": "rebase", "rebase-apply": "rebase or am",
               "CHERRY_PICK_HEAD": "cherry-pick", "REVERT_HEAD": "revert"}


class HistoryError(Exception):
    pass


@dataclass
class HistoryPlan:
    commits: list[str]
    tags: list[str]
    messages: audit.MessageAudit  # commits and tags together
    tag_changes: int
    plan: paths.Plan
    path_commits: dict[str, int]  # rule -> commits that touched one of its paths


def preview(root: Path, cfg: Config) -> HistoryPlan:
    commits = audit.rev_list(root, ["--all"])
    tags = audit.annotated_tags(root)
    msgs = audit.audit_messages(root, cfg.cleaner(), commits + tags)
    all_paths = audit.paths_in_commits(root, ["--all"], added_only=False)
    plan = audit.plan_paths(cfg, all_paths)
    path_commits = {}
    for rule, ps in plan.removed.items():
        out = gitx.run(["log", "--all", "--format=%H", "-m", "--", *[f":(literal){p}" for p in ps]],
                       root).stdout.split()
        path_commits[rule] = len(set(out))
    return HistoryPlan(commits, tags, msgs, sum(1 for t in tags if t in msgs.examples), plan,
                       path_commits)


def find_filter_repo() -> tuple[list[str], str] | None:
    for cmd in FILTER_REPO_CANDIDATES:
        exe = gitx.which(cmd[0])
        if exe is None:
            continue
        cmd = [exe] + cmd[1:]
        try:
            p = subprocess.run(cmd + ["--version"], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode == 0 and p.stdout.strip():
            return cmd, p.stdout.strip()
    return None


def callback_body(cfg: Config) -> str:
    """The --message-callback body. filter-repo wraps it in `def callback(message):` and keeps
    its globals between calls, so msgfilter is loaded once per run, from this installed file."""
    return "\n".join([
        "g = globals()",
        "if '_scrub_clean' not in g:",
        "    import importlib.util",
        f"    spec = importlib.util.spec_from_file_location('_scrub_msgfilter', {msgfilter.__file__!r})",
        "    mod = importlib.util.module_from_spec(spec)",
        "    spec.loader.exec_module(mod)",
        f"    g['_scrub_clean'] = mod.make_cleaner({cfg.remove_trailers!r}, {cfg.remove_lines!r})",
        "return g['_scrub_clean'](message)",
    ])


def verify_bundle(root: Path, bundle: Path) -> tuple[bool, str]:
    p = gitx.run(["bundle", "verify", str(bundle)], root, check=False)
    return p.returncode == 0, (p.stdout + p.stderr).decode("utf-8", "replace").strip()


def _preconditions(root: Path) -> None:
    # In-progress state first: a resolved-but-uncommitted merge also looks like a dirty tree,
    # and "finish the merge" is the instruction that actually helps.
    for name, what in IN_PROGRESS.items():
        if gitx.git_path(root, name).exists():
            raise HistoryError(f"a {what} is in progress; finish or abort it first")
    dirty = gitx.out(["status", "--porcelain", "--untracked-files=no"], root).strip()
    if dirty:
        raise HistoryError("the working tree must be clean (commit your changes first; never "
                           "`git stash` your way around a history rewrite):\n" + dirty)


def _confirm(root: Path, yes: bool) -> None:
    if yes:
        return
    try:
        typed = input(f"This rewrites ALL history of '{root.name}'. Type the repo name to confirm: ")
    except EOFError:
        typed = ""
    if typed.strip() != root.name:
        raise HistoryError(f"confirmation failed: expected the repo name '{root.name}' "
                           "(or pass --yes in scripts). Nothing was changed.")


def redact_url(url: str) -> str:
    """Hide credentials before a URL is printed (reports land in terminals and CI logs).
    Rule, for scheme://rest (over-redacting is the safe direction):
      1. Cut rest at the first '?' or '#'. If an '@' appears after that cut, we cannot tell a
         password holding '?'/'#' from a query holding '@': hide everything (scheme://***).
         Otherwise the query/fragment is shown as ?*** (it may carry a token).
      2. Before the cut, userinfo is everything up to the LAST '@' (a password may hold '/' or
         '@'): user:password -> user:***, token-only -> ***.
    scp-style `git@host:path` and local paths carry no secret and are left alone."""
    m = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)(.*)$", url)
    if not m:
        return url
    scheme, rest = m.groups()
    cut = min([i for i in (rest.find(c) for c in "?#") if i != -1], default=len(rest))
    rest, after = rest[:cut], rest[cut:]
    if "@" in after:
        return scheme + "***"
    tail = "?***" if after else ""
    userinfo, at, hostpath = rest.rpartition("@")
    if not at:
        return scheme + rest + tail
    user = userinfo.split(":", 1)[0] + ":***" if ":" in userinfo else "***"
    return f"{scheme}{user}@{hostpath}{tail}"


def _remotes(root: Path) -> dict[str, str]:
    """{name: push url}. One git call per remote: `git remote -v` output cannot be split
    safely when a URL or local path contains spaces (it lost one in the dogfood run)."""
    names = gitx.out(["remote"], root).split()
    return {n: gitx.out(["remote", "get-url", "--push", n], root).strip() for n in names}


def run_history(root: Path, cfg: Config, apply: bool, yes: bool) -> tuple[int, Report]:
    hp = preview(root, cfg)
    if hp.plan.protected:
        raise protected_error(hp.plan)
    fr = find_filter_repo()
    msgs, plan = hp.messages, hp.plan
    n_commits = len(hp.commits)

    r = Report(f"scrub {__version__} git --history | repo {root.name} | {n_commits} commits, "
               f"{len(hp.tags)} annotated tags | config: {cfg.source}", dry_run=not apply)
    r.lines.append("git-filter-repo: " + (f"{fr[1]} via `{' '.join(fr[0])}`" if fr
                                          else "NOT FOUND. " + INSTALL_HINT))
    for (kind, rule), shas in msgs.by_rule.items():
        c = sum(1 for s in shas if s not in hp.tags)
        t = len(shas) - c
        r.changed.append((rule, f"{c} / {n_commits} commits" + (f", {t} tag{'s' * (t != 1)}" if t else "")))
    for rule, ps in plan.removed.items():
        r.changed.append((rule, f"{len(ps)} path(s), in {hp.path_commits[rule]} commit(s)"))
        r.changed += [(f"    {p}", "") for p in ps[:20]]
        if len(ps) > 20:
            r.changed.append((f"    ... and {len(ps) - 20} more", ""))
    for reason, shas in msgs.kept.items():
        r.protected.append((reason, f"kept in {len(shas)} commit(s)/tag(s), protected in code"))
    for rule, ps in plan.kept.items():
        r.protected.append((f"keep_paths {rule}", f"{len(ps)} path(s) kept in every commit"))
    for sha, (before, after) in list(msgs.examples.items())[:1]:
        from scrub.check import _diff_lines
        r.lines.append(f"Example {sha[:10]}:")
        r.lines += _diff_lines(before, after)

    if not msgs.examples and not plan.removed:
        r.lines.append("Nothing to rewrite: no configured trailer, line or path in any commit or tag.")
        r.undo = ["nothing changed"]
        return 0, r

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bundle = cfg.backup_dir / f"{root.name}-{stamp}.bundle"
    if not apply:
        r.lines += [
            "",
            "IF YOU APPLY:",
            f"  * Commit IDs change from the first edited commit on; {len(hp.tags)} annotated tag(s) are rewritten.",
            "  * Everyone with a clone must re-clone (or hard-reset). Open PRs and hash links break.",
            "  * Forks and old clones keep the old history; a rewrite does not un-publish.",
            f"  * A verified backup is written first: {bundle.as_posix()}",
            "  * filter-repo removes the 'origin' remote; scrub never pushes.",
            "Next: scrub git --history --apply   (asks you to type the repo name; --yes in scripts)",
        ]
        r.undo = ["dry run: nothing to undo."]
        return 0, r

    # ---- apply ----
    if fr is None:
        raise HistoryError("git-filter-repo not found (tried: "
                           + "; ".join(" ".join(c) for c in FILTER_REPO_CANDIDATES) + "). "
                           + INSTALL_HINT)
    _preconditions(root)
    _confirm(root, yes)
    remotes = _remotes(root)

    cfg.backup_dir.mkdir(parents=True, exist_ok=True)
    gitx.run(["bundle", "create", str(bundle), "--all"], root)
    ok, detail = verify_bundle(root, bundle)
    if not ok:
        raise HistoryError(f"git bundle verify failed for {bundle}; history NOT rewritten.\n{detail}")
    r.lines.append(f"Backup: {bundle.as_posix()} (git bundle verify: ok)")

    # Files the final `reset --hard` would delete: tracked now and removed by the plan.
    on_disk = [p for p in plan.paths if (root / p).is_file() and not (root / p).is_symlink()]
    aside = cfg.backup_dir / f"{root.name}-{stamp}-files"
    for p in on_disk:
        (aside / p).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / p, aside / p)

    args = fr[0] + ["--force", "--replace-refs", "update-no-add",
                    "--message-callback", callback_body(cfg)]
    paths_file = cfg.backup_dir / f"{root.name}-{stamp}-paths.txt"
    if plan.paths:
        if any("\n" in p for p in plan.paths):
            raise HistoryError("a path contains a newline; filter-repo's paths file cannot "
                               "express it. Nothing was rewritten.")
        paths_file.write_text("".join(f"literal:{p}\n" for p in plan.paths), encoding="utf-8",
                              newline="\n")
        args += ["--paths-from-file", str(paths_file), "--invert-paths"]
    # --force: filter-repo's fresh-clone check stands in for a backup; ours is the verified
    # bundle above, so we take responsibility for the precondition it guards.
    p = subprocess.run(args, cwd=root, capture_output=True)
    if p.returncode != 0:
        raise HistoryError(
            "git-filter-repo failed; restore from the bundle if anything looks wrong:\n"
            f"  git clone {bundle.as_posix()} {root.name}-restored\n"
            + (p.stdout + p.stderr).decode("utf-8", "replace"))

    restored = []
    for p_ in on_disk:
        dest = root / p_
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(aside / p_, dest)
            restored.append(p_)

    after = preview(root, cfg)
    left = len(after.messages.examples) + len(after.plan.paths)
    dropped = len(hp.commits) - len(after.commits)
    r.lines.append(f"Commits: {len(hp.commits)} before, {len(after.commits)} after"
                   + (f"; {dropped} became empty once their paths were removed and were dropped "
                      "by filter-repo, messages included (they are in the bundle)." if dropped > 0
                      else "."))
    r.lines.append(f"Re-scan after rewrite: {len(after.messages.examples)} message(s) and "
                   f"{len(after.plan.paths)} path(s) still match"
                   + (" (clean)." if left == 0 else " -- NOT CLEAN, see above."))
    if restored:
        r.protected.append(("personal files on disk",
                            f"{len(restored)} put back after filter-repo's reset --hard "
                            f"(copies in {aside.as_posix()})"))
        r.lines.append("They are untracked now; run `scrub git --apply` to add the ignore rules.")
    gone = sorted(set(remotes) - set(_remotes(root)))
    if gone:
        r.protected.append(("remote(s) " + ", ".join(gone), "removed by filter-repo; scrub never pushes"))
    r.undo = [
        "Restore the old history into a new folder:",
        f"  git clone {bundle.as_posix()} {root.name}-restored",
        f"(The bundle holds every ref as it was before the rewrite; filter-repo's old->new id map is in "
        f"{(gitx.git_path(root, 'filter-repo') / 'commit-map').as_posix()}.)",
    ]
    if remotes:
        r.undo.append("To publish the rewrite (YOU run these; scrub never pushes):")
        for name, url in remotes.items():
            r.undo += [
                f"  git remote add {name} {shlex.quote(redact_url(url))}",
                f"  git fetch {name}",
                f"  git push --force-with-lease {name} --all",
                f"  git push --force-with-lease {name} --tags",
            ]
    print_err = left != 0
    if print_err:
        print("scrub: warning: the re-scan still finds matches; see the report", file=sys.stderr)
    return (2 if print_err else 0), r

