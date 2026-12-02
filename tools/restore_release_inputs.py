"""Restore a pinned native input closure without changing its original receipts.

The Windows Manager build reuses source-built SDK and KMI components. Their
compile receipts retain the original paths; a junction binds the recorded source
root to the current checkout. Existing files must match, and all original SDK
and component verifiers still run after restoration.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import zipfile


def file_sha256(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bind_repository(original, repository):
    if original.exists():
        require(original.resolve() == repository, 'Recorded source root belongs to another checkout')
        return
    require(os.name == 'nt', 'Native receipt restoration requires Windows')
    require(original.is_absolute() and original.parent.is_dir(), 'Invalid recorded source root')
    environment = dict(os.environ, MAPLESU_RECEIPT_ROOT=str(original), MAPLESU_CHECKOUT=str(repository))
    subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command',
                    'New-Item -ItemType Junction -Path $env:MAPLESU_RECEIPT_ROOT '
                    '-Target $env:MAPLESU_CHECKOUT | Out-Null'], env=environment, check=True)
    require(original.resolve() == repository, 'Recorded source root binding failed')


def restore(archive, lock, repository):
    archive, repository = Path(archive), Path(repository).resolve()
    require(archive.stat().st_size == lock['bytes'] and file_sha256(archive) == lock['sha256'],
            'Native input archive identity mismatch')
    with zipfile.ZipFile(archive) as source:
        metadata = json.loads(source.read('inputs.json'))
        require(metadata.get('schema') == 'maplesu-release-inputs/1', 'Native input archive schema')
        rows = metadata['files']
        require(isinstance(rows, list) and rows, 'Native input inventory is empty')
        names = [row['member'] for row in rows]
        require(len(set(names)) == len(names) and len(source.namelist()) == len(names) + 1
                and set(source.namelist()) == {'inputs.json', *names}, 'Native input inventory coverage')
        paths = set()
        for row in rows:
            name, path = PurePosixPath(row['member']), Path(row['path'])
            require(not name.is_absolute() and name.parts[0] == 'files' and '..' not in name.parts
                    and '\\' not in row['member'] and path.is_absolute(), 'Native input path')
            key = os.path.normcase(str(path))
            require(key not in paths, 'Duplicate native input path')
            paths.add(key)
            with source.open(row['member']) as item:
                digest = hashlib.file_digest(item, 'sha256').hexdigest()
            require(source.getinfo(row['member']).file_size == row['bytes'] and digest == row['sha256'],
                    'Native input member identity mismatch: ' + row['member'])
        bind_repository(Path(metadata['repositoryRoot']), repository)
        # Check the complete existing tree before restoring any missing file.
        for row in rows:
            path = Path(row['path'])
            if path.exists():
                require(path.is_file() and path.stat().st_size == row['bytes']
                        and file_sha256(path) == row['sha256'],
                        'Existing source or native input differs: ' + str(path))
        for row in rows:
            path = Path(row['path'])
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                with source.open(row['member']) as item, path.open('xb') as target:
                    shutil.copyfileobj(item, target)
            require(file_sha256(path) == row['sha256'], 'Restored native input differs: ' + str(path))
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--lock', type=Path, default=Path('.github/release-inputs.json'))
    parser.add_argument('--repository', type=Path, default=Path.cwd())
    parser.add_argument('--lock-entry', choices=('claim',))
    parser.add_argument('--github-env', type=Path)
    args = parser.parse_args()
    lock = json.loads(args.lock.read_text(encoding='utf-8-sig'))
    metadata = restore(args.archive, lock[args.lock_entry] if args.lock_entry else lock, args.repository)
    values = {
        'MAPLESU_RELEASE_SDK': str(Path(metadata['sdkDirectory']).resolve()),
        'MAPLESU_RELEASE_COMPONENT_PLAN': str(Path(metadata['componentPlan']).resolve()),
        'MAPLESU_RELEASE_NORMAL_PAYLOAD': str(Path(metadata['normalPayloadDirectory']).resolve()),
        'ORG_GRADLE_PROJECT_maplesuUltraSdkDirectory': str(Path(metadata['sdkDirectory']).resolve()),
    }
    if 'claimDirectory' in metadata:
        values['MAPLESU_RELEASE_CLAIM'] = str(Path(metadata['claimDirectory']).resolve())
    if args.github_env:
        with args.github_env.open('a', encoding='utf-8') as output:
            for name, value in values.items():
                require('\n' not in value and '\r' not in value, 'Invalid build input environment value')
                output.write(name + '=' + value + '\n')
    print(json.dumps(dict(restoredFiles=len(metadata['files']), deviceAcceptance=False)))


if __name__ == '__main__':
    main()
