"""Archive the original completed/failed SDK output without broad runner uploads."""
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.build/zygisk-next-sdk-r3'
if OUT.is_dir():
    members = []
    evidence = OUT / 'SDK-BUILD-CLOSURE.zip'
    with zipfile.ZipFile(evidence, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as packed:
        for prefix in ('build', 'sdk', 'toolchain-check', 'delivery-tests'):
            for path in sorted((OUT / prefix).rglob('*')):
                if path.is_file():
                    assert not path.is_symlink() and path.resolve().is_relative_to(OUT)
                    name = path.relative_to(ROOT).as_posix()
                    raw = path.read_bytes()
                    packed.writestr(name, raw)
                    members.append(dict(path=name, size=len(raw), sha256=hashlib.sha256(raw).hexdigest()))
    with evidence.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    (OUT / 'EVIDENCE.json').write_text(json.dumps(dict(members=members,
        archive=dict(path=evidence.relative_to(ROOT).as_posix(), bytes=evidence.stat().st_size,
                     sha256=digest),
        originalOutputBytesUnchanged=True, uploadScope='explicit generation output only'), indent=2) + '\n')
