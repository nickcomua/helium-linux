#!/bin/bash
set -euxo pipefail

. "/repo/scripts/shared.sh"

setup_environment

# hosted runners skip sccache: chromium compiles with clang modules, which
# sccache can't cache, and the actions cache is far too small for chromium
if [ "$_runner_environment" != "github-hosted" ]; then  # depot
    export SCCACHE_WEBDAV_KEY_PREFIX="$_build_arch"
fi

if [ "$_prepare_only" = true ]; then
    fetch_sources false true
    apply_patches
    apply_domsub
    helium_substitution
    helium_apply_translations
    helium_version
    helium_resources
    fetch_pgo_profile true
    write_gn_args
    gn_gen
else
    _task_timeout=18000
    _deadline=$(( $(date +%s) + _task_timeout ))
    _precheck_stamp="${_build_dir}/.fork-precheck.stamp"
    cd "$_src_dir"

    # seconds left in this part; timeout(1) treats 0 as "no limit"
    remaining() {
        local left=$(( _deadline - $(date +%s) ))
        [ "$left" -gt 60 ] && echo "$left" || echo 60
    }

    configure_remoteexec
    export SISO_PATH="${_src_dir}/third_party/siso/cipd/siso"
    _autoninja="${_src_dir}/third_party/depot_tools/autoninja.py"

    # Build what this fork's patches touch first, so a patch that doesn't
    # compile fails early instead of hours into the full build. Keep going
    # past the first error to report every broken file in one run.
    _fork_patches=()
    if [ -s "${_root_dir}/patches/series" ]; then
        while read -r p; do
            _fork_patches+=("${_root_dir}/patches/$p")
        done < <(grep -vE '^\s*(#|$)' "${_root_dir}/patches/series")
    fi

    _fork_hash=""
    if [ "${#_fork_patches[@]}" -gt 0 ]; then
        _fork_hash=$(cat "${_fork_patches[@]}" | sha256sum | cut -d' ' -f1)
    fi

    if [ -n "$_fork_hash" ] && [ "$(cat "$_precheck_stamp" 2>/dev/null)" != "$_fork_hash" ]; then
        mapfile -t _fork_targets < <(python3 "${_root_dir}/.github/scripts/fork-targets.py" \
            "$_out_dir" "${_fork_patches[@]}")
        echo "fork precheck: ${#_fork_targets[@]} targets"
        printf '  %s\n' "${_fork_targets[@]}"

        rc=0
        if [ "${#_fork_targets[@]}" -gt 0 ]; then
            set +e
            timeout -k 5m -s INT "$(remaining)"s \
                "$_autoninja" -C out/Default -k 0 "${_fork_targets[@]}"
            rc=$?
            set -e
        fi

        if [ "$rc" -eq 124 ] && [ "${_gha_final}" != "true" ]; then
            echo "Fork precheck timed out; continuing in next run."
            echo "status=running" >> "$GITHUB_OUTPUT"
            exit 0
        elif [ "$rc" -ne 0 ]; then
            echo "::error::Fork patches failed to build, see the precheck output above."
            exit "$rc"
        fi
        echo "$_fork_hash" > "$_precheck_stamp"
    fi

    # -k 0 keeps building past errors, so one part reports every broken
    # file at once and still leaves the most finished work in the cache
    _build_log="${_build_dir}/build-part.log"
    set +e
    timeout -k 5m -s INT "$(remaining)"s \
        "$_autoninja" -C out/Default -k 0 chrome chromedriver 2>&1 | tee "$_build_log"
    rc=$?
    set -e

    if [ "$rc" -ne 0 ] && grep -q '^FAILED: ' "$_build_log"; then
        echo "::error::Build failed, see the FAILED: entries above."
        grep -E '^FAILED: |: error: ' "$_build_log" | sort -u || true
        exit 1
    elif [ "${_gha_final}" != "true" ] && [ "$rc" -eq 124 ]; then
        echo "Task timed out after ${_task_timeout}s; continuing in next run."
        echo "status=running" >> "$GITHUB_OUTPUT"
        exit 0
    elif [ "$rc" -eq 0 ] && [ -x "${_out_dir}/helium" ] && [ -x "${_out_dir}/chromedriver" ]; then
        echo "status=completed" >> "$GITHUB_OUTPUT"
    fi

    exit "$rc"
fi
