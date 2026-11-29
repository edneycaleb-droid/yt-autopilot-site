#!/usr/bin/env python3
"""Manage content-addressed static releases. Publish each change as one Git commit."""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


REVISION = re.compile(r'[a-f0-9]{64}')
COMPONENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}')
EXTENSIONS = set('html css js mjs json txt xml webmanifest svg png jpg jpeg gif webp avif ico woff woff2 ttf otf pdf'.split())
MARKER = 'release.json'
MAX_FILES = 512
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_MARKER = 1024 * 1024


class ReleaseError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ReleaseError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    require(isinstance(value, str) and REVISION.fullmatch(value), 'invalid SHA-256 revision or digest')
    return value


def check_component(name):
    require(COMPONENT.fullmatch(name) and not name.endswith('.'), f'unsupported path component {name!r}')


def validate_files(files):
    require(type(files) is dict and 1 <= len(files) <= MAX_FILES, 'invalid release file count')
    require('index.html' in files, 'release requires index.html')
    seen = {}
    for name, checksum in files.items():
        require(type(name) is str and len(name) <= 512, 'invalid asset path')
        parts = name.split('/')
        for i, part in enumerate(parts, 1):
            check_component(part)
            path = '/'.join(parts[:i])
            record = (path, 'file' if i == len(parts) else 'dir')
            require(seen.setdefault(path.casefold(), record) == record, f'case or file/directory collision at {path}')
        require(parts[0].casefold() != MARKER, f'{MARKER} is reserved')
        require(Path(name).suffix[1:].lower() in EXTENSIONS, f'unsupported static asset {name}')
        digest(checksum)
    return files


def checked_path(value):
    path = Path(value).absolute()
    require('..' not in path.parts, 'parent directory references are unsupported')
    for ancestor in (*reversed(path.parents), path):
        require(not ancestor.is_symlink(), f'symlink at {ancestor}')
    return path


def read_bytes(path, limit):
    require(not path.is_symlink() and path.is_file(), f'expected a regular file at {path}')
    require(path.stat().st_size <= limit, f'file size limit exceeded at {path}')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, f'file size limit exceeded at {path}')
    return data


def read_tree(directory, *, generated=False):
    require(directory.is_dir() and not directory.is_symlink(), f'expected release directory at {directory}')
    files = {}
    total = 0
    stack = [directory]
    while stack:
        current = stack.pop()
        for path in current.iterdir():
            name = path.relative_to(directory).as_posix()
            require(not path.is_symlink(), f'symlink at {name}')
            if generated and name == MARKER:
                continue
            check_component(path.name)
            require(len(name) <= 512, f'path too long at {name}')
            if path.is_dir():
                stack.append(path)
                continue
            require(len(files) < MAX_FILES, 'file count limit exceeded')
            data = read_bytes(path, MAX_FILE)
            total += len(data)
            require(total <= MAX_TOTAL, 'total asset size limit exceeded')
            files[name] = data
    return files


def marker_for(files):
    manifest = {'format': 1, 'files': validate_files({path: sha(data) for path, data in files.items()})}
    return {**manifest, 'revision': sha(canonical(manifest))}


def parse_marker(raw, target, revision=None):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), 'duplicate JSON key')
        return obj

    marker = json.loads(raw, object_pairs_hook=unique)
    keys = {'format', 'revision', 'files'}
    if target == 'current':
        keys |= {'previous', 'transition'}
    require(type(marker) is dict and set(marker) == keys, f'invalid {target} marker fields')
    require(type(marker['format']) is int and marker['format'] == 1, 'unsupported manifest format')
    files = validate_files(marker['files'])
    actual = digest(marker['revision'])
    require(actual == sha(canonical({'format': 1, 'files': files})), 'manifest digest mismatch')
    require(revision is None or actual == revision, f'expected {revision}, got {actual}')
    if target == 'current':
        previous = marker['previous']
        if previous is not None:
            digest(previous)
        require(previous != actual and marker['transition'] in ('promote', 'rollback'), 'invalid transition record')
        require(previous is not None or marker['transition'] == 'promote', 'rollback requires a previous revision')
    return marker


def read_release(path, target, revision=None):
    checked_path(path)
    marker = parse_marker(read_bytes(path / MARKER, MAX_MARKER), target, revision)
    assets = read_tree(path, generated=True)
    require(marker_for(assets)['revision'] == marker['revision'], f'assets do not match {path / MARKER}')
    return marker


def preview(root, revision):
    return read_release(root / 'versions' / digest(revision), 'preview', revision)


def current_release(root):
    current = checked_path(root / 'current')
    if not current.exists():
        return None
    marker = read_release(current, 'current')
    preview(root, marker['revision'])
    if marker['previous'] is not None:
        checked_path(root / 'versions' / marker['previous'])
        require((root / 'versions' / marker['previous']).is_dir(), 'previous release is missing')
    return marker


