import os
from pathlib import Path
import re
import shlex
import subprocess


class FlowError(Exception):
    """The operation could not satisfy a lifecycle requirement."""


def run(root, *args, capture=True, data=None, env=None, label=None):
    result = subprocess.run(
        args, cwd=root, input=data, env=env, text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    if result.returncode:
        raise FlowError(f"{label or shlex.join(args[:2])} failed (exit {result.returncode}).")
    return result.stdout.removesuffix("\n") if capture else None


def git(root, *args, **kwargs):
    return run(root, "git", *args, **kwargs)


def reject_git_overrides():
    # These variables can redirect Git outside the checkout being validated.
    overrides = {
        "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_NAMESPACE", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE",
        "GIT_QUARANTINE_PATH", "GIT_GRAFT_FILE",
    }
    active = sorted(overrides.intersection(os.environ))
    if active:
        raise FlowError(f"Unset these Git overrides before using klesar: {', '.join(active)}")
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"


def worktree_records(root):
    output = git(root, "worktree", "list", "--porcelain", "-z")
    records = []
    for entry in output.split("\0\0"):
        if entry:
            fields = (field.partition(" ") for field in entry.split("\0"))
            records.append({key: value for key, _, value in fields if key})
    return records


def checkout_root(root):
    top = Path(git(root, "rev-parse", "--show-toplevel")).resolve()
    if root != top:
        raise FlowError(f"Run klesar from the checkout root: {top}")


def admin_dir(root, flag):
    return Path(git(root, "rev-parse", "--path-format=absolute", flag))


def branch_ref(root):
    return git(root, "rev-parse", "--symbolic-full-name", "HEAD")


def require_idle(root):
    admin = admin_dir(root, "--git-dir")
    operations = (
        "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "REBASE_HEAD",
        "rebase-merge", "rebase-apply", "sequencer", "BISECT_START",
    )
    if any((admin / name).exists() for name in operations):
        raise FlowError("Finish the in-progress Git operation before continuing.")


def require_clean(root):
    require_idle(root)
    if git(root, "status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"):
        raise FlowError("Commit or move tracked and untracked changes before continuing.")


def github_repo(url):
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+?)(?:\.git)?/?",
        url,
    )
    if not match or match[1].split("/")[1] in {".", ".."}:
        raise FlowError("The fetch and push URLs must identify a github.com repository.")
    return match[1].lower()


def remote_repository(root, remote):
    fetch_urls = git(root, "remote", "get-url", "--all", remote).splitlines()
    push_urls = git(root, "remote", "get-url", "--push", "--all", remote).splitlines()
    if len(fetch_urls) != 1 or len(push_urls) != 1:
        raise FlowError("Configure exactly one fetch URL and one push URL for the remote.")
    repo = github_repo(fetch_urls[0])
    if github_repo(push_urls[0]) != repo:
        raise FlowError("The fetch and push URLs point to different GitHub repositories.")
    return repo


def fetch_base(root, remote, integration):
    ref = f"refs/heads/{integration}"
    tracking = f"refs/remotes/{remote}/{integration}"
    git(root, "fetch", "--no-tags", "--no-prune", "--no-recurse-submodules",
        "--no-write-fetch-head", "--refmap=", remote, f"+{ref}:{tracking}", capture=False)
    return git(root, "rev-parse", f"{tracking}^{{commit}}")


def current_remote_refs(root, remote, *refs):
    lines = git(root, "ls-remote", "--refs", remote, *refs).splitlines()
    return {ref: sha for sha, ref in (line.split("\t", 1) for line in lines) if ref in refs}
