"""Small packaging negatives; no SDK/Next execution or hardware claims."""
import copy
from pathlib import Path
import tempfile
import unittest
import zipfile

from package_sdk_inputs import compile_lineage, read_members, rebase_stage


class PackagingContract(unittest.TestCase):
    def test_one_prefix_only(self):
        old, new = '.build/sdk', '.build/sdk/work/sdk'
        value = dict(path=old + '/helper/autorun_bootstrap', sibling=old + '-other/init',
            nested=[old, 'prefix/' + old + '/init', '/absolute/' + old + '/init'])
        actual = rebase_stage(value, old, new)
        self.assertEqual(actual['path'], new + '/helper/autorun_bootstrap')
        self.assertEqual(actual['sibling'], value['sibling'])
        self.assertEqual(actual['nested'], [new, *value['nested'][1:]])
        self.assertEqual(value['path'], old + '/helper/autorun_bootstrap')

    def test_original_compiler_dependencies_required(self):
        item = dict(path='runtime/input.h', size=7, sha256='a' * 64, roles=['header'])
        manifest = dict(sourceBuild=dict(inputs=[item], buildReport=dict(path='report', size=8, sha256='b' * 64)),
            archive=dict(path='archive', size=9, sha256='c' * 64), sdkBuildId='build',
            helper=dict(sha256='d' * 64), environmentPolicyBoot=dict(backend=dict(sha256='e' * 64)))
        unit = dict(source=item['path'], dependencies=[item['path']], precompile_complete=True, precompile_errors=[])
        build = dict(provenance=dict(schema='maplesu-sdk-source-provenance/2', closure_complete=True,
            incomplete_reasons=[], translation_units=[unit]))
        proof = compile_lineage(manifest, b'producer', build)
        self.assertEqual(proof['translationUnits'], 1)
        self.assertEqual(proof['compileDependencies'], [{key: item[key] for key in ('path', 'size', 'sha256')}])
        mutations = [lambda saved: saved['provenance'].update(closure_complete=False),
            lambda saved: saved['provenance']['translation_units'][0].update(precompile_complete=False),
            lambda saved: saved['provenance']['translation_units'][0].update(dependencies=['missing.h']),
            lambda saved: saved['provenance']['translation_units'][0].update(dependencies=[dict(item, size=8)])]
        for mutate in mutations:
            saved = copy.deepcopy(build)
            mutate(saved)
            with self.assertRaises((AssertionError, KeyError)):
                compile_lineage(manifest, b'producer', saved)

    def test_zip_paths_and_identity(self):
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            valid = directory / 'valid.zip'
            with zipfile.ZipFile(valid, 'x') as packed:
                packed.writestr('sdk/helper/autorun_bootstrap', b'original')
            self.assertEqual(read_members(valid), {'sdk/helper/autorun_bootstrap': b'original'})
            for index, name in enumerate(('../init', '/init', 'C:/init', 'sdk\\init', 'sdk/')):
                with self.subTest(name=name):
                    invalid = directory / f'bad{index}.zip'
                    with zipfile.ZipFile(invalid, 'x') as packed:
                        # ZipInfo normally rewrites Windows separators even at
                        # creation. Preserve the actual malformed member bytes.
                        item = zipfile.ZipInfo('fixture')
                        item.filename = item.orig_filename = name
                        packed.writestr(item, b'original')
                    with self.assertRaises(AssertionError):
                        read_members(invalid)
            linked = directory / 'linked.zip'
            with zipfile.ZipFile(linked, 'x') as packed:
                item = zipfile.ZipInfo('sdk/init')
                item.external_attr = (0o120777 << 16)
                packed.writestr(item, 'elsewhere')
            with self.assertRaises(AssertionError):
                read_members(linked)


if __name__ == '__main__':
    unittest.main()
