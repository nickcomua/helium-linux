#!/usr/bin/env python3
"""Lists build outputs that consume files this fork's patches touch.

usage: fork-targets.py <out dir> <patch>...

Reads the ninja files gn wrote for the default toolchain, and prints one
output per build edge that has a patched file as an input: object files
for patched .cc files, grit outputs for patched .grd/.grdp files, and the
WebUI build steps for patched .ts/.html files. CI builds these first, so
a patch that doesn't compile fails within the hour instead of after a
full Chromium build.
"""

import os
import re
import sys

SKIP_OUTPUTS = {'build.ninja', 'build.ninja.stamp'}
TEST_OUTPUT = re.compile(r'(unit_?tests?|browser_?tests?|test_support|_test|/test/)')


def patched_files(patches):
    files = set()
    for patch in patches:
        with open(patch, encoding='utf-8', errors='replace') as f:
            for line in f:
                if line.startswith('+++ b/'):
                    files.add('../../' + line[6:].split('\t')[0].strip())
    return files


def ninja_statements(path):
    """Yields 'build' statements with continuation lines joined."""
    with open(path, encoding='utf-8', errors='replace') as f:
        pending = ''
        for line in f:
            line = line.rstrip('\n')
            if line.endswith('$') and not line.endswith('$$'):
                pending += line[:-1]
                continue
            line = pending + line
            pending = ''
            if line.startswith('build '):
                yield line[6:]


def split_tokens(text):
    # ninja escapes spaces and colons with '$'
    return [t.replace('$ ', ' ').replace('$:', ':')
            for t in re.split(r'(?<!\$) +', text.strip()) if t]


def main():
    out_dir, patches = sys.argv[1], sys.argv[2:]
    wanted = patched_files(patches)
    if not wanted:
        return

    ninja_files = [os.path.join(out_dir, 'toolchain.ninja')]
    for dirpath, _, filenames in os.walk(os.path.join(out_dir, 'obj')):
        ninja_files += [os.path.join(dirpath, f)
                        for f in filenames if f.endswith('.ninja')]

    targets = []
    for ninja_file in ninja_files:
        if not os.path.exists(ninja_file):
            continue
        for statement in ninja_statements(ninja_file):
            outputs, sep, rest = re.split(r'(?<!\$)(:)', statement, maxsplit=1) \
                if re.search(r'(?<!\$):', statement) else (statement, '', '')
            if not sep:
                continue
            tokens = split_tokens(rest)
            if not tokens or tokens[0] == 'phony':
                continue
            inputs = [t for t in tokens[1:] if t not in ('|', '||', '|@')]
            if not wanted.intersection(inputs):
                continue
            output = split_tokens(outputs.split('|')[0])[0]
            # test targets aren't part of chrome, and helium prunes the
            # test data some of them depend on
            if output in SKIP_OUTPUTS or TEST_OUTPUT.search(output):
                continue
            targets.append(output)

    for target in sorted(set(targets)):
        print(target)


if __name__ == '__main__':
    main()
