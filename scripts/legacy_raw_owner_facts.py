"""Recognize one real ARM64 legacy-CFI owner/shadow instruction profile.

This is an image-facts consumer, not a runtime owner implementation. Every
offset is derived from input instructions and checked against an independent
consumer. Unsupported code retains an error; no source-header layout is used.
"""
import hashlib
import re
import struct
from dataclasses import dataclass

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN


class OwnerFactsError(ValueError):
    pass


def require(condition, label):
    if not condition:
        raise OwnerFactsError("LEGACY_OWNER_FACTS:" + label)


@dataclass
class Function:
    name: str
    start: int
    end: int
    rows: list


def analyze_owner(image, symbols):
    """Derive owner/shadow facts using the input IMG's decoded symbol table."""
    require(symbols.image_size == len(image), "IMAGE_SIZE")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)

    def unique(name):
        hits = set(symbols.all_offsets(name))
        require(len(hits) == 1, "SYMBOL:" + name)
        return hits.pop()

    def function(prefix):
        names = {name for _, kind, name in symbols.rows
                 if kind == "TEXT" and
                 (name == prefix or re.fullmatch(re.escape(prefix) + r"\.llvm\.\d+", name))}
        require(len(names) == 1, "FUNCTION:" + prefix)
        name = names.pop()
        start = unique(name)
        end = symbols.next_offset(start)
        require(end is not None and 0 <= start < end <= len(image) and
                start % 4 == end % 4 == 0 and end - start <= 32768,
                "FUNCTION_BOUNDS:" + prefix)
        rows = list(decoder.disasm(image[start:end], start))
        require(len(rows) * 4 == end - start, "FUNCTION_DECODE:" + prefix)
        return Function(name, start, end, rows)

    def sequence(fun, patterns, label):
        hits = []
        for index in range(len(fun.rows) - len(patterns) + 1):
            block = fun.rows[index:index + len(patterns)]
            found = [re.fullmatch(pattern, ins.mnemonic + " " + ins.op_str)
                     for pattern, ins in zip(patterns, block)]
            if all(found):
                hits.append((block, found))
        require(len(hits) == 1, label)
        return hits[0]

    def immediate(match, key):
        return int(match.group(key), 0)

    def address_pair(first, second, register, load=False, load_register=None):
        first_match = re.fullmatch(r"adrp " + register + r", #(?P<page>0x[0-9a-f]+)",
                                  first.mnemonic + " " + first.op_str)
        tail = (r"ldr " + (load_register or register) + r", \[" + register + r", #(?P<disp>0x[0-9a-f]+)\]"
                if load else r"add " + register + r", " + register + r", #(?P<disp>0x[0-9a-f]+|0)")
        second_match = re.fullmatch(tail, second.mnemonic + " " + second.op_str)
        require(first_match and second_match, "GLOBAL_ADDRESS_PAIR")
        return immediate(first_match, "page") + immediate(second_match, "disp")

    def direct_target(ins):
        match = re.fullmatch(r"bl #(?P<target>0x[0-9a-f]+)", ins.mnemonic + " " + ins.op_str)
        require(match is not None, "DIRECT_CALL")
        return immediate(match, "target")

    def actual_call(ins, name):
        body = unique(name)
        target = direct_target(ins)
        if target == body:
            return True
        entries = set(symbols.all_offsets(name + ".cfi_jt"))
        if len(entries) != 1 or target not in entries:
            return False
        at = target
        word = int.from_bytes(image[at:at+4], "little")
        if word in (0xd503245f, 0xd50324df):
            at += 4
            word = int.from_bytes(image[at:at+4], "little")
        if word & 0xfc000000 != 0x14000000:
            return False
        displacement = word & 0x3ffffff
        if displacement & (1 << 25):
            displacement -= 1 << 26
        return at + displacement * 4 == body

    proofs = []

    def proof(label, instructions):
        proofs.append({"label": label, "instructions": [
            {"offset": row.address, "bytes": row.bytes.hex(),
             "mnemonic": row.mnemonic, "operands": row.op_str}
            for row in instructions]})

    add = function("add_module_to_shadow")
    remove = function("remove_module_from_shadow")
    slow = function("__cfi_slowpath")
    update = function("update_shadow")
    module = function("__module_address")

    block, found = sequence(add, [
        r"ldr x9, \[x1, #(?P<checker>0x[0-9a-f]+)\]",
        r"ldr x11, \[x0, #(?P<minpage>0x[0-9a-f]+)\]",
        r"lsr x8, x9, #(?P<shift>0x[0-9a-f]+)",
        r"subs x8, x8, x11", r"b.lo #0x[0-9a-f]+",
        r"lsr x10, x8, #(?P<indexshift>0x[0-9a-f]+|[0-9]+)",
        r"cmp x10, #(?P<indexlimit>0x[0-9a-f]+)",
        r"csinv w8, w8, wzr, ls",
        r"tst x9, #(?P<mask>0x[0-9a-f]+)",
        r"b.ne #0x[0-9a-f]+", r"tbnz w8, #0x1f, #0x[0-9a-f]+",
        r"add x9, x1, #(?P<core>0x[0-9a-f]+)",
        r"ldr x10, \[x1, #(?P<base>0x[0-9a-f]+)\]",
        r"ldr w12, \[x9, #(?P<text>0x[0-9a-f]+)\]",
        r"and x9, x10, #(?P<roundmask>0x[0-9a-f]+)",
        r"add x10, x10, x12", r"and x10, x10, #0x[0-9a-f]+",
    ], "ADD_OWNER_PROFILE")
    checker = immediate(found[0], "checker")
    minpage = immediate(found[1], "minpage")
    page_shift = immediate(found[2], "shift")
    range_shift = immediate(found[5], "indexshift")
    range_limit = immediate(found[6], "indexlimit")
    core = immediate(found[11], "core")
    text_relative = immediate(found[13], "text")
    require(core == immediate(found[12], "base"), "CORE_BASE_ORIGIN")
    require(page_shift == 12 and immediate(found[8], "mask") == (1 << page_shift) - 1 and
            immediate(found[14], "roundmask") == ((1 << 64) - (1 << page_shift)) and
            block[14].op_str.split(", ")[-1] == block[16].op_str.split(", ")[-1],
            "PAGE_GEOMETRY")
    proof("add_owner_checker_core_text_and_page_bounds", block)

    block, found = sequence(remove, [
        r"add x8, x1, #(?P<core>0x[0-9a-f]+)",
        r"ldr x9, \[x1, #(?P<base>0x[0-9a-f]+)\]",
        r"ldr w10, \[x8, #(?P<text>0x[0-9a-f]+)\]",
    ], "REMOVE_OWNER_PROFILE")
    require(core == immediate(found[0], "core") == immediate(found[1], "base") and
            text_relative == immediate(found[2], "text"), "ADD_REMOVE_LAYOUT_CONFLICT")
    proof("remove_uses_same_owner_text_range", block)

    block, found = sequence(slow, [
        r"bl #(?P<lookup>0x[0-9a-f]+)", r"cbz x0, #0x[0-9a-f]+",
        r"ldr x24, \[x0, #(?P<checker>0x[0-9a-f]+)\]", r"b #0x[0-9a-f]+",
    ], "FALLBACK_OWNER_PROFILE")
    require(immediate(found[0], "lookup") == module.start and
            immediate(found[2], "checker") == checker, "FALLBACK_OWNER_CONFLICT")
    proof("shadow_miss_falls_back_to_real_module_address_checker", block)
    block, _ = sequence(slow, [r"mov x20, x2", r"mov x19, x1", r"mov x21, x0"],
                        "SLOWPATH_ARGUMENT_ORIGIN")
    proof("slowpath_saves_real_type_target_diag", block)
    block, _ = sequence(slow, [r"mov x0, x21", r"mov x1, x19", r"mov x2, x20", r"blr x24"],
                        "SLOWPATH_CHECKER_CALL")
    proof("same_type_target_diag_reach_actual_checker", block)
    block, found = sequence(slow, [
        r"ldr x9, \[x8, #(?P<minpage>0x[0-9a-f]+)\]",
        r"lsr x10, x19, #(?P<shift>0x[0-9a-f]+)", r"subs x10, x10, x9",
        r"b.lo #0x[0-9a-f]+",
    ], "SLOWPATH_MIN_PAGE")
    require(immediate(found[0], "minpage") == minpage and
            immediate(found[1], "shift") == page_shift, "SHADOW_MIN_PAGE_CONFLICT")
    proof("slowpath_min_page_and_target_origin", block)

    # Cross-check shadow capacity against add/remove/slowpath bounds and actual
    # allocation/initialization; the derived count is not a saved IMG offset.
    def bounds(fun, label, source, result):
        rows, matches = sequence(fun, [
            r"lsr " + result + ", " + source + r", #(?P<shift>0x[0-9a-f]+|[0-9]+)",
            r"cmp " + result + r", #(?P<limit>0x[0-9a-f]+)", r"b.hi #0x[0-9a-f]+",
        ], label)
        require(immediate(matches[0], "shift") == range_shift and
                immediate(matches[1], "limit") == range_limit, "SHADOW_RANGE_CONFLICT")
        proof(label, rows)
    bounds(add, "add_page_index_bound", "x11", "x12")
    bounds(remove, "remove_page_index_bound", "x12", "x13")
    # slowpath includes a second w-register bounds check; only the x form is
    # recognized here, independently of either untrusted source/config.
    block, found = sequence(slow, [
        r"lsr x11, x10, #(?P<shift>0x[0-9a-f]+|[0-9]+)",
        r"cmp x11, #(?P<limit>0x[0-9a-f]+)", r"mov x24, xzr", r"b.hi #0x[0-9a-f]+",
    ], "SLOWPATH_SHADOW_BOUND")
    require(immediate(found[0], "shift") == range_shift and
            immediate(found[1], "limit") == range_limit, "SHADOW_RANGE_CONFLICT")
    proof("slowpath_page_index_bound", block)
    block, found = sequence(slow, [
        r"add x8, x8, x10, lsl #1", r"ldrh w8, \[x8, #(?P<entries>0x[0-9a-f]+)\]",
        r"mov w10, #0xffff", r"cmp x8, x10", r"b.eq #0x[0-9a-f]+",
        r"add x8, x9, x8", r"lsl x24, x8, #(?P<shift>0x[0-9a-f]+)",
    ], "SHADOW_ENTRY_PROFILE")
    entries = immediate(found[1], "entries")
    require(immediate(found[6], "shift") == page_shift, "SHADOW_CHECKER_PAGE_SHIFT")
    proof("shadow_u16_index_reconstructs_page_aligned_checker", block)
    block, found = sequence(update, [
        r"add x23, x19, #(?P<entries>0x[0-9a-f]+)", r"mov w1, #0xff",
        r"mov w2, #(?P<bytes>0x[0-9a-f]+)", r"mov x0, x23", r"bl #0x[0-9a-f]+",
    ], "SHADOW_INITIALIZATION")
    storage_bytes = immediate(found[2], "bytes")
    require(immediate(found[0], "entries") == entries and
            storage_bytes == ((range_limit + 1) << range_shift) * 2,
            "SHADOW_CAPACITY_CONFLICT")
    require(actual_call(block[4], "memset"), "SHADOW_INITIALIZATION_CALLEE")
    proof("actual_shadow_initialization_capacity", block)
    block, found = sequence(update, [
        r"mov w1, #(?P<order>0x[0-9a-f]+|[0-9]+)", r"mov x21, x3",
        r"mov x20, x2", r"bl #0x[0-9a-f]+",
        r"lsr x8, x23, #(?P<minshift>0x[0-9a-f]+)",
        r"lsr x9, x20, #(?P<maxshift>0x[0-9a-f]+)",
        r"mov x19, x0", r"stp x23, x20, \[x0\]",
        r"stp x8, x9, \[x0, #(?P<minpage>0x[0-9a-f]+)\]",
    ], "SHADOW_ALLOCATION_ORDER")
    order = immediate(found[0], "order")
    require(order <= 8 and (1 << (order + page_shift)) == entries + storage_bytes,
            "SHADOW_ALLOCATION_CAPACITY")
    require(actual_call(block[3], "__get_free_pages") and
            immediate(found[4], "minshift") == immediate(found[5], "maxshift") == page_shift and
            immediate(found[8], "minpage") == minpage,
            "SHADOW_ALLOCATION_CALLEE_OR_RESULT")
    proof("allocation_order_matches_shadow_storage", block)

    # Recognize both local release-store/unlock/RCU windows. Reachability,
    # dominance and complete publish/drain/withdraw control flow are separate.
    shadow = unique("cfi_shadow")
    shadow_mutex = unique("shadow_update_lock")
    mutex_lock = {unique("mutex_lock")}
    if symbols.all_offsets("mutex_lock.cfi_jt"):
        mutex_lock.add(unique("mutex_lock.cfi_jt"))
    mutex_unlock = {unique("mutex_unlock")}
    if symbols.all_offsets("mutex_unlock.cfi_jt"):
        mutex_unlock.add(unique("mutex_unlock.cfi_jt"))
    rcu = {unique("synchronize_rcu")}
    if symbols.all_offsets("synchronize_rcu.cfi_jt"):
        rcu.add(unique("synchronize_rcu.cfi_jt"))
    block, _ = sequence(update, [r"adrp x0, #0x[0-9a-f]+",
                               r"add x0, x0, #0x[0-9a-f]+", r"bl #0x[0-9a-f]+",
                               r"adrp x8, #0x[0-9a-f]+",
                               r"ldr x20, \[x8, #0x[0-9a-f]+\]"], "SHADOW_LOCK_AND_PREVIOUS")
    require(address_pair(block[0], block[1], "x0") == shadow_mutex and
            direct_target(block[2]) in mutex_lock and
            address_pair(block[3], block[4], "x8", load=True, load_register="x20") == shadow,
            "SHADOW_LOCK_IDENTITY")
    proof("actual_shadow_mutex_before_previous_snapshot", block)
    publications = []
    for index, ins in enumerate(update.rows):
        if ins.mnemonic != "stlr":
            continue
        require(ins.op_str == "x19, [x8]" and index >= 2 and index + 4 < len(update.rows),
                "SHADOW_RELEASE_STORE")
        block = update.rows[index-2:index+5]
        require(address_pair(block[0], block[1], "x8") == shadow and
                address_pair(block[3], block[4], "x0") == shadow_mutex and
                direct_target(block[5]) in mutex_unlock and direct_target(block[6]) in rcu,
                "PUBLICATION_UNLOCK_RCU_ORDER")
        proof("shadow_release_store_unlock_rcu", block)
        publications.append(ins.address)
    require(len(publications) == 2, "SHADOW_PUBLICATION_PATHS")

    # The module-address fallback independently reads the same core bounds and
    # real init bounds. This is not a complete layout for all module readers.
    block, found = sequence(module, [
        r"ldr x9, \[x8, #(?P<initbase>0x[0-9a-f]+)\]", r"cmp x9, x0",
        r"b.hi #0x[0-9a-f]+", r"ldr w10, \[x8, #(?P<initsize>0x[0-9a-f]+)\]",
        r"add x9, x9, x10", r"cmp x9, x0", r"b.hi #0x[0-9a-f]+",
        r"ldr x9, \[x8, #(?P<corebase>0x[0-9a-f]+)\]", r"cmp x9, x0",
        r"b.hi #0x[0-9a-f]+", r"ldr w10, \[x8, #(?P<coresize>0x[0-9a-f]+)\]",
        r"add x9, x9, x10", r"cmp x9, x0", r"b.ls #0x[0-9a-f]+",
    ], "MODULE_ADDRESS_RANGES")
    require(immediate(found[7], "corebase") == core, "MODULE_CORE_BASE_CONFLICT")
    init_base = immediate(found[0], "initbase")
    init_size = immediate(found[3], "initsize")
    core_size = immediate(found[10], "coresize")
    require(init_size-init_base == core_size-core == 8 and text_relative >= 12,
            "MODULE_LAYOUT_WIDTHS")
    proof("module_address_independent_core_and_init_bounds", block)

    functions = [add, remove, slow, update, module]
    return {
        "schema": "maplesu-legacy-owner-image-facts/1",
        "kernelSha256": hashlib.sha256(image).hexdigest(),
        "profile": "arm64-legacy-shadow-release-rcu",
        "ownerFields": {"checker": {"offset": checker, "bytes": 8},
                        "coreBase": {"offset": core, "bytes": 8},
                        "coreSize": {"offset": core_size, "bytes": 4},
                        "coreTextSize": {"offset": core+text_relative, "bytes": 4},
                        "initBase": {"offset": init_base, "bytes": 8},
                        "initSize": {"offset": init_size, "bytes": 4}},
        "shadow": {"globalImageOffset": shadow, "pageShift": page_shift,
                   "minimumPageOffset": minpage, "entriesOffset": entries,
                   "entryBytes": 2, "entryCount": storage_bytes // 2,
                   "invalidEntry": 65535, "allocationOrder": order,
                   "publicationOffsets": publications},
        "fallback": {"function": module.name, "requiresPersistentDiscoverableOwner": True,
                     "shadowAloneCoversLifetime": False},
        "functions": [{"name": f.name, "offset": f.start, "bytes": f.end-f.start,
                       "sha256": hashlib.sha256(image[f.start:f.end]).hexdigest()}
                      for f in functions],
        "proofs": proofs,
        "completeModuleLayout": False, "ownerLifecycleImplemented": False,
        "publicationSegmentsVerified": True, "controlFlowAndDrainQualified": False,
        "runtimeOwnerQualified": False, "deviceQualified": False,
    }


