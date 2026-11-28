"""Stable project fingerprints, including ignored inputs and untracked files."""
import hashlib
import os
from pathlib import Path
import stat
import subprocess

from .mapping import SPDException, canonical


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ignored(relative, generated):
    rel = relative.strip('/')
    return (any(part == '.git' for part in rel.split('/')) or
            rel == '.spd' or rel.startswith('.spd/') or
            any(rel == p.rstrip('/') or rel.startswith(p.rstrip('/') + '/') for p in generated))


def manifest(root, generated):
    records = {}
    def walk_error(exc):
        raise SPDException(3, f'Cannot enumerate project files: {exc}')
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
        kept = []
        for name in sorted(dirs):
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            if ignored(rel, generated):
                continue
            if path.is_symlink():
                files.append(name)
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            if ignored(rel, generated):
                continue
            try:
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode):
                    kind, content = 'symlink', os.fsencode(os.readlink(path))
                elif stat.S_ISREG(mode):
                    kind = 'executable' if mode & 0o111 else 'file'
                    content = path.read_bytes()
                else:
                    raise SPDException(3, f'Unsupported fingerprint input type: {rel}')
            except OSError as exc:
                raise SPDException(3, f'Cannot fingerprint {rel}: {exc}') from exc
            records[rel] = (kind, sha(content))
    return records


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=False,
                          env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})


def fingerprint(root, generated=(), with_manifest=False):
    root = Path(root).resolve()
    exclusions = ['.git/', '.spd/', *sorted(set(generated))]
    current = manifest(root, generated)
    # Never consult an enclosing repository: the target root is the only project.
    local_git = (root / '.git').exists()
    try:
        head = git(root, 'rev-parse', '--verify', 'HEAD') if local_git else None
    except (FileNotFoundError, PermissionError):
        head = None
    records = [(path, *value) for path, value in sorted(current.items())]
    if head and head.returncode == 0:
        tree = git(root, 'ls-tree', '-rz', '--full-tree', 'HEAD')
        if tree.returncode:
            raise SPDException(3, f'Cannot read HEAD tree: {os.fsdecode(tree.stderr)}')
        baseline = {}
        for entry in tree.stdout.split(b'\0'):
            if not entry:
                continue
            header, raw_path = entry.split(b'\t', 1)
            mode, kind, oid = header.split()
            rel = os.fsdecode(raw_path)
            if ignored(rel, generated):
                continue
            if kind != b'blob':
                raise SPDException(3, f'Git submodule inputs unsupported: {rel}')
            content = git(root, 'cat-file', 'blob', oid.decode())
            if content.returncode:
                raise SPDException(3, f'Cannot read HEAD input {rel}')
            file_type = 'symlink' if mode == b'120000' else ('executable' if mode == b'100755' else 'file')
            baseline[rel] = (file_type, sha(content.stdout))
        records = [(path, *(current.get(path) or ('deleted', sha(b''))))
                   for path in sorted(set(current) | set(baseline)) if current.get(path) != baseline.get(path)]
        result = {'kind': 'git', 'head_sha': head.stdout.decode().strip(),
                  'dirty_hash': sha(canonical(records).encode()), 'files_hash': None,
                  'exclusions': exclusions, 'reason': None}
    else:
        result = {'kind': 'files', 'head_sha': None, 'dirty_hash': None,
                  'files_hash': sha(canonical(records).encode()), 'exclusions': exclusions,
                  'reason': 'git unavailable or HEAD absent'}
    return (result, records) if with_manifest else result


def identity(fp):
    return tuple(fp.get(k) for k in ('kind', 'head_sha', 'dirty_hash', 'files_hash', 'exclusions'))
