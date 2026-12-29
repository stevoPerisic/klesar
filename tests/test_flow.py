import fcntl
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


STABLE = "release/stable"
FEATURE = "feature/frost-dates"
CLI = shutil.which("klesar")
SERVICE = Path(__file__).with_name("fake_service.py").resolve()


class StandaloneFlow(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(CLI, "Install the CLI and put klesar on PATH before running the tests.")
        tmp = tempfile.TemporaryDirectory(prefix="klesar-test-")
        self.addCleanup(tmp.cleanup)
        self.sandbox = Path(tmp.name).resolve()
        self.repo = self.sandbox / "Cedar Almanac"
        self.remote = self.sandbox / "remote.git"
        self.target = self.sandbox / "Cedar Almanac-worktrees" / "frost-dates"
        self.pr_file = self.sandbox / "pr.json"
        self.body = self.sandbox / "description.md"
        self.body.write_text("Records the first frost date.\n", encoding="utf-8")
        bin_dir = self.sandbox / "bin"
        bin_dir.mkdir()
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Cedar Almanac Maintainer",
            "GIT_AUTHOR_EMAIL": "maintainer@example.invalid",
            "GIT_COMMITTER_NAME": "Cedar Almanac Maintainer",
            "GIT_COMMITTER_EMAIL": "maintainer@example.invalid",
            "GIT_SSH_VARIANT": "ssh",
            "FIXTURE_REMOTE": str(self.remote),
            "FIXTURE_PR": str(self.pr_file),
            "LC_ALL": "C",
        }
        service = shlex.join((sys.executable, str(SERVICE)))
        self.env["GIT_SSH_COMMAND"] = f"{service} ssh"
        gh = bin_dir / "gh"
        gh.write_text(f'#!/bin/sh\nexec {service} gh "$@"\n', encoding="utf-8")
        gh.chmod(0o755)

        self.repo.mkdir()
        self.git("init", "--initial-branch", STABLE)
        self.git("init", "--bare", "--initial-branch", STABLE, str(self.remote))
        self.git("remote", "add", "delivery", "git@github.com:Example/Cedar-Almanac.git")
        (self.repo / "seasons.txt").write_text("Spring\nSummer\nFall\nWinter\n", encoding="utf-8")
        (self.repo / "verify.sh").write_text(
            'set -eu\n'
            'test "$(wc -l < seasons.txt)" -ge 4\n'
            'test "$KLESAR_HEAD" = "$(git rev-parse HEAD)"\n'
            'git merge-base --is-ancestor "$KLESAR_BASE" "$KLESAR_HEAD"\n'
            'if [ "${CHANGE_DURING_CHECK:-}" = yes ]; then\n'
            '    git commit --allow-empty -m "Changed during check"\n'
            'fi\n'
            'if [ -n "${ADVANCE_BASE_TO:-}" ]; then\n'
            '    git --git-dir "$FIXTURE_REMOTE" update-ref refs/heads/release/stable "$ADVANCE_BASE_TO"\n'
            'fi\n'
            'test "${FAIL_CHECK:-}" != yes\n',
            encoding="utf-8",
        )
        self.git("add", ".")
        self.git("commit", "-m", "Create seasonal almanac")
        self.klesar("init", "--remote", "delivery", "--integration", STABLE,
                "--check", "sh verify.sh", "--check", "test -f seasons.txt")
        self.git("add", ".klesar.toml")
        self.git("commit", "-m", "Configure almanac checks")
        self.git("push", "delivery", STABLE)

    def command(self, argv, cwd=None, *, data=None, failure=None, extra_env=None):
        result = subprocess.run(
            argv, cwd=cwd or self.repo, env={**self.env, **(extra_env or {})},
            input=data, text=True, capture_output=True, timeout=120,
        )
        output = result.stdout + result.stderr
        if failure is None:
            self.assertEqual(result.returncode, 0, output)
        else:
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn(failure, output)
        return output.rstrip("\n")

    def git(self, *args, cwd=None, **kwargs):
        return self.command(["git", *args], cwd, **kwargs)

    def klesar(self, *args, cwd=None, **kwargs):
        return self.command([CLI, *args], cwd, **kwargs)

    def start(self):
        return self.klesar("start", "frost-dates")

    def commit_feature(self):
        with (self.target / "seasons.txt").open("a", encoding="utf-8") as file:
            file.write("First frost: October 18\n")
        self.git("add", "seasons.txt", cwd=self.target)
        self.git("commit", "-m", "Add frost dates", cwd=self.target)
        return self.git("rev-parse", "HEAD", cwd=self.target)

    def advance_integration(self):
        self.git("commit", "--allow-empty", "-m", "Advance upstream")
        self.git("push", "delivery", STABLE)
        return self.git("rev-parse", "HEAD")

    def prepare_review(self):
        self.start()
        self.commit_feature()
        self.klesar("check", cwd=self.target)
        self.klesar("review", cwd=self.target, data="reviewed\n")

    def pr(self, **kwargs):
        return self.klesar("pr", "--title", "Add frost dates", "--body-file", str(self.body),
                       cwd=self.target, **kwargs)

    def metadata(self, name):
        directory = self.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=self.target)
        return Path(directory) / "klesar" / f"{name}.json"

    def close_pr(self, *, merged):
        data = json.loads(self.pr_file.read_text(encoding="utf-8"))
        data.update(state="closed", head_sha=self.git("rev-parse", "HEAD", cwd=self.target))
        if merged:
            self.git("fetch", "delivery")
            self.git("merge", "--squash", f"delivery/{FEATURE}")
            self.git("commit", "-m", "Squash merge frost dates")
            self.git("push", "delivery", STABLE)
            data["merged_at"] = "2026-12-28T12:00:00Z"
        self.pr_file.write_text(json.dumps(data), encoding="utf-8")

    def clean(self, *args, **kwargs):
        return self.klesar("clean", "frost-dates", *args, **kwargs)

    def test_install_to_pr_and_idempotent_retry(self):
        base = self.advance_integration()
        # The primary checkout can be behind; feature creation uses the fetched remote commit.
        self.git("reset", "--hard", "HEAD~")
        self.assertIn(base, self.start())
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.target), base)
        upstream = self.git("for-each-ref", "--format=%(upstream)", f"refs/heads/{FEATURE}", cwd=self.target)
        self.assertFalse(upstream)
        head = self.commit_feature()
        output = self.klesar("check", cwd=self.target)
        self.assertIn(f"Feature head {head}", output)
        self.assertIn(f"Integration base ({STABLE}) {base}", output)
        self.assertIn("First frost: October 18", self.klesar("review", cwd=self.target, data="reviewed\n"))
        for record in ("check", "review"):
            snapshot = json.loads(self.metadata(record).read_text(encoding="utf-8"))["snapshot"]
            self.assertEqual((snapshot["head"], snapshot["base"]), (head, base))
        url = "https://github.com/example/cedar-almanac/pull/17"
        self.assertIn(url, self.pr())
        self.assertIn(url, self.pr())
        head_on_remote = self.git("--git-dir", str(self.remote), "rev-parse", f"refs/heads/{FEATURE}")
        self.assertEqual(head_on_remote, head)
        self.assertEqual(self.git("--git-dir", str(self.remote), "rev-parse", f"refs/heads/{STABLE}"), base)
        self.assertEqual(self.pr_file.with_suffix(".log").read_text().count("POST "), 1)

    def test_provisioning_rejects_duplicates_invalid_names_and_failed_fetch(self):
        for name in ("../escape", "UPPER", "a/b", "a;echo", "a" * 64):
            with self.subTest(name=name):
                self.klesar("start", name, failure="lowercase")
        self.klesar("start", "frost-dates", failure="fetch failed",
                extra_env={"FIXTURE_REMOTE": str(self.sandbox / "missing.git")})
        self.assertFalse(self.target.exists())
        self.assertFalse(self.git("for-each-ref", f"refs/heads/{FEATURE}"))
        self.start()
        self.klesar("start", "frost-dates", failure="occupied")

    def test_rejects_primary_nested_detached_mismatched_and_locked_checkouts(self):
        self.start()
        self.commit_feature()
        self.klesar("check", failure="assigned feature")
        self.klesar("start", "other", cwd=self.target, failure="primary checkout")
        subdir = self.target / "subdir"
        subdir.mkdir()
        self.klesar("review", cwd=subdir, failure="checkout root")
        self.git("worktree", "lock", str(self.target))
        self.klesar("check", cwd=self.target, failure="locked")
        self.git("worktree", "unlock", str(self.target))
        self.git("switch", "--detach", cwd=self.target)
        self.klesar("check", cwd=self.target, failure="Expected branch")
        self.git("switch", "-c", "feature/other", cwd=self.target)
        self.klesar("check", cwd=self.target, failure="Expected branch")
        self.git("switch", FEATURE, cwd=self.target)
        moved = self.target.with_name("moved")
        self.git("worktree", "move", str(self.target), str(moved))
        self.klesar("check", cwd=moved, failure="assigned feature")

    def test_lifecycle_lock_is_shared_across_worktrees(self):
        self.start()
        self.commit_feature()
        lockfile = self.repo / ".git" / "klesar.lock"
        with lockfile.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.klesar("check", cwd=self.target, failure="Another klesar lifecycle operation")
            self.klesar("start", "other", failure="Another klesar lifecycle operation")

    def test_symlinks_in_worktree_container_and_state_are_rejected(self):
        outside = self.sandbox / "outside"
        outside.mkdir()
        self.target.parent.symlink_to(outside, target_is_directory=True)
        self.klesar("start", "frost-dates", failure="symlink")
        self.target.parent.unlink()
        self.start()
        self.commit_feature()
        self.metadata("check").symlink_to(outside / "record.json")
        self.klesar("check", cwd=self.target, failure="Invalid klesar check record")
        self.assertEqual(list(outside.iterdir()), [])

    def test_checks_fail_fast_and_head_changes_cannot_be_recorded(self):
        self.start()
        self.commit_feature()
        output = self.klesar("check", cwd=self.target, failure="Check 1 failed", extra_env={"FAIL_CHECK": "yes"})
        self.assertNotIn("Running check 2", output)
        self.assertFalse(self.metadata("check").exists())
        self.klesar("check", cwd=self.target, failure="head changed",
                extra_env={"CHANGE_DURING_CHECK": "yes"})
        self.assertFalse(self.metadata("check").exists())

    def test_review_requires_passing_checks_and_confirmation(self):
        self.start()
        self.commit_feature()
        self.klesar("review", cwd=self.target, failure="stale check evidence", data="reviewed\n")
        self.klesar("check", cwd=self.target)
        self.klesar("review", cwd=self.target, failure="confirmation was declined", data="no\n")
        self.assertFalse(self.metadata("review").exists())

    def test_new_feature_head_invalidates_review_before_github_calls(self):
        self.prepare_review()
        self.git("commit", "--allow-empty", "-m", "Amend reviewed scope", cwd=self.target)
        self.pr(failure="stale review evidence")
        self.assertFalse(self.pr_file.with_suffix(".log").exists())
        self.assertFalse(self.git("--git-dir", str(self.remote), "for-each-ref", f"refs/heads/{FEATURE}"))

    def test_moved_base_invalidates_review_and_requires_incorporation(self):
        self.prepare_review()
        new_base = self.advance_integration()
        output = self.pr(failure="stale review evidence")
        self.assertIn(new_base, output)
        self.assertFalse(self.pr_file.with_suffix(".log").exists())
        self.klesar("check", cwd=self.target, failure=f"Update your feature with delivery/{STABLE}")
        self.git("merge", "--no-edit", f"delivery/{STABLE}", cwd=self.target)
        self.klesar("check", cwd=self.target)
        self.klesar("review", cwd=self.target, data="reviewed\n")
        self.pr()

    def test_pr_reruns_checks_before_push(self):
        self.prepare_review()
        self.pr(failure="Check 1 failed", extra_env={"FAIL_CHECK": "yes"})
        self.assertFalse(self.metadata("check").exists())
        self.assertFalse(self.pr_file.exists())
        self.assertFalse(self.git("--git-dir", str(self.remote), "for-each-ref", f"refs/heads/{FEATURE}"))

    def test_integration_move_during_checks_prevents_pr_submission(self):
        self.prepare_review()
        base = self.git("rev-parse", "HEAD")
        updated = self.advance_integration()
        self.git("--git-dir", str(self.remote), "update-ref", f"refs/heads/{STABLE}", base)
        self.pr(failure="Integration base moved", extra_env={"ADVANCE_BASE_TO": updated})
        self.assertFalse(self.metadata("check").exists())
        self.assertFalse(self.pr_file.exists())
        self.assertFalse(self.git("--git-dir", str(self.remote), "for-each-ref", f"refs/heads/{FEATURE}"))

    def test_existing_pr_with_foreign_head_repository_fails_closed(self):
        self.prepare_review()
        self.pr()
        self.pr(failure="GitHub pull request head differs", extra_env={"FIXTURE_PR_HEAD_REPO": "fork/cedar-almanac"})
        self.assertEqual(self.pr_file.with_suffix(".log").read_text().count("POST "), 1)

    def test_reuses_existing_pr_after_integration_moves_even_with_historical_api_sha(self):
        self.prepare_review()
        self.pr()
        old_base = self.git("rev-parse", "HEAD")
        self.advance_integration()
        self.git("fetch", "delivery", cwd=self.target)
        self.git("merge", "--no-edit", f"delivery/{STABLE}", cwd=self.target)
        self.klesar("check", cwd=self.target)
        self.klesar("review", cwd=self.target, data="reviewed\n")
        self.assertIn("/pull/17", self.pr(extra_env={"FIXTURE_PR_BASE_SHA": old_base}))
        self.assertEqual(self.pr_file.with_suffix(".log").read_text().count("POST "), 1)

    def test_pr_rejects_remote_push_destination_mismatch(self):
        self.prepare_review()
        self.git("remote", "set-url", "--push", "delivery", "git@github.com:example/other.git")
        self.pr(failure="different GitHub repositories")
        self.assertFalse(self.pr_file.with_suffix(".log").exists())

    def test_check_policy_comes_from_integration_commit(self):
        self.start()
        self.commit_feature()
        config = self.target / ".klesar.toml"
        config.write_text(config.read_text().replace("sh verify.sh", "false"), encoding="utf-8")
        self.git("add", config.name, cwd=self.target)
        self.git("commit", "-m", "Propose changing integration checks", cwd=self.target)
        self.klesar("check", cwd=self.target)

    def test_dirty_checkouts_and_git_overrides_are_rejected(self):
        self.start()
        self.commit_feature()
        (self.target / "untracked.txt").touch()
        self.klesar("check", cwd=self.target, failure="tracked and untracked changes")
        self.klesar("check", cwd=self.target, failure="GIT_DIR",
                extra_env={"GIT_DIR": str(self.repo / ".git")})

    def test_clean_previews_and_removes_worktree_branch_and_ignored_artifacts_after_squash_merge(self):
        self.git("config", "core.excludesFile", str(self.sandbox / "excludes"))
        (self.sandbox / "excludes").write_text(".env\nbuild/\n", encoding="utf-8")
        self.prepare_review()
        self.pr()
        self.close_pr(merged=True)
        self.git("push", "delivery", "--delete", FEATURE)
        (self.target / ".env").touch()
        (self.target / "build").mkdir()
        (self.target / "build" / "result.txt").touch()
        records = self.metadata("assignment").parent

        preview = self.clean("--dry-run")
        for value in ("/pull/17", str(self.target), FEATURE, "'.env'", "'build/'"):
            self.assertIn(value, preview)
        self.clean("--yes", failure="--yes --discard-ignored")
        self.assertIn("Cleanup cancelled", self.clean(data="\n"))
        self.assertTrue(records.exists())
        self.assertTrue((self.target / "build" / "result.txt").exists())
        self.clean(data="y\n")
        self.assertFalse(self.target.exists())
        self.assertFalse(records.exists())
        self.assertFalse(self.git("for-each-ref", f"refs/heads/{FEATURE}"))

    def test_clean_refuses_open_closed_unmerged_and_divergent_features(self):
        self.prepare_review()
        self.pr()
        self.clean("--yes", failure="requires a merged pull request")
        self.close_pr(merged=False)
        self.clean("--yes", failure="requires a merged pull request")
        self.close_pr(merged=True)
        self.clean("--yes", failure="requires a merged pull request",
                   extra_env={"FIXTURE_PR_HEAD_REPO": "fork/cedar-almanac"})
        self.git("commit", "--allow-empty", "-m", "Unmerged local work", cwd=self.target)
        self.clean("--yes", failure="requires a merged pull request")
        self.assertTrue(self.target.exists())
        self.assertTrue(self.git("for-each-ref", f"refs/heads/{FEATURE}"))

    def test_clean_previews_blockers_and_requires_explicit_discard(self):
        self.prepare_review()
        self.pr()
        self.close_pr(merged=True)
        tracked = self.target / "seasons.txt"
        tracked.write_text("Uncommitted changes\n", encoding="utf-8")
        staged = self.target / "staged.txt"
        staged.touch()
        self.git("add", staged.name, cwd=self.target)
        notes = self.target / "local notes"
        notes.mkdir()
        (notes / "draft.txt").touch()
        self.git("config", "core.excludesFile", str(self.sandbox / "excludes"))
        (self.sandbox / "excludes").write_text(".env\n", encoding="utf-8")
        ignored = self.target / ".env"
        ignored.touch()

        preview = self.clean("--dry-run")
        for entry in ("'seasons.txt' (uncommitted change)", "'staged.txt' (uncommitted change)",
                      "'local notes/' (untracked)", "'.env'"):
            self.assertIn(entry, preview)
        self.clean("--yes", "--discard-ignored", failure="Run without --yes")
        self.assertIn("Cleanup cancelled", self.clean(data="y\n"))
        self.assertEqual(tracked.read_text(encoding="utf-8"), "Uncommitted changes\n")
        self.assertTrue(staged.exists())
        self.assertTrue((notes / "draft.txt").exists())
        self.assertTrue(ignored.exists())

        self.assertIn("Deleted local branch", self.clean(data="delete\n"))
        self.assertFalse(self.target.exists())
        self.assertFalse(self.git("for-each-ref", f"refs/heads/{FEATURE}"))

    def test_clean_lists_initialized_submodule_even_without_local_changes(self):
        self.start()
        self.git("-c", "protocol.file.allow=always", "submodule", "add", str(self.remote), "reference",
                 cwd=self.target)
        self.git("commit", "-m", "Add almanac reference", cwd=self.target)
        self.klesar("check", cwd=self.target)
        self.klesar("review", cwd=self.target, data="reviewed\n")
        self.pr()
        self.close_pr(merged=True)
        self.assertIn("'reference' (initialized submodule)", self.clean("--dry-run"))
        self.clean(data="delete\n")
        self.assertFalse(self.target.exists())

    def test_clean_refuses_locked_or_busy_worktrees_and_can_finish_branch_removal(self):
        self.prepare_review()
        self.pr()
        self.close_pr(merged=True)
        self.clean("--yes", cwd=self.target, failure="primary checkout")
        operation = self.metadata("assignment").parent.parent / "BISECT_START"
        operation.touch()
        self.clean(data="delete\n", failure="in-progress Git operation")
        operation.unlink()
        self.git("worktree", "lock", str(self.target))
        self.clean("--yes", failure="locked")
        self.git("worktree", "unlock", str(self.target))
        self.git("worktree", "remove", str(self.target))
        self.assertIn("Deleted local branch", self.clean("--yes"))
        self.assertFalse(self.git("for-each-ref", f"refs/heads/{FEATURE}"))


if __name__ == "__main__":
    unittest.main()