class FactsError(ValueError):
    pass

def analyze_discoverability(image,table):
    md=Cs(CS_ARCH_ARM64,CS_MODE_LITTLE_ENDIAN)
    proofs=[]
    def one(name):
        rows=set(table.all_offsets(name))
        if len(rows)!=1:
            raise FactsError('OWNER_TREE_UNIQUE:'+name)
        return rows.pop()
    def require(label,at,patterns):
        rows=list(md.disasm(image[at:at+len(patterns)*4],at))
        found=[re.fullmatch(pattern,row.mnemonic+' '+row.op_str) for pattern,row in zip(patterns,rows)]
        if len(rows)!=len(patterns) or not all(found):
            raise FactsError('OWNER_TREE_INSTRUCTIONS:'+label)
        proofs.append(dict(label=label,instructions=[dict(offset=i.address,bytes=i.bytes.hex(),mnemonic=i.mnemonic,operands=i.op_str) for i in rows]))
        return found
    lookup,insert,remove,load,free=[one(n) for n in ('__module_address','__mod_tree_insert','mod_tree_remove','load_module','free_module')]
    rows=require('address_bounds',lookup,[r'adrp x8, #(?P<page>0x[0-9a-f]+)',r'add x8, x8, #(?P<disp>0x[0-9a-f]+)',
        r'ldr x9, \[x8\]',r'cmp x9, x0',r'b.hi #0x[0-9a-f]+',r'ldr x8, \[x8, #8\]',r'cmp x8, x0',r'b.lo #0x[0-9a-f]+'])
    bounds=int(rows[0]['page'],0)+int(rows[1]['disp'],0)
    rows=require('tree_global_and_stride',lookup+0x20,[r'adrp x8, #(?P<page>0x[0-9a-f]+)',r'add x8, x8, #(?P<disp>0x[0-9a-f]+)',
        r'adrp x9, #0x[0-9a-f]+',r'mov w10, #(?P<stride>0x[0-9a-f]+)'])
    tree=int(rows[0]['page'],0)+int(rows[1]['disp'],0)
    stride=int(rows[3]['stride'],0)
    require('latched_roots',lookup+0x48,[r'ldr w11, \[x8\]',r'and x12, x11, #1',r'add x13, x8, x12, lsl #3',r'ldr x14, \[x13, #8\]'])
    require('node_range_read',lookup+0x70,[r'madd x13, x12, x10, x14',r'ldur x15, \[x13, #-0x20\]',r'cmp x15, x0',r'b.hi #0x[0-9a-f]+',r'ldur w16, \[x13, #-0x18\]'])
    require('owner_from_node',lookup+0xa0,[r'cbz x13, #0x[0-9a-f]+',r'ldur x8, \[x13, #-8\]',r'cbz x8, #0x[0-9a-f]+'])
    init=require('owner_init_range',lookup+0xac,[r'ldr x9, \[x8, #(?P<base>0x[0-9a-f]+)\]',r'cmp x9, x0',r'b.hi #0x[0-9a-f]+',r'ldr w10, \[x8, #(?P<size>0x[0-9a-f]+)\]'])
    core=require('owner_core_range',lookup+0xc8,[r'ldr x9, \[x8, #(?P<base>0x[0-9a-f]+)\]',r'cmp x9, x0',r'b.hi #0x[0-9a-f]+',r'ldr w10, \[x8, #(?P<size>0x[0-9a-f]+)\]'])
    require('state_unformed_excluded',lookup+0xe4,[r'ldr w9, \[x8\]',r'cmp w9, #3',r'csel x0, xzr, x8, eq',r'ret '])
    init_base,init_size=int(init[0]['base'],0),int(init[3]['size'],0)
    core_base,core_size=int(core[0]['base'],0),int(core[3]['size'],0)
    rows=require('loader_core_tree_publish',load+0x8fc,[r'add x0, x20, #(?P<mtn>0x[0-9a-f]+)',r'str x22, \[sp, #0x20\]',
        r'str x20, \[x20, #(?P<coremod>0x[0-9a-f]+)\]',r'str x20, \[x20, #(?P<initmod>0x[0-9a-f]+)\]',r'bl #'+hex(insert)])
    core_mtn,init_mtn=int(rows[0]['mtn'],0),int(rows[3]['initmod'],0)
    if core_mtn!=int(rows[2]['coremod'],0) or core_mtn-core_base!=24 or init_mtn-init_base!=24 or bounds!=tree+24 or stride!=24:
        raise FactsError('OWNER_TREE_LAYOUT_CONFLICT')
    require('loader_conditional_init_tree',load+0x910,[r'ldr w8, \[x20, #'+hex(init_size)+r'\]',r'cbz w8, #0x[0-9a-f]+',r'add x0, x20, #'+hex(init_mtn),r'bl #'+hex(insert)])
    require('insert_uses_real_global',insert+0x14,[r'adrp x21, #'+hex(tree&~4095),r'dmb ishst',r'add x21, x21, #'+hex(tree&4095)])
    require('remove_core_two_nodes',remove+0x20,[r'mov x1, x19',r'mov x20, x0',r'add x0, x0, #'+hex(core_mtn+8),
        r'add w8, w8, #1',r'str w8, \[x1\], #8',r'dmb ishst',r'bl #0x[0-9a-f]+'])
    require('withdraw_then_rcu_then_cfi',free+0x39c,[r'mov x0, x19',r'str x23, \[x19, #0x10\]',r'bl #'+hex(remove),
        r'mov x0, x19',r'bl #0x[0-9a-f]+',r'bl #'+hex(one('synchronize_rcu'))])
    kallsyms=one('find_kallsyms_symbol')
    rows=require('address_kallsyms_pointer',kallsyms+0x24,[r'ldr x23, \[x0, #(?P<field>0x[0-9a-f]+)\]',r'ldr x9, \[x0, #'+hex(init_base)+r'\]'])
    kallsyms_field=int(rows[0]['field'],0)
    require('kallsyms_unconditional_descriptor_read',kallsyms+0x58,[r'ldr w8, \[x23, #8\]',r'cmp w8, #2',r'b.lo #0x[0-9a-f]+'])
    require('kallsyms_independent_list_reader',one('module_kallsyms_on_each_symbol')+0x5c,[r'ldr x24, \[x21, #'+hex(kallsyms_field)+r'\]',r'ldr w8, \[x24, #8\]',r'cbz w8, #0x[0-9a-f]+'])
    require('exception_table_optional_guard',one('search_module_extables')+0x2c,[r'ldr w1, \[x0, #0x174\]',r'cbz w1, #0x[0-9a-f]+',r'ldr x0, \[x0, #0x178\]'])
    require('jump_label_owner_range',one('jump_label_update')+0x3c,[r'ldr x8, \[x0, #0x320\]',r'ldr w9, \[x0, #0x328\]',r'add x20, x8, x9, lsl #4'])
    require('module_put_refcount',one('module_put')+0x38,[r'ldr w9, \[x0, #0x380\]',r'add x8, x0, #0x380'])
    require('try_module_get_refcount',one('try_module_get')+0x40,[r'ldr w9, \[x20, #0x380\]'])
    require('try_module_get_state_and_zero',one('try_module_get')+0x34,[r'ldr w8, \[x0\]',r'cmp w8, #2',r'b.eq #0x[0-9a-f]+',
        r'ldr w9, \[x20, #0x380\]',r'mov x19, x30',r'add x8, x20, #0x380',r'cbz w9, #0x[0-9a-f]+'])
    require('module_put_subtract_and_negative',one('module_put')+0x38,[r'ldr w9, \[x0, #0x380\]',r'add x8, x0, #0x380',r'subs w10, w9, #1',r'b.mi #0x[0-9a-f]+'])
    require('address_module_name',one('module_address_lookup')+0x44,[r'cbz x22, #0x[0-9a-f]+',r'add x8, x0, #0x18',r'str x8, \[x22\]'])
    callers=[]
    # Record real direct BLs from named executable ranges; this is not an
    # exhaustive indirect-reader analysis of struct module.
    for start,kind,name in table.rows:
        if kind not in ('TEXT','WEAK'):
            continue
        stop=table.next_offset(start)
        if stop is None or stop>len(image):
            continue
        for at in range(start,stop,4):
            word=struct.unpack_from('<I',image,at)[0]
            if word&0xfc000000!=0x94000000:
                continue
            delta=word&0x3ffffff
            if delta&(1<<25): delta-=1<<26
            if at+4*delta==lookup:
                callers.append(dict(function=name,functionOffset=start,callOffset=at))
    return dict(kernelSha256=hashlib.sha256(image).hexdigest(),functions={name:dict(offset=at,bytes=table.next_offset(at)-at,sha256=hashlib.sha256(image[at:table.next_offset(at)]).hexdigest())
        for name,at in [('lookup',lookup),('insert',insert),('remove',remove),('load',load),('free',free),('kallsyms',kallsyms)]},
        globals=dict(tree=tree,minimum=bounds,maximum=bounds+8,moduleList=one('modules'),moduleMutex=one('module_mutex')),
        fields=dict(state=0,list=8,name=24,coreBase=core_base,coreSize=core_size,coreMtnMod=core_mtn,coreRbNodes=[core_mtn+8,core_mtn+8+stride],
                    initBase=init_base,initSize=init_size,initMtnMod=init_mtn,kallsymsPointer=kallsyms_field,
                    exceptionCount=0x174,exceptionTable=0x178,jumpEntries=0x320,jumpEntryCount=0x328,refcount=0x380),
        directLookupCallers=callers,kallsymsDescriptor=dict(symtab=0,symbolCount=8,stringTable=16,observedMinimumBytes=24,
            symbolCountBelowTwoReturnsBeforeSymtabRead=True,sourceStrongerPreconditionsNotAssumed=True),
        stateSemantics=dict(addressLookupExcluded=3,tryModuleGetRejected=2),nameSemantics=dict(offset=24,terminatedStringRequired=True,arrayCapacityDerived=False),proofs=proofs)


