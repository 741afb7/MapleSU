"""Signed-candidate input boundary units; no keystore, real SDK or device execution."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import next_acceptance_inputs as candidate


class CandidateInputs(unittest.TestCase):
    source = 'a' * 40
    workflow = 'c' * 40

    def contexts(self, folder):
        workspace = Path(folder).resolve()
        control, root = workspace / 'control', workspace / 'source'
        control.mkdir()
        root.mkdir()
        env = dict(GITHUB_REPOSITORY=candidate.REPOSITORY, GITHUB_EVENT_NAME='workflow_dispatch',
                   DEFAULT_BRANCH='main', GITHUB_REF='refs/heads/main', GITHUB_SHA=self.workflow,
                   GITHUB_WORKSPACE=str(workspace))
        return control, root, env

    def test_source_guard_requires_the_explicit_dispatch(self):
        with tempfile.TemporaryDirectory() as folder:
            control, root, env = self.contexts(folder)
            with patch.dict(os.environ, env, clear=True), patch.object(candidate, 'ROOT', control), \
                    patch.object(candidate.subprocess, 'check_output', side_effect=[self.workflow, self.source]) as git, \
                    patch.object(candidate.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as ancestor:
                self.assertEqual(candidate.guard(self.source, self.workflow, root), root)
                self.assertEqual(git.call_count, 2)
                self.assertEqual([call.kwargs['cwd'] for call in git.call_args_list], [control, root])
                ancestor.assert_called_once()
            for key, value in [('GITHUB_REPOSITORY', 'other/repo'), ('GITHUB_EVENT_NAME', 'push'),
                               ('DEFAULT_BRANCH', 'other'), ('GITHUB_REF', 'refs/heads/feature'),
                               ('GITHUB_SHA', self.source)]:
                with self.subTest(key=key), patch.dict(os.environ, dict(env, **{key: value}), clear=True), \
                        patch.object(candidate, 'ROOT', control), patch.object(candidate.subprocess, 'check_output') as git:
                    with self.assertRaises(AssertionError):
                        candidate.guard(self.source, self.workflow, root)
                    git.assert_not_called()

    def test_invalid_source_never_invokes_git(self):
        for value in ['a' * 39, 'a' * 41, 'x' * 40, 'a' * 39 + '\n']:
            with self.subTest(value=value), patch.object(candidate.subprocess, 'check_output') as git:
                with self.assertRaises(AssertionError):
                    candidate.guard(value, self.workflow, Path('.'))
                git.assert_not_called()
            with self.subTest(workflow=value), patch.object(candidate.subprocess, 'check_output') as git:
                with self.assertRaises(AssertionError):
                    candidate.guard(self.source, value, Path('.'))
                git.assert_not_called()

    def test_both_checkouts_and_main_ancestry_are_bound(self):
        with tempfile.TemporaryDirectory() as folder:
            control, root, env = self.contexts(folder)
            cases = [([self.source], 0), ([self.workflow, self.workflow], 0),
                     ([self.workflow, self.source], 1)]
            for heads, code in cases:
                with self.subTest(heads=heads, code=code), patch.dict(os.environ, env, clear=True), \
                        patch.object(candidate, 'ROOT', control), \
                        patch.object(candidate.subprocess, 'check_output', side_effect=heads), \
                        patch.object(candidate.subprocess, 'run', return_value=SimpleNamespace(returncode=code)):
                    with self.assertRaises(AssertionError):
                        candidate.guard(self.source, self.workflow, root)
            with patch.dict(os.environ, env, clear=True), patch.object(candidate, 'ROOT', control), \
                    patch.object(candidate.subprocess, 'check_output') as git:
                with self.assertRaises(AssertionError):
                    candidate.guard(self.source, self.workflow, root / 'other')
                git.assert_not_called()

    def test_artifact_member_names_are_single_safe_leaves(self):
        self.assertEqual(candidate.member_name('inputs.zip'), 'inputs.zip')
        for value in ['', '.', '..', '../inputs.zip', '/inputs.zip', 'dir/file', 'dir\\file',
                      'C:inputs.zip', 'file\n.zip', 'file\r.zip', 'file\x00.zip']:
            with self.subTest(value=value), self.assertRaises(AssertionError):
                candidate.member_name(value)

    def test_exact_size_and_digest_are_required(self):
        raw = b'identity fixture'
        row = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        candidate.checked(raw, row)
        for value in [dict(row, bytes=len(raw) + 1), dict(row, sha256='0' * 64)]:
            with self.subTest(value=value), self.assertRaises(AssertionError):
                candidate.checked(raw, value)

    def fixture(self, root):
        inputs = b'not-a-real-SDK-unit-fixture'
        accepted = dict(schema='maplesu-native-release-acceptance/1', status='ACCEPTED',
                        sourceCommit='b' * 40, runs=[dict(role='acceptance', id='123')])
        acceptance = json.dumps(accepted).encode()
        lock = dict(asset='inputs.zip', bytes=len(inputs), sha256=hashlib.sha256(inputs).hexdigest(),
                    acceptance=dict(asset='ACCEPTED.json', bytes=len(acceptance),
                                    sha256=hashlib.sha256(acceptance).hexdigest()))
        (root / '.github').mkdir()
        (root / '.github/release-inputs.json').write_text(json.dumps(lock))
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('inputs.zip', inputs)
            archive.writestr('ACCEPTED.json', acceptance)
        raw = stream.getvalue()
        run = dict(status='completed', conclusion='success', path='.github/workflows/source.yml',
                   head_sha='b' * 40)
        artifact = dict(expired=False, size_in_bytes=len(raw),
                        digest='sha256:' + hashlib.sha256(raw).hexdigest(),
                        workflow_run=dict(id=123, head_sha='b' * 40))
        return raw, run, artifact

    def test_restore_binds_artifact_to_completed_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            raw, run, artifact = self.fixture(root)
            env = root / 'github-env'
            def download(*args, **kwargs):
                kwargs['stdout'].write(raw)
            with patch.object(candidate, 'ROOT', root), patch.object(candidate, 'guard', return_value=root), \
                    patch.object(candidate, 'github', side_effect=[run, artifact]), \
                    patch.object(candidate.subprocess, 'run', side_effect=download):
                candidate.restore(self.source, self.workflow, root, '123', '456', root / 'output', env)
            result = json.loads((root / 'output/INPUTS-RESTORED.json').read_text())
            self.assertFalse(result['published'])
            self.assertEqual(result['acceptanceSource'], run['head_sha'])
            self.assertEqual(result['workflowSource'], self.workflow)
            self.assertIn('MAPLESU_RELEASE_ACCEPTANCE=', env.read_text())

    def test_wrong_run_or_artifact_rejected_before_download(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            _, run, artifact = self.fixture(root)
            cases = [(dict(run, conclusion='failure'), artifact),
                     (run, dict(artifact, expired=True)),
                     (run, dict(artifact, workflow_run=dict(id=999, head_sha='b' * 40))),
                     (run, dict(artifact, workflow_run=dict(id=123, head_sha='c' * 40)))]
            for index, (observed_run, observed_artifact) in enumerate(cases):
                with self.subTest(index=index), patch.object(candidate, 'ROOT', root), \
                        patch.object(candidate, 'guard', return_value=root), \
                        patch.object(candidate, 'github', side_effect=[observed_run, observed_artifact]), \
                        patch.object(candidate.subprocess, 'run') as download:
                    with self.assertRaises(AssertionError):
                        candidate.restore(self.source, self.workflow, root, '123', '456', root / f'output-{index}', root / 'env')
                    download.assert_not_called()
                    self.assertFalse((root / f'output-{index}').exists())

    def test_modified_artifact_rejected_without_environment_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            raw, run, artifact = self.fixture(root)
            def download(*args, **kwargs):
                kwargs['stdout'].write(raw[:-1] + bytes([raw[-1] ^ 1]))
            with patch.object(candidate, 'ROOT', root), patch.object(candidate, 'guard', return_value=root), \
                    patch.object(candidate, 'github', side_effect=[run, artifact]), \
                    patch.object(candidate.subprocess, 'run', side_effect=download):
                with self.assertRaises(AssertionError):
                    candidate.restore(self.source, self.workflow, root, '123', '456', root / 'output', root / 'env')
            self.assertFalse((root / 'env').exists())

    def test_acceptance_identity_uses_candidate_not_workflow_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            identity, env = root / 'identity.json', root / 'github-env'
            with patch.object(candidate, 'guard', return_value=root), \
                    patch.object(candidate.subprocess, 'check_output',
                                 side_effect=['false', '270', 'candidate subject', 'candidate body']):
                result = candidate.prepare(self.source, self.workflow, root, identity, env)
            self.assertEqual(result['commit']['sha'], self.source)
            self.assertEqual(result['workflowSource'], self.workflow)
            self.assertEqual(result['versionCode'], 100270)
            self.assertTrue(result['versionName'].endswith('-' + self.source[:8]))
            self.assertEqual(result['channel'], 'acceptance')
            self.assertFalse(result['published'])
            self.assertNotIn('releaseTag', result)
            self.assertIn('ORG_GRADLE_PROJECT_maplesuManagerVersionName=', env.read_text())
            self.assertIn('ORG_GRADLE_PROJECT_maplesuManagerVersionCode=100270', env.read_text())
            self.assertEqual(json.loads(identity.read_text()), result)

    def test_acceptance_identity_requires_full_history_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            identity, env = root / 'identity.json', root / 'github-env'
            with patch.object(candidate, 'guard', return_value=root), \
                    patch.object(candidate.subprocess, 'check_output', return_value='true'):
                with self.assertRaises(AssertionError):
                    candidate.prepare(self.source, self.workflow, root, identity, env)
            self.assertFalse(identity.exists())
            self.assertFalse(env.exists())


if __name__ == '__main__':
    unittest.main()
