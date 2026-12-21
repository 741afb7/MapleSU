"""Package freshly compiled native assets with an unchanged pinned userspace SDK."""
import argparse
import hashlib
import json
import lzma
from pathlib import Path, PurePosixPath
import zipfile

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / '.build/ultra-native-cloud'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def checked(raw, row):
    if len(raw) != row.get('bytes', row.get('size')) or sha(raw) != row['sha256']:
        raise ValueError('Component identity differs')
    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    if not args.revision.isdigit():
        raise ValueError('Invalid input revision')
    lock = load(ROOT / '.github/release-inputs.json')
    checked(args.base.read_bytes(), lock)
    publication = load(BASE / 'NATIVE-PUBLICATION.json')
    if publication.get('passed') is not True:
        raise ValueError('Native publication did not complete')
    manifest_path = BASE / 'assets/ultra-manager-claim/manifest.json'
    checked(manifest_path.read_bytes(), publication['manifest'])
    manifest = load(manifest_path)
    for name, digest in manifest['inputs'].items():
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT) or sha(path.read_bytes()) != digest:
            raise ValueError('Published source changed: ' + name)
    raw_families = {'android14-6.1', 'android15-6.6', 'android16-6.12', 'android17-6.18'}
    if set(manifest['payloads']) != raw_families:
        raise ValueError('Raw family set differs')
    assets = {}
    for directory, prefix in ((BASE / 'catalog', 'ultra-init-bridge'),
                               (BASE / 'assets/ultra-manager-claim', 'ultra-manager-claim')):
        for path in sorted(directory.rglob('*')):
            if path.is_file():
                if path.is_symlink() or not path.resolve().is_relative_to(directory.resolve()):
                    raise ValueError('Invalid asset path')
                assets['assets/' + prefix + '/' + path.relative_to(directory).as_posix()] = path.read_bytes()
    import sys
    sys.path.insert(0, str(ROOT / 'runtime/ultra/boot/init-bridge'))
    import native_work_layout
    component_catalog = json.loads(assets['assets/ultra-init-bridge/catalog-kmi.json'])
    work_variants = []
    for component in component_catalog['components']:
        prefix = 'assets/ultra-init-bridge/' + component['prefix']
        declaration = json.loads(assets[prefix + 'manifest.json'])
        module = assets[prefix + declaration['bridge']]
        sources = json.loads(assets[prefix + declaration['bundleSources']])
        embedded = native_work_layout.inspect_embedded(module)
        proof = sources.get('workLayoutVariant')
        if (embedded is not None) != (proof is not None):
            raise ValueError('Embedded OEM bridge proof differs')
        if embedded is not None:
            inner = native_work_layout.verify_embedded(module, proof)
            if component['kmi'] != 'android14-6.1':
                raise ValueError('Embedded OEM bridge family differs')
            work_variants.append(dict(kmi=component['kmi'], sha256=sha(inner), bytes=len(inner),
                outerSha256=sha(module), proofSha256=sha(json.dumps(proof, sort_keys=True).encode())))
    if len(work_variants) != 1:
        raise ValueError('Exactly one compiled OEM bridge is required')
    def descriptor(family, item):
        checked(assets['assets/ultra-manager-claim/' + family + '/claim.so'], item)
        compressed = b''.join(checked(assets['assets/ultra-manager-claim/' + row['path']], row)
                              for row in item['chunks'])
        checked(compressed, dict(bytes=item['xzBytes'], sha256=item['xzSha256']))
        decoded = lzma.decompress(compressed)
        checked(decoded, dict(bytes=item['decodedBytes'], sha256=item['decodedSha256']))
        metadata = json.loads(decoded)
        if not metadata['referenceAbi']['complete'] or not metadata['callbackCfi']['supported']:
            raise ValueError('Final ABI/CFI closure differs')
        if metadata['sha256'] != item['sha256']:
            raise ValueError('Metadata payload differs')
        return dict(family=family, sha256=item['sha256'], abiComplete=True, cfiSupported=True)
    descriptors = []
    for family, item in manifest['payloads'].items():
        descriptors.append(descriptor(family, item))
        for variant in item.get('layoutVariants', []):
            descriptors.append(descriptor(variant['assetFamily'], variant['payload']))
    if len(descriptors) != 5:
        raise ValueError('OEM candidate missing')
    with zipfile.ZipFile(args.base) as previous:
        if len(previous.namelist()) != len(set(previous.namelist())) or previous.testzip():
            raise ValueError('Invalid pinned archive')
        products = {name: previous.read(name) for name in previous.namelist()
                    if name.startswith(('sdk/', 'normal/')) and not name.endswith('/')}
        sdk = json.loads(products['sdk/SDK-RELEASE.json'])
        sdk_archive = products['sdk/lib/arm64-v8a/libkernel_module_kit_static.a']
        checked(sdk_archive, sdk['archive'])
        sys.path.insert(0, str(ROOT / 'tools'))
        from check_retained_sdk_lineage import verify as verify_lineage
        lineage_path = ROOT / '.github/retained-sdk-lineage.json'
        changed_selected_only, inherited_input_states = verify_lineage(
            products['sdk/SDK-RELEASE.json'], load(lineage_path), ROOT)
        products.update(assets)
    out = ROOT / '.build/native-input-package'
    out.mkdir(parents=True, exist_ok=False)
    archive = out / ('MapleSU-5.2.1-manager-inputs-r' + args.revision + '.zip')
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as target:
        for name, raw in sorted(products.items()):
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or ':' in name or '\\' in name:
                raise ValueError('Invalid package member')
            info = zipfile.ZipInfo(name, (2026, 12, 18, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(info, raw)
    with zipfile.ZipFile(archive) as packed:
        if packed.testzip() or len(packed.namelist()) != len(products):
            raise ValueError('Packaged archive differs')
        for name, raw in products.items():
            if packed.read(name) != raw:
                raise ValueError('Packaged bytes differ: ' + name)
    new_lock = dict(schema=lock['schema'], tag='manager-inputs-5.2.1-r' + args.revision,
                    asset=archive.name, bytes=archive.stat().st_size, sha256=sha(archive.read_bytes()))
    receipt = dict(status='PACKAGED', deliverableAccepted=False, originalLock=lock, newLock=new_lock,
                   freshNativePublication=publication, descriptors=descriptors,
                   nativeWorkLayoutVariants=work_variants,
                   inheritedSdkBuildId=sdk['sdkBuildId'], inheritedSdkArchive=sdk['archive'],
                   sdkHelperBackendUnchanged=True, sdkRecompiled=False,
                   changedSelectionOnlyInputs=changed_selected_only,
                   inheritedCompileLineage=dict(path='.github/retained-sdk-lineage.json',
                       bytes=lineage_path.stat().st_size, sha256=sha(lineage_path.read_bytes())),
                   inheritedInputStates=inherited_input_states,
                   inheritedMembers=len(products)-len(assets), freshNativeAssets=len(assets))
    for name, value in (('release-inputs.json', new_lock), ('PACKAGE.json', receipt)):
        (out / name).write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()
