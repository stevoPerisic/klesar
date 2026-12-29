import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

from .config import Config, FILENAME, committed_config
from .git import (
    FlowError, branch_ref, checkout_root, current_remote_refs,
    fetch_base, git, reject_git_overrides, remote_repository, require_clean, require_idle,
    run, worktree_records,
)
from .state import Records, lifecycle_lock


def feature_path(primary, name):
    return primary.parent / f"{primary.name}-worktrees" / name


def validate_feature_name(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name):
        raise FlowError("Use 1–63 lowercase letters, digits or hyphens, starting with a letter or digit.")


def primary_checkout(root, integration):
    primary = worktree_records(root)[0]
    if Path(primary["worktree"]) != root or branch_ref(root) != f"refs/heads/{integration}":
        raise FlowError(f"Use the primary checkout on the integration branch ({integration}).")


def initialize(root, args):
    ref = branch_ref(root)
    if args.integration is None and not ref.startswith("refs/heads/"):
        raise FlowError("Check out the integration branch before running klesar init.")
    integration = args.integration or ref.removeprefix("refs/heads/")
    config = Config(args.remote, integration, tuple(args.check)).validate(root)
    primary_checkout(root, integration)
    remote_repository(root, config.remote)
    config.write(root)
    print(f"Created {FILENAME}. Review it, then commit and publish it on {integration}.")


def start(root, name):
    validate_feature_name(name)
    config = committed_config(root, "HEAD")
    primary_checkout(root, config.integration)
    require_clean(root)
    repo = remote_repository(root, config.remote)
    target = feature_path(root, name)
    branch = f"feature/{name}"
    if target.parent.is_symlink() or target.is_symlink() or target.exists():
        raise FlowError(f"Worktree path is occupied or uses a symlink: {target}")
    if git(root, "for-each-ref", "--format=%(refname)", f"refs/heads/{branch}"):
        raise FlowError(f"Feature branch already exists: {branch}")
    base = fetch_base(root, *config.target())
    if config.target() != committed_config(root, base).target():
        raise FlowError("The published integration configuration changed. Update the primary checkout.")
    primary_checkout(root, config.integration)
    require_clean(root)
    target.parent.mkdir(exist_ok=True)
    git(root, "worktree", "add", "--no-track", "-b", branch, str(target), base, capture=False)
    Records(target).write("assignment", {
        "feature": name,
        "remote": config.remote,
        "integration": config.integration,
        "repository": repo,
        "worktree": str(target),
    })
    print(f"Worktree {target}\nBranch {branch}\nIntegration base {base}")


@dataclass(frozen=True)
class Feature:
    root: Path
    name: str
    remote: str
    integration: str
    repository: str

    @property
    def branch(self):
        return f"feature/{self.name}"

    @property
    def head_ref(self):
        return f"refs/heads/{self.branch}"

    @property
    def base_ref(self):
        return f"refs/heads/{self.integration}"

    @classmethod
    def load(cls, root, records):
        assignment = records.read("assignment")
        if not isinstance(assignment, dict) or assignment.get("worktree") != str(root):
            raise FlowError("Use the assigned feature checkout created by klesar start.")
        fields = ("feature", "remote", "integration", "repository")
        if not all(isinstance(assignment.get(key), str) and assignment[key] for key in fields):
            raise FlowError("Invalid klesar worktree assignment.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", assignment["feature"]):
            raise FlowError("Invalid klesar feature name in worktree assignment.")
        return cls(root, *(assignment[key] for key in fields))

    def validate(self, *, for_cleanup=False):
        checkout_root(self.root)
        primary, *linked = worktree_records(self.root)
        target = feature_path(Path(primary["worktree"]), self.name)
        if target != self.root or target.parent.is_symlink() or target.is_symlink():
            raise FlowError(f"Wrong feature worktree. Expected {target}.")
        matching = [record for record in linked if record.get("branch") == self.head_ref]
        ref = branch_ref(self.root)
        if ref != self.head_ref:
            raise FlowError(f"Expected branch {self.branch}; found {ref.removeprefix('refs/heads/')}.")
        if len(matching) != 1 or matching[0].get("worktree") != str(self.root):
            raise FlowError("Git worktree registration does not match the assignment.")
        if "locked" in matching[0] or "prunable" in matching[0]:
            raise FlowError("The assigned Git worktree is locked or prunable.")
        if remote_repository(self.root, self.remote) != self.repository:
            raise FlowError("The configured GitHub repository changed since klesar start.")
        if for_cleanup:
            require_idle(self.root)
            for record in linked:
                path = Path(record["worktree"])
                if path != self.root and path.is_relative_to(self.root):
                    raise FlowError(f"Another registered worktree is inside the feature worktree: {path}")
        else:
            require_clean(self.root)
        return git(self.root, "rev-parse", "HEAD")


