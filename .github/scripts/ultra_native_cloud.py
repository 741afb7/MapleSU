"""Build current Ultra native consumers on hosted runners with pinned DDK images."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import traceback

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / '.build/ultra-native-cloud'
BRIDGE = ROOT / 'runtime/ultra/boot/init-bridge'
IMAGES = {
    'android12-5.10': '272ada1e61c525116032246df2a790d1ccec1804b7a9e0b09203c5e650dcb78e',
    'android13-5.15': '9e68cd9fcab748584755d31ba88ef134efc938dbde17f258c2652315f6cd81cd',
    'android14-6.1': '1dd6ac340b627a90a4031d6d0df6b129d8cc949b139fb56032c898f023d3d5d3',
    'android15-6.6': '51159bc935c75a282fc65bc87e02f16bd098d1cdf55dc558c4fdd0fcf7a132e2',
    'android16-6.12': 'fd3ec5cc71d7f2716212e9df8d5674a9afe68fb769282fcac87b83f207f949ee',
    'android17-6.18': 'fb8b66200bf402cf65a751060fc1aa29524b9fa8840feef16c7b196a4f3f0e6e',
}


def identity(path):
    path = Path(path)
    return dict(path=str(path.resolve()), bytes=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def run(folder, name, command, **kwargs):
    with (folder / (name + '.log')).open('xb') as log:
        result = subprocess.run(list(map(str, command)), stdout=log, stderr=subprocess.STDOUT, **kwargs)
    save(folder / (name + '.command.json'), dict(command=list(map(str, command)), exitCode=result.returncode))
    print(name + ': ' + str(result.returncode), flush=True)
    if result.returncode:
        print((folder / (name + '.log')).read_text(encoding='utf-8', errors='replace')[-18000:], flush=True)
        raise RuntimeError(name + ' failed: ' + str(result.returncode))


def builder_module():
    sys.path.insert(0, str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location('cloud_claim_builder', ROOT / 'scripts/build-ultra-manager-claim.py')
    builder = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = builder
    spec.loader.exec_module(builder)
    return builder


def freeze():
    path = BASE / 'CURRENT-SOURCE-SELECTION.json'
    builder = builder_module()
    if not path.exists():
        builder.current_sources.freeze_current_sources(builder, path)
    builder.current_sources.select_current_sources(builder, path, identity(path)['sha256'])
    return path, builder


def module_inner(family, work_variant=False):
    folder = BASE / family / 'work56' if work_variant else BASE / family
    selection, _ = freeze()
    source = Path('/opt/ddk/src') / family
    kernel = Path('/opt/ddk/kdir') / family
    llvm, = sorted(Path('/opt/ddk/clang').glob('*/bin'))
    environment = dict(os.environ, PATH=str(llvm) + os.pathsep + os.environ['PATH'],
                       PYTHONDONTWRITEBYTECODE='1', SOURCE_DATE_EPOCH='1700000000')
    if work_variant:
        if family != 'android14-6.1':
            raise ValueError('OEM work variant belongs to android14-6.1 only')
        from claim_work_layout import install_overlay
        install_overlay(source / 'include/linux/workqueue.h', folder)
    for name in ('module', 'reference-stage'):
        run(folder, 'stage-' + name, [sys.executable, BRIDGE / 'stage.py', '--repo-root', ROOT,
            '--kernel-source', source, '--kernel-build', kernel, '--current-source-selection', selection,
            '--current-source-selection-sha256', identity(selection)['sha256'], '--runtime-facts',
            '--resident-text-owner', '--native-su-namespace', '--out', folder / name], env=environment)
    run(folder, 'reference', [sys.executable, BRIDGE / 'native_reference.py',
        '--module-source', folder / 'reference-stage', '--kernel-build', kernel,
        '--llvm-bin', llvm, '--evidence', folder / 'reference-evidence'], env=environment)
    module = folder / 'module'
    work_proof = None
    if family == 'android14-6.1' and not work_variant:
        sys.path.insert(0, str(BRIDGE))
        import native_work_layout
        work_proof = folder / 'work56/work-layout-proof/PROOF.json'
        proof = native_work_layout.verify(json.loads(work_proof.read_bytes()))
        if (source / 'include/linux/workqueue.h').read_bytes() != Path(proof['beforeHeader']['path']).read_bytes():
            raise ValueError('Standard workqueue header was not preserved')
        section = module / 'work-layout-section.bin'
        shutil.copyfile(proof['section']['path'], section)
        shutil.copyfile(work_proof, module / 'WORK-LAYOUT-VARIANT.json')
        if not re.fullmatch(r'[A-Za-z0-9_./-]+', str(section)):
            raise ValueError('Unexpected native section assembly path')
        (module / 'work_layout_variant.S').write_text(
            '.section .msu.bridge.work56,"",%progbits\n.incbin "' + str(section) +
            '"\n.section .note.GNU-stack,"",%progbits\n')
        (module / 'work-layout-variant.mk').write_text('maplesu_ultra_bridge-y += work_layout_variant.o\n')
        work_proof = module / 'WORK-LAYOUT-VARIANT.json'
    inputs = sorted(path for path in module.rglob('*') if path.is_file())
    command = [sys.executable, BRIDGE / 'build_target.py', '--repo-root', ROOT,
        '--kernel-source', source, '--kernel-build', kernel, '--llvm-bin', llvm,
        '--module-source', module, '--evidence', folder / 'build',
        '--modpost', kernel / 'scripts/mod/modpost']
    if family in ('android12-5.10', 'android13-5.15'):
        command += ['--legacy-direct-v2', '--python-dependency-root', BASE / 'python-deps',
            '--python-dependency-manifest', BASE / 'PYTHON-DEPENDENCY.json',
            '--python-dependency-manifest-sha256', identity(BASE / 'PYTHON-DEPENDENCY.json')['sha256']]
    for path in inputs:
        command += ['--source', path]
    if work_variant:
        command += ['--source', source / 'include/linux/workqueue.h']
    run(folder, 'build', command, env=environment)
    if work_variant:
        facts_command = list(command)
        facts_command[facts_command.index('--evidence') + 1] = folder / 'facts-build'
        facts_command += ['--object', 'native_work_layout_facts.o']
        run(folder, 'facts-build', facts_command, env=environment)
        sys.path.insert(0, str(BRIDGE))
        import native_work_layout
        native_work_layout.collect(module, folder / 'build/BUILD.json', folder / 'facts-build/BUILD.json',
            kernel, folder / 'work-layout-variant.json', folder / 'work-layout-proof', llvm,
            module / 'SOURCE-SELECTION.json')
    # Retain the original compressed DWARF and derive only the stack-analysis copy.
    # The gate binds all executable sections, function extents and Build ID.
    run(folder, 'stack-debug', [llvm / 'llvm-objcopy', '--decompress-debug-sections',
        folder / 'build/maplesu_ultra_bridge.unstripped.ko',
        folder / 'build/maplesu_ultra_bridge.stack-debug.ko'], env=environment)
    package_command = [sys.executable, BRIDGE / 'package.py', 'component',
        '--kernel-build', kernel, '--bridge', module / 'maplesu_ultra_bridge.ko',
        '--handoff', BASE / 'handoff/maplesu-ultra-init', '--handoff-verifier', ROOT / 'runtime/ultra/boot/ultra-init/build.py',
        '--source-selection', module / 'SOURCE-SELECTION.json', '--strict-build', folder / 'build/BUILD.json',
        '--output', folder / 'bundle', '--kmi', family, '--cfi-mode',
        'legacy-lto-cfi' if family in ('android12-5.10', 'android13-5.15') else 'kcfi']
    if work_proof is not None:
        package_command += ['--work-variant-proof', work_proof]
    run(folder, 'package', package_command, env=environment)
    # Preserve the selected DDK-private headers at their exact original paths for aggregation.
    chosen = json.loads((module / 'SOURCE-SELECTION.json').read_bytes())
    headers = []
    for row in chosen['inputs']:
        if row.get('selection') != 'native-kernel-private-header':
            continue
        path = Path(row['selected']['path'])
        destination = folder / 'private-headers' / path.relative_to('/')
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        headers.append(dict(original=identity(path), saved=identity(destination)))
    save(folder / 'PRIVATE-HEADERS.json', headers)


def restore_components(incoming, selection):
    rows = []
    handoff = None
    for family in IMAGES:
        archives = list(incoming.rglob(family + '.tar.gz'))
        if len(archives) != 1:
            raise ValueError('Expected one completed component: ' + family)
        archive = archives[0]
        declared = archive.parent / 'CURRENT-SOURCE-SELECTION.json'
        if declared.read_bytes() != selection.read_bytes():
            raise ValueError('Component source generation differs: ' + family)
        with tarfile.open(archive) as packed:
            for member in packed.getmembers():
                path = Path(member.name)
                if path.is_absolute() or '..' in path.parts or path.parts[0] != family or \
                        member.issym() or member.islnk() or member.isdev():
                    raise ValueError('Invalid component archive member')
            if (BASE / family).exists():
                raise ValueError('Component output already exists')
            packed.extractall(BASE, filter='data')
        folder = BASE / family
        result = json.loads((folder / 'RESULT.json').read_bytes())
        if result['status'] != 'COMPILED' or result['sourceSelection']['sha256'] != identity(selection)['sha256']:
            raise ValueError('Component was not compiled successfully')
        candidate = archive.parent / 'maplesu-ultra-init'
        if not candidate.exists():
            candidate = archive.parent / 'handoff/maplesu-ultra-init'
        if handoff is None:
            handoff = candidate.read_bytes()
            (BASE / 'handoff').mkdir()
            (BASE / 'handoff/maplesu-ultra-init').write_bytes(handoff)
        if candidate.read_bytes() != handoff:
            raise ValueError('Component handoff bytes differ')
        for header in json.loads((folder / 'PRIVATE-HEADERS.json').read_bytes()):
            original, saved = Path(header['original']['path']), Path(header['saved']['path'])
            if not original.is_relative_to('/opt/ddk') or original.is_symlink() or \
                    not saved.resolve().is_relative_to(folder.resolve()) or \
                    any(identity(saved)[key] != header['original'][key] for key in ('bytes', 'sha256')):
                raise ValueError('Selected private header identity/path differs')
            if original.exists():
                if original.read_bytes() != saved.read_bytes():
                    raise ValueError('Selected private header conflict')
            else:
                subprocess.run(['sudo', 'install', '-D', '-m', '0644', str(saved), str(original)], check=True)
        # Catalog validation reads the original config/release paths. Recover
        # only those inputs from the same pinned image and match build receipts.
        sources = json.loads((folder / 'bundle/BUNDLE-SOURCES.json').read_bytes())['inputs']
        image = 'ghcr.io/ylarod/ddk-min@sha256:' + IMAGES[family]
        run(BASE, 'restore-pull-' + family, ['docker', 'pull', image])
        container = subprocess.check_output(['docker', 'create', '--entrypoint', '/bin/true', image], text=True).strip()
        try:
            for name in ('config', 'release'):
                item = sources[name]
                original = Path(item['path'])
                if not original.is_relative_to('/opt/ddk/kdir/' + family):
                    raise ValueError('Invalid DDK input path')
                recovered = folder / ('recovered-' + name)
                subprocess.run(['docker', 'cp', container + ':' + str(original), str(recovered)], check=True)
                if any(identity(recovered)[key] != item[key] for key in ('bytes', 'sha256')):
                    raise ValueError('Recovered DDK input differs: ' + name)
                if original.exists() and original.read_bytes() != recovered.read_bytes():
                    raise ValueError('Existing DDK input differs: ' + name)
                subprocess.run(['sudo', 'install', '-D', '-m', '0644', str(recovered), str(original)], check=True)
        finally:
            subprocess.run(['docker', 'rm', container], check=True)
        run(BASE, 'restore-release-image-' + family, ['docker', 'image', 'rm', image])
        rows.append(dict(bundle=str(folder / 'bundle'), sourceSelection=str(folder / 'module/SOURCE-SELECTION.json'),
                         strictBuild=str(folder / 'build/BUILD.json')))
    plan = BASE / 'catalog-plan.json'
    save(plan, dict(schema='maplesu-init-bridge-catalog-plan/2', components=rows))
    run(BASE, 'catalog', [sys.executable, BRIDGE / 'package_catalog.py', '--plan', plan,
                        '--output', BASE / 'catalog'])
    return BASE / 'catalog/catalog-kmi.json', plan


def raw_build(incoming):
    selection, builder = freeze()
    catalog, plan = restore_components(incoming, selection)
    original_run = subprocess.run
    docker_calls = []

    def pinned_run(command, *args, **kwargs):
        actual = list(command)
        if actual and Path(str(actual[0])).name == 'docker' and 'run' in actual:
            position = actual.index('run') + 1
            # Only the OEM compiler overlay writes its own ephemeral DDK header.
            # Standard builds keep the host output owner's UID/GID.
            actual[position:position] = (['--user', '0:0', '--cap-add', 'DAC_OVERRIDE']
                if builder.WORK_LAYOUT_VARIANT else ['--user', f'{os.getuid()}:{os.getgid()}'])
            for family, digest in IMAGES.items():
                actual = [str(value).replace('ghcr.io/ylarod/ddk-min:' + family + '-20260828',
                          'ghcr.io/ylarod/ddk-min@sha256:' + digest) for value in actual]
            docker_calls.append(dict(requested=list(map(str, command)), actual=actual))
            save(BASE / 'RAW-DOCKER-COMMANDS.json', docker_calls)
        return original_run(actual, *args, **kwargs)

    subprocess.run = pinned_run
    environment = builder.kernel_environment

    def hosted_environment(family, output):
        if family != 'android17-6.18':
            return environment(family, output)
        return (f'make -C /opt/ddk/kdir/{family} M=/output/{family} ARCH=arm64 LLVM=1',
            ['--mount', f'type=bind,source={ROOT},target=/source,readonly',
             '--mount', f'type=bind,source={output},target=/output'], family,
            f'/opt/ddk/src/{family}/include/linux/fs_struct.h', f'/opt/ddk/kdir/{family}/vmlinux')

    builder.kernel_environment = hosted_environment
    builder.KERNEL_618_OBJTREE = Path('/opt/ddk/kdir/android17-6.18')
    # This generation references the pinned DDK ELF, not retired raw-Image preparation inputs.
    builder.RAW_REFERENCE_INPUTS = []
    inputs = {str(path.relative_to(ROOT)): builder.sha(path)
              for path in builder.current_sources.build_inputs(builder)}
    output = BASE / 'raw'
    output.mkdir()
    results = []
    report = dict(inputs=inputs, inputsUnchanged=False, support={}, results=results, flags=builder.FLAGS,
                  scope='Hosted fresh raw Kbuild with actual ABI/CFI collection; kernel/device execution is separate')
    try:
        run(BASE, 'pull-support', ['docker', 'pull', 'ghcr.io/ylarod/ddk-min@sha256:' + IMAGES['android16-6.12']])
        report['support'] = builder.build_support(output)
        # Retirement bootstrap is compiled from 6.12 for every raw family.
        for family in sorted(builder.RAW_FAMILIES):
            run(BASE, 'pull-raw-' + family, ['docker', 'pull', 'ghcr.io/ylarod/ddk-min@sha256:' + IMAGES[family]])
            row = builder.build(family, output)
            results.append(row)
            save(output / 'PROGRESS.json', report)
            if row['exitCode'] or row.get('buildError') or row.get('metadataError') or \
                    not row.get('payload', {}).get('referenceAbi', {}).get('complete') or \
                    not row.get('payload', {}).get('callbackCfi', {}).get('supported'):
                print(json.dumps(dict(family=family, metadataError=row.get('metadataError'),
                    referenceMissing=row.get('payload', {}).get('referenceAbi', {}).get('missing'),
                    cfiMissing=row.get('payload', {}).get('callbackCfi', {}).get('missing')), indent=2), flush=True)
                raise RuntimeError('Raw build/ABI/CFI failed: ' + family)
            if family != 'android16-6.12':
                run(BASE, 'release-raw-image-' + family, ['docker', 'image', 'rm',
                    'ghcr.io/ylarod/ddk-min@sha256:' + IMAGES[family]])
    finally:
        report['inputsUnchanged'] = all(builder.sha(ROOT / name) == value for name, value in inputs.items())
        save(output / 'results.json', report)
    builder.MODULE_ROUTE_BINDING = builder.inspect_selected_catalog(catalog, plan, builder.RUNTIME_LAYOUT_SELECTION)
    builder.MODULE_ROUTE_INPUTS = (catalog, plan)
    from policy_payload_publish import publish_existing
    assets = BASE / 'assets/ultra-manager-claim'
    if publish_existing(vars(builder), output, assets, inputs) != 0:
        raise RuntimeError('Raw publication failed')
    # Compile the OEM workqueue consumer closure separately, preserving standard candidates.
    variant = BASE / 'raw-oem-work56'
    variant.mkdir()
    builder.MODULE_ROUTE_BINDING = builder.MODULE_ROUTE_INPUTS = None
    builder.WORK_LAYOUT_VARIANT = builder.work_layout.VARIANT
    run(BASE, 'pull-oem-support', ['docker', 'pull',
        'ghcr.io/ylarod/ddk-min@sha256:' + IMAGES['android16-6.12']])
    support = builder.build_support(variant)
    run(BASE, 'pull-oem-61', ['docker', 'pull',
        'ghcr.io/ylarod/ddk-min@sha256:' + IMAGES['android14-6.1']])
    row = builder.build('android14-6.1', variant)
    save(variant / 'results.json', dict(inputs=inputs, inputsUnchanged=all(
        builder.sha(ROOT / name) == value for name, value in inputs.items()),
        support=support, results=[row], flags=builder.FLAGS))
    if row['exitCode'] or row.get('metadataError') or row.get('buildError'):
        raise RuntimeError('OEM workqueue candidate build failed')
    builder.work_layout.publish_variant(builder, variant, assets, inputs)
    save(BASE / 'NATIVE-PUBLICATION.json', dict(passed=True, sourceSelection=identity(selection),
         manifest=identity(assets / 'manifest.json'), catalog=identity(catalog), commit=os.environ['GITHUB_SHA'],
         moduleSourceRun=os.environ['NATIVE_SOURCE_RUN']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--family', choices=IMAGES)
    parser.add_argument('--raw-from', type=Path)
    parser.add_argument('--inside', action='store_true')
    parser.add_argument('--work-variant', action='store_true')
    args = parser.parse_args()
    if args.raw_from:
        raw_build(args.raw_from.resolve())
        return
    if not args.family:
        parser.error('--family or --raw-from is required')
    if args.inside:
        module_inner(args.family, args.work_variant)
        return
    folder = BASE / args.family
    folder.mkdir(parents=True, exist_ok=False)
    record = dict(commit=os.environ.get('GITHUB_SHA'), family=args.family, status='FAILED',
                  ddkImage='ghcr.io/ylarod/ddk-min@sha256:' + IMAGES[args.family])
    try:
        selection, _ = freeze()
        record['sourceSelection'] = identity(selection)
        # Install a pure-Python parser closure, never a developer-machine dependency archive.
        import elftools
        deps = BASE / 'python-deps'
        if not deps.exists():
            deps.mkdir()
            shutil.copytree(Path(elftools.__file__).parent, deps / 'elftools',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            files = [dict(relativePath=p.relative_to(deps).as_posix(), bytes=p.stat().st_size,
                          sha256=identity(p)['sha256']) for p in sorted(deps.rglob('*')) if p.is_file()]
            save(BASE / 'PYTHON-DEPENDENCY.json', dict(schema='maplesu-python-dependency-source/1',
                 distribution='pyelftools', version=elftools.__version__, files=files))
        run(folder, 'pull', ['docker', 'pull', record['ddkImage']])
        command = ['docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}', '--network', 'none', '--cap-drop', 'ALL',
            '--mount', f'type=bind,source={ROOT},target={ROOT}',
            '-e', 'PYTHONPATH=' + str(deps), '-e', 'PYTHONDONTWRITEBYTECODE=1',
            '-e', 'SOURCE_DATE_EPOCH=1700000000', '--entrypoint', 'python3', record['ddkImage'],
            '-B', Path(__file__).resolve(), '--family', args.family, '--inside']
        if args.family == 'android14-6.1':
            (folder / 'work56').mkdir()
            variant_command = list(command)
            variant_command[variant_command.index('--user') + 1] = '0:0'
            position = variant_command.index('--cap-drop') + 2
            variant_command[position:position] = ['--cap-add', 'DAC_OVERRIDE']
            run(folder, 'work56-module-run', variant_command + ['--work-variant'])
        run(folder, 'module-run', command)
        record.update(status='COMPILED', bridge=identity(folder / 'module/maplesu_ultra_bridge.ko'),
                      bundle=identity(folder / 'bundle/manifest.json'))
    except BaseException:
        record['error'] = traceback.format_exc()
        raise
    finally:
        save(folder / 'RESULT.json', record)
        # Source, objects and receipts are kept together; no external workspace inputs.
        with tarfile.open(BASE / (args.family + '.tar.gz'), 'w:gz') as archive:
            archive.add(folder, arcname=args.family)


if __name__ == '__main__':
    main()
