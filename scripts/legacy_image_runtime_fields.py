"""Selected dynamic fields from the input Image's real operations.

These records qualify machine accesses and physical storage. They do not create
nominal BTF signatures or claim that an allocation extent is a complete C type.
"""
import hashlib

from legacy_image_selected_abi import _Image, _need
from legacy_image_namespace_abi import selected_layout as _namespace_layout
from legacy_image_namespace_abi import _call, _calls, _saved, _mov_argument, _branch, _fs_path, _address

SCHEMA = "maplesu-image-runtime-field/1"
_NAMESPACE = {
    "task_struct.fs", "task_struct.files", "task_struct.nsproxy",
    "fs_struct.root", "fs_struct.pwd", "path.mnt", "path.dentry",
    "nsproxy.mnt_ns", "files_struct.count",
}
_SYNC = {"fs_struct.lock", "fs_struct.seq"}
_TASK_FLAGS = {"task_struct.real_parent", "task_struct.atomic_flags"}
SUPPORTED = frozenset(_NAMESPACE | _SYNC | _TASK_FLAGS)


def _constant_before(view, rows, register, stop):
    for at, word in reversed(rows):
        if at >= stop or word & 31 != register:
            continue
        view.word(at)
        if word & 0x7fe0ffe0 == 0x2a0003e0:
            register = (word >> 16) & 31
            if register == 31:
                return 0, at
            continue
        if word & 0x7f800000 == 0x52800000:
            return ((word >> 5) & 0xffff) << (((word >> 21) & 3) * 16), at
        _need(False, "RUNTIME_CONSTANT_VALUE")
    _need(False, "RUNTIME_CONSTANT_MISSING")


def _qspin(view):
    rows = view.function("_raw_spin_lock")
    atomic, word = view.one(rows, lambda w: w & 0xffe0fc00 == 0x88e07c00, "RUNTIME_QSPIN_CAS32")
    saved = (word >> 5) & 31
    saved_at, _ = view.one([row for row in rows if row[0] < atomic],
                           lambda w: w == (0xaa0003e0 | saved), "RUNTIME_QSPIN_ARGUMENT")
    compare, desired = (word >> 16) & 31, word & 31
    zero, zero_at = _constant_before(view, rows, compare, atomic)
    one, one_at = _constant_before(view, rows, desired, atomic)
    _need(zero == 0 and one == 1, "RUNTIME_QSPIN_CAS_VALUES")
    _need(saved_at < zero_at < atomic and one_at < atomic, "RUNTIME_QSPIN_ORDER")
    view.no_clobber(rows, saved, saved_at, atomic, "RUNTIME_QSPIN_POINTER")
    # The image contains a real LL/SC replacement path as well as the LSE CAS.
    branches = [(at, _branch(at, w)) for at, w in rows
                if w & 0xfc000000 == 0x14000000 and _branch(at, w) not in dict(rows)]
    candidates = []
    for at, target in branches:
        if target < 0 or target > len(view.image) - 28:
            continue
        words = [view.word(target + index * 4, False) for index in range(7)]
        if words[0] & 0xffffffe0 != (0xf9800000 | saved << 5):
            continue
        load = words[1]
        if load & 0xffffffe0 != (0x885ffc00 | saved << 5):
            continue
        loaded = load & 31
        eor = words[2]
        if eor & 0xffe0ffe0 != (0x4a000000 | loaded << 5):
            continue
        check, expected = eor & 31, (eor >> 16) & 31
        if words[3] != 0x35000000 | (3 << 5) | check:
            continue
        store = words[4]
        if store & 0xffe0ffe0 != (0x88007c00 | saved << 5):
            continue
        status, replacement = (store >> 16) & 31, store & 31
        if words[5] != (0x35000000 | ((-4 & 0x7ffff) << 5) | status):
            continue
        if words[6] & 0xfc000000 != 0x14000000 or _branch(target + 24, words[6]) != at + 4:
            continue
        before = [(where, w) for where, w in rows if where < at]
        expected_zero, _ = view.one(before, lambda w: w == (0xaa1f03e0 | expected), "RUNTIME_QSPIN_LLSC_ZERO")
        desired_one, _ = view.one(before, lambda w: w == (0x52800020 | replacement), "RUNTIME_QSPIN_LLSC_ONE")
        view.no_clobber(rows, expected, expected_zero, at, "RUNTIME_QSPIN_LLSC_EXPECTED")
        view.no_clobber(rows, replacement, desired_one, at, "RUNTIME_QSPIN_LLSC_REPLACEMENT")
        for index in range(7):
            view.word(target + index * 4)
        view.word(at)
        candidates.append(target)
    _need(len(candidates) == 1, "RUNTIME_QSPIN_LLSC_PATH")
    slow = _call(view, rows, "queued_spin_lock_slowpath")
    _mov_argument(view, rows, slow, saved)
    unlock = view.function("_raw_spin_unlock")
    released, release = view.one(unlock, lambda w: w & 0xffffffe0 == 0x089ffc00,
                               "RUNTIME_QSPIN_RELEASE8")
    value = release & 31
    zero, _ = view.one([row for row in unlock if row[0] < released],
                       lambda w: w == (0x2a1f03e0 | value), "RUNTIME_QSPIN_RELEASE_ZERO")
    view.no_clobber(unlock, 0, unlock[0][0] - 4, released, "RUNTIME_QSPIN_RELEASE_ARGUMENT")
    view.no_clobber(unlock, value, zero, released, "RUNTIME_QSPIN_RELEASE_VALUE")
    return 4


