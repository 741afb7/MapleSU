"""Restore the current SDK, JNI and packaged assets from a pinned input archive."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import zipfile


def file_sha256(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def restore(archive, lock, repository):
    archive, repository = Path(archive), Path(repository).resolve()
    if archive.stat().st_size != lock['bytes'] or file_sha256(archive) != lock['sha256']:
        raise ValueError('Native input archive identity mismatch')
    destination = repository / '.build/manager-inputs'
    with zipfile.ZipFile(archive) as source:
        for name in source.namelist():
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or ':' in name or '\\' in name:
                raise ValueError('Native input archive path: ' + name)
            if not (destination / name).resolve().is_relative_to(destination):
                raise ValueError('Native input archive escapes build directory')
        source.extractall(destination)
    assets = repository / 'manager/src/main/assets'
    for name in ('ultra-init-bridge', 'ultra-manager-claim'):
        target = assets / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(destination / 'assets' / name, target)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--lock', type=Path, default=Path('.github/release-inputs.json'))
    parser.add_argument('--repository', type=Path, default=Path.cwd())
    parser.add_argument('--github-env', type=Path)
    args = parser.parse_args()
    lock = json.loads(args.lock.read_text(encoding='utf-8-sig'))
    destination = restore(args.archive, lock, args.repository)
    values = {
        'MAPLESU_RELEASE_SDK': str(destination / 'sdk'),
        'MAPLESU_RELEASE_NORMAL_PAYLOAD': str(destination / 'normal'),
        'ORG_GRADLE_PROJECT_maplesuUltraSdkDirectory': str(destination / 'sdk'),
    }
    if args.github_env:
        with args.github_env.open('a', encoding='utf-8') as output:
            for name, value in values.items():
                output.write(name + '=' + value + '\n')
    print('Restored current Manager native inputs to ' + str(destination))


if __name__ == '__main__':
    main()
