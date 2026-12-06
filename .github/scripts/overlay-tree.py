#!/usr/bin/env python3
"""Brings an already built tree up to date with a freshly prepared one.

usage: overlay-tree.py <fresh build-cache .tar.zst> <repo root>

The repo root must already hold the build/ tree of an earlier run. Every
file from the fresh archive is compared with the file on disk, and only
the ones whose contents differ are rewritten. Unchanged files keep their
old mtimes, so siso rebuilds just what the changed files feed into.

Generated build files under out/ are kept from the old tree, apart from
args.gn. siso reruns gn on its own once args.gn or any BUILD.gn changes.
"""

import filecmp
import os
import shutil
import subprocess
import sys
import tarfile

CHUNK = 1 << 20
OUT_PREFIX = 'build/src/out/'
KEEP_FROM_FRESH = {'build/src/out/Default/args.gn'}


def same_contents(stream, path, size):
    """Reads the member from stream. Returns None when path already holds
    the same bytes, otherwise the path of a temporary file holding them."""
    old = None
    try:
        if os.path.isfile(path) and not os.path.islink(path) \
                and os.path.getsize(path) == size:
            old = open(path, 'rb')
    except OSError:
        old = None

    tmp = None
    offset = 0
    try:
        while True:
            chunk = stream.read(CHUNK)
            if not chunk:
                break
            if old is not None and tmp is None:
                if old.read(len(chunk)) == chunk:
                    offset += len(chunk)
                    continue
                # first difference: start the new copy from the equal prefix
                tmp = open(path + '.overlay-tmp', 'wb')
                old.seek(0)
                remaining = offset
                while remaining:
                    data = old.read(min(CHUNK, remaining))
                    tmp.write(data)
                    remaining -= len(data)
            elif tmp is None:
                tmp = open(path + '.overlay-tmp', 'wb')
            tmp.write(chunk)
        if tmp is None and old is None:
            # empty member and no matching file on disk
            tmp = open(path + '.overlay-tmp', 'wb')
    finally:
        if old is not None:
            old.close()
        if tmp is not None:
            tmp.close()
    return None if tmp is None else path + '.overlay-tmp'


def remove(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def main():
    archive, root = sys.argv[1], sys.argv[2]
    os.chdir(root)

    seen = set()
    changed = []
    zstd = subprocess.Popen(['zstd', '-dc', archive], stdout=subprocess.PIPE)
    with tarfile.open(fileobj=zstd.stdout, mode='r|') as tar:
        for member in tar:
            name = os.path.normpath(member.name)
            if name.startswith(OUT_PREFIX) and name not in KEEP_FROM_FRESH:
                continue
            seen.add(name)

            if member.isdir():
                if not os.path.isdir(name):
                    if os.path.lexists(name):
                        remove(name)
                    os.makedirs(name, exist_ok=True)
                continue

            parent = os.path.dirname(name)
            if parent and not os.path.isdir(parent):
                if os.path.lexists(parent):
                    remove(parent)
                os.makedirs(parent, exist_ok=True)

            if member.issym():
                if not (os.path.islink(name)
                        and os.readlink(name) == member.linkname):
                    if os.path.lexists(name):
                        remove(name)
                    os.symlink(member.linkname, name)
                    changed.append(name)
                continue

            if member.islnk():
                source = os.path.normpath(member.linkname)
                if not (os.path.isfile(name)
                        and filecmp.cmp(source, name, shallow=False)):
                    if os.path.lexists(name):
                        remove(name)
                    shutil.copy2(source, name)
                    os.utime(name)
                    changed.append(name)
                continue

            if not member.isfile():
                continue

            if os.path.isdir(name) and not os.path.islink(name):
                shutil.rmtree(name)
            tmp = same_contents(tar.extractfile(member), name, member.size)
            if tmp is not None:
                os.chmod(tmp, member.mode & 0o7777)
                os.replace(tmp, name)
                changed.append(name)
            elif (os.stat(name).st_mode & 0o7777) != (member.mode & 0o7777):
                os.chmod(name, member.mode & 0o7777)

    if zstd.wait() != 0:
        sys.exit(f'zstd failed with exit code {zstd.returncode}')

    # drop source files the fresh tree no longer has
    removed = 0
    for dirpath, dirnames, filenames in os.walk('build/src'):
        if dirpath == 'build/src':
            dirnames[:] = [d for d in dirnames if d != 'out']
        dirnames[:] = [d for d in dirnames if d != '__pycache__']
        for filename in filenames:
            path = os.path.join(dirpath, filename)
            if path not in seen:
                os.unlink(path)
                removed += 1

    print(f'overlay: {len(changed)} files changed, {removed} removed')
    for name in changed[:200]:
        print(f'  {name}')
    if len(changed) > 200:
        print(f'  ... and {len(changed) - 200} more')


if __name__ == '__main__':
    main()
