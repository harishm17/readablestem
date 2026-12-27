#!/usr/bin/env bash
# Did the pull request merged as this commit already pass CI on exactly this tree? Run by the
# `tested` job of ci.yml on a push to main. Prints `skip=true` or `skip=false`, and the reason on
# stderr. A pull request's run tests refs/pull/N/merge, which is main merged with the head, not
# the head itself. So its result carries over only when:
#   - the head holds everything main held before the merge. Then main at the time of the run was
#     also part of the head, and the merge that was tested has the head's own tree;
#   - the pull request was never pointed at another base, which that run would have merged;
#   - the pushed commit has the head's tree, and the head's newest pull request run passed.
# A cache saved by a pull request is not shared with main, so a change to a file that a cache
# key is made from runs in full. Any doubt (an API error, missing data) is `skip=false`.
#
# By hand, read-only: GITHUB_REPOSITORY=<owner>/<repo> GITHUB_SHA=<sha> BEFORE=<its parent> \
#   scripts/tested_on_pr.sh
set -uo pipefail

decide() {
  echo "$2" >&2
  echo "skip=$1"
  exit 0
}

api="repos/$GITHUB_REPOSITORY"

git rev-parse --quiet --verify "$BEFORE^{commit}" > /dev/null \
  || git fetch --quiet --no-tags --depth=1 origin "$BEFORE" \
  || decide false "cannot fetch main as it was before the push"
git diff --quiet "$BEFORE" "$GITHUB_SHA" -- '*uv.lock' '*pyproject.toml' \
  tests/workflows/corpus/corpus.json tests/test_web_browser.py .github/workflows/ci.yml \
  || decide false "a file that a cache key is made from changed"
tree="$(git rev-parse --verify "$GITHUB_SHA^{tree}")" || decide false "no tree for the commit"

# GitHub can take some seconds to link a new commit to its pull request.
for wait in 0 10 20; do
  sleep "$wait"
  pr="$(gh api "$api/commits/$GITHUB_SHA/pulls" --jq \
    '.[] | select(.merged_at != null and .base.ref == "main" and .merge_commit_sha == env.GITHUB_SHA) | "\(.number) \(.head.sha)"')" \
    || decide false "cannot read the commit's pull requests"
  [ -n "$pr" ] && break
done
[[ "$pr" =~ ^([0-9]+)\ ([0-9a-f]{40})$ ]] || decide false "not the merge of one pull request"
number="${BASH_REMATCH[1]}" head="${BASH_REMATCH[2]}"

behind="$(gh api "$api/compare/$BEFORE...$head" --jq .behind_by)" \
  || decide false "cannot compare #$number with main"
[ "$behind" = 0 ] || decide false "main had moved past the head of #$number"
head_tree="$(gh api "$api/git/commits/$head" --jq .tree.sha)" \
  || decide false "cannot read the head of #$number"
[ "$head_tree" = "$tree" ] || decide false "the commit's tree is not that of the head of #$number"
rebased="$(gh api --paginate "$api/issues/$number/events?per_page=100" \
  --jq '.[] | select(.event | startswith("base_ref_") or startswith("automatic_base_")) | .event')" \
  || decide false "cannot read the events of #$number"
[ -z "$rebased" ] || decide false "the base of #$number was changed"
run="$(gh api "$api/actions/workflows/ci.yml/runs?event=pull_request&head_sha=$head&per_page=1" \
  --jq '.workflow_runs[0] | "\(.conclusion) \(.html_url)"')" || decide false "cannot read the runs of #$number"
[ "${run%% *}" = success ] || decide false "no passed run for the head of #$number ($run)"
decide true "#$number passed on this tree: ${run#* }"