@dataclass(frozen=True)
class Snapshot:
    feature: Feature
    head: str
    base: str
    config: Config

    @classmethod
    def capture(cls, feature):
        head = feature.validate()
        base = fetch_base(feature.root, feature.remote, feature.integration)
        config = committed_config(feature.root, base)
        if config.target() != (feature.remote, feature.integration):
            raise FlowError("The published remote or integration branch changed since klesar start.")
        snapshot = cls(feature, head, base, config)
        snapshot.verify_local()
        print(f"Feature head {head}\nIntegration base ({feature.integration}) {base}", flush=True)
        return snapshot

    def identity(self):
        return {
            "repository": self.feature.repository,
            "remote": self.feature.remote,
            "branch": self.feature.branch,
            "integration": self.feature.integration,
            "head": self.head,
            "base": self.base,
        }

    def require_integrated(self):
        git(
            self.feature.root, "merge-base", "--is-ancestor", self.base, self.head,
            label=f"Update your feature with {self.feature.remote}/{self.feature.integration} before verification",
        )
        if self.base == self.head:
            raise FlowError("Commit a feature change before verification.")

    def verify_local(self):
        if self.feature.validate() != self.head:
            raise FlowError("Feature head changed during the operation. Repeat klesar check and klesar review.")

    def verify_remote(self, submitted=False):
        feature = self.feature
        refs = current_remote_refs(
            feature.root, feature.remote, feature.base_ref, feature.head_ref,
        )
        if refs.get(feature.base_ref) != self.base:
            raise FlowError("Integration base moved. Update the feature and repeat klesar check and klesar review.")
        if submitted and refs.get(feature.head_ref) != self.head:
            raise FlowError("The remote feature head does not match the checked commit.")

    def record(self, records, name):
        records.write(name, {
            "snapshot": self.identity(),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        })

    def require_record(self, records, name):
        record = records.read(name)
        if not isinstance(record, dict) or record.get("snapshot") != self.identity():
            raise FlowError(f"Missing or stale {name} evidence. Run klesar {name} for this head and base.")


def check(snapshot, records):
    records.clear("check")
    snapshot.require_integrated()
    env = dict(os.environ, KLESAR_HEAD=snapshot.head, KLESAR_BASE=snapshot.base)
    for number, command in enumerate(snapshot.config.checks, start=1):
        print(f"Running check {number} of {len(snapshot.config.checks)}", flush=True)
        run(snapshot.feature.root, "/bin/sh", "-c", command, capture=False, env=env,
            label=f"Check {number}")
        snapshot.verify_local()
    snapshot.verify_remote()
    snapshot.verify_local()
    snapshot.record(records, "check")
    print("Checks passed.", flush=True)


def review(snapshot, records):
    snapshot.require_record(records, "check")
    snapshot.require_integrated()
    snapshot.verify_local()
    git(snapshot.feature.root, "--no-pager", "diff", "--no-ext-diff", "--no-textconv",
        snapshot.base, snapshot.head, "--", capture=False)
    if input("Type reviewed to record your review of this diff: ") != "reviewed":
        raise FlowError("Review confirmation was declined.")
    snapshot.verify_remote()
    snapshot.verify_local()
    snapshot.record(records, "review")
    print("Advisory review recorded.")


def github(root, method, endpoint, *, fields=(), payload=None):
    arguments = ["api", "--hostname", "github.com", "--method", method, endpoint]
    for field in fields:
        arguments.extend(("-f", field))
    if payload is not None:
        arguments.extend(("--input", "-"))
    data = json.dumps(payload) if payload is not None else None
    return json.loads(run(root, "gh", *arguments, data=data))


def pr_ref_matches(feature, value, side):
    record = value.get(side)
    repo = record.get("repo") if isinstance(record, dict) else None
    repository = repo.get("full_name") if isinstance(repo, dict) else None
    ref = feature.branch if side == "head" else feature.integration
    return isinstance(repository, str) and repository.lower() == feature.repository and record.get("ref") == ref


def verified_pr_url(snapshot, value, *, before_push=False):
    feature = snapshot.feature
    if not isinstance(value, dict) or value.get("state") != "open":
        raise FlowError("GitHub did not return an open pull request.")
    for side in ("head", "base"):
        if not pr_ref_matches(feature, value, side):
            raise FlowError(f"GitHub pull request {side} differs from the verified repository or ref.")
    if not before_push and value["head"].get("sha") != snapshot.head:
        raise FlowError("GitHub pull request head does not match the verified commit. Retry klesar pr.")
    number = value.get("number")
    if type(number) is not int or number < 1:
        raise FlowError("GitHub did not return a valid pull request number.")
    return f"https://github.com/{feature.repository}/pull/{number}"


