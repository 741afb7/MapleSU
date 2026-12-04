"""Bind a raw legacy owner's 32-byte runtime shape to its actual retained ELF."""
import io
import re
import struct
from elftools.elf.elffile import ELFFile

SHAPE = ".msu.raw.owner.shape"
MAGIC = 0x4f57524d

def require(ok, error):
    if not ok:
        raise ValueError(error)

def inspect(data, kernel, carrier):
    elf = ELFFile(io.BytesIO(data))
    require(elf.elfclass == 64 and elf.little_endian and
            elf['e_machine'] == 'EM_AARCH64' and elf['e_type'] == 'ET_DYN', 'RAW_SHAPE_ELF')
    begin = carrier.index('val sections = raw.filter')
    end = carrier.index('}.map { item ->', begin)
    exclusions = set(re.findall(r'"([^"\n]+)"', carrier[begin:end]))
    require('.eh_frame' in exclusions and '.msu.task_profile.layout' in exclusions,
            'RAW_SHAPE_CARRIER_RETENTION')
    retained = [s for s in elf.iter_sections() if s['sh_flags'] & 2 and s['sh_size'] and
                s['sh_type'] in ('SHT_PROGBITS', 'SHT_NOBITS') and s.name not in exclusions]
    retained.sort(key=lambda s: s['sh_addr'])
    require(0 < len(retained) <= 32, 'RAW_SHAPE_RETAINED_COUNT')
    for index, section in enumerate(retained):
        require(0 <= section['sh_addr'] < 1048576 and
                0 < section['sh_size'] <= 1048576 - section['sh_addr'] and
                section['sh_flags'] & 5 != 5, 'RAW_SHAPE_RETAINED_RANGE')
        if index:
            previous = retained[index - 1]
            require(previous['sh_addr'] + previous['sh_size'] <= section['sh_addr'],
                    'RAW_SHAPE_RETAINED_OVERLAP')
    shape_rows = [s for s in retained if s.name == SHAPE]
    require(len(shape_rows) == 1, 'RAW_SHAPE_SECTION_MISSING_OR_AMBIGUOUS')
    shape = shape_rows[0]
    require(shape['sh_type'] == 'SHT_PROGBITS' and shape['sh_size'] == 32 and
            shape['sh_flags'] == 2 and shape['sh_addr'] % 4 == 0, 'RAW_SHAPE_SECTION_LAYOUT')
    loads = [p for p in elf.iter_segments() if p['p_type'] == 'PT_LOAD']
    rx = [p for p in loads if p['p_flags'] & 5 == 5]
    require(len(rx) == 1 and rx[0]['p_flags'] == 5, 'RAW_SHAPE_UNIQUE_RX')
    rx = rx[0]
    text_start, text_bytes = rx['p_vaddr'], rx['p_memsz']
    require(text_start % 4 == 0 and text_bytes > 0 and text_bytes % 4 == 0,
            'RAW_SHAPE_RX_RANGE')
    for section in retained:
        if section['sh_flags'] & 4:
            require(text_start <= section['sh_addr'] and
                    section['sh_addr'] + section['sh_size'] <= text_start + text_bytes,
                    'RAW_SHAPE_EXEC_OUTSIDE_RX')
    table = elf.get_section_by_name('.symtab')
    owners = table.get_symbol_by_name('msu_legacy_raw_module') if table else []
    require(len(owners or []) == 1, 'RAW_SHAPE_OWNER_SYMBOL')
    owner = owners[0]
    require(owner['st_info']['type'] == 'STT_OBJECT' and owner['st_size'] > 0 and
            isinstance(owner['st_shndx'], int), 'RAW_SHAPE_OWNER_OBJECT')
    owner_section = elf.get_section(owner['st_shndx'])
    require(owner_section in retained and owner_section['sh_flags'] & 7 == 3 and
            owner['st_value'] >= owner_section['sh_addr'] and
            owner['st_value'] + owner['st_size'] <= owner_section['sh_addr'] + owner_section['sh_size'],
            'RAW_SHAPE_OWNER_RW_NX')
    require(any(p['p_flags'] == 6 and p['p_vaddr'] <= owner['st_value'] and
                owner['st_value'] + owner['st_size'] <= p['p_vaddr'] + p['p_memsz'] for p in loads),
            'RAW_SHAPE_OWNER_RW_LOAD')
    require(kernel[56:60] == b'ARM\x64', 'RAW_SHAPE_IMAGE_HEADER')
    shift = {1: 12, 2: 14, 3: 16}.get((struct.unpack_from('<I', kernel, 24)[0] >> 1) & 3)
    require(shift is not None, 'RAW_SHAPE_IMAGE_PAGE')
    memory_end = retained[-1]['sh_addr'] + retained[-1]['sh_size']
    payload_memory = (memory_end + 15) & -16
    mapping = (payload_memory + (1 << shift) - 1) & -(1 << shift)
    kernel_memory = struct.unpack_from('<Q', kernel, 16)[0]
    require(len(kernel) <= kernel_memory < 2 ** 32 and text_start + text_bytes <= mapping,
            'RAW_SHAPE_MAPPING_RANGE')
    # The native raw-owner contract bounds instruction facts with the complete
    # uncompressed file length. ARM64 image_size includes additional memory.
    words = [MAGIC, 1, 32, len(kernel), mapping, text_start, text_bytes, 0]
    return dict(shapeFileOffset=shape['sh_offset'], words=words, pageShift=shift,
                kernelFileBytes=len(kernel), kernelImageMemoryBytes=kernel_memory,
                payloadMemoryBytes=payload_memory, retainedSectionCount=len(retained),
                carrierExcludedSections=sorted(exclusions),
                text=dict(offset=text_start, bytes=text_bytes, source='unique actual RX PT_LOAD'),
                owner=dict(offset=owner['st_value'], bytes=owner['st_size'], section=owner_section.name),
                retainedSections=[dict(name=s.name, offset=s['sh_addr'], bytes=s['sh_size'],
                                       flags=s['sh_flags']) for s in retained])


def materialize(data, kernel, carrier):
    facts = inspect(data, kernel, carrier)
    at = facts["shapeFileOffset"]
    initial = struct.unpack_from("<8I", data, at)
    require(initial[:3] == (MAGIC, 1, 32) and initial[3] in (0, facts["words"][3]) and
            initial[4:] == (0, 0, 0, 0), "RAW_SHAPE_INITIAL_WORDS")
    result = bytearray(data)
    struct.pack_into("<8I", result, at, *facts["words"])
    require(result[:at] == data[:at] and result[at + 32:] == data[at + 32:],
            "RAW_SHAPE_ONLY_DECLARED_FIELD_PATCH")
    require(inspect(bytes(result), kernel, carrier) == facts, "RAW_SHAPE_POSTCHECK")
    return bytes(result), facts
