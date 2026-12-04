"""Selected physical ABI facts derived from an ARM64 Image's actual code.

These projections describe the machine fields that a consumer uses. They do not
invent a BTF root type, C anonymous-union topology or a complete C object size.
"""
import hashlib
import struct

SCHEMA = "maplesu-image-selected-physical-layout/1"


def _need(ok, code):
    if not ok:
        raise ValueError("LEGACY_IMAGE_LAYOUT:" + code)


def _signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


class _Image:
    def __init__(self, image, symbols):
        _need(len(image) == symbols.image_size, "IMAGE_IDENTITY")
        self.image, self.symbols, self.used = image, symbols, {}

    def word(self, at, retain=True):
        _need(at >= 0 and at % 4 == 0 and at <= len(self.image) - 4, "WORD_BOUNDS")
        word = struct.unpack_from("<I", self.image, at)[0]
        if retain:
            self.used[at] = word
        return word

    def symbol(self, name):
        values = set(self.symbols.all_offsets(name))
        _need(len(values) == 1, "SYMBOL:" + name)
        return values.pop()

    def window(self, start, stop):
        _need(0 <= start < stop <= len(self.image) and start % 4 == stop % 4 == 0 and
              stop - start <= 256 * 1024, "WINDOW")
        return [(at, self.word(at, False)) for at in range(start, stop, 4)]

    def function(self, name):
        start = self.symbol(name)
        stop = self.symbols.next_offset(start)
        _need(stop is not None, "FUNCTION_END:" + name)
        return self.window(start, stop)

    def exact(self, at, expected, code):
        _need(self.word(at) == expected, code)
        return at

    def one(self, rows, predicate, code):
        found = [(at, word) for at, word in rows if predicate(word)]
        _need(len(found) == 1, code)
        self.word(found[0][0])
        return found[0]

    def pair(self, rows, load, left, right, code):
        prefix = (0xa9400000 if load else 0xa9000000) | right << 10 | 31 << 5 | left
        at, word = self.one(rows, lambda w: w & 0xffc07fff == prefix, code)
        return at, _signed((word >> 15) & 127, 7) * 8

    def system(self, rows, opcode, code):
        at, word = self.one(rows, lambda w: w & 0xffffffe0 == opcode, code)
        return at, word & 31

    def no_clobber(self, rows, register, start, stop, code):
        for at, word in rows:
            if not start < at < stop:
                continue
            self.word(at)
            writes = set()
            # Immediate/conditional/compare/test/indirect branches do not write
            # a general destination, apart from the AAPCS64 link register.
            if word & 0x7c000000 == 0x14000000:
                if word & 0x80000000:
                    _need(register == 31 or 19 <= register <= 29, code + ":CALL")
                continue
            if (word & 0xff000010 == 0x54000000 or word & 0x7e000000 in (0x34000000, 0x36000000) or
                    word & 0xfe000000 == 0xd6000000):
                continue
            if word & 0x3a000000 == 0x28000000:
                if word & (1 << 22):
                    writes.update((word & 31, (word >> 10) & 31))
                if (word >> 23) & 3 in (1, 3):
                    writes.add((word >> 5) & 31)
            elif word & 0x3b000000 == 0x39000000:
                if (word >> 22) & 3:
                    writes.add(word & 31)
            elif word & 0x3b000000 == 0x38000000:
                if (word >> 22) & 3:
                    writes.add(word & 31)
                if (word >> 10) & 3 in (1, 3) and not word & (1 << 21):
                    writes.add((word >> 5) & 31)
            elif word & 0xfff00000 == 0xd5100000:
                continue  # MSR and barrier/hint encodings have no GPR destination.
            elif register == 31:
                if word & 0x1f000000 in (0x11000000, 0x0b000000) and not word & (1 << 29):
                    writes.add(word & 31)
            else:
                writes.add(word & 31)
            _need(register not in writes, code + ":" + hex(at))


