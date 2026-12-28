# Delivery recovery demo

Klesar checks and reviews a feature against `main`. As Klesar starts pushing the feature branch, a second checkout advances `main`. The feature push succeeds, Klesar detects that the reviewed base is stale, and the command exits before creating a pull request. The demo then fetches and merges the new `main`, repeats the check and review, and opens the PR on retry.

## Run it

Install Klesar using the [project instructions](../README.md#install) and sign in with `gh auth login --hostname github.com`. Create a disposable private GitHub repository with no README, license, or initial commit. Run the demo from a Klesar checkout.

```sh
bash demo/delivery-recovery.sh https://github.com/OWNER/EMPTY-REPO
```

The script refuses a repository that already has refs. It creates temporary local checkouts and leaves two branches and one open PR in the demo repository. The script pipes the review acknowledgment for its own example commits. In regular use, read the displayed diff and type the acknowledgment yourself.

## What to look for

1. The first `klesar pr` prints `Integration base moved` and exits with an error. The script queries GitHub and confirms that both branches advanced and the PR count is zero.
2. The second `klesar pr` prints a URL. The script confirms that there is one open pull request and that its head SHA matches the commit checked and reviewed after merging the new base.

The temporary pre-push hook makes the timing repeatable by pushing the second checkout's commit just before Git sends the feature update. Klesar uses the same commands it would use without the demo hook.
