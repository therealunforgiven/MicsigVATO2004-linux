"""Startup git update: fast-forward when clean, never overwrite local work."""

import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from update_check import check_and_update, run_git, to_shell  # noqa: E402


def _git(repo, *args, check=True):
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Update Test",
        "GIT_AUTHOR_EMAIL": "update-test@example.com",
        "GIT_COMMITTER_NAME": "Update Test",
        "GIT_COMMITTER_EMAIL": "update-test@example.com",
        "GIT_TERMINAL_PROMPT": "0",
    })
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=check, capture_output=True, text=True,
    )


def _commit(repo, name, text):
    path = os.path.join(repo, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    _git(repo, "add", name)
    _git(repo, "commit", "-m", f"add {name}")


def _rev(repo):
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _pair(root):
    origin = os.path.join(root, "origin")
    clone = os.path.join(root, "clone")
    os.makedirs(origin)
    _git(origin, "init", "-b", "main")
    _commit(origin, "readme.txt", "one\n")
    _git(root, "clone", origin, clone)
    return origin, clone


class UpdateCheckTests(unittest.TestCase):
    def test_clean_fast_forward(self):
        with tempfile.TemporaryDirectory() as root:
            origin, clone = _pair(root)
            before = _rev(clone)
            _commit(origin, "readme.txt", "two\n")
            result = check_and_update(clone, timeout=3)
            self.assertEqual(result.status, "updated")
            self.assertNotEqual(_rev(clone), before)
            self.assertEqual(_rev(clone), _rev(origin))
            with open(os.path.join(clone, "readme.txt"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "two\n")
            self.assertIn(result.old_rev, result.message)
            self.assertIn(result.new_rev, result.message)
            self.assertIn("export MICSIG_UPDATE_NOTICE=", to_shell(result))

    def test_dirty_tree_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            origin, clone = _pair(root)
            before = _rev(clone)
            _commit(origin, "readme.txt", "upstream\n")
            with open(os.path.join(clone, "readme.txt"), "w", encoding="utf-8") as handle:
                handle.write("local edit\n")
            result = check_and_update(clone, timeout=3)
            self.assertEqual(result.status, "skipped_dirty")
            self.assertEqual(_rev(clone), before)
            with open(os.path.join(clone, "readme.txt"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "local edit\n")
            self.assertIn("uncommitted", result.message)
            self.assertNotIn("git reset", to_shell(result))

    def test_diverged_branch_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            origin, clone = _pair(root)
            _commit(origin, "upstream.txt", "up\n")
            _commit(clone, "local.txt", "mine\n")
            before = _rev(clone)
            result = check_and_update(clone, timeout=3)
            self.assertEqual(result.status, "skipped_diverged")
            self.assertEqual(_rev(clone), before)
            self.assertTrue(os.path.isfile(os.path.join(clone, "local.txt")))
            self.assertFalse(os.path.isfile(os.path.join(clone, "upstream.txt")))

    def test_timeout_does_not_pull(self):
        calls = []

        def hung_fetch(args, cwd, timeout, env):
            calls.append(list(args))
            if "fetch" in args:
                raise subprocess.TimeoutExpired(cmd=args, timeout=timeout)
            return run_git(args, cwd, timeout, env)

        with tempfile.TemporaryDirectory() as root:
            _origin, clone = _pair(root)
            before = _rev(clone)
            result = check_and_update(clone, timeout=3, run=hung_fetch)
            self.assertEqual(result.status, "offline")
            self.assertEqual(_rev(clone), before)
            self.assertFalse(any("pull" in " ".join(cmd) for cmd in calls))
            self.assertIn("skipped", result.message.lower() + " update")

    def test_unreachable_remote_returns_quickly(self):
        with tempfile.TemporaryDirectory() as root:
            repo = os.path.join(root, "repo")
            os.makedirs(repo)
            _git(repo, "init", "-b", "main")
            _commit(repo, "readme.txt", "one\n")
            _git(repo, "remote", "add", "origin", "https://10.255.255.1/does-not-exist.git")
            _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
            _git(repo, "branch", "-u", "origin/main")
            before = _rev(repo)
            started = time.monotonic()
            result = check_and_update(repo, timeout=0.4)
            elapsed = time.monotonic() - started
            self.assertEqual(result.status, "offline")
            self.assertEqual(_rev(repo), before)
            self.assertLess(elapsed, 3.0)
            self.assertNotIn("export MICSIG_UPDATE_NOTICE=", to_shell(result))


if __name__ == "__main__":
    unittest.main()
