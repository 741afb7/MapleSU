"""Image-derived legacy canonical binding; no native loader/publication is implied."""
from dataclasses import asdict, dataclass
import hashlib
import re
import struct


@dataclass(frozen=True)
class Binding:
    kernel_sha256: str
    logical_symbol: str
    actual_body_symbol: str
    actual_canonical_symbol: str
    body_offset: int
    canonical_offset: int
    branch_offset: int
    branch_instruction: int

    def body_import(self, kernel, logical_symbol):
        self._identity(kernel, logical_symbol)
        return self.body_offset

    def target_pointer_identity(self, kernel, logical_symbol):
        self._identity(kernel, logical_symbol)
        return self.canonical_offset

    def _identity(self, kernel, logical_symbol):
        if logical_symbol != self.logical_symbol or hashlib.sha256(kernel).hexdigest() != self.kernel_sha256:
            raise ValueError('LEGACY_IMPORT_IMAGE_OR_SYMBOL_CHANGED')

    def record(self):
        return asdict(self)


def canonical_binding(kernel, table, logical_symbol):
    if len(kernel) != table.image_size:
        raise ValueError('LEGACY_CFI_IMAGE_IDENTITY')
    if not logical_symbol or logical_symbol.endswith('.cfi_jt'):
        raise ValueError('LEGACY_CFI_BODY_NAME')
    pattern = re.compile(re.escape(logical_symbol) + r'\$[0-9a-f]{32}')
    names = {name for _, _, name in table.rows if name == logical_symbol or pattern.fullmatch(name)}
    if len(names) != 1:
        raise ValueError('LEGACY_CFI_BODY_NAME_AMBIGUOUS:' + logical_symbol)
    actual = names.pop()
    def one(name, label):
        values = set(table.all_offsets(name))
        if len(values) != 1:
            raise ValueError(label + ':' + name)
        value = values.pop()
        if value < 0 or value % 4 or value > len(kernel)-4:
            raise ValueError('LEGACY_CFI_SYMBOL_BOUNDS:' + name)
        return value
    body = one(actual, 'LEGACY_CFI_BODY_AMBIGUOUS')
    canonical_name = actual + '.cfi_jt'
    canonical = one(canonical_name, 'LEGACY_CFI_CANONICAL_AMBIGUOUS')
    branch = canonical
    instruction = struct.unpack_from('<I', kernel, branch)[0]
    if instruction in (0xd503245f, 0xd50324df):
        branch += 4
        if branch > len(kernel)-4:
            raise ValueError('LEGACY_CFI_CANONICAL_TRUNCATED')
        instruction = struct.unpack_from('<I', kernel, branch)[0]
    if instruction & 0xfc000000 != 0x14000000:
        raise ValueError('LEGACY_CFI_CANONICAL_BRANCH')
    displacement = instruction & 0x3ffffff
    if displacement & (1 << 25):
        displacement -= 1 << 26
    if branch + displacement*4 != body:
        raise ValueError('LEGACY_CFI_CANONICAL_TARGET')
    return Binding(hashlib.sha256(kernel).hexdigest(), logical_symbol, actual, canonical_name,
                   body, canonical, branch, instruction)