def analyze_mutex(image, symbols):
    """Bind required native mutex storage to actual initialization writes."""
    def one(name):
        hits = set(symbols.all_offsets(name))
        require(len(hits) == 1, "MUTEX_SYMBOL:" + name)
        return hits.pop()
    start = one("__mutex_init")
    stop = symbols.next_offset(start)
    require(stop is not None and start < stop <= len(image) and stop - start <= 256,
            "MUTEX_INIT_BOUNDS")
    rows = list(Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN).disasm(image[start:stop], start))
    patterns = [r"add x8, x0, #(?P<list>0x[0-9a-f]+)", r"str xzr, \[x0\]",
                r"str wzr, \[x0, #8\]", r"str x8, \[x0, #(?P<head>0x[0-9a-f]+)\]",
                r"stp x8, xzr, \[x0, #(?P<tail>0x[0-9a-f]+)\]",
                r"str wzr, \[x0, #0xc\]", r"ret "]
    matches = [re.fullmatch(pattern, row.mnemonic + " " + row.op_str)
               for pattern, row in zip(patterns, rows)]
    require(len(rows) == len(patterns) and all(matches), "MUTEX_INIT_WRITES")
    list_at, head_at, tail_at = int(matches[0]["list"], 0), int(matches[3]["head"], 0), int(matches[4]["tail"], 0)
    width = tail_at + 16
    require(list_at == head_at and tail_at == list_at + 8 and list_at % 8 == 0,
            "MUTEX_LIST_STORAGE")
    objects = []
    for name in ("module_mutex", "shadow_update_lock"):
        at = one(name)
        end = symbols.next_offset(at)
        require(at % 8 == 0 and end is not None and end - at == width and end <= len(image),
                "MUTEX_INDEPENDENT_OBJECT:" + name)
        objects.append({"name": name, "offset": at, "bytes": width,
                        "sha256": hashlib.sha256(image[at:end]).hexdigest()})
    return {"requiredBytes": width, "requiredAlignment": 8,
            "fullCTypeQualified": False, "objects": objects,
            "instructions": [{"offset": row.address, "bytes": row.bytes.hex(),
                              "mnemonic": row.mnemonic, "operands": row.op_str} for row in rows]}
