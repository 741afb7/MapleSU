"""Bind modern raw claims and legacy native modules to the actual packaged catalog."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / 'runtime/ultra/boot/init-bridge'
RAW_FAMILIES = {'android14-6.1', 'android15-6.6', 'android16-6.12', 'android17-6.18'}
LEGACY_FAMILIES = {'android12-5.10': '5.10', 'android13-5.15': '5.15'}
COMMON_SOURCES = ('manager_management.c', 'manager_resident_host.c', 'manager_owner_watch.c',
                  'manager_uid_gateway.c', 'manager_uid_snapshot.c', 'manager_ksu_compat.c')
COMMON_PATHS = {'runtime/ultra/identity/kernel/' + name for name in COMMON_SOURCES} | {
    'runtime/ultra/identity/kernel/manager_ksu_compat.h',
    *('runtime/ultra/boot/init-bridge/' + name for name in ('boot_events.c', 'boot_events.h', 'preinit.h'))}
REQUIRED_COMPONENTS = ('targetBoot', 'bridge', 'handoff', 'config', 'moduleSymvers',
                       'targetContract', 'bundleSources', 'sessionAbi', 'taskProfileAbi')


def require(value, code):
    if not value:
        raise ValueError('CLAIM_ROUTE_' + code)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode('ascii')


def api(name):
    spec = importlib.util.spec_from_file_location('claim_route_' + name, BRIDGE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def relative(path):
    require(isinstance(path, str) and re.fullmatch(r'[A-Za-z0-9._/-]{1,240}', path) and
            all(x not in ('', '.', '..') for x in path.split('/')), 'PATH')
    return path


def verify_native_module(module, contract, components):
    package = api('package')
    sys.path.insert(0, str(ROOT / 'tools/specgen'))
    from specgen.bootimg import _inspect, decode as decode_kernel
    from specgen.kallsyms import decode as decode_symbols
    if 'targetBoot' in components:
        boot = components['targetBoot']
        layout = _inspect(boot)
        require(layout['kernelSize'] > 0, 'TARGET_BOOT_KERNEL')
        image = decode_kernel(boot[layout['kernelOffset']:layout['kernelOffset'] + layout['kernelSize']])
        require(digest(image) == contract['inputs']['kernelImage']['sha256'], 'TARGET_KERNEL')
        require(api('legacy_cfi_contract').target_facts(image, decode_symbols(image)) == contract['legacyCfi'], 'TARGET_CFI')
    else:
        facts = json.loads(components['referenceFacts'])
        require(facts.get('schema') == 'maplesu-init-bridge-reference-facts/1' and
                facts.get('legacyCfi') is True and
                facts.get('referenceKernelSha256') == contract['inputs']['kernelImage']['sha256'], 'SOURCE_CFI_FACTS')
    config = dict(line.split('=', 1) for line in components['config'].decode().splitlines()
                  if line.startswith('CONFIG_') and '=' in line)
    # Reuse normal MODULE/package qualification. This adds no raw BTF requirement.
    package.inspect_module(module, contract['kernelRelease'], config, components['moduleSymvers'], contract)
    session = json.loads(components['sessionAbi'])
    require(session.get('cfiPolicy', {}).get('mode') == 'legacy-lto-cfi', 'SESSION_CFI')
    package.verify_session_module(module, session)
    api('legacy_cfi_contract').verify_module(module, contract['legacyCfi'], session['callbacks'])
    api('task_profile_abi').verify_module(module, json.loads(components['taskProfileAbi']))


def catalog_routes(read, raw_sources=None, verify_module=verify_native_module):
    catalog_bytes = read('catalog.json')
    catalog = json.loads(catalog_bytes)
    require(catalog.get('schema') == 'maplesu-init-bridge-catalog/1', 'CATALOG_SCHEMA')
    generation = catalog.get('sourceGenerationSha256')
    require(isinstance(generation, str) and re.fullmatch('[0-9a-f]{64}', generation), 'GENERATION')
    rows = catalog.get('variants')
    require(isinstance(rows, list) and 1 <= len(rows) <= 64, 'CATALOG_VARIANTS')
    require(len({r['manifestSha256'] for r in rows}) == len(rows) and
            catalog.get('defaultManifestSha256') in {r['manifestSha256'] for r in rows}, 'CATALOG_MEMBERS')
    families = {}
    for row in rows:
        prefix = row['prefix']
        require(prefix == ('' if row['manifestSha256'] == catalog['defaultManifestSha256'] else
                'variants/' + row['manifestSha256'] + '/'), 'PREFIX')
        require(row['proof'] == 'catalog-proofs/' + row['manifestSha256'] + '.json', 'PROOF_PATH')
        manifest_bytes = read(prefix + 'manifest.json')
        require(digest(manifest_bytes) == row['manifestSha256'], 'MANIFEST_IDENTITY')
        manifest = json.loads(manifest_bytes)
        proof_bytes = read(relative(row['proof']))
        require(digest(proof_bytes) == row['proofSha256'], 'PROOF_IDENTITY')
        proof = json.loads(proof_bytes)
        require(proof.get('schema') == 'maplesu-init-bridge-variant/1' and
                proof.get('sourceGenerationSha256') == row.get('sourceGenerationSha256') == generation and
                digest(encoded(proof['generationInputs'])) == generation, 'SOURCE_GENERATION')
        for key in ('manifestSha256', 'targetBootSha256', 'kernelSha256'):
            require(proof.get(key) == row.get(key), 'PROOF_BINDING:' + key)
        compact = manifest.get('schemaVersion') == 3
        required = (tuple(field for field in REQUIRED_COMPONENTS if field != 'targetBoot') + ('referenceFacts',)) if compact else REQUIRED_COMPONENTS
        require(manifest.get('schemaVersion') in (1, 3) and all(field in manifest for field in required),
                'MODULE_COMPONENTS')
        if compact:
            require(manifest.get('kind') == 'target-template' and not ({'targetBoot', 'btf', 'btfSha256'} & manifest.keys()), 'COMPACT_SCHEMA')
        components = {field: read(prefix + relative(manifest[field])) for field in required}
        for field, body in components.items():
            require(digest(body) == manifest.get(field + 'Sha256'), 'COMPONENT_IDENTITY:' + field)
        require(proof['generationInputs'].get('handoffSha256') == digest(components['handoff']), 'HANDOFF_GENERATION')
        require(manifest['targetBootSha256'] == row['targetBootSha256'] and
                manifest['kernelSha256'] == row['kernelSha256'], 'TARGET_IDENTITY')
        contract = json.loads(components['targetContract'])
        require(contract.get('schema') == 'maplesu-init-bridge-kmi-target/1', 'TARGET_CONTRACT')
        if compact:
            facts = json.loads(components['referenceFacts'])
            require(manifest.get('sourceGenerationSha256') == generation and
                    proof.get('targetInputs', {}).get('referenceFacts') == manifest['referenceFactsSha256'], 'COMPACT_GENERATION')
            api('reference_facts').verify(facts, manifest, contract, components)
        inputs = contract.get('inputs', {})
        for field, key in (('targetBoot', 'targetBoot'), ('config', 'targetConfig')):
            require(inputs.get(key, {}).get('sha256') == manifest[field + 'Sha256'], 'CONTRACT_TARGET:' + key)
        require(inputs.get('kernelImage', {}).get('sha256') == manifest['kernelSha256'], 'CONTRACT_KERNEL')
        release = contract.get('kernelRelease', '')
        family = next((f for f, series in LEGACY_FAMILIES.items() if re.match(re.escape(series) + r'(?:\.|-|$)', release)), None)
        if family is None:
            continue
        require(family not in families and contract.get('cfiMode') == 'legacy-lto-cfi' and
                isinstance(contract.get('legacyCfi'), dict), 'MODULE_CFI_OR_FAMILY')
        require(proof['bundledModule'] == {'bytes': len(components['bridge']), 'sha256': digest(components['bridge'])},
                'MODULE_IDENTITY')
        common = proof['generationInputs'].get('moduleSources', {})
        required = COMMON_PATHS
        require(required <= common.keys(), 'COMMON_SOURCE_CLOSURE')
        if raw_sources is not None:
            require(required <= raw_sources.keys() and all(common[key] == raw_sources[key] for key in
                    common.keys() & raw_sources.keys()), 'COMMON_SOURCE_GENERATION')
        verify_module(components['bridge'], contract, components)
        families[family] = {key: row[key] for key in ('manifestSha256', 'prefix', 'targetBootSha256',
                            'kernelSha256', 'sourceGenerationSha256', 'proof', 'proofSha256')}
    require(families.keys() == LEGACY_FAMILIES.keys(), 'MODULE_FAMILY_CLOSURE')
    return dict(schema='maplesu-claim-module-routes/1', catalog={'bytes': len(catalog_bytes), 'sha256': digest(catalog_bytes)},
                sourceGenerationSha256=generation, families=families)


def component_routes(read, raw_sources=None):
    catalog_bytes = read('catalog-kmi.json')
    catalog = json.loads(catalog_bytes)
    require(catalog.get('schema') == 'maplesu-init-bridge-catalog/2', 'COMPONENT_CATALOG_SCHEMA')
    generation = catalog.get('sourceGenerationSha256')
    require(isinstance(generation, str) and re.fullmatch('[0-9a-f]{64}', generation), 'GENERATION')
    rows = catalog.get('components')
    require(isinstance(rows, list) and 1 <= len(rows) <= 64, 'COMPONENT_CATALOG_ROWS')
    seen, families = set(), {}
    package = api('package')
    for row in rows:
        key = (row['kmi'], row['architecture'], row['pageSize'], row['cfiMode'])
        require(key not in seen and row['architecture'] == 'arm64' and
                row['pageSize'] in (4096, 16384, 65536), 'COMPONENT_IDENTITY')
        seen.add(key)
        prefix = row['prefix']
        require(re.fullmatch('[0-9a-f]{64}', row['manifestSha256']) and
                prefix == 'components/' + row['manifestSha256'] + '/', 'PREFIX')
        body = read(prefix + 'manifest.json')
        require(digest(body) == row['manifestSha256'], 'MANIFEST_IDENTITY')
        manifest = json.loads(body)
        require(manifest.get('schemaVersion') == 2 and manifest.get('kind') == 'kmi-component' and
                manifest.get('credentialMode') == 'keyless' and
                manifest.get('runtimeFactsAbi') == 'maplesu-runtime-facts/1' and
                all(manifest.get(field) == row[field] for field in
                    ('kmi', 'architecture', 'pageSize', 'cfiMode')) and
                manifest.get('sourceGenerationSha256') == generation, 'COMPONENT_MANIFEST')
        components = {field: read(prefix + relative(manifest[field])) for field in
                      ('bridge', 'handoff', 'bundleSources')}
        require(all(digest(body) == manifest.get(field + 'Sha256') for field, body in components.items()),
                'COMPONENT_BYTES')
        sources = json.loads(components['bundleSources'])
        inputs = sources.get('generationInputs', {})
        require(sources.get('schemaVersion') == 2 and sources.get('kind') == 'kmi-component' and
                sources.get('sourceGenerationSha256') == generation and digest(encoded(inputs)) == generation and
                inputs.get('handoffSha256') == digest(components['handoff']), 'SOURCE_GENERATION')
        common = inputs.get('moduleSources', {})
        require(COMMON_PATHS <= common.keys(), 'COMMON_SOURCE_CLOSURE')
        if raw_sources is not None:
            require(COMMON_PATHS <= raw_sources.keys() and all(common[key] == raw_sources[key]
                    for key in common.keys() & raw_sources.keys()), 'COMMON_SOURCE_GENERATION')
        proof_bytes = read(prefix + 'COMPONENT-PROOF.json')
        proof = json.loads(proof_bytes)
        module = {'bytes': len(components['bridge']), 'sha256': digest(components['bridge'])}
        require(proof == dict(schema='maplesu-init-bridge-component/1',
                manifestSha256=row['manifestSha256'], sourceGenerationSha256=generation,
                kmi=row['kmi'], architecture=row['architecture'], pageSize=row['pageSize'],
                cfiMode=row['cfiMode'], sourceSelection={key: sources['sourceSelection'][key] for key in ('bytes', 'sha256')},
                strictBuild={key: sources['strictBuild'][key] for key in ('bytes', 'sha256')}, bundledModule=module,
                artifactQualified=False, deviceQualified=False), 'COMPONENT_PROOF')
        page = {4096: '4K', 16384: '16K', 65536: '64K'}[row['pageSize']]
        actual = package.inspect_component_module(components['bridge'], manifest['kernelRelease'],
            {'CONFIG_ARM64': 'y', 'CONFIG_MODULES': 'y', 'CONFIG_ARM64_' + page + '_PAGES': 'y'}, row['cfiMode'])
        require(actual['cfiMode'] == row['cfiMode'] and
                actual['metadataDisplacement'] == manifest['metadataDisplacement'], 'COMPONENT_MODULE')
        family = row['kmi']
        if family in LEGACY_FAMILIES:
            require(family not in families and row['cfiMode'] == 'legacy-lto-cfi', 'MODULE_CFI_OR_FAMILY')
            families[family] = dict(row, proofSha256=digest(proof_bytes))
    require(families.keys() == LEGACY_FAMILIES.keys(), 'MODULE_FAMILY_CLOSURE')
    return dict(schema='maplesu-claim-module-routes/2',
                catalog={'bytes': len(catalog_bytes), 'sha256': digest(catalog_bytes)},
                sourceGenerationSha256=generation, families=families)


def verify_manifest_routes(manifest, read, verify_module=verify_native_module):
    payloads = manifest.get('payloads')
    require(isinstance(payloads, dict), 'PAYLOADS')
    if 'moduleRoutes' not in manifest:
        require(set(payloads) >= RAW_FAMILIES | LEGACY_FAMILIES.keys(), 'FAMILY_CLOSURE')
        return
    require(set(payloads) == RAW_FAMILIES, 'RAW_FAMILY_CLOSURE')
    actual = (component_routes(read) if manifest['moduleRoutes'].get('schema') == 'maplesu-claim-module-routes/2'
              else catalog_routes(read, verify_module=verify_module))
    require(manifest['moduleRoutes'] == actual, 'CATALOG_BINDING')
    return actual


def inspect_selected_catalog(catalog_path, plan_path, source_selection):
    catalog_path, plan_path = Path(catalog_path).resolve(), Path(plan_path).resolve()
    catalog = json.loads(catalog_path.read_bytes())
    plan = json.loads(plan_path.read_bytes())
    raw_sources = {row['logicalPath']: {k: row['after'][k] for k in ('bytes', 'sha256')}
                   for row in source_selection['files']}
    if plan.get('schema') == 'maplesu-init-bridge-catalog-plan/2':
        components = [api('package_catalog').inspect_component(row, plan_path.parent) for row in plan['components']]
        entries = []
        for item in components:
            proof = item['proof']
            entry = {field: proof[field] for field in ('kmi', 'architecture', 'pageSize', 'cfiMode', 'manifestSha256')}
            entry['prefix'] = 'components/' + proof['manifestSha256'] + '/'
            entries.append(entry)
            require(json.loads((catalog_path.parent / entry['prefix'] / 'COMPONENT-PROOF.json').read_bytes()) == proof,
                    'STRICT_PROOF')
            for name, expected in item['files'].items():
                body = (catalog_path.parent / entry['prefix'] / relative(name)).read_bytes()
                require(len(body) == expected['bytes'] and digest(body) == expected['sha256'], 'STRICT_COMPONENT')
        require(components and len({item['generation'] for item in components}) == 1 and catalog == dict(
            schema='maplesu-init-bridge-catalog/2', sourceGenerationSha256=components[0]['generation'],
            components=sorted(entries, key=lambda row: (row['kmi'], row['pageSize'], row['cfiMode']))), 'STRICT_COMPONENTS')
        return component_routes(lambda name: (catalog_path.parent / relative(name)).read_bytes(), raw_sources)
    require(plan.get('schema') == 'maplesu-init-bridge-catalog-plan/1', 'PLAN_SCHEMA')
    variants = [api('package_catalog').inspect_variant(row, plan_path.parent) for row in plan['variants']]
    require({v['proof']['manifestSha256'] for v in variants} == {v['manifestSha256'] for v in catalog['variants']}, 'STRICT_VARIANTS')
    for item in variants:
        row, = [r for r in catalog['variants'] if r['manifestSha256'] == item['proof']['manifestSha256']]
        require(json.loads((catalog_path.parent / relative(row['proof'])).read_bytes()) == item['proof'], 'STRICT_PROOF')
        for name, expected in item['files'].items():
            body = (catalog_path.parent / (row['prefix'] + name)).read_bytes()
            require(len(body) == expected['bytes'] and digest(body) == expected['sha256'], 'STRICT_COMPONENT')
    return catalog_routes(lambda name: (catalog_path.parent / relative(name)).read_bytes(), raw_sources)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claim-manifest', type=Path, required=True)
    parser.add_argument('--catalog', type=Path, required=True)
    args = parser.parse_args()
    verify_manifest_routes(json.loads(args.claim_manifest.read_bytes()),
                           lambda name: (args.catalog.parent / relative(name)).read_bytes())

if __name__ == '__main__': main()