@contextlib.contextmanager
def locked(root, write):
    if not write and not root.exists():
        yield
        return
    if write:
        root.mkdir(parents=True, exist_ok=True)
    require(root.is_dir(), 'release root must be a directory')
    with contextlib.ExitStack() as cleanup:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        cleanup.callback(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        backup = checked_path(root / '.release-previous')
        if backup.exists():
            require(write, 'interrupted change: retry the writing operation to recover')
            old = read_release(backup, 'current')
            preview(root, old['revision'])
            live = checked_path(root / 'current')
            if live.exists():
                current = current_release(root)
                require(current['previous'] == old['revision'], 'inconsistent interrupted transition')
                shutil.rmtree(backup)
            else:
                backup.rename(live)
        yield


def write_marker(directory, marker):
    (directory / MARKER).write_bytes(canonical(marker) + b'\n')


def stage(root, source):
    files = read_tree(source)
    marker = marker_for(files)
    revision = marker['revision']
    versions = checked_path(root / 'versions')
    versions.mkdir(exist_ok=True)
    target = checked_path(versions / revision)
    if target.exists():
        preview(root, revision)
        return revision
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.release-build-') as work:
        tree = Path(work) / 'tree'
        for name, data in files.items():
            path = tree / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        write_marker(tree, marker)
        read_release(tree, 'preview', revision)
        tree.rename(target)
    return revision


def switch(root, operation, expected, requested=None):
    old = current_release(root)
    current = old['revision'] if old else None
    if expected is not None:
        digest(expected)
    if operation == 'promote':
        digest(requested)
        if current == requested and (expected == current or (old['transition'] == 'promote' and expected == old['previous'])):
            return current
        target = requested
    else:
        require(expected is not None and old is not None, 'rollback requires an existing current release')
        if old['transition'] == 'rollback' and expected == old['previous']:
            return current
        target = old['previous']
    require(current == expected, f'current revision changed: expected {expected}, found {current}')
    require(target is not None, 'there is no previous release')
    marker = preview(root, target)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.release-switch-') as work:
        replacement = Path(work) / 'current'
        shutil.copytree(root / 'versions' / target, replacement)
        write_marker(replacement, {**marker, 'previous': current, 'transition': operation})
        read_release(replacement, 'current', target)
        live = root / 'current'
        backup = root / '.release-previous'
        if old:
            live.rename(backup)
        try:
            replacement.rename(live)
        except OSError:
            if old:
                backup.rename(live)
            raise
        if old:
            shutil.rmtree(backup)
    return target


def verify(root, revision):
    current = current_release(root)
    if revision:
        preview(root, revision)
    else:
        versions = checked_path(root / 'versions')
        require(versions.is_dir(), 'there are no staged versions')
        entries = list(versions.iterdir())
        require(entries, 'there are no staged versions')
        for path in entries:
            preview(root, path.name)
    return {'verified': revision or 'all', 'current': current['revision'] if current else None}


def download(url, limit, nonce):
    address = url if nonce is None else url + '?check=' + nonce
    request = Request(address, headers={'Cache-Control': 'no-cache', 'User-Agent': 'Release-Desk/1'})
    with urlopen(request, timeout=20) as response:
        require(response.status == 200 and response.geturl() == request.full_url, 'asset redirected or returned an unexpected status')
        data = response.read(limit + 1)
    require(len(data) <= limit, 'HTTP response exceeds release limits')
    return data


def verify_live(base_url, revision, target):
    digest(revision)
    uri = urlsplit(base_url)
    require(uri.scheme == 'https' and uri.hostname and not uri.username and not uri.password and not uri.query and not uri.fragment,
            'use an HTTPS release root without credentials, query, or fragment')
    base = base_url.rstrip('/') + '/'
    targets = ['preview', 'current'] if target == 'both' else [target]
    nonce = str(time.time_ns())
    for name in targets:
        directory = base + (f'versions/{revision}/' if name == 'preview' else 'current/')
        marker_url = directory + MARKER
        initial = download(marker_url, MAX_MARKER, nonce)
        marker = parse_marker(initial, name, revision)
        total = 0
        for asset, checksum in marker['files'].items():
            data = download(directory + asset, MAX_FILE, nonce)
            total += len(data)
            require(total <= MAX_TOTAL, 'total asset size limit exceeded')
            require(sha(data) == checksum, f'live asset mismatch at {directory + asset}')
        default_document = download(directory, MAX_FILE, None)
        require(sha(default_document) == marker['files']['index.html'], f'live default document mismatch at {directory}')
        final = download(marker_url, MAX_MARKER, nonce + '-end')
        require(final == initial, f'live release marker changed during verification at {marker_url}')
    return {'revision': revision, 'verified': targets}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('stage', 'promote', 'rollback', 'verify', 'status', 'verify-live'):
        command = commands.add_parser(name)
        if name != 'verify-live':
            command.add_argument('--root', required=True)
        if name == 'stage':
            command.add_argument('--source', required=True)
        if name in ('promote', 'verify', 'verify-live'):
            command.add_argument('--revision', required=name != 'verify')
        if name in ('promote', 'rollback'):
            command.add_argument('--expect', required=True)
        if name == 'verify-live':
            command.add_argument('--base-url', required=True)
            group = command.add_mutually_exclusive_group()
            group.add_argument('--target', choices=['preview', 'current', 'both'], default='both')
            group.add_argument('--preview-only', dest='target', action='store_const', const='preview')
    args = parser.parse_args(argv)
    if args.command == 'verify-live':
        result = verify_live(args.base_url, args.revision, args.target)
    else:
        root = checked_path(args.root)
        if args.command == 'stage':
            source = checked_path(args.source)
            require(not source.is_relative_to(root) and not root.is_relative_to(source), 'source and release root must be separate')
        with locked(root, args.command in ('stage', 'promote', 'rollback')):
            if args.command == 'stage':
                result = stage(root, source)
            elif args.command in ('promote', 'rollback'):
                expected = None if args.expect == 'none' else args.expect
                result = switch(root, args.command, expected, getattr(args, 'revision', None))
            elif args.command == 'verify':
                result = verify(root, args.revision)
            else:
                marker = current_release(root) or {}
                result = {'current': marker.get('revision'), 'previous': marker.get('previous')}
    print(result if isinstance(result, str) else json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RecursionError) as error:
        sys.exit(f'release: {error}')