def submit(snapshot, records, title, body_file):
    snapshot.require_record(records, "review")
    snapshot.require_record(records, "check")
    if not title.strip():
        raise FlowError("Provide a nonempty pull request title.")
    body = body_file.read_text(encoding="utf-8")
    feature = snapshot.feature
    root = feature.root
    endpoint = f"repos/{feature.repository}/pulls"
    owner = feature.repository.split("/", 1)[0]
    matches = github(root, "GET", endpoint, fields=(
        "state=open", f"head={owner}:{feature.branch}", f"base={feature.integration}", "per_page=100",
    ))
    if not isinstance(matches, list) or len(matches) > 1:
        raise FlowError("GitHub did not return an unambiguous pull request result.")
    if matches:
        # An existing PR may still point to the previous feature commit before the push.
        verified_pr_url(snapshot, matches[0], before_push=True)
    check(snapshot, records)
    snapshot.require_record(records, "review")
    snapshot.verify_local()
    git(root, "-c", f"remote.{feature.remote}.mirror=false", "push", "--no-follow-tags",
        "--recurse-submodules=no", feature.remote, f"{snapshot.head}:{feature.head_ref}", capture=False)
    snapshot.verify_remote(submitted=True)
    snapshot.verify_local()
    if matches:
        value = github(root, "GET", f"{endpoint}/{matches[0]['number']}")
    else:
        value = github(root, "POST", endpoint, payload={
            "head": feature.branch, "base": feature.integration, "title": title, "body": body,
        })
    url = verified_pr_url(snapshot, value)
    # GitHub PR metadata can report a historical base SHA. Read the live refs.
    snapshot.verify_remote(submitted=True)
    print(url)


def merged_pr_number(root, feature, head):
    owner = feature.repository.split("/", 1)[0]
    page = 1
    while True:
        matches = github(root, "GET", f"repos/{feature.repository}/pulls", fields=(
            "state=closed", f"head={owner}:{feature.branch}", f"base={feature.integration}",
            "per_page=100", f"page={page}",
        ))
        if not isinstance(matches, list):
            raise FlowError("GitHub did not return a pull request list.")
        for value in matches:
            if (
                isinstance(value, dict) and value.get("state") == "closed" and value.get("merged_at")
                and pr_ref_matches(feature, value, "head") and pr_ref_matches(feature, value, "base")
                and value["head"].get("sha") == head
            ):
                number = value.get("number")
                if type(number) is int and number > 0:
                    return number
        if len(matches) < 100:
            raise FlowError("Cleanup requires a merged pull request matching the current local feature commit.")
        page += 1


def ignored_paths(root):
    paths = git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    return sorted(filter(None, paths.split("\0")))


def cleanup_blockers(root):
    status = git(root, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=normal",
                 "--ignore-submodules=none")
    blockers = {entry[3:]: "untracked" if entry.startswith("?? ") else "uncommitted change"
                for entry in filter(None, status.split("\0"))}
    index = git(root, "ls-files", "--stage", "-z")
    for entry in index.split("\0"):
        if entry.startswith("160000 "):
            path = entry.split("\t", 1)[1]
            if (root / path / ".git").exists():
                blockers[path] = "initialized submodule"
    return blockers


