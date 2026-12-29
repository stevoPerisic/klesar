# klesar

`klesar` creates isolated Git feature worktrees and records which commit passed your checks and received a local review. It submits that commit to your existing GitHub.com repository.

## Install

### Homebrew

```sh
brew tap stevoperisic/klesar https://github.com/stevoPerisic/klesar.git
brew install stevoperisic/klesar/klesar
```

Homebrew installs Git, the GitHub CLI, and Python as dependencies. Once the tap is set up, use `brew upgrade stevoperisic/klesar/klesar` to upgrade.

### From source

Use macOS or Linux with Python 3.11+, Git 2.36+, and the GitHub CLI. From a local checkout of klesar, install into a dedicated virtual environment:

```sh
python3 -m venv ~/.venvs/klesar
~/.venvs/klesar/bin/python -m pip install .
export PATH="$HOME/.venvs/klesar/bin:$PATH"
```

### GitHub access

After either installation, check the command and sign in to GitHub.

```sh
klesar --help
gh auth login --hostname github.com
```

Git also needs credentials for the repository's configured SSH or HTTPS remote. Use an account with permission to push feature branches and open pull requests.

## Configure an existing repository

From the root of the clean primary checkout on your integration branch, choose the commands your project already uses:

```sh
klesar init --remote origin --integration main --check 'make lint' --check 'make test'
git add .klesar.toml
git commit -m 'Configure feature verification'
```

Publish the configuration commit to the integration branch through your usual GitHub workflow, then update your primary checkout. The resulting file looks like this:

```toml
remote = "origin"
integration = "main"
checks = [
    "make lint",
    "make test",
]
```

`klesar init` defaults to `origin` and the current branch. Both the fetch and push URLs must point to the same GitHub.com repository. The integration branch can be named anything valid for Git outside the reserved `feature/` namespace. Changes to the configured remote or integration branch require starting a new feature assignment. Other configuration changes take effect once they reach the integration branch.

## Deliver a feature

From the primary integration checkout:

```sh
klesar start invoice-export
```

Change into the absolute worktree path printed by the command. For a repository named `my-app`, it will be at `../my-app-worktrees/invoice-export`, on branch `feature/invoice-export`. Install your project's dependencies there, make your changes with your usual coding tools, and commit them. Use the root of the assigned worktree for the remaining commands:

```sh
klesar check
klesar review
```

`klesar check` fetches the integration branch and runs its configured commands in order in the feature worktree. Change requests to the check list take effect after integration. Each command runs through `/bin/sh` with `KLESAR_HEAD` and `KLESAR_BASE` set to the full commit IDs. The checkout must be clean, with no Git operation in progress. `klesar review` displays the diff between those exact commits. Read the diff and type `reviewed` to record your advisory acknowledgment. You can also ask your usual reviewer or coding agent to inspect the two printed SHAs before confirming.

Write your PR description to a file outside the worktree, then submit:

```sh
klesar pr --title 'Add invoice export' --body-file /path/to/pr-body.md
```

Submission requires successful checks and a review for the current feature head and integration base. It reruns the checks, pushes the verified commit to the assigned branch, and creates a PR or returns the matching open PR. GitHub controls reviews, required CI, and merge authorization.

## When a commit moves

Every verification and submission prints the full feature commit and integration base. If you amend, rebase, or add a commit, run `klesar check` and `klesar review` again. If integration moves, incorporate the fetched integration branch using your team's normal Git workflow, then repeat both commands. For example, when your team uses merge commits to update features:

```sh
git fetch origin
git merge origin/main
klesar check
klesar review
```

If integration moves during submission, `klesar pr` reports a failure. The branch push or PR creation may already have happened. After updating and reviewing, rerun `klesar pr` to update the open PR. Existing branch updates require a normal fast-forward push. Keep an already-pushed feature branch up to date with merges if you want to keep using `klesar pr` on it. GitHub refs remain mutable after submission, so enforce freshness and required approvals through GitHub protection.

The [delivery recovery demo](demo/README.md) reproduces a base change during submission and verifies the recovery on GitHub.

## Clean up after merge

From the primary checkout, run `klesar clean` with the name you passed to `start`.

```sh
klesar clean invoice-export
```

Klesar verifies that GitHub merged a PR for the exact local feature commit, including after a squash or rebase merge. It shows the worktree, local branch, and any ignored paths before asking for confirmation. If uncommitted changes, untracked files or folders, or initialized submodules block standard Git removal, Klesar lists them too. Type `delete` at that prompt to discard the listed data and finish cleanup, or press Enter to keep the worktree intact.

Confirming removes the worktree, its Klesar records, and the local feature branch. The GitHub branch and artifacts outside the worktree are kept. Use `--dry-run` to preview. For scripts, `--yes` skips the prompt when there are no blockers. Pair it with `--discard-ignored` to include ignored paths. In-progress Git operations, locked worktrees, and local commits missing from the merged PR still prevent cleanup. If worktree removal completed before an interruption, run the same command again to finish removing the matching local branch.

## Trust and local state

**Project checks can execute repository-controlled code with the operator's permissions.** They inherit the environment and can read credentials or modify files the operator can access. Use them only in repositories and worktrees you trust. Ignored files, installed dependencies, Git hooks, and the local environment can affect results. Worktrees share Git metadata and provide filesystem separation for working copies.

The assignment and verification records are local files in the linked worktree's Git administrative directory under `klesar/`. They are writable by the operator and serve as advisory evidence. A repository-wide lock serializes `klesar` commands across worktrees. Ordinary Git commands and GitHub activity can still change refs, so the CLI revalidates before recording evidence or submitting. GitHub's own protected branch or ruleset provides authoritative merge protection.

## Develop and test

```sh
python -m pip install .
python -m unittest discover -s tests -v
```

The suite runs the installed `klesar` against a disposable example repository with real Git worktrees and a bare Git remote. It uses a local SSH transport fixture and simulated GitHub API responses, so no token or hosted repository is required. The CI matrix runs this suite on macOS and Linux.
