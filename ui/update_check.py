"""Fast, offline-safe fast-forward check used before the scope UI starts.

``launch_scope.sh`` runs this and only then starts Python, so a clean
fast-forward is already on disk for that launch. A dirty tree, a diverged
branch, or a fetch that does not answer within the timeout is left untouched.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import time
from dataclasses import dataclass


class UpdateTimeout(Exception):
    pass


@dataclass
class UpdateResult:
    status: str
    message: str = ""
    old_rev: str = ""
    new_rev: str = ""


def _git_env(base=None):
    env = dict(os.environ if base is None else base)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def run_git(args, cwd, timeout, env):
    """Run one git command. ``timeout`` is the remaining budget, in seconds."""
    try:
        return subprocess.run(
            list(args),
            cwd=cwd,
            timeout=max(0.05, float(timeout)),
            capture_output=True,
            text=True,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise UpdateTimeout("timed out") from exc
    except OSError as exc:
        raise UpdateTimeout(str(exc)) from exc


def _sh_single(text):
    return "'" + str(text).replace("'", "'\"'\"'") + "'"


def to_shell(result: UpdateResult) -> str:
    """Shell snippet: print the one-line notice and export it for the UI."""
    announce = {"updated", "skipped_dirty", "skipped_diverged", "offline"}
    remember = {"updated", "skipped_dirty", "skipped_diverged"}
    if result.status not in announce or not result.message:
        return ""
    lines = [f"printf '%s\\n' {_sh_single(result.message)}"]
    if result.status in remember:
        lines.append(f"export MICSIG_UPDATE_NOTICE={_sh_single(result.message)}")
    return "\n".join(lines) + "\n"


def check_and_update(repo, timeout=3.0, run=None) -> UpdateResult:
    """Fetch and fast-forward ``repo`` when that is safe.

    Never resets, checks out, or stashes. ``run`` is the git runner, so tests
    can simulate a hung fetch without waiting on the network.
    """
    repo = os.path.abspath(repo)
    runner = run or run_git
    env = _git_env()
    deadline = time.monotonic() + max(0.1, float(timeout))

    def remaining():
        return deadline - time.monotonic()

    def git(args, check=True):
        if remaining() <= 0:
            raise UpdateTimeout("timed out")
        proc = runner(args, repo, remaining(), env)
        if check and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(detail or f"git exited {proc.returncode}")
        return proc

    try:
        inside = git(["git", "rev-parse", "--is-inside-work-tree"], check=False)
        if inside.returncode != 0 or (inside.stdout or "").strip() != "true":
            return UpdateResult("skipped_not_repo")

        head = git(["git", "symbolic-ref", "-q", "HEAD"], check=False)
        if head.returncode != 0:
            return UpdateResult("skipped_detached", "Update skipped: detached HEAD. Not pulling.")
        branch = (head.stdout or "").strip().removeprefix("refs/heads/") or "HEAD"

        upstream = git(["git", "rev-parse", "--abbrev-ref", "@{upstream}"], check=False)
        if upstream.returncode != 0:
            return UpdateResult("skipped_no_upstream")
        remote = (upstream.stdout or "").strip().split("/", 1)[0]
        if not remote:
            return UpdateResult("skipped_no_upstream")

        try:
            git(["git", "fetch", "--quiet", remote])
        except (UpdateTimeout, RuntimeError, subprocess.TimeoutExpired):
            return UpdateResult("offline", f"Update check skipped: no response from {remote} ({timeout:g}s).")

        counts = git(["git", "rev-list", "--left-right", "--count", "HEAD...@{upstream}"])
        ahead_s, behind_s = (counts.stdout or "0 0").split()[:2]
        ahead, behind = int(ahead_s), int(behind_s)
        if ahead and behind:
            return UpdateResult(
                "skipped_diverged",
                f"Update skipped: {branch} has diverged from upstream. Not pulling.",
            )
        if behind == 0:
            return UpdateResult("up_to_date")

        dirty = git(["git", "diff-index", "--quiet", "HEAD", "--"], check=False)
        if dirty.returncode != 0:
            return UpdateResult(
                "skipped_dirty",
                "Update skipped: uncommitted changes. Not pulling.",
            )

        old = (git(["git", "rev-parse", "--short", "HEAD"]).stdout or "").strip()
        try:
            git(["git", "pull", "--ff-only", "--quiet"])
        except (UpdateTimeout, RuntimeError, subprocess.TimeoutExpired):
            return UpdateResult(
                "offline",
                "Update skipped: fast-forward did not finish. Local files were left as they were.",
            )
        new = (git(["git", "rev-parse", "--short", "HEAD"]).stdout or "").strip()
        return UpdateResult(
            "updated",
            f"Updated {branch} {old}..{new}",
            old_rev=old,
            new_rev=new,
        )
    except (UpdateTimeout, subprocess.TimeoutExpired):
        return UpdateResult("offline", f"Update check skipped: no response from upstream ({timeout:g}s).")
    except RuntimeError as exc:
        return UpdateResult("offline", f"Update check skipped: {exc}".splitlines()[0][:200])


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fast-forward this repo when it is safe.")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--timeout", type=float, default=3.0)
    parser.add_argument("--shell", action="store_true", help="Print a shell snippet for launch_scope.sh")
    args = parser.parse_args(argv)
    result = check_and_update(args.repo, timeout=args.timeout)
    if args.shell:
        text = to_shell(result)
        if text:
            print(text, end="")
    elif result.message:
        print(result.message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
