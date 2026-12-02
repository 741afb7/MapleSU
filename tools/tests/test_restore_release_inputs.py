import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

MODULE = Path(__file__).resolve().parents[1] / 'restore_release_inputs.py'
spec = importlib.util.spec_from_file_location('restore_release_inputs', MODULE)
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)


class ReleaseInputsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.target = self.root / 'sdk' / 'payload'

    def bundle(self, *, payload=b'keyless-sdk', digest=None, member='files/payload', extra=False):
        row = dict(path=str(self.target), member=member, bytes=len(payload),
                   sha256=digest or hashlib.sha256(payload).hexdigest())
        metadata = dict(schema='maplesu-release-inputs/1', repositoryRoot=str(self.root),
                        sdkDirectory=str(self.root / 'sdk'), componentPlan=str(self.root / 'plan.json'),
                        normalPayloadDirectory=str(self.root / 'normal'), files=[row])
        archive = self.root / 'inputs.zip'
        with zipfile.ZipFile(archive, 'w') as output:
            output.writestr('inputs.json', json.dumps(metadata))
            output.writestr(member, payload)
            if extra:
                output.writestr('unexpected', b'extra')
        lock = dict(bytes=archive.stat().st_size, sha256=restore.file_sha256(archive))
        return archive, lock

    def test_restores_exact_bytes_and_reuses_identical_files(self):
        archive, lock = self.bundle()
        restore.restore(archive, lock, self.root)
        self.assertEqual(self.target.read_bytes(), b'keyless-sdk')
        restore.restore(archive, lock, self.root)

    @unittest.skipUnless(os.name == 'nt', 'Windows receipt paths')
    def test_binds_original_source_root_to_current_checkout(self):
        checkout = self.root / 'checkout'
        checkout.mkdir()
        original = self.root / 'original'
        try:
            restore.bind_repository(original, checkout)
            self.assertEqual(original.resolve(), checkout)
        finally:
            if original.is_dir():
                original.rmdir()

    def test_rejects_existing_different_source_root(self):
        other = self.root / 'other-checkout'
        other.mkdir()
        with self.assertRaises(ValueError):
            restore.bind_repository(other, self.root)

    def test_rejects_wrong_archive_before_writing(self):
        archive, lock = self.bundle()
        lock['sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            restore.restore(archive, lock, self.root)
        self.assertFalse(self.target.exists())

    def test_rejects_wrong_member_bytes_before_writing(self):
        archive, lock = self.bundle(digest='0' * 64)
        with self.assertRaises(ValueError):
            restore.restore(archive, lock, self.root)
        self.assertFalse(self.target.exists())

    def test_preserves_different_checkout_source(self):
        archive, lock = self.bundle()
        self.target.parent.mkdir()
        self.target.write_bytes(b'new-source')
        with self.assertRaises(ValueError):
            restore.restore(archive, lock, self.root)
        self.assertEqual(self.target.read_bytes(), b'new-source')

    def test_rejects_unlisted_member(self):
        archive, lock = self.bundle(extra=True)
        with self.assertRaises(ValueError):
            restore.restore(archive, lock, self.root)
        self.assertFalse(self.target.exists())

    def test_rejects_archive_traversal(self):
        archive, lock = self.bundle(member='../payload')
        with self.assertRaises(ValueError):
            restore.restore(archive, lock, self.root)
        self.assertFalse(self.target.exists())


if __name__ == '__main__':
    unittest.main()
