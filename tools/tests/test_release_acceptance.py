import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('acceptance', ROOT/'tools/check_release_acceptance.py')
gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)

class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.root=Path(self.directory.name);self.archive=self.root/'inputs.zip';self.receipt=self.root/'accepted.json'
        paths=['runtime/ultra/identity/kernel/'+name for name in ('manager_su_gate.c','manager_su_runtime_factory.c','manager_management.c')]
        self.inputs={}
        for name in paths:
            p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(name.encode());self.inputs[name]=gate.digest(p.read_bytes())
        native=json.dumps(dict(inputs=self.inputs)).encode()
        with zipfile.ZipFile(self.archive,'w') as z:z.writestr('assets/ultra-manager-claim/manifest.json',native)
        self.lock=dict(asset=self.archive.name,bytes=self.archive.stat().st_size,sha256=gate.digest(self.archive.read_bytes()))
        self.value=dict(schema=gate.SCHEMA,status='ACCEPTED',inputArchive=dict(self.lock),sourceCommit='a'*40,
            coverage=dict(finalBootFlow=True,exactRecovery=True,stockAndPatchedQemuInit=True,finalBridgeLoaded=True,factoryCleanup=True),
            codeInputs=self.inputs,nativeManifestSha256=gate.digest(native),
            runs=[dict(role=role,id=str(i+1),commit='a'*40) for i,role in enumerate(('acceptance','native-modules','native-raw-oem'))])
        self.write()
    def write(self):
        self.receipt.write_text(json.dumps(self.value),encoding='utf-8');self.lock['acceptance']=dict(bytes=self.receipt.stat().st_size,sha256=gate.digest(self.receipt.read_bytes()))
    def lookup(self,_):return dict(status='completed',conclusion='success',head_sha='a'*40,path='.github/workflows/source.yml')
    def verify(self,lookup=None):return gate.verify(self.archive,self.receipt,self.lock,self.root,lookup or self.lookup)
    def test_accepted_exact_archive(self):self.assertTrue(self.verify()['passed'])
    def test_packaged_is_not_accepted(self):
        self.value['status']='PACKAGED';self.write()
        with self.assertRaisesRegex(ValueError,'ACCEPTANCE_STATUS'):self.verify()
    def test_failed_or_unfinished_run(self):
        for status,conclusion in [('completed','failure'),('in_progress',None),('completed','cancelled')]:
            with self.subTest(status=status,conclusion=conclusion):
                with self.assertRaisesRegex(ValueError,'RUN_NOT_SUCCESSFUL'):self.verify(lambda _:dict(status=status,conclusion=conclusion,head_sha='a'*40,path='.github/workflows/source.yml'))
    def test_changed_source_stops_release(self):
        next(iter(self.root.rglob('manager_su_gate.c'))).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):self.verify()
    def test_missing_source_stops_release(self):
        next(iter(self.root.rglob('manager_management.c'))).unlink()
        with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):self.verify()
    def test_changed_archive_stops_release(self):
        self.archive.write_bytes(self.archive.read_bytes()+b'tampered')
        with self.assertRaisesRegex(ValueError,'ARCHIVE_IDENTITY'):self.verify()
    def test_changed_acceptance_stops_release(self):
        self.receipt.write_bytes(self.receipt.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'RECEIPT_IDENTITY'):self.verify()
    def test_missing_native_source_binding(self):
        self.value['codeInputs'].pop(next(iter(self.inputs)));self.write()
        with self.assertRaisesRegex(ValueError,'SOURCE_CLOSURE'):self.verify()
    def test_missing_runtime_coverage(self):
        self.value['coverage']['factoryCleanup']=False;self.write()
        with self.assertRaisesRegex(ValueError,'REQUIRED_COVERAGE'):self.verify()
    def test_wrong_commit_stops_release(self):
        with self.assertRaisesRegex(ValueError,'RUN_NOT_SUCCESSFUL'):self.verify(lambda _:dict(status='completed',conclusion='success',head_sha='b'*40,path='.github/workflows/source.yml'))

if __name__=='__main__':unittest.main()

class RetainedLineageTest(unittest.TestCase):
    def setUp(self):
        spec=importlib.util.spec_from_file_location('lineage',ROOT/'tools/check_retained_sdk_lineage.py')
        self.api=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.api)
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup);self.root=Path(self.directory.name)
        self.row=dict(path='source.cpp',size=3,sha256=self.api.sha(b'abc'),roles=['source','header'])
        self.sdk=dict(sourceBuild=dict(buildReport=dict(sha256='f'*64),inputs=[self.row]),archive=dict(sha256='a'*64),helper=dict(sha256='b'*64),environmentPolicyBoot=dict(backend=dict(sha256='c'*64)))
        self.raw=json.dumps(self.sdk).encode()
        self.proof=dict(schema='maplesu-retained-sdk-compile-lineage/1',baselineManifestSha256=self.api.sha(self.raw),baselineReport=self.sdk['sourceBuild']['buildReport'],archive=self.sdk['archive'],sourceReportClosureComplete=True,helper='b'*64,backend='c'*64,compileDependencyCount=1,compileDependencies=[{k:self.row[k] for k in ('path','size','sha256')}])
    def test_missing_compiled_input_is_explicit_inherited_proof(self):
        changed,states=self.api.verify(self.raw,self.proof,self.root)
        self.assertFalse(changed);self.assertEqual(states[0]['state'],'INHERITED_COMPILE_PROOF')
    def test_changed_actual_dependency_is_rejected(self):
        (self.root/'source.cpp').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'compilation input changed'):self.api.verify(self.raw,self.proof,self.root)
    def test_missing_compile_proof_is_rejected(self):
        self.proof['compileDependencies']=[]
        with self.assertRaisesRegex(ValueError,'proof is incomplete'):self.api.verify(self.raw,self.proof,self.root)
    def test_unbound_compile_proof_is_rejected(self):
        self.proof['compileDependencies'][0]['sha256']='d'*64
        with self.assertRaisesRegex(ValueError,'not bound'):self.api.verify(self.raw,self.proof,self.root)
    def test_changed_baseline_report_is_rejected(self):
        self.proof['baselineReport']=dict(sha256='e'*64)
        with self.assertRaisesRegex(ValueError,'lineage differs'):self.api.verify(self.raw,self.proof,self.root)
    def test_current_unchanged_is_distinct_from_inherited(self):
        (self.root/'source.cpp').write_bytes(b'abc')
        _,states=self.api.verify(self.raw,self.proof,self.root)
        self.assertEqual(states[0]['state'],'CURRENT_BYTES_MATCH')
