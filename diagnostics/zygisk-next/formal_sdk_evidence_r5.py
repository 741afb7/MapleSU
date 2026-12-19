"""Freeze every actual input and original output for same-path disposable replay."""
from pathlib import Path
from sdk_corpus import capture

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.build/zygisk-next-sdk-r5'
if OUT.is_dir():
    capture(ROOT, OUT, ROOT / '.inputs/zygisk-next-sdk-r5')
