#!/bin/bash
# Picks an earlier run whose build cache this run can start from.
#
# RESUME_FROM is "auto", "none", or a run ID. With "auto", the newest run
# of this workflow that still has a build cache for $ARCH, was built by
# this CI (pax caches, see export-cache.sh), and used the same Chromium
# version wins; successful runs are tried before failed ones. Prints
# run_id=<id> to $GITHUB_OUTPUT, or nothing for a build from scratch.
set -euo pipefail

_base_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && cd ../.. && pwd)"
_repo="$GITHUB_REPOSITORY"
_artifact="build-cache-$ARCH"
_want="${RESUME_FROM:-auto}"

_sub_repo=$(git -C "$_base_dir" config -f .gitmodules submodule.helium-chromium.url \
    | sed -E 's#^https://github.com/##; s#\.git$##')
_our_version=$(cat "$_base_dir/helium-chromium/chromium_version.txt")

has_cache() {
    local ids
    ids=$(gh api "repos/$_repo/actions/runs/$1/artifacts?per_page=100" \
        --jq ".artifacts[] | select(.name == \"$_artifact\" and (.expired | not)) | .id" \
        2>/dev/null) || return 1
    [ -n "$ids" ]
}

compatible() {
    local sha="$1" sub version
    # runs from before this script existed exported caches siso can't reuse
    gh api "repos/$_repo/contents/.github/scripts/overlay-tree.py?ref=$sha" \
        --jq .sha >/dev/null 2>&1 || return 1
    sub=$(gh api "repos/$_repo/contents/helium-chromium?ref=$sha" --jq .sha) || return 1
    version=$(gh api "repos/$_sub_repo/contents/chromium_version.txt?ref=$sub" \
        --jq .content | base64 -d) || return 1
    [ "$version" = "$_our_version" ]
}

pick() {
    echo "run_id=$1" >> "$GITHUB_OUTPUT"
    echo "resuming from run $1"
    exit 0
}

case "$_want" in
    none|"")
        echo "building from scratch"
        exit 0
        ;;
    auto) ;;
    *)
        has_cache "$_want" || { echo "::error::run $_want has no $_artifact artifact"; exit 1; }
        pick "$_want"
        ;;
esac

_runs=$(gh api "repos/$_repo/actions/workflows/build.yml/runs?status=completed&per_page=30" \
    --jq '.workflow_runs[] | [.id, .head_sha, .conclusion] | @tsv')

for conclusion in success failure cancelled; do
    while IFS=$'\t' read -r id sha concl; do
        [ "$id" != "${GITHUB_RUN_ID:-}" ] && [ "$concl" = "$conclusion" ] || continue
        has_cache "$id" && compatible "$sha" && pick "$id"
    done <<< "$_runs"
done

echo "no compatible build cache found, building from scratch"