def _pt_regs(image, symbols):
    view = _Image(image, symbols)
    vectors, entry, returned, svc = map(view.symbol, ("vectors", "el0_sync", "ret_to_user", "el0_svc"))
    vector = vectors + 0x400
    allocation = view.word(vector + 8)
    _need(allocation & 0xffc003ff == 0xd10003ff, "VECTOR_FRAME_ALLOCATION")
    frame = (allocation >> 10) & 4095
    _need(frame > 0 and frame % 16 == 0, "VECTOR_FRAME_ALIGNMENT")
    for at, word in ((vector + 12, 0x8b2063ff), (vector + 16, 0xcb2063e0),
                     (vector + 24, 0xcb2063e0), (vector + 28, 0xcb2063ff)):
        view.exact(at, word, "VECTOR_SP_X0_CONSERVATION")
    test = view.word(vector + 20)
    _need(test & 0xfff8001f == 0x37700000, "VECTOR_STACK_TEST")
    view.exact(vector + 32, 0x14000000 | (((entry - vector - 32) // 4) & 0x3ffffff), "VECTOR_ENTRY")
    entered = view.window(entry, view.symbol("el0_sync_compat"))
    for index in range(15):
        view.exact(entry + index * 4, 0xa9000000 | index * 2 << 15 | (index * 2 + 1) << 10 |
                   31 << 5 | index * 2, "GPR_SAVE:" + str(index))
    sp_at, sp_reg = view.system(entered, 0xd5384100, "SP_SOURCE")
    pc_at, pc_reg = view.system(entered, 0xd5384020, "PC_SOURCE")
    state_at, state_reg = view.system(entered, 0xd5384000, "PSTATE_SOURCE")
    lr_save, lr_offset = view.pair(entered, False, 30, sp_reg, "LR_SP_SAVE")
    pc_save, pc_offset = view.pair([r for r in entered if r[0] > state_at], False, pc_reg, state_reg, "PC_PSTATE_SAVE")
    _need(lr_offset == 30 * 8 and pc_offset == lr_offset + 16, "STATE_CONTIGUITY")
    view.no_clobber(entered, sp_reg, sp_at, lr_save, "SP_SOURCE_CLOBBER")
    view.no_clobber(entered, pc_reg, pc_at, pc_save, "PC_SOURCE_CLOBBER")
    view.no_clobber(entered, state_reg, state_at, pc_save, "PSTATE_SOURCE_CLOBBER")
    tail, tail_offset = view.pair(entered, False, 31, 31, "FRAME_TAIL")
    _need(tail_offset + 16 == frame and pc_offset + 16 <= tail_offset, "FRAME_EXTENT")
    esr, esr_reg = view.system(entered, 0xd5385200, "EXCEPTION_CLASS_SOURCE")
    shift = view.word(esr + 4)
    _need(shift & 0xffffffe0 == (0xd35afc00 | esr_reg << 5), "EXCEPTION_CLASS_SHIFT")
    class_reg = shift & 31
    view.exact(esr + 8, 0xf100001f | 0x15 << 10 | class_reg << 5, "SVC_CLASS")
    view.exact(esr + 12, 0x54000000 | (((svc - esr - 12) // 4) & 0x7ffff) << 5, "SVC_DISPATCH")
    view.no_clobber(entered, 31, entry - 4, esr, "ENTRY_FRAME_BASE")
    view.exact(svc, 0x910003e0, "C_FRAME_HANDOFF")
    handler = view.symbol("el0_svc_handler")
    view.exact(svc + 4, 0x94000000 | (((handler - svc - 4) // 4) & 0x3ffffff), "C_HANDLER")
    view.exact(svc + 8, 0x14000000 | (((returned - svc - 8) // 4) & 0x3ffffff), "C_RETURN")
    exit_rows = view.window(returned, svc)
    pc_write, pc_return = view.system(exit_rows, 0xd5184020, "PC_RETURN")
    state_write, state_return = view.system(exit_rows, 0xd5184000, "PSTATE_RETURN")
    restored, restored_offset = view.pair(exit_rows, True, pc_return, state_return, "PC_STATE_RESTORE")
    _need(restored_offset == pc_offset, "PSTATE_OFFSET")
    sp_write, sp_return = view.system(exit_rows, 0xd5184100, "SP_RETURN")
    sp_load, sp_word = view.one(exit_rows, lambda w: w & 0xffc003ff == (0xf9400000 | 31 << 5 | sp_return), "SP_RESTORE")
    sp_offset = ((sp_word >> 10) & 4095) * 8
    _need(sp_offset == lr_offset + 8, "SP_OFFSET")
    view.no_clobber(exit_rows, pc_return, restored, pc_write, "PC_RETURN_CLOBBER")
    view.no_clobber(exit_rows, state_return, restored, state_write, "PSTATE_RETURN_CLOBBER")
    view.no_clobber(exit_rows, sp_return, sp_load, sp_write, "SP_RETURN_CLOBBER")
    calls = [(at, w) for at, w in exit_rows if restored < at < state_write and w & 0xfc000000 == 0x94000000]
    _need(len(calls) == 1, "RETURN_HELPER_CALL")
    call, word = calls[0]
    helper = call + _signed(word & 0x3ffffff, 26) * 4
    _need(helper == view.symbol("post_ttbr_update_workaround"), "RETURN_HELPER_IDENTITY")
    view.word(call)
    for i in range(3):
        view.exact(helper + i * 4, 0xd503201f, "RETURN_HELPER_NOPS")
    view.exact(helper + 12, 0xd65f03c0, "RETURN_HELPER_RET")
    first_restore = None
    for index in range(15):
        at, offset = view.pair(exit_rows, True, index * 2, index * 2 + 1, "GPR_RESTORE:" + str(index))
        _need(offset == index * 16 and (first_restore is None or at == first_restore + index * 4), "GPR_RESTORE_LAYOUT")
        if first_restore is None:
            first_restore = at
    lr_load = first_restore + 60
    view.exact(lr_load, 0xf9400000 | (lr_offset // 8) << 10 | 31 << 5 | 30, "LR_RESTORE")
    view.exact(lr_load + 4, 0x910003ff | frame << 10, "FRAME_RELEASE")
    view.exact(lr_load + 8, 0xd69f03e0, "EXCEPTION_RETURN")
    view.no_clobber(exit_rows, 31, restored - 4, lr_load + 4, "RETURN_FRAME_BASE")
    _need(first_restore > state_write and sp_write < first_restore, "RETURN_STATE_BEFORE_GPRS")
    # The actual saved x8 reaches the C handler's second argument unchanged.
    handler_rows = view.function("el0_svc_handler")
    argument, argword = view.one(handler_rows, lambda w: w & 0xffc003ff == 0xb9400001, "SVC_NUMBER_ARGUMENT")
    _need(((argword >> 10) & 4095) * 4 == 8 * 8, "SVC_X8_ARGUMENT")
    common = view.symbol("el0_svc_common")
    call_rows = [(at, w) for at, w in handler_rows if w & 0xfc000000 == 0x94000000 and
                 at + _signed(w & 0x3ffffff, 26) * 4 == common]
    _need(len(call_rows) == 1 and argument < call_rows[0][0], "SVC_COMMON_CALL")
    common_call = call_rows[0][0]
    view.word(common_call)
    view.no_clobber(handler_rows, 0, handler - 4, common_call, "HANDLER_FRAME")
    view.no_clobber(handler_rows, 1, argument, common_call, "HANDLER_NUMBER")
    common_rows = view.function("el0_svc_common")
    number_store, store_word = view.one(common_rows, lambda w: w & 0xffc003ff == 0xb9000001, "SYSCALLNO_STORE")
    number_offset = ((store_word >> 10) & 4095) * 4
    view.no_clobber(common_rows, 0, common - 4, number_store, "COMMON_FRAME")
    view.no_clobber(common_rows, 1, common - 4, number_store, "COMMON_NUMBER")
    trace = view.function("syscall_trace_enter")
    frame_move, move_word = view.one(trace, lambda w: w & 0xffffffe0 == 0xaa0003e0, "TRACE_FRAME_MOVE")
    trace_base = move_word & 31
    signed_loads = [(at, w) for at, w in trace if w & 0xffc003e0 == (0xb9800000 | trace_base << 5)]
    _need(len(signed_loads) == 1, "SYSCALLNO_SIGNED_LOAD")
    number_read, read_word = signed_loads[0]
    _need(((read_word >> 10) & 4095) * 4 == number_offset and frame_move < number_read and
          number_offset >= pc_offset + 16 and number_offset + 4 <= tail_offset, "SYSCALLNO_OFFSET")
    view.word(number_read)
    view.no_clobber(trace, trace_base, frame_move, number_read, "TRACE_FRAME")
    members = {"regs": {"offset": 0, "bytes": 31 * 8, "semanticEncoding": "aarch64-x0-x30-bits"},
               "sp": {"offset": sp_offset, "bytes": 8, "semanticEncoding": "aarch64-sp-el0-bits"},
               "pstate": {"offset": pc_offset + 8, "bytes": 8, "semanticEncoding": "aarch64-spsr-el1-bits"},
               "syscallno": {"offset": number_offset, "bytes": 4, "semanticEncoding": "aarch64-syscallno-signed32"}}
    return {"schema": SCHEMA, "origin": "input-image-machine-code", "structure": "pt_regs",
            "kernelSha256": hashlib.sha256(image).hexdigest(),
            "physicalExtent": {"bytes": frame, "kind": "exception-frame-allocation", "completeCType": False, "alignment": 16},
            "members": members, "decisiveInstructions": [{"offset": at, "word": word} for at, word in sorted(view.used.items())]}


def selected_layout(image, symbols, type_name, members):
    if type_name != "pt_regs":
        raise ValueError("LEGACY_IMAGE_LAYOUT_UNSUPPORTED:" + type_name)
    record = _pt_regs(image, symbols)
    names = sorted(set(members))
    _need(bool(names) and all(name in record["members"] for name in names), "MEMBERS:" + type_name)
    record["members"] = {name: record["members"][name] for name in names}
    return record