def _fs_sync(view):
    values = []
    for anchor in ("set_fs_root", "set_fs_pwd"):
        rows = view.function(anchor)
        saved_at, fs = _saved(view, rows, 0)
        path_offset = _fs_path(view, anchor)
        locked, unlocked = _call(view, rows, "_raw_spin_lock"), _call(view, rows, "_raw_spin_unlock")
        additions = [(at, w) for at, w in rows if saved_at < at < locked and
                     w & 0xffc003e0 == (0x91000000 | fs << 5) and 19 <= w & 31 <= 29]
        add_at, add = view.one(additions, lambda w: True, "RUNTIME_FS_LOCK_ADDRESS")
        lock, lock_offset = add & 31, (add >> 10) & 4095
        _need(lock != fs and lock_offset > 0, "RUNTIME_FS_LOCK_OFFSET")
        _mov_argument(view, rows, locked, lock)
        _mov_argument(view, rows, unlocked, lock)
        view.no_clobber(rows, fs, saved_at, unlocked, "RUNTIME_FS_SYNC_OWNER")
        view.no_clobber(rows, lock, add_at, unlocked, "RUNTIME_FS_SYNC_LOCK")
        loads = [(at, w) for at, w in rows if locked < at < unlocked and
                 w & 0xffc003e0 == (0xb9400000 | fs << 5)]
        _need(len(loads) == 2, "RUNTIME_FS_SEQUENCE_LOADS")
        offsets = {((w >> 10) & 4095) * 4 for _, w in loads}
        _need(len(offsets) == 1, "RUNTIME_FS_SEQUENCE_MEMBER")
        seq = offsets.pop()
        stores = []
        for index, (at, load) in enumerate(loads):
            register = load & 31
            stop = loads[index + 1][0] if index + 1 < len(loads) else unlocked
            added, _ = view.one([(where, w) for where, w in rows if at < where < stop],
                               lambda w: w == (0x11000400 | register << 5 | register),
                               "RUNTIME_FS_SEQUENCE_INCREMENT")
            stored, _ = view.one([(where, w) for where, w in rows if added < where < stop],
                                lambda w: w == (0xb9000000 | (seq // 4) << 10 | fs << 5 | register),
                                "RUNTIME_FS_SEQUENCE_PUBLISH")
            view.word(at)
            view.no_clobber(rows, register, at, added, "RUNTIME_FS_SEQUENCE_VALUE")
            view.no_clobber(rows, register, added, stored, "RUNTIME_FS_SEQUENCE_RESULT")
            stores.append(stored)
        path_store, _ = view.one(rows, lambda w: w & 0xffc003e0 ==
                                 (0xa9000000 | fs << 5) and ((w >> 15) & 127) * 8 == path_offset,
                                 "RUNTIME_FS_SYNC_PATH")
        barriers = [at for at, w in rows if w == 0xd5033abf and stores[0] < at < loads[1][0]]
        _need(len(barriers) == 2 and barriers[0] < path_store < barriers[1] and
              stores[0] < path_store < stores[1], "RUNTIME_FS_SEQUENCE_BARRIERS")
        for at in barriers:
            view.word(at)
        _need(seq >= 0 and (seq + 4 <= lock_offset or lock_offset + 4 <= seq) and
              (seq + 4 <= path_offset or path_offset + 16 <= seq), "RUNTIME_FS_SYNC_OVERLAP")
        values.append((lock_offset, seq))
    _need(len(set(values)) == 1, "RUNTIME_FS_SYNC_CONFLICT")
    return values[0], _qspin(view)


def _real_parent(view):
    rows = view.function("__arm64_sys_getppid")
    shape = [0xf800865e, 0xa9be7bfd, 0xf9000bf3, 0x910003fd, None, 0xd5384108,
             None, 0x52800021, 0xaa1f03e2, None, 0x2a0003f3, None, 0x93407e60,
             0xf9400bf3, 0xa8c27bfd, 0xf85f8e5e, 0xd65f03c0]
    _need(len(rows) == len(shape), "RUNTIME_PARENT_FUNCTION_SHAPE")
    for (at, word), expected in zip(rows, shape):
        if expected is not None:
            _need(word == expected, "RUNTIME_PARENT_INSTRUCTION")
            view.word(at)
    for index, name in ((4, "__rcu_read_lock"), (9, "__task_pid_nr_ns"), (11, "__rcu_read_unlock")):
        _need(_call(view, rows, name) == rows[index][0], "RUNTIME_PARENT_CALL:" + name)
    at, load = rows[6]
    _need(load & 0xffc003ff == 0xf9400100, "RUNTIME_PARENT_TASK_POINTER")
    view.word(at)
    return ((load >> 10) & 4095) * 8


def _atomic_flags(view):
    rows = view.function("__do_sys_prctl")
    start, end = rows[0][0], rows[-1][0] + 4
    wrapper = view.function("__arm64_sys_prctl")
    called = _call(view, wrapper, "__do_sys_prctl")
    wrapper_at = called - 16
    _need([view.word(wrapper_at + i * 4) for i in range(4)] ==
          [0xb9400008, 0xa9408801, 0xa9419003, 0x2a0803e0], "RUNTIME_PRCTL_SYSCALL_ARGUMENTS")
    dispatched, _ = view.one(rows, lambda w: w == 0x51000708, "RUNTIME_PRCTL_OPTION_MINUS_ONE")
    for delta, expected in ((4, 0x7100dd1f), (8, 0x928002a0), (12, 0xd5384113),
                            (32, 0x7868792b), (36, 0x8b0b094a), (40, 0xd61f0140)):
        view.exact(dispatched + delta, expected, "RUNTIME_PRCTL_DISPATCH")
    bound = view.word(dispatched + 16)
    _need(bound & 0xff00001f == 0x54000008, "RUNTIME_PRCTL_OPTION_BOUND")
    for register, word in ((21, 0xaa0403f5), (23, 0xaa0303f7), (22, 0xaa0203f6),
                           (20, 0xaa0103f4), (24, 0x2a0003f8)):
        saved_at, _ = view.one([(at, w) for at, w in rows if at < dispatched], lambda w: w == word,
                               "RUNTIME_PRCTL_SAVED_ARGUMENT")
        view.no_clobber(rows, register, saved_at, dispatched + 40, "RUNTIME_PRCTL_ARGUMENT_LIFETIME")
    page, add, base = [view.word(dispatched + delta) for delta in (20, 24, 28)]
    _need(page & 0x9f00001f == 0x90000009 and add & 0xffc003ff == 0x91000129 and
          base & 0x9f00001f == 0x1000000a, "RUNTIME_PRCTL_TABLE_ADDRESS")
    table = _address(dispatched + 20, page) + ((add >> 10) & 4095)
    labels = _address(dispatched + 28, base)
    reads = []
    cases = []
    for option in (38, 39):
        at = table + (option - 1) * 2
        _need(0 <= at <= len(view.image) - 2, "RUNTIME_PRCTL_TABLE_BOUNDS")
        data = view.image[at:at + 2]
        target = labels + int.from_bytes(data, "little") * 4
        _need(start <= target < end, "RUNTIME_PRCTL_CASE_BOUNDS")
        reads.append({"offset": at, "bytes": 2, "hex": data.hex()})
        cases.append(target)
    setter, getter = cases
    for delta, expected in ((0, 0xf100069f), (4, 0x928002a0), (12, 0xaa1702a8),
                            (16, 0xaa160108)):
        view.exact(setter + delta, expected, "RUNTIME_NO_NEW_PRIVS_SET_ARGUMENTS")
    rejected, _, _ = _branch19(view, setter + 8, 0xff00001f, 0x54000001)
    rejected_other, _, _ = _branch19(view, setter + 20, 0xff00001f, 0xb5000008)
    _need(rejected == rejected_other, "RUNTIME_NO_NEW_PRIVS_SET_REJECT")
    address = view.word(setter + 24)
    _need(address & 0xffc003ff == 0x91000268, "RUNTIME_NO_NEW_PRIVS_MEMBER_ADDRESS")
    offset = (address >> 10) & 4095
    jump = setter + 28
    visited = set()
    for _ in range(4):
        word = view.word(jump)
        if word & 0xfc000000 != 0x14000000:
            break
        target = _branch(jump, word)
        _need(start <= target < end and target not in visited, "RUNTIME_NO_NEW_PRIVS_ATOMIC_BRANCH")
        visited.add(target); jump = target
    for delta, expected in ((0, 0xf9800111), (4, 0xc85f7d09), (8, 0xb2400129),
                            (12, 0xc80a7d09), (16, 0x35ffffaa)):
        view.exact(jump + delta, expected, "RUNTIME_NO_NEW_PRIVS_ATOMIC_OR64")
    finish = view.word(jump + 20)
    _need(finish & 0xfc000000 == 0x14000000, "RUNTIME_NO_NEW_PRIVS_ATOMIC_FINISH")
    returned = _branch(jump + 20, finish)
    view.exact(returned, 0xaa1f03e0, "RUNTIME_NO_NEW_PRIVS_SET_SUCCESS")
    exit_word = view.word(returned + 4)
    _need(exit_word & 0xfc000000 == 0x14000000 and _branch(returned + 4, exit_word) == rejected,
          "RUNTIME_NO_NEW_PRIVS_SET_RETURN")
    for delta, expected in ((0, 0xaa1702a8), (4, 0xaa140108), (8, 0xaa160108), (20, 0x92400100)):
        view.exact(getter + delta, expected, "RUNTIME_NO_NEW_PRIVS_GET_ARGUMENTS")
    _branch19(view, getter + 12, 0xff00001f, 0xb5000008)
    load = view.word(getter + 16)
    _need(load & 0xffc003ff == 0xf9400268 and ((load >> 10) & 4095) * 8 == offset,
          "RUNTIME_NO_NEW_PRIVS_READBACK_MEMBER")
    exit_word = view.word(getter + 24)
    _need(exit_word & 0xfc000000 == 0x14000000 and _branch(getter + 24, exit_word) == rejected,
          "RUNTIME_NO_NEW_PRIVS_GET_RETURN")
    return offset, reads


def _branch19(view, at, mask, opcode):
    word = view.word(at)
    _need(word & mask == opcode, "RUNTIME_PRCTL_CONDITIONAL_BRANCH")
    displacement = (word >> 5) & 0x7ffff
    if displacement & (1 << 18):
        displacement -= 1 << 19
    return at + displacement * 4, at, word


def selected_field(image, symbols, name):
    _need(name in SUPPORTED, "RUNTIME_FIELD_UNSUPPORTED:" + name)
    if name in _TASK_CRED_SUPPORTED:
        return _task_cred_field(image, symbols, name)
    if name in _FS_SUPPORTED:
        return _fs_field(image, symbols, name)
    owner, member = name.split(".", 1)
    used = {}
    reads = []
    if name in _NAMESPACE:
        record = _namespace_layout(image, symbols, owner, (member,))
        field = record["members"][member]
        extent = record["physicalExtent"]
    elif name in _TASK_FLAGS:
        record = _namespace_layout(image, symbols, "task_struct", ("fs",))
        extent = record["physicalExtent"]
        view = _Image(image, symbols)
        if member == "real_parent":
            offset, encoding = _real_parent(view), "rcu-parent-task-pointer64"
        else:
            offset, reads = _atomic_flags(view)
            encoding = "atomic-bitset64-no-new-privs-bit0"
        field = {"offset": offset, "bytes": 8, "semanticEncoding": encoding}
        used.update(view.used)
    else:
        record = _namespace_layout(image, symbols, "fs_struct", ("root", "pwd"))
        view = _Image(image, symbols)
        (lock, seq), width = _fs_sync(view)
        field = {"offset": lock if member == "lock" else seq, "bytes": width if member == "lock" else 4,
                 "semanticEncoding": "qspinlock32-acquire-release8" if member == "lock" else
                     "seqcount32-odd-even-under-spinlock"}
        extent = record["physicalExtent"]
        used.update(view.used)
    used.update((item["offset"], item["word"]) for item in record["decisiveInstructions"])
    _need(field["offset"] >= 0 and field["bytes"] > 0 and
          field["offset"] + field["bytes"] <= extent["bytes"], "RUNTIME_FIELD_EXTENT:" + name)
    result = {"schema": SCHEMA, "origin": "input-image-machine-code", "kernelSha256": hashlib.sha256(image).hexdigest(),
            "name": name, "offset": field["offset"], "bytes": field["bytes"], "ownerExtent": extent,
            "semanticEncoding": field["semanticEncoding"], "nominalTypeQualified": False,
            "decisiveInstructions": [{"offset": at, "word": word} for at, word in sorted(used.items())]}
    if reads:
        result["decisiveData"] = reads
    return result


# Imported after the lock recipe so child parsers can reuse it without a cycle.
from runtime_field_task_cred import SUPPORTED as _TASK_CRED_SUPPORTED, selected_field as _task_cred_field
from runtime_field_fs import SUPPORTED as _FS_SUPPORTED, selected_field as _fs_field
SUPPORTED = frozenset(SUPPORTED | _TASK_CRED_SUPPORTED | _FS_SUPPORTED)

from runtime_field_task_cred import SUPPORTED_ADDRESSES as _TASK_CRED_ADDRESSES, selected_address as _task_cred_address
from runtime_field_fs import SUPPORTED_ADDRESSES as _FS_ADDRESSES, selected_address as _fs_address
SUPPORTED_ADDRESSES = frozenset(_TASK_CRED_ADDRESSES | _FS_ADDRESSES)


def selected_address(image, symbols, name):
    _need(name in SUPPORTED_ADDRESSES, "RUNTIME_ADDRESS_UNSUPPORTED:" + name)
    if name in _TASK_CRED_ADDRESSES:
        return _task_cred_address(image, symbols, name)
    return _fs_address(image, symbols, name)
