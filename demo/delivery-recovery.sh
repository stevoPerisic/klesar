#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 || ! $1 =~ ^https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)$ ]]; then
    echo "Usage: bash demo/delivery-recovery.sh https://github.com/OWNER/EMPTY-REPO" >&2
    exit 2
fi
url=$1
owner=${BASH_REMATCH[1]}
repo=${BASH_REMATCH[2]%.git}
pulls="repos/$owner/$repo/pulls"
branch=feature/invoice-export
ref="refs/heads/$branch"

command -v klesar >/dev/null
gh api --hostname github.com user --jq .login >/dev/null

scratch=$(mktemp -d "${TMPDIR:-/tmp}/klesar-demo.XXXXXX")
scratch=$(cd "$scratch" && pwd -P)
trap 'rm -rf -- "$scratch"' EXIT
primary="$scratch/invoices"
upstream="$scratch/upstream"
feature="$scratch/invoices-worktrees/invoice-export"

setup_checkout() {
    mkdir "$1"
    git -C "$1" init -q --initial-branch=main
    git -C "$1" remote add origin "$url"
    git -C "$1" config user.name 'Klesar Demo'
    git -C "$1" config user.email 'klesar-demo@users.noreply.github.com'
    git -C "$1" config commit.gpgSign false
    git -C "$1" config core.hooksPath "$1/.git/hooks"
    git -C "$1" config --add credential.https://github.com.helper ''
    git -C "$1" config --add credential.https://github.com.helper '!gh auth git-credential'
}

require_equal() {
    if [[ "$1" != "$2" ]]; then
        printf 'Expected %s to be %s, got %s\n' "$3" "$2" "$1" >&2
        exit 1
    fi
}

remote_sha() {
    git ls-remote --refs origin "$1" | cut -f1
}

feature_prs() {
    gh api --hostname github.com --method GET "$pulls" -f state=all -f "head=$owner:$branch" --jq "$1"
}

setup_checkout "$primary"
cd "$primary"
refs=$(git ls-remote origin)
if [[ -n "$refs" ]]; then
    echo 'The demo requires an empty GitHub repository. No remote changes were made.' >&2
    exit 2
fi

printf '\n1. Seed the empty repository and publish its check policy.\n'
cat > invoices.txt <<'EOF'
Invoices are tracked in the ledger.
EOF
cat > verify.sh <<'EOF'
set -eu
test "$(git rev-parse HEAD)" = "$KLESAR_HEAD"
git merge-base --is-ancestor "$KLESAR_BASE" "$KLESAR_HEAD"
grep -q '^Invoices are tracked in the ledger\.$' invoices.txt
printf 'Verified ledger and commit pair.\n'
EOF
git add .
git commit -qm 'Initialize invoice demo'
klesar init --check 'sh verify.sh'
git add .klesar.toml
git commit -qm 'Publish verification policy'
git push origin main

printf '\n2. Create, check, and review the feature at the first integration commit.\n'
klesar start invoice-export
cd "$feature"
printf 'Invoice exports include the invoice number and total.\n' >> invoices.txt
git add invoices.txt
git commit -qm 'Describe invoice export'
first_head=$(git rev-parse HEAD)
klesar check
printf 'reviewed\n' | klesar review
cat > "$scratch/pr-body.md" <<'EOF'
Demonstrates Klesar withholding PR creation when `main` advances during the
first submission. The feature branch landed, then the new base was merged,
checked, and reviewed before retrying.
EOF

printf '\n3. Advance main from a second checkout as the first feature push starts.\n'
setup_checkout "$upstream"
git -C "$upstream" fetch -q origin main
git -C "$upstream" switch -q --no-track -C main origin/main
printf 'Exported totals use the currency on the invoice.\n' > "$upstream/currency.txt"
git -C "$upstream" add currency.txt
git -C "$upstream" commit -qm 'Document invoice currency on main'
new_base=$(git -C "$upstream" rev-parse HEAD)

hook="$primary/.git/hooks/pre-push"
export KLESAR_DEMO_UPSTREAM="$upstream"
cat > "$hook" <<'EOF'
#!/bin/sh
set -eu
printf '\nDemo hook: pushing the new main commit from the second checkout.\n'
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX
git -C "$KLESAR_DEMO_UPSTREAM" push origin main
EOF
chmod +x "$hook"
if klesar pr --title 'Document invoice export' --body-file "$scratch/pr-body.md" > "$scratch/first-submit.log" 2>&1; then
    cat "$scratch/first-submit.log"
    echo 'Expected submission to stop after main moved.' >&2
    exit 1
fi
cat "$scratch/first-submit.log"
grep -q 'klesar: Integration base moved\.' "$scratch/first-submit.log"
rm "$hook"
require_equal "$(remote_sha refs/heads/main)" "$new_base" 'remote main'
require_equal "$(remote_sha "$ref")" "$first_head" 'remote feature branch'
require_equal "$(feature_prs 'length')" 0 'pull request count after first submission'
printf 'Confirmed on GitHub: main moved, the feature push landed, and no pull request exists.\n'

printf '\n4. Merge the new base, check, review, and retry.\n'
git fetch origin main
git merge --no-edit origin/main
klesar check
printf 'reviewed\n' | klesar review
klesar pr --title 'Document invoice export' --body-file "$scratch/pr-body.md"
require_equal "$(feature_prs 'length')" 1 'pull request count after retry'
require_equal "$(feature_prs '.[0].state')" open 'pull request state'
require_equal "$(feature_prs '.[0].head.sha')" "$(git rev-parse HEAD)" 'pull request head'
require_equal "$(remote_sha refs/heads/main)" "$new_base" 'remote main after retry'
printf 'Confirmed on GitHub: the open pull request points to the newly checked and reviewed commit.\n'
