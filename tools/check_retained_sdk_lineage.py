"""Classify inherited SDK inputs against their original digest-bound compile lineage."""
import hashlib
import json
from pathlib import Path


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def input_key(row):
    return row.get('pathSha256') or sha(row['path'].encode())


def verify(raw_manifest, lineage, root):
    sdk = json.loads(raw_manifest)
    if (lineage.get('schema') != 'maplesu-retained-sdk-compile-lineage/1' or
            lineage['baselineManifestSha256'] != sha(raw_manifest) or
            lineage['baselineReport'] != sdk['sourceBuild']['buildReport'] or
            lineage['archive'] != sdk['archive'] or not lineage['sourceReportClosureComplete'] or
            lineage['helper'] != sdk['helper']['sha256'] or
            lineage['backend'] != sdk['environmentPolicyBoot']['backend']['sha256']):
        raise ValueError('Inherited compile lineage differs from the pinned SDK')
    compiled = {input_key(row): row for row in lineage['compileDependencies']}
    if len(compiled) != lineage['compileDependencyCount'] or not compiled:
        raise ValueError('Inherited compile dependency proof is incomplete')
    original = {input_key(row): row for row in sdk['sourceBuild']['inputs']}
    if len(original) != len(sdk['sourceBuild']['inputs']):
        raise ValueError('Duplicate inherited input')
    for key, row in compiled.items():
        bound = original.get(key)
        if bound is None or any(row[field] != bound[field] for field in ('size', 'sha256')):
            raise ValueError('Inherited compilation input is not bound to the original manifest')
    changed, states = [], []
    root = Path(root).resolve()
    for key, row in original.items():
        external = ':' in row['path']
        path = (root / row['path']).resolve()
        if not external and (not path.is_relative_to(root) or path.is_symlink()):
            raise ValueError('Inherited input path differs')
        present = not external and path.is_file()
        if present:
            if sha(path.read_bytes()) != row['sha256'] or path.stat().st_size != row['size']:
                if key in compiled or row['roles'] != ['selected_source']:
                    raise ValueError('Inherited SDK compilation input changed: ' + row['path'])
                changed.append(row['path'])
                state = 'REGISTERED_ONLY_CHANGED'
            else:
                state = 'CURRENT_BYTES_MATCH'
        elif key in compiled:
            state = 'INHERITED_COMPILE_PROOF'
        else:
            state = 'INHERITED_REGISTERED_INPUT'
        states.append(dict(inputKey=key, state=state, actualCompileDependency=key in compiled,
                           originalSha256=row['sha256']))
    return changed, states