def clean(root, name, *, dry_run, yes, discard_ignored):
    validate_feature_name(name)
    primary, *linked = worktree_records(root)
    if Path(primary["worktree"]) != root:
        raise FlowError(f"Run klesar clean {name} from the primary checkout: {primary['worktree']}")

    target = feature_path(root, name)
    if target.parent.is_symlink() or target.is_symlink():
        raise FlowError(f"Worktree path uses a symlink: {target}")

    registered = any(record.get("worktree") == str(target) for record in linked)
    if registered:
        if not target.is_dir():
            raise FlowError(f"The registered feature worktree is missing: {target}")
        feature = Feature.load(target, Records(target))
        head = feature.validate(for_cleanup=True)
        ignored = ignored_paths(target)
        blockers = cleanup_blockers(target)
    else:
        if target.exists():
            raise FlowError(f"The path belongs to an unassigned worktree or directory: {target}")
        # Worktree removal and ref removal are separate Git operations. A retry can finish the second.
        config = committed_config(root, "HEAD")
        feature = Feature(target, name, *config.target(), remote_repository(root, config.remote))
        if any(record.get("branch") == feature.head_ref for record in linked):
            raise FlowError(f"The local branch {feature.branch} is checked out in another worktree.")
        refs = git(root, "for-each-ref", "--format=%(refname) %(objectname)", feature.head_ref)
        head = dict(line.split(" ", 1) for line in refs.splitlines()).get(feature.head_ref)
        if head is None:
            raise FlowError(f"No assigned worktree or local branch for {name}.")
        ignored = []
        blockers = {}

    number = merged_pr_number(root, feature, head)
    print(f"Merged pull request https://github.com/{feature.repository}/pull/{number}")
    if registered:
        print(f"Remove worktree {target} (including its Klesar records)")
    print(f"Delete local branch {feature.branch} at {head}")
    if ignored:
        print("Ignored paths that will be removed with the worktree:")
        for path in ignored:
            print(f"  {path!r}")
    if blockers:
        print("Local paths that block standard removal:")
        for path, reason in sorted(blockers.items()):
            print(f"  {path!r} ({reason})")
    if dry_run:
        return
    if yes and blockers:
        raise FlowError("Run without --yes to review the blockers and choose whether to discard them.")
    if yes and ignored and not discard_ignored:
        raise FlowError("Review the listed paths, then run interactively or pass --yes --discard-ignored.")
    if not yes:
        if blockers:
            prompt = "Type delete to permanently discard the listed local data and remove the worktree [Enter cancels]: "
            confirm = {"delete"}
        else:
            prompt = "Proceed with cleanup? [y/N] "
            confirm = {"y", "yes"}
        if input(prompt).strip().lower() not in confirm:
            print("Cleanup cancelled.")
            return

    if registered:
        if (feature.validate(for_cleanup=True) != head or ignored_paths(target) != ignored
                or cleanup_blockers(target) != blockers):
            raise FlowError("The feature or paths changed during preview. Rerun klesar clean.")
        options = ["--force"] if blockers else []
        git(root, "worktree", "remove", *options, str(target), capture=False)
        print(f"Removed worktree {target}", flush=True)
    if any(record.get("branch") == feature.head_ref for record in worktree_records(root)):
        raise FlowError(f"The local branch {feature.branch} is now checked out in a worktree.")
    git(root, "update-ref", "--no-deref", "-d", feature.head_ref, head,
        label=f"Delete local branch {feature.branch}")
    print(f"Deleted local branch {feature.branch}")


def parse_args():
    parser = argparse.ArgumentParser(prog="klesar", description="Verify and submit committed feature work.")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Write the project configuration")
    init.add_argument("--remote", default="origin")
    init.add_argument("--integration", help="Integration branch (defaults to the current branch)")
    init.add_argument("--check", action="append", required=True, help="Shell command (repeat to add more checks)")
    commands.add_parser("start", help="Create an isolated feature worktree").add_argument("feature")
    commands.add_parser("check", help="Run project checks for the committed feature")
    commands.add_parser("review", help="Inspect the exact diff and record an advisory review")
    pr = commands.add_parser("pr", help="Push the verified feature and open or report its PR")
    pr.add_argument("--title", required=True)
    pr.add_argument("--body-file", type=Path, required=True)
    cleanup = commands.add_parser("clean", help="Remove the local worktree and branch after its PR merges")
    cleanup.add_argument("feature", help="Feature name passed to klesar start")
    confirmation = cleanup.add_mutually_exclusive_group()
    confirmation.add_argument("--dry-run", action="store_true", help="Preview what would be removed")
    confirmation.add_argument("--yes", action="store_true", help="Skip confirmation when there are no blockers")
    cleanup.add_argument("--discard-ignored", action="store_true", help="Allow --yes to remove ignored paths")
    return parser.parse_args()


def main():
    args = parse_args()
    root = Path.cwd().resolve()
    try:
        reject_git_overrides()
        checkout_root(root)
        with lifecycle_lock(root):
            if args.command == "init":
                initialize(root, args)
            elif args.command == "start":
                start(root, args.feature)
            elif args.command == "clean":
                clean(root, args.feature, dry_run=args.dry_run, yes=args.yes, discard_ignored=args.discard_ignored)
            else:
                records = Records(root)
                snapshot = Snapshot.capture(Feature.load(root, records))
                if args.command == "check":
                    check(snapshot, records)
                elif args.command == "review":
                    review(snapshot, records)
                else:
                    submit(snapshot, records, args.title, args.body_file)
        return 0
    except (FlowError, OSError, ValueError, EOFError, KeyboardInterrupt) as error:
        print(f"klesar: {error or 'Operation cancelled.'}", file=sys.stderr)
        return 1
