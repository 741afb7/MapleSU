"""Named by-value BTF graphs for the separately compiled 6.1 OEM bridge."""
import struct
from policy_btf_abi import Btf

SELECTOR_TYPES = ('work_struct', 'delayed_work', 'user_namespace', 'srcu_struct')


class NamedBtf(Btf):
    def signature(self, index, depth=0, pointer=False):
        if depth >= 32:
            raise ValueError('BTF signature cycle')
        resolved = self.resolve(index) if index else 0
        if not resolved or self.types[resolved][1] not in (4, 5):
            return super().signature(index, depth, pointer)
        name, kind, count, size, _, at = self.types[resolved]
        result = ('s' if kind == 4 else 'u') + self.name(name)
        if pointer and name:
            return result
        result += f':{size}{{'
        for ordinal in range(count):
            member = self.name(self.u32(at + ordinal * 12))
            child, offset = self.u32(at + ordinal * 12 + 4), self.u32(at + ordinal * 12 + 8)
            result += f'{len(member.encode("utf-8"))}:{member}@{offset}={self.signature(child, depth + 1)};'
            if len(result.encode('utf-8')) > 65536:
                raise ValueError('BTF signature size')
        return result + '}'


def type_graphs(data, required=SELECTOR_TYPES):
    btf = NamedBtf(data)
    result = {}
    for name in required:
        signatures = {btf.signature(index) for index, row in enumerate(btf.types)
                      if row and row[1] == 4 and btf.name(row[0]) == name}
        if len(signatures) != 1:
            raise ValueError('Missing or ambiguous bridge by-value graph: ' + name)
        result[name] = signatures.pop()
    return result


def graph_contract(graphs):
    if set(graphs) != set(SELECTOR_TYPES) or not graphs['work_struct'].startswith('swork_struct:56{'):
        raise ValueError('OEM bridge graph selector')
    result = bytearray(b'MSUWGR01' + struct.pack('<I', len(SELECTOR_TYPES)))
    for name in SELECTOR_TYPES:
        label, value = name.encode('ascii'), graphs[name].encode('utf-8')
        if not 0 < len(value) <= 65536 or b'\0' in value:
            raise ValueError('OEM bridge graph extent')
        result.extend(struct.pack('<II', len(label), len(value)) + label + value)
    if len(result) > 256 * 1024:
        raise ValueError('OEM bridge graph contract size')
    return bytes(result)


def variant_section(module, graphs):
    if (len(module) < 64 or module[:7] != b'\x7fELF\x02\x01\x01' or
            struct.unpack_from('<HH', module, 16) != (1, 183)):
        raise ValueError('OEM bridge module ELF')
    contract = graph_contract(graphs)
    return struct.pack('<8sIIQQ', b'MSUBWV01', 32, len(contract), len(module), 0) + contract + module
