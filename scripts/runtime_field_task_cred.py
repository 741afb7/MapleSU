"""Task/credential runtime fields proved by the input Image's actual accesses.

The records describe storage used by machine operations, not nominal C types.
"""
import hashlib
import re

from legacy_image_selected_abi import _Image, _need, _signed
from legacy_image_namespace_abi import _address, _branch, _preserved_path, _saved, _mov_argument

SUPPORTED = {
    "task_struct.mm", "task_struct.alloc_lock", "task_struct.flags",
    "task_struct.self_exec_id", "task_struct.usage", "task_struct.sighand", "task_struct.stack",
    "mm_struct.mm_count", "sighand_struct.siglock", "cred.fsuid", "cred.fsgid",
    "cred.user", "cred.security", "nsproxy.count",
    "task_struct.cred", "task_struct.real_cred", "cred.usage", "cred.non_rcu",
    "cred.uid", "cred.gid", "cred.euid", "cred.egid", "cred.cap_inheritable",
    "cred.cap_permitted", "cred.cap_effective", "task_struct.seccomp", "seccomp.mode", "seccomp.filter",
    "cred.securebits", "cred.cap_bset", "cred.cap_ambient", "cred.user_ns", "cred.group_info",
    "group_info.usage", "cred.suid", "cred.sgid",
    "mm_struct.mmap_lock", "task_struct.thread_info", "thread_info.flags", "thread_info.preempt_count",
    "task_struct.rcu", "task_struct.signal", "task_struct.thread_node", "signal_struct.thread_head",
    "task_struct.comm", "task_struct.pid",
}


class _View(_Image):
    def spelling(self, name):
        pattern = re.compile(re.escape(name) + r"\$[0-9a-f]{32}")
        names = {n for _, _, n in self.symbols.rows if n == name}
        if not names:
            names = {n for _, _, n in self.symbols.rows if pattern.fullmatch(n)}
        _need(len(names) == 1, "TASK_CRED_BODY:" + name)
        return names.pop()

    def symbol(self, name):
        return super().symbol(self.spelling(name))


def _calls(view, rows, name):
    spelling = view.spelling(name)
    body = _Image.symbol(view, spelling)
    targets = {body}
    canonical = set(view.symbols.all_offsets(spelling + ".cfi_jt"))
    _need(len(canonical) <= 1, "TASK_CRED_CANONICAL_AMBIGUOUS:" + name)
    for at in canonical:
        first = view.word(at)
        branch_at = at + 4 if first in (0xd503245f, 0xd50324df) else at
        word = view.word(branch_at)
        _need(word & 0xfc000000 == 0x14000000 and _branch(branch_at, word) == body,
              "TASK_CRED_CANONICAL_TARGET:" + name)
        targets.add(at)
    found = [at for at, word in rows if word & 0xfc000000 == 0x94000000 and _branch(at, word) in targets]
    for at in found:
        view.word(at)
    return found


def _call(view, rows, name):
    found = _calls(view, rows, name)
    _need(len(found) == 1, "TASK_CRED_CALL:" + name)
    return found[0]


def _load(view, rows, base, width=8, dest=None):
    opcode = 0xf9400000 if width == 8 else 0xb9400000
    at, word = view.one(rows, lambda w: w & 0xffc003e0 == (opcode | base << 5) and
                        (dest is None or w & 31 == dest), "TASK_CRED_LOAD")
    return at, word & 31, ((word >> 10) & 4095) * width


def _add(view, rows, base, dest=None):
    at, word = view.one(rows, lambda w: w & 0xffc003e0 == (0x91000000 | base << 5) and
                        (dest is None or w & 31 == dest), "TASK_CRED_MEMBER_ADDRESS")
    return at, word & 31, (word >> 10) & 4095


def _atomic(view, rows, address, subtract=False):
    candidates = []
    for at, word in rows:
        if word & 0xffffffe0 != (0x885f7c00 | address << 5):
            continue
        value = word & 31
        change = view.word(at + 4, False)
        if subtract:
            if change & 0xffe0ffff != (0x4b000000 | value << 5 | value):
                continue
            step = (change >> 16) & 31
            one_at, _ = view.one([r for r in rows if r[0] < at], lambda w: w == (0x52800020 | step),
                                 "TASK_CRED_ATOMIC_DECREMENT_ONE")
            _preserved_path(view, rows, step, one_at, at)
        elif change != 0x11000400 | value << 5 | value:
            continue
        store = view.word(at + 8, False)
        prefix = 0x8800fc00 if subtract else 0x88007c00
        if store & 0xffe0ffff != (prefix | address << 5 | value):
            continue
        status = (store >> 16) & 31
        if view.word(at + 12, False) != 0x35000000 | ((-3 & 0x7ffff) << 5) | status:
            continue
        for current in range(at, at + 16, 4):
            view.word(current)
        if subtract:
            view.exact(at + 16, 0xd5033bbf, "TASK_CRED_ATOMIC_RELEASE_BARRIER")
        candidates.append(at)
    _need(len(candidates) == 1, "TASK_CRED_ATOMIC_LOOP")
    return candidates[0]


def _named_slab(view, owner, initializer, consumer, cache_name):
    rows = view.function(initializer)
    creators = sorted(set(_calls(view, rows, "kmem_cache_create") +
                          _calls(view, rows, "kmem_cache_create_usercopy")))
    candidates = []
    for called in creators:
        page, store = view.word(called + 4, False), view.word(called + 8, False)
        register = page & 31
        if page & 0x9f000000 != 0x90000000 or register in (0, 31) or \
                store & 0xffc003ff != 0xf9000000 | register << 5:
            continue
        first = max((at + 12 for at in creators if at < called), default=rows[0][0])
        prefix = [r for r in rows if first <= r[0] < called]
        additions = [(at, w) for at, w in prefix if w & 0xffc003ff == 0x91000000]
        if not additions:
            continue
        add_at, add = additions[-1]
        pages = [(at, w) for at, w in prefix if at < add_at and w & 0x9f00001f == 0x90000000]
        if not pages:
            continue
        name_at, name_page = pages[-1]
        name = _address(name_at, name_page) + ((add >> 10) & 4095)
        text = cache_name.encode("ascii") + b"\0"
        if not (0 <= name <= len(view.image) - len(text) and view.image[name:name + len(text)] == text):
            continue
        view.word(add_at); view.word(name_at)
        view.no_clobber(rows, 0, name_at, add_at, "TASK_CRED_CACHE_NAME_BASE")
        view.no_clobber(rows, 0, add_at, called, "TASK_CRED_CACHE_NAME_ARGUMENT")
        size_at, size_word = view.one(prefix, lambda w: w & 0xff80001f == 0x52800001, "TASK_CRED_CACHE_SIZE")
        size = ((size_word >> 5) & 0xffff) << (((size_word >> 21) & 3) * 16)
        view.no_clobber(rows, 1, size_at, called, "TASK_CRED_CACHE_SIZE_ARGUMENT")
        _need(size > 0, "TASK_CRED_CACHE_SIZE_ZERO")
        publication = _address(called + 4, page) + ((store >> 10) & 4095) * 8
        for at in (called + 4, called + 8):
            view.word(at)
        consumed = view.function(consumer)
        uses = []
        for alloc in _calls(view, consumed, "kmem_cache_alloc"):
            loads = [(at, w) for at, w in consumed if at < alloc and w & 0xffc0001f == 0xf9400000]
            if not loads:
                continue
            load_at, load = loads[-1]
            base = (load >> 5) & 31
            pages = [(at, w) for at, w in consumed if at < load_at and
                     w & 0x9f00001f == (0x90000000 | base)]
            if not pages:
                continue
            input_at, input_page = pages[-1]
            if _address(input_at, input_page) + ((load >> 10) & 4095) * 8 != publication:
                continue
            view.no_clobber(consumed, base, input_at, load_at, "TASK_CRED_CACHE_CONSUMER_BASE")
            view.no_clobber(consumed, 0, load_at, alloc, "TASK_CRED_CACHE_CONSUMER_ARGUMENT")
            view.word(input_at); view.word(load_at)
            uses.append(alloc)
        _need(len(uses) == 1, "TASK_CRED_CACHE_CONSUMPTION:" + owner)
        candidates.append(size)
    _need(len(candidates) == 1, "TASK_CRED_NAMED_SLAB:" + owner)
    return candidates[0]


def _owner(view, owner):
    if owner == "thread_info":
        return _thread_info(view)[2]
    if owner == "seccomp":
        return _seccomp(view)[2]
    if owner == "group_info":
        return _groups(view)[1]
    if owner in ("task_struct", "nsproxy"):
        from legacy_image_namespace_abi import selected_layout
        record = selected_layout(view.image, view.symbols, owner, ["fs" if owner == "task_struct" else "mnt_ns"])
        view.used.update({row["offset"]: row["word"] for row in record["decisiveInstructions"]})
        return record["physicalExtent"]["bytes"]
    return _named_slab(view, owner, *{
        "mm_struct": ("proc_caches_init", "mm_alloc", "mm_struct"),
        "cred": ("cred_init", "prepare_creds", "cred_jar"),
        "sighand_struct": ("proc_caches_init", "copy_process", "sighand_cache"),
        "signal_struct": ("proc_caches_init", "copy_process", "signal_cache"),
    }[owner])


def _task_mm(view):
    rows = view.function("get_task_mm")
    saved, task = _saved(view, rows, 0)
    lock_at, lock, lock_offset = _add(view, rows, 0)
    acquired, released = _call(view, rows, "_raw_spin_lock"), _call(view, rows, "_raw_spin_unlock")
    _need(lock_at < saved < acquired, "TASK_CRED_MM_LOCK_INPUT")
    _mov_argument(view, rows, acquired, lock); _mov_argument(view, rows, released, lock)
    view.no_clobber(rows, 0, rows[0][0] - 4, lock_at, "TASK_CRED_TASK_INPUT")
    view.no_clobber(rows, lock, lock_at, released, "TASK_CRED_LOCK_LIFETIME")
    loaded, mm, offset = _load(view, rows, task)
    address_at, address, _ = _add(view, rows, mm)
    retained = _atomic(view, rows, address)
    returned = _mov_argument(view, rows, rows[-1][0] + 4, mm)
    _need(saved < acquired < loaded < address_at < released < returned, "TASK_CRED_MM_LOCKED_LOAD")
    _preserved_path(view, rows, address, address_at, retained)
    _preserved_path(view, rows, mm, loaded, address_at)
    _preserved_path(view, rows, mm, retained + 12, returned)
    from legacy_image_runtime_fields import _qspin
    _qspin(view)
    return offset, lock_offset


def _mm_count(view):
    rows = view.function("use_mm")
    saved, mm = _saved(view, rows, 0)
    address_at, address, offset = _add(view, rows, mm)
    incremented = _atomic(view, rows, address)
    _preserved_path(view, rows, mm, saved, address_at)
    _preserved_path(view, rows, address, address_at, incremented)
    current_at, current_word = view.one(rows, lambda w: w & 0xffffffe0 == 0xd5384100, "TASK_CRED_MM_CURRENT")
    current = current_word & 31
    loaded, old, _ = _load(view, rows, current)
    old_at, old_address, old_offset = _add(view, rows, old)
    _need(old_offset == offset, "TASK_CRED_MM_REFERENCE_SAME_FIELD")
    decremented = _atomic(view, rows, old_address, True)
    _preserved_path(view, rows, old_address, old_at, decremented)
    _preserved_path(view, rows, old, loaded, old_at)
    release = _call(view, rows, "__mmdrop")
    forward = _mov_argument(view, rows, release, old)
    _preserved_path(view, rows, old, decremented + 16, forward)
    _need(current_at < loaded < old_at, "TASK_CRED_MM_OLD_SOURCE")
    return offset


def _sighand(view):
    rows = view.function("__lock_task_sighand")
    moved, task = _saved(view, rows, 0)
    flags_at, flags = _saved(view, rows, 1)
    locked = _call(view, rows, "_raw_spin_lock_irqsave")
    released = _call(view, rows, "_raw_spin_unlock_irqrestore")
    entered, exited = _call(view, rows, "__rcu_read_lock"), _call(view, rows, "__rcu_read_unlock")
    at, word = view.one([r for r in rows if entered < r[0] < locked],
                        lambda w: w & 0xffc003e0 == (0xf9400000 | task << 5), "TASK_CRED_SIGHAND_LOAD")
    pointer, offset = word & 31, ((word >> 10) & 4095) * 8
    argument = _mov_argument(view, rows, locked, pointer)
    _need(moved < entered < at < argument < locked < released < exited and flags_at < locked,
          "TASK_CRED_SIGHAND_RCU_LOCK")
    view.exact(locked + 4, 0xf9000000 | flags << 5, "TASK_CRED_SIGHAND_IRQ_FLAGS")
    checked, check = view.one([r for r in rows if locked < r[0] < released],
                              lambda w: w & 0xffc003e0 == (0xf9400000 | task << 5), "TASK_CRED_SIGHAND_RECHECK")
    _need(((check >> 10) & 4095) * 8 == offset, "TASK_CRED_SIGHAND_RECHECK_OFFSET")
    view.exact(checked + 4, 0xeb00001f | pointer << 16 | (check & 31) << 5,
               "TASK_CRED_SIGHAND_RECHECK_POINTER")
    _mov_argument(view, rows, released, pointer)
    _mov_argument(view, rows, rows[-1][0], pointer)
    from legacy_image_runtime_fields import _qspin
    _qspin(view)
    return offset, 0


def _flags(view):
    rows = view.function("exit_signals")
    moved, task = _saved(view, rows, 0)
    offsets = set()
    for at, word in rows:
        if word & 0xffc003e0 != (0xb9400000 | task << 5):
            continue
        value = word & 31
        if view.word(at + 4, False) != 0x321e0000 | value << 5 | value:
            continue
        offset = ((word >> 10) & 4095) * 4
        if view.word(at + 8, False) != 0xb9000000 | (offset // 4) << 10 | task << 5 | value:
            continue
        _preserved_path(view, rows, task, moved, at)
        for current in range(at, at + 12, 4):
            view.word(current)
        offsets.add(offset)
    _need(len(offsets) == 1, "TASK_CRED_EXITING_FLAGS")
    return offsets.pop()


def _exec_id(view):
    rows = view.function("setup_new_exec")
    current_at, current = view.one(rows, lambda w: w & 0xffffffe0 == 0xd5384100 and
                                   19 <= w & 31 <= 29, "TASK_CRED_EXEC_CURRENT")
    task = current & 31
    called = _call(view, rows, "flush_signal_handlers")
    candidates = []
    for at, word in rows:
        if not current_at < at < called or word & 0xffc003e0 != (0xf9400000 | task << 5):
            continue
        value = word & 31
        increment = [(a, w) for a, w in rows if at < a < called and w == 0x91000400 | value << 5 | value]
        if len(increment) != 1:
            continue
        inc, _ = increment[0]
        offset = ((word >> 10) & 4095) * 8
        stores = [(a, w) for a, w in rows if inc < a < called and
                  w == 0xf9000000 | (offset // 8) << 10 | task << 5 | value]
        if len(stores) != 1:
            continue
        stored = stores[0][0]
        view.no_clobber(rows, value, at, inc, "TASK_CRED_EXEC_GENERATION_LOAD")
        view.no_clobber(rows, value, inc, stored, "TASK_CRED_EXEC_GENERATION_VALUE")
        view.no_clobber(rows, task, current_at, stored, "TASK_CRED_EXEC_TASK")
        view.word(at); view.word(inc); view.word(stored)
        candidates.append(offset)
    _need(len(candidates) == 1, "TASK_CRED_EXEC_GENERATION")
    return candidates[0]


def _usage(view):
    rows = view.function("get_pid_task")
    called = _call(view, rows, "refcount_inc_checked")
    at, word = view.one([r for r in rows if r[0] < called], lambda w: w & 0xffc0001f == 0x91000000,
                        "TASK_CRED_TASK_REFERENCE_ARGUMENT")
    task, offset = (word >> 5) & 31, (word >> 10) & 4095
    view.no_clobber(rows, 0, at, called, "TASK_CRED_TASK_REFERENCE_FORWARD")
    released = view.function("__put_task_struct")
    saved, owner = _saved(view, released, 0)
    checks = [(a, w) for a, w in released if w & 0xffc003e0 == (0xb9400000 | owner << 5) and
              ((w >> 10) & 4095) * 4 == offset]
    _need(bool(checks), "TASK_CRED_TASK_RELEASE_REFERENCE")
    check_at, check = checks[0]
    view.word(check_at)
    view.no_clobber(released, owner, saved, check_at, "TASK_CRED_TASK_RELEASE_OWNER")
    branch = view.word(check_at + 4)
    _need(branch & 0xff00001f == (0x35000000 | check & 31), "TASK_CRED_TASK_RELEASE_ZERO")
    target = check_at + 4 + _signed((branch >> 5) & 0x7ffff, 19) * 4
    view.exact(target, 0xd4210000, "TASK_CRED_TASK_RELEASE_NONZERO_TRAP")
    returned = _mov_argument(view, rows, rows[-1][0], 19)
    view.one([r for r in rows if called < r[0] < returned], lambda w: w == 0xaa0003f3 | task << 16,
             "TASK_CRED_REFERENCED_TASK_RETURN")
    primitive = view.function("refcount_inc_checked")
    _load(view, primitive[:8], 0, 4)
    return offset


def _stack(view):
    rows = view.function("get_wchan")
    saved, task = _saved(view, rows, 0)
    retained = _call(view, rows, "refcount_inc_not_zero_checked")
    released = _call(view, rows, "put_task_stack")
    put = view.function("put_task_stack")
    moved, owner = _saved(view, put, 0)
    free = _call(view, put, "free_thread_stack")
    possible = []
    for clear, word in put:
        if clear <= free or word & 0xffc003ff != (0xf900001f | owner << 5):
            continue
        offset = ((word >> 10) & 4095) * 8
        if any(retained < at < released and load & 0xffc003e0 == (0xf9400000 | task << 5) and
               ((load >> 10) & 4095) * 8 == offset and
               view.word(at + 4, False) & 0xff00001f == (0xb4000000 | load & 31) for at, load in rows):
            possible.append((clear, offset))
    _need(len(possible) == 1, "TASK_CRED_STACK_CLEAR")
    clear, offset = possible[0]
    view.word(clear)
    at, load = view.one([r for r in rows if retained < r[0] < released], lambda w:
                        w & 0xffc003e0 == (0xf9400000 | task << 5) and
                        ((w >> 10) & 4095) * 8 == offset, "TASK_CRED_STACK_REFERENCE_LOAD")
    checked = view.word(at + 4)
    _need(checked & 0xff00001f == (0xb4000000 | load & 31), "TASK_CRED_STACK_NONNULL")
    _mov_argument(view, rows, released, task)
    _preserved_path(view, rows, task, saved, at)
    _need(moved < free < clear, "TASK_CRED_STACK_RELEASE_ORDER")
    _mov_argument(view, put, free, owner)
    return offset


def _fs_id(view, group):
    rows = view.function("__sys_setfsgid" if group else "__sys_setfsuid")
    current_at, current = view.one(rows, lambda w: w & 0xffffffe0 == 0xd5384100, "TASK_CRED_FSID_CURRENT")
    loaded, old, _ = _load(view, [r for r in rows if current_at < r[0]], current & 31)
    prepared, committed = _call(view, rows, "prepare_creds"), _call(view, rows, "commit_creds")
    input_at, input_word = view.one([r for r in rows if r[0] < prepared],
                                   lambda w: w & 0xffffffe0 == 0x2a0003e0 and 19 <= w & 31 <= 29,
                                   "TASK_CRED_FSID_INPUT")
    requested = input_word & 31
    new_at, new = _saved(view, [r for r in rows if prepared < r[0] < committed], 0)
    at, word = view.one(rows, lambda w: w & 0xffc003ff == (0xb9000000 | new << 5 | requested),
                        "TASK_CRED_FSID_WRITE")
    offset = ((word >> 10) & 4095) * 4
    old_loads = [(a, w) for a, w in rows if loaded < a < prepared and
                 w & 0xffc003e0 == (0xb9400000 | old << 5) and ((w >> 10) & 4095) * 4 == offset]
    _need(len(old_loads) == 1 and input_at < prepared < new_at < at < committed, "TASK_CRED_FSID_OLD_AND_NEW")
    view.word(old_loads[0][0])
    _preserved_path(view, rows, requested, input_at, at)
    _preserved_path(view, rows, new, new_at, at)
    _mov_argument(view, rows, committed, new)
    return offset


def _cred_user(view):
    released = view.function("put_cred_rcu")
    freed = _call(view, released, "free_uid")
    loads = [(a, w) for a, w in released if a < freed and w & 0xffc0001f == 0xf9400000]
    _need(bool(loads), "TASK_CRED_USER_FREE_ARGUMENT")
    at, word = loads[-1]
    view.word(at)
    owner, offset = (word >> 5) & 31, ((word >> 10) & 4095) * 8
    view.no_clobber(released, 0, at, freed, "TASK_CRED_USER_FREE_FORWARD")
    prepared = view.function("prepare_creds")
    saved, cred = _saved(view, prepared, 0)
    loaded, _ = view.one(prepared, lambda w: w == 0xf9400000 | (offset // 8) << 10 | cred << 5,
                         "TASK_CRED_USER_RETAIN_ARGUMENT")
    calls = [a for a in _calls(view, prepared, "refcount_inc_checked") if loaded < a]
    _need(bool(calls), "TASK_CRED_USER_RETAIN")
    view.no_clobber(prepared, 0, loaded, calls[0], "TASK_CRED_USER_RETAIN_FORWARD")
    _need(saved < loaded, "TASK_CRED_USER_OWNER")
    anchored, container = _saved(view, released, 0)
    adjusted, _ = view.one([r for r in released if anchored < r[0] < at], lambda w:
                           w & 0xffe00fe0 == (0xb8400c00 | container << 5),
                           "TASK_CRED_USER_RCU_CONTAINER")
    _need(owner == container and adjusted < at, "TASK_CRED_USER_RCU_OWNER")
    _preserved_path(view, released, owner, adjusted, at)
    return offset


def _cred_security(view):
    rows = view.function("security_cred_free")
    saved, cred = _saved(view, rows, 0)
    freed = _call(view, rows, "kfree")
    at, _, offset = _load(view, [r for r in rows if saved < r[0] < freed], cred, dest=0)
    view.no_clobber(rows, 0, at, freed, "TASK_CRED_LSM_FREE_FORWARD")
    clear, _ = view.one(rows, lambda w: w == 0xf900001f | (offset // 8) << 10 | cred << 5,
                        "TASK_CRED_LSM_FREE_CLEAR")
    _need(freed < clear, "TASK_CRED_LSM_FREE_ORDER")
    prepared = view.function("prepare_creds")
    moved, new = _saved(view, prepared, 0)
    security = _call(view, prepared, "security_prepare_creds")
    zero, _ = view.one(prepared, lambda w: w == 0xf900001f | (offset // 8) << 10 | new << 5,
                       "TASK_CRED_LSM_PREPARE_CLEAR")
    _need(moved < zero < security, "TASK_CRED_LSM_PREPARE_ORDER")
    _mov_argument(view, prepared, security, new)
    return offset


def _ns_count(view):
    rows = view.function("switch_task_namespaces")
    released = _call(view, rows, "free_nsproxy")
    argument = [(a, w) for a, w in rows if a < released and w & 0xffe0ffff == 0xaa0003e0][-1]
    ns = (argument[1] >> 16) & 31
    view.word(argument[0]); view.no_clobber(rows, 0, argument[0], released, "TASK_CRED_NSPROXY_RELEASE")
    _atomic(view, rows, ns, True)
    copied = view.function("copy_namespaces")
    saved, task = _saved(view, copied, 1)
    loaded, pointer, _ = _load(view, [r for r in copied if r[0] < saved], 1)
    retained = _atomic(view, copied, pointer)
    _preserved_path(view, copied, pointer, loaded, retained)
    _need(loaded < saved, "TASK_CRED_NSPROXY_COPY_SOURCE")
    return 0


def _uid_getter(view, member):
    rows = view.function("__arm64_sys_get" + member)
    current_at, current = view.one(rows, lambda w: w & 0xffffffe0 == 0xd5384100, "TASK_CRED_ID_CURRENT")
    loaded, cred, task_offset = _load(view, rows, current & 31)
    read, value, offset = _load(view, [r for r in rows if loaded < r[0]], cred, 4)
    view.no_clobber(rows, current & 31, current_at, loaded, "TASK_CRED_ID_TASK")
    view.no_clobber(rows, cred, loaded, read, "TASK_CRED_ID_CREDENTIAL")
    view.exact(read + 4, 0x3100041f | value << 5, "TASK_CRED_ID_OVERFLOW_COMPARE")
    selected = view.word(read + 8)
    _need(selected & 0xffe0fc1f == 0x1a800000 and (selected >> 16) & 31 == value,
          "TASK_CRED_ID_RETURN_SELECTION")
    view.exact(read + 12, 0xd65f03c0, "TASK_CRED_ID_RETURN")
    return task_offset, offset


def _credential_reference(view):
    rows = view.function("get_task_cred")
    saved, task = _saved(view, rows, 0)
    entered, exited = _call(view, rows, "__rcu_read_lock"), _call(view, rows, "__rcu_read_unlock")
    loaded, cred, real_offset = _load(view, rows, task)
    read, value, usage = _load(view, rows, cred, 4)
    atomic, _ = view.one(rows, lambda w: w & 0xffe0ffe0 == (0x88e0fc00 | cred << 5),
                         "TASK_CRED_CREDENTIAL_CAS32")
    exclusive, _ = view.one(rows, lambda w: w & 0xffffffe0 == (0x885f7c00 | cred << 5),
                            "TASK_CRED_CREDENTIAL_EXCLUSIVE32")
    _need(usage == 0 and saved < entered < loaded < read < atomic < exited,
          "TASK_CRED_CREDENTIAL_REFERENCE_ORDER")
    checked = view.word(read + 4)
    _need(checked & 0xff00001f == (0x34000000 | value), "TASK_CRED_CREDENTIAL_REFERENCE_ZERO")
    view.one(rows, lambda w: w & 0xffffffe0 == (0x11000400 | value << 5),
             "TASK_CRED_CREDENTIAL_REFERENCE_INCREMENT")
    clear, word = view.one(rows, lambda w: w & 0xffc003ff == (0xb900001f | cred << 5),
                           "TASK_CRED_CREDENTIAL_RCU_CLEAR")
    non_rcu = ((word >> 10) & 4095) * 4
    ret, _ = view.one(rows, lambda w: w == 0xd65f03c0, "TASK_CRED_CREDENTIAL_RET")
    returned = _mov_argument(view, rows, ret, cred)
    _preserved_path(view, rows, cred, loaded, exclusive)
    _preserved_path(view, rows, cred, exclusive, returned)
    released = view.function("__put_cred")
    count_at, count, count_offset = _load(view, released, 0, 4)
    _need(count_offset == usage, "TASK_CRED_CREDENTIAL_RELEASE_SAME_COUNT")
    branch = view.word(count_at + 4)
    _need(branch & 0xff00001f == (0x35000000 | count), "TASK_CRED_CREDENTIAL_RELEASE_ZERO")
    target = count_at + 4 + _signed((branch >> 5) & 0x7ffff, 19) * 4
    view.exact(target, 0xd4210000, "TASK_CRED_CREDENTIAL_RELEASE_TRAP")
    adjusted, load = view.one(released, lambda w: w & 0xffe00fe0 == 0xb8400c00,
                              "TASK_CRED_NON_RCU_LOAD_ADVANCE")
    _need(_signed((load >> 12) & 511, 9) == non_rcu and read < clear,
          "TASK_CRED_NON_RCU_MATCHING_OFFSET")
    direct = _call(view, released, "put_cred_rcu")
    _need(adjusted < direct, "TASK_CRED_NON_RCU_DIRECT_RELEASE")
    return real_offset, usage, non_rcu


def _cap_output(view, member):
    rows = view.function("cap_capget")
    moved, task = _saved(view, rows, 0)
    entered, exited = _call(view, rows, "__rcu_read_lock"), _call(view, rows, "__rcu_read_unlock")
    loaded, cred, _ = _load(view, [r for r in rows if entered < r[0] < exited], task)
    argument = {"cap_effective": 1, "cap_inheritable": 2, "cap_permitted": 3}[member]
    saved, output = _saved(view, rows, argument)
    stored, word = view.one(rows, lambda w: w & 0xffffffe0 == (0xf9000000 | output << 5),
                            "TASK_CRED_CAP_OUTPUT_STORE")
    value = word & 31
    reads = [(a, w) for a, w in rows if loaded < a < stored and
             w & 0xffc003ff == (0xf9400000 | cred << 5 | value)]
    _need(bool(reads), "TASK_CRED_CAP_OUTPUT_LOAD")
    read, read_word = reads[-1]
    view.word(read)
    offset = ((read_word >> 10) & 4095) * 8
    _need(moved < entered < loaded < read < stored < exited and saved < stored,
          "TASK_CRED_CAP_OUTPUT_ORDER")
    view.no_clobber(rows, output, saved, stored, "TASK_CRED_CAP_OUTPUT_POINTER")
    view.no_clobber(rows, value, read, stored, "TASK_CRED_CAP_OUTPUT_VALUE")
    return offset


def _seccomp(view):
    mode_rows = view.function("prctl_get_seccomp")
    current_at, current = view.one(mode_rows, lambda w: w & 0xffffffe0 == 0xd5384100, "TASK_CRED_SECCOMP_CURRENT")
    read, word = view.one(mode_rows, lambda w: w & 0xffc003ff == (0xb9800000 | (current & 31) << 5),
                          "TASK_CRED_SECCOMP_MODE_RETURN")
    mode = ((word >> 10) & 4095) * 4
    _need(current_at < read, "TASK_CRED_SECCOMP_MODE_SOURCE")
    view.exact(read + 4, 0xd65f03c0, "TASK_CRED_SECCOMP_MODE_RET")
    get = view.function("get_seccomp_filter")
    loaded, pointer, filtered = _load(view, get, 0, dest=0)
    retained = _call(view, get, "refcount_inc_checked")
    _need(loaded < retained and pointer == 0, "TASK_CRED_SECCOMP_FILTER_RETAIN")
    view.no_clobber(get, 0, loaded, retained, "TASK_CRED_SECCOMP_FILTER_RETAIN_FORWARD")
    put = view.function("put_seccomp_filter")
    released = _call(view, put, "refcount_dec_and_test_checked")
    old_at, old, observed = _load(view, [r for r in put if r[0] < released], 0)
    _need(observed == filtered and old_at < released, "TASK_CRED_SECCOMP_FILTER_RELEASE_FIELD")
    _mov_argument(view, put, released, old)
    freed = _call(view, put, "kfree")
    _mov_argument(view, put, freed, old)
    _need(filtered > mode and (filtered - mode) % 8 == 0, "TASK_CRED_SECCOMP_EMBEDDED_RANGE")
    return mode, filtered - mode, filtered - mode + 8


def _prctl_case(view, option):
    rows = view.function("cap_task_prctl")
    sub_at, sub = view.one(rows, lambda w: w & 0xffc003e0 == 0x51000000, "TASK_CRED_PRCTL_OPTION_INDEX")
    index, first = sub & 31, (sub >> 10) & 4095
    compared, compare = view.one(rows, lambda w: w & 0xffc003ff == (0x7100001f | index << 5),
                                 "TASK_CRED_PRCTL_OPTION_BOUND")
    _need(first <= option <= first + ((compare >> 10) & 4095), "TASK_CRED_PRCTL_OPTION_RANGE")
    bound = view.word(compared + 8)
    _need(bound & 0xff00001f == 0x54000008, "TASK_CRED_PRCTL_OPTION_DEFAULT")
    lookup_at, lookup = view.one(rows, lambda w: w & 0xffe0fc00 == 0x38606800 and
                                 (w >> 16) & 31 == index, "TASK_CRED_PRCTL_TABLE_BYTE")
    table, relative = (lookup >> 5) & 31, lookup & 31
    page_at, page = view.one([r for r in rows if r[0] < lookup_at],
                             lambda w: w & 0x9f00001f == (0x90000000 | table), "TASK_CRED_PRCTL_TABLE_PAGE")
    add_at, add = view.one([r for r in rows if page_at < r[0] < lookup_at],
                           lambda w: w & 0xffc003ff == (0x91000000 | table << 5 | table),
                           "TASK_CRED_PRCTL_TABLE_ADDRESS")
    dispatch = view.word(lookup_at + 4)
    base = dispatch & 31
    _need(dispatch == 0x8b000800 | relative << 16 | base << 5 | base, "TASK_CRED_PRCTL_CASE_RELATIVE")
    base_at, base_word = view.one([r for r in rows if r[0] < lookup_at],
                                  lambda w: w & 0x9f00001f == (0x10000000 | base), "TASK_CRED_PRCTL_CASE_BASE")
    view.exact(lookup_at + 8 + 4, 0xd61f0000 | base << 5, "TASK_CRED_PRCTL_DISPATCH")
    table_at = _address(page_at, page) + ((add >> 10) & 4095)
    _need(0 <= table_at + option - first < len(view.image), "TASK_CRED_PRCTL_TABLE_BOUNDS")
    start = _address(base_at, base_word) + view.image[table_at + option - first] * 4
    _need(start in dict(rows), "TASK_CRED_PRCTL_CASE_BOUNDS")
    view.no_clobber(rows, index, sub_at, lookup_at, "TASK_CRED_PRCTL_INDEX")
    view.no_clobber(rows, table, page_at, add_at, "TASK_CRED_PRCTL_TABLE_BASE")
    view.no_clobber(rows, table, add_at, lookup_at, "TASK_CRED_PRCTL_TABLE")
    current_at, current = view.one([r for r in rows if r[0] < lookup_at],
                                  lambda w: w & 0xffffffe0 == 0xd5384100, "TASK_CRED_PRCTL_CURRENT")
    loaded, cred, _ = _load(view, [r for r in rows if current_at < r[0] < lookup_at], current & 31)
    view.no_clobber(rows, cred, loaded, lookup_at + 12, "TASK_CRED_PRCTL_CREDENTIAL")
    return rows, start, cred


def _securebits(view):
    rows, start, cred = _prctl_case(view, 27)
    word = view.word(start)
    _need(word & 0xffc003ff == (0xb9400000 | cred << 5), "TASK_CRED_SECUREBITS_RETURN")
    ret, _ = view.one(rows, lambda w: w == 0xd65f03c0, "TASK_CRED_PRCTL_RET")
    _preserved_path(view, rows, 0, start, ret)
    return ((word >> 10) & 4095) * 4


def _cap_bset(view):
    rows, start, cred = _prctl_case(view, 23)
    moved, capability = _saved(view, rows, 1)
    compared = view.word(start)
    _need(compared & 0xffc003ff == (0xf100001f | capability << 5), "TASK_CRED_BSET_CAP_BOUND")
    branch = view.word(start + 4)
    _need(branch & 0xff00001f == 0x54000008, "TASK_CRED_BSET_CAP_DEFAULT")
    last = (compared >> 10) & 4095
    shifted = view.word(start + 8)
    index = shifted & 31
    _need(shifted == 0xd343fc00 | capability << 5 | index, "TASK_CRED_BSET_WORD_INDEX_SHIFT")
    view.exact(start + 12, 0x927ee800 | index << 5 | index, "TASK_CRED_BSET_WORD_INDEX_MASK")
    added = view.word(start + 16)
    base = added & 31
    _need(added == 0x8b000000 | index << 16 | cred << 5 | base, "TASK_CRED_BSET_WORD_ADDRESS")
    read = view.word(start + 20)
    value = read & 31
    _need(read & 0xffc003e0 == (0xb9400000 | base << 5), "TASK_CRED_BSET_WORD_LOAD")
    offset = ((read >> 10) & 4095) * 4
    view.exact(start + 24, 0x1ac02400 | capability << 16 | value << 5 | value, "TASK_CRED_BSET_BIT_SHIFT")
    view.exact(start + 28, 0x12000000 | value << 5, "TASK_CRED_BSET_BIT_RETURN")
    _need(moved < start and last < 4096, "TASK_CRED_BSET_INPUT")
    return offset, (last // 32 + 1) * 4


def _cap_ambient(view):
    rows, start, _ = _prctl_case(view, 47)
    _, command = _saved(view, rows, 1)
    compared, _ = view.one([r for r in rows if start <= r[0] < start + 16],
                           lambda w: w == 0xf100101f | command << 5, "TASK_CRED_AMBIENT_CLEAR_ALL_OPTION")
    prepared = [at for at in _calls(view, rows, "prepare_creds") if at > compared][0]
    next_branch = next(at for at, word in rows if prepared < at and word & 0xfc000000 == 0x14000000)
    clear, word = view.one([r for r in rows if prepared < r[0] < next_branch],
                           lambda w: w & 0xffc003ff == 0xf900001f, "TASK_CRED_AMBIENT_CLEAR_ALL64")
    view.no_clobber(rows, 0, prepared, clear, "TASK_CRED_AMBIENT_PREPARED_CREDENTIAL")
    return ((word >> 10) & 4095) * 8


def _user_ns(view):
    rows = view.function("cap_capable")
    loaded, pointer, offset = _load(view, rows, 0)
    view.exact(loaded + 4, 0xeb01001f | pointer << 5, "TASK_CRED_USER_NAMESPACE_ARGUMENT_COMPARE")
    view.no_clobber(rows, 0, rows[0][0] - 4, loaded, "TASK_CRED_USER_NAMESPACE_CREDENTIAL")
    return offset


def _groups(view):
    rows = view.function("set_groups")
    loaded, old, offset = _load(view, rows, 0)
    moved, cred = _saved(view, rows, 0)
    saved, new = _saved(view, rows, 1)
    old_count = _atomic(view, rows, old, True)
    new_count = _atomic(view, rows, new)
    stored, _ = view.one(rows, lambda w: w == 0xf9000000 | (offset // 8) << 10 | cred << 5 | new,
                         "TASK_CRED_GROUPS_PUBLICATION")
    _preserved_path(view, rows, old, loaded, old_count)
    _preserved_path(view, rows, new, saved, new_count)
    _preserved_path(view, rows, new, new_count + 12, stored)
    _need(moved < stored, "TASK_CRED_GROUPS_CREDENTIAL")
    allocated = view.function("groups_alloc")
    shifted, word = view.one(allocated, lambda w: w & 0xffffffe0 == 0x531e7400, "TASK_CRED_GROUPS_ELEMENT_SCALE")
    size_at, size = view.one(allocated, lambda w: w & 0xffc003e0 == (0x11000000 | (word & 31) << 5),
                             "TASK_CRED_GROUPS_HEADER_EXTENT")
    header = (size >> 10) & 4095
    initialized, _ = view.one(allocated, lambda w: w & 0xffffffe0 == 0xb9000000,
                               "TASK_CRED_GROUPS_REFERENCE_INITIALIZATION")
    _need(shifted < size_at < initialized and header >= 4, "TASK_CRED_GROUPS_ALLOCATION_ORDER")
    return offset, header


def _saved_id(view, group):
    rows = view.function("__do_sys_getresgid" if group else "__do_sys_getresuid")
    current_at, current = view.one(rows, lambda w: w & 0xffffffe0 == 0xd5384100, "TASK_CRED_SAVED_ID_CURRENT")
    credentials = [(a, w) for a, w in rows[:6] if current_at < a and
                   w & 0xffc003e0 == (0xf9400000 | (current & 31) << 5)]
    _need(bool(credentials), "TASK_CRED_SAVED_ID_CREDENTIAL")
    loaded, credential_word = credentials[0]
    view.word(loaded)
    cred = credential_word & 31
    _, real = _uid_getter(view, "gid" if group else "uid")
    _, effective = _uid_getter(view, "egid" if group else "euid")
    fields = [(a, w) for a, w in rows[:12] if loaded < a and
              w & 0xffc003e0 == (0xb9400000 | cred << 5) and ((w >> 10) & 4095) * 4 not in (real, effective)]
    _need(len(fields) == 1, "TASK_CRED_SAVED_ID_THIRD_VALUE")
    at, word = fields[0]
    value, offset = word & 31, ((word >> 10) & 4095) * 4
    compare, _ = view.one(rows, lambda w: w == 0x3100041f | value << 5, "TASK_CRED_SAVED_ID_OVERFLOW")
    selected = view.word(compare + 4)
    mapped = selected & 31
    _need(selected & 0xffe0fc00 == 0x1a800000 and (selected >> 16) & 31 == value,
          "TASK_CRED_SAVED_ID_MAPPING")
    pointers = [(a, w) for a, w in rows if w & 0xffffffe0 == 0x9a9f0040]
    candidates = []
    for pointer_at, pointer_word in pointers:
        pointer = pointer_word & 31
        for store_at, store in rows:
            if pointer_at >= store_at or store != 0xb9000000 | pointer << 5 | mapped:
                continue
            try:
                _preserved_path(view, rows, mapped, compare + 4, store_at)
                _preserved_path(view, rows, pointer, pointer_at, store_at)
            except ValueError:
                continue
            view.word(pointer_at); view.word(store_at)
            candidates.append(store_at)
    _need(len(candidates) == 1 and current_at < at < compare, "TASK_CRED_SAVED_ID_THIRD_OUTPUT")
    view.word(at)
    return offset


# Integration fragment for scripts/runtime_field_task_cred.py.
# Uses its existing _View/_Image/_need/_signed, _call/_calls, _saved,
# _load/_add/_branch/_address/_mov_argument/_preserved_path helpers.
# No capstone, source tree, C layout table, fixed field offset, or Image hash dependency.


def _called_named_body(view, rows, name):
    spelling = view.spelling(name)
    bodies = set(view.symbols.all_offsets(spelling))
    _need(bool(bodies), "TASK_CRED_CALLED_BODY:" + name)
    targets = {at: at for at in bodies}
    canonical = set(view.symbols.all_offsets(spelling + ".cfi_jt"))
    _need(len(canonical) <= 1, "TASK_CRED_CALLED_CANONICAL:" + name)
    for at in canonical:
        branch_at = at + 4 if view.word(at) in (0xd503245f, 0xd50324df) else at
        word = view.word(branch_at)
        body = _branch(branch_at, word)
        _need(word & 0xfc000000 == 0x14000000 and body in bodies,
              "TASK_CRED_CALLED_CANONICAL_TARGET:" + name)
        targets[at] = body
    found = [(at, targets[_branch(at, word)]) for at, word in rows
             if word & 0xfc000000 == 0x94000000 and _branch(at, word) in targets]
    _need(len(found) == 1, "TASK_CRED_CALLED_BODY_UNIQUE:" + name)
    called, body = found[0]
    view.word(called)
    _need(spelling in view.symbols.names_at(body), "TASK_CRED_CALLED_BODY_NAME:" + name)
    stop = view.symbols.next_offset(body)
    _need(stop is not None, "TASK_CRED_CALLED_BODY_END:" + name)
    return called, view.window(body, stop)


def _thread_flags(view):
    rows = view.function("signal_wake_up_state")
    moved, task = _saved(view, rows, 0)
    at, word = view.one(rows, lambda w: w & 0xffffffe0 == (0xc85f7c00 | task << 5),
                        "TASK_CRED_THREAD_FLAG_SET64")
    value = word & 31
    view.exact(at + 4, 0xb2400000 | value << 5 | value, "TASK_CRED_THREAD_SIGNAL_BIT_SET")
    store = view.word(at + 8)
    _need(store & 0xffe0ffff == (0xc8007c00 | task << 5 | value), "TASK_CRED_THREAD_FLAG_SET_STORE64")
    status = (store >> 16) & 31
    view.exact(at + 12, 0x35000000 | ((-3 & 0x7ffff) << 5) | status, "TASK_CRED_THREAD_FLAG_SET_RETRY")
    _preserved_path(view, rows, task, moved, at)
    # The exclusive operand is the saved task argument itself, with no displacement.
    offset = 0
    recalc = view.function("recalc_sigpending")
    current_at, current_word = view.one(recalc, lambda w: w & 0xffffffe0 == 0xd5384100,
                                       "TASK_CRED_THREAD_FLAG_CLEAR_CURRENT")
    current = current_word & 31
    cleared = []
    for clear, load in recalc:
        if load & 0xffffffe0 != (0xc85f7c00 | current << 5):
            continue
        value = load & 31
        change = view.word(clear + 4, False)
        if change & 0xffe0ffff != (0x8a200000 | value << 5 | value):
            continue
        bit = (change >> 16) & 31
        ones = [a for a, w in recalc if a < clear and w == (0x52800020 | bit)]
        _need(bool(ones), "TASK_CRED_THREAD_SIGNAL_BIT_CLEAR")
        one_at = ones[-1]
        store = view.word(clear + 8)
        _need(store & 0xffe0ffff == (0xc8007c00 | current << 5 | value), "TASK_CRED_THREAD_FLAG_CLEAR_STORE64")
        status = (store >> 16) & 31
        view.exact(clear + 12, 0x35000000 | ((-3 & 0x7ffff) << 5) | status, "TASK_CRED_THREAD_FLAG_CLEAR_RETRY")
        view.word(clear); view.word(clear + 4)
        _preserved_path(view, recalc, current, current_at, clear)
        _preserved_path(view, recalc, bit, one_at, clear)
        cleared.append(clear)
    _need(len(cleared) == 1, "TASK_CRED_THREAD_SIGNAL_CLEAR_UNIQUE")
    resume = view.function("do_notify_resume")
    current_at, current_word = view.one(resume, lambda w: w & 0xffffffe0 == 0xd5384100,
                                       "TASK_CRED_THREAD_RESUME_CURRENT")
    current = current_word & 31
    reads = [(at, w) for at, w in resume if at > current_at and
             w & 0xffffffe0 == (0xf9400000 | current << 5)]
    _need(bool(reads), "TASK_CRED_THREAD_RESUME_FLAGS64")
    for at, _ in reads:
        view.word(at)
        _preserved_path(view, resume, current, current_at, at)
    returned = view.function("ret_to_user")
    read, load = view.one(returned, lambda w: w & 0xffc00000 == 0xf9400000,
                         "TASK_CRED_THREAD_RETURN_FLAGS64")
    base, value = (load >> 5) & 31, load & 31
    _need(((load >> 10) & 4095) * 8 == offset, "TASK_CRED_THREAD_RETURN_FLAGS_OFFSET")
    mask = view.word(read + 4)
    masked = mask & 31
    _need(mask == (0x92401400 | value << 5 | masked), "TASK_CRED_THREAD_RETURN_WORK_MASK")
    pending = view.word(read + 8)
    _need(pending & 0xff00001f == (0xb5000000 | masked), "TASK_CRED_THREAD_RETURN_WORK_TEST")
    target = read + 8 + _signed((pending >> 5) & 0x7ffff, 19) * 4
    _need(target == view.symbol("work_pending"), "TASK_CRED_THREAD_RETURN_WORK_TARGET")
    _call(view, view.function("work_pending"), "do_notify_resume")
    entry = view.function("el0_sync")
    entered, _ = view.one(entry, lambda w: w == (0xd5184100 | base), "TASK_CRED_THREAD_ENTRY_CURRENT")
    entry_reads = [(at, w) for at, w in entry if at < entered and
                   w & 0xffffffe0 == (0xf9400000 | base << 5)]
    _need(bool(entry_reads), "TASK_CRED_THREAD_ENTRY_FLAGS64")
    for at, _ in entry_reads:
        view.word(at)
    return offset


def _thread_preempt(view):
    locked = view.function("_raw_spin_lock")
    current_at, word = view.one(locked, lambda w: w & 0xffffffe0 == 0xd5384100,
                               "TASK_CRED_PREEMPT_LOCK_CURRENT")
    current = word & 31
    loaded, value, offset = _load(view, locked, current, 4)
    view.no_clobber(locked, current, current_at, loaded, "TASK_CRED_PREEMPT_LOCK_BASE")
    view.exact(loaded + 4, 0x11000400 | value << 5 | value, "TASK_CRED_PREEMPT_INCREMENT32")
    view.exact(loaded + 8, 0xb9000000 | (offset // 4) << 10 | current << 5 | value,
               "TASK_CRED_PREEMPT_WRITE32")
    unlocked = view.function("_raw_spin_unlock")
    current_at, word = view.one(unlocked, lambda w: w & 0xffffffe0 == 0xd5384100,
                               "TASK_CRED_PREEMPT_UNLOCK_CURRENT")
    current = word & 31
    read = current_at + 4
    load = view.word(read)
    _need(load & 0xffc003e0 == (0xf9400000 | current << 5) and
          ((load >> 10) & 4095) * 8 == offset, "TASK_CRED_PREEMPT_COMBINED_READ64")
    value = load & 31
    view.exact(read + 4, 0xf1000400 | value << 5 | value, "TASK_CRED_PREEMPT_COMBINED_SUB64")
    view.exact(read + 8, 0xb9000000 | (offset // 4) << 10 | current << 5 | value,
               "TASK_CRED_PREEMPT_LOW_WRITE32")
    called = _call(view, unlocked, "preempt_schedule")
    branch = view.word(read + 12)
    _need(branch & 0xff00001f == 0x54000000 and
          read + 12 + _signed((branch >> 5) & 0x7ffff, 19) * 4 == called,
          "TASK_CRED_PREEMPT_COMBINED_ZERO_SCHEDULE")
    _need(offset % 8 == 0, "TASK_CRED_PREEMPT_COMBINED_ALIGNMENT")
    view.exact(read + 16, 0xf9400000 | (offset // 8) << 10 | current << 5 | current,
               "TASK_CRED_PREEMPT_RECHECK64")
    branch = view.word(read + 20)
    _need(branch & 0xff00001f == (0xb4000000 | current) and
          read + 20 + _signed((branch >> 5) & 0x7ffff, 19) * 4 == called,
          "TASK_CRED_PREEMPT_RECHECK_ZERO_SCHEDULE")
    resched = view.function("resched_curr")
    at, word = view.one(resched, lambda w: w & 0xffffffe0 == 0xd5384100,
                        "TASK_CRED_PREEMPT_RESCHED_CURRENT")
    current = word & 31
    upper, store = view.one(resched, lambda w: w & 0xffc003ff == (0xb900001f | current << 5),
                            "TASK_CRED_PREEMPT_RESCHED_HIGH_CLEAR32")
    _need(((store >> 10) & 4095) * 4 == offset + 4, "TASK_CRED_PREEMPT_HIGH_HALF")
    view.no_clobber(resched, current, at, upper, "TASK_CRED_PREEMPT_RESCHED_BASE")
    return offset


def _thread_info(view):
    flags, preempt = _thread_flags(view), _thread_preempt(view)
    switched = view.function("cpu_switch_to")
    written, _ = view.one(switched, lambda w: w == 0xd5184101, "TASK_CRED_THREAD_NEXT_CURRENT")
    view.no_clobber(switched, 1, switched[0][0] - 4, written, "TASK_CRED_THREAD_NEXT_TASK_BASE")
    rows = view.function("__switch_to")
    saved, task = _saved(view, rows, 1)
    called = _call(view, rows, "cpu_switch_to")
    forward, _ = view.one([r for r in rows if r[0] < called],
                          lambda w: w == (0xaa0003e1 | task << 16), "TASK_CRED_THREAD_NEXT_TASK_FORWARD")
    view.no_clobber(rows, 1, forward, called, "TASK_CRED_THREAD_NEXT_TASK_ARGUMENT")
    _preserved_path(view, rows, task, saved, forward)
    limits = []
    for at, load in rows:
        if load & 0xffc003e0 != (0xf9400000 | task << 5):
            continue
        value = load & 31
        if view.word(at + 4, False) == (0xb100041f | value << 5):
            view.word(at); view.word(at + 4)
            _preserved_path(view, rows, task, saved, at)
            limits.append(((load >> 10) & 4095) * 8)
    _need(len(limits) == 1, "TASK_CRED_THREAD_ADDR_LIMIT64")
    exited = view.function("finish_ret_to_user")
    at, word = view.one(exited, lambda w: w & 0xffffffe0 == 0xd5384100, "TASK_CRED_THREAD_TTBR_CURRENT")
    current = word & 31
    load = view.word(at + 4)
    _need(load & 0xffc003e0 == (0xf9400000 | current << 5), "TASK_CRED_THREAD_TTBR_READ64")
    value, ttbr = load & 31, ((load >> 10) & 4095) * 8
    written, _ = view.one(exited, lambda w: w == (0xd5182000 | value), "TASK_CRED_THREAD_TTBR_HARDWARE")
    _need(at + 4 < written, "TASK_CRED_THREAD_TTBR_ORDER")
    view.no_clobber(exited, value, at + 4, written, "TASK_CRED_THREAD_TTBR_VALUE")
    offsets = sorted((flags, limits[0], ttbr, preempt))
    _need(offsets[0] == 0 and all(b == a + 8 for a, b in zip(offsets, offsets[1:])),
          "TASK_CRED_THREAD_FOUR_WORD_PREFIX")
    return flags, preempt, offsets[-1] + 8


def _mmap_lock(view):
    allocated = view.function("mm_alloc")
    moved, mm = _saved(view, allocated, 0)
    called, rows = _called_named_body(view, allocated, "mm_init")
    forwarded = _mov_argument(view, allocated, called, mm)
    _preserved_path(view, allocated, mm, moved, forwarded)
    saved_at, owner = _saved(view, rows, 0)
    initialized = _call(view, rows, "__init_rwsem")
    at, _, offset = _add(view, [r for r in rows if r[0] < initialized], 0, dest=0)
    view.no_clobber(rows, 0, rows[0][0] - 4, at, "TASK_CRED_MMAP_INIT_OWNER")
    view.no_clobber(rows, 0, at, initialized, "TASK_CRED_MMAP_INIT_ARGUMENT")
    name_at, page = view.one([r for r in rows if r[0] < initialized],
                             lambda w: w & 0x9f00001f == 0x90000001, "TASK_CRED_MMAP_INIT_NAME_PAGE")
    add_at, add = view.one([r for r in rows if name_at < r[0] < initialized],
                           lambda w: w & 0xffc003ff == 0x91000021, "TASK_CRED_MMAP_INIT_NAME_ADD")
    name = _address(name_at, page) + ((add >> 10) & 4095)
    names = (b"&mm->mmap_sem\0", b"&mm->mmap_lock\0")
    _need(any(0 <= name <= len(view.image) - len(text) and view.image[name:name + len(text)] == text for text in names),
          "TASK_CRED_MMAP_INIT_NAME")
    view.no_clobber(rows, 1, name_at, add_at, "TASK_CRED_MMAP_NAME_BASE")
    view.no_clobber(rows, 1, add_at, initialized, "TASK_CRED_MMAP_NAME_ARGUMENT")
    consumed = view.function("arm64_notify_segfault")
    acquired, released = _call(view, consumed, "down_read"), _call(view, consumed, "__up_read")
    current_at, current_word = view.one(consumed, lambda w: w & 0xffffffe0 == 0xd5384100,
                                       "TASK_CRED_MMAP_CURRENT")
    current = current_word & 31
    mm_offset = _task_mm(view)[0]
    previous = current_at
    for call in (acquired, released):
        interval = [r for r in consumed if previous < r[0] < call]
        address_at, address_word = view.one(interval, lambda w: w & 0xffc0001f == 0x91000000,
                                            "TASK_CRED_MMAP_CALL_MEMBER_ADDRESS")
        pointer = (address_word >> 5) & 31
        observed_lock = (address_word >> 10) & 4095
        loaded, _, observed = _load(view, [r for r in interval if r[0] < address_at], current, dest=pointer)
        _need(observed == mm_offset and observed_lock == offset, "TASK_CRED_MMAP_SAME_MM_AND_LOCK")
        view.no_clobber(consumed, current, current_at, loaded, "TASK_CRED_MMAP_CURRENT_LIFETIME")
        view.no_clobber(consumed, pointer, loaded, address_at, "TASK_CRED_MMAP_POINTER")
        view.no_clobber(consumed, 0, address_at, call, "TASK_CRED_MMAP_CALL_ARGUMENT")
        previous = call
    wrapper = view.function("up_read")
    inner = _call(view, wrapper, "__up_read")
    view.no_clobber(wrapper, 0, wrapper[0][0] - 4, inner, "TASK_CRED_MMAP_UP_READ_FORWARD")
    init = view.function("__init_rwsem")
    init_saved, sem = _saved(view, init, 0)
    zero64 = [(a, ((w >> 10) & 4095) * 8) for a, w in init if w & 0xffc003ff == 0xf900001f]
    zero32 = [(a, ((w >> 10) & 4095) * 4) for a, w in init if w & 0xffc003ff == 0xb900001f]
    _need(len(zero64) == len(zero32) == 2, "TASK_CRED_MMAP_RWSEM_INITIAL_FIELDS")
    down = view.function("down_read")
    first_branch = min(a for a, w in down if w & 0xfc000000 == 0x14000000)
    argument_at, argument_word = view.one([r for r in down if r[0] < first_branch],
                                         lambda w: w & 0xffffffe0 == 0xaa0003e0,
                                         "TASK_CRED_MMAP_DOWN_ARGUMENT")
    view.no_clobber(down, 0, down[0][0] - 4, argument_at, "TASK_CRED_MMAP_DOWN_INPUT")
    pointer = argument_word & 31
    owner_at, _, owner_offset = _load(view, down, pointer)
    # Follow this Image's selected non-LSE branch, which lives beyond the function symbol.
    at = argument_at + 4
    seen = set()
    while view.word(at, False) & 0xfc000000 == 0x14000000:
        _need(at not in seen and len(seen) < 16, "TASK_CRED_MMAP_DOWN_BRANCH_CHAIN")
        seen.add(at)
        at = _branch(at, view.word(at))
    view.exact(at, 0xf9800011 | pointer << 5, "TASK_CRED_MMAP_DOWN_COUNT_PREFETCH")
    count = view.word(at + 4)
    _need(count & 0xffffffe0 == (0xc85ffc00 | pointer << 5), "TASK_CRED_MMAP_DOWN_COUNT64")
    value = count & 31
    view.exact(at + 8, 0x91040000 | value << 5 | value, "TASK_CRED_MMAP_DOWN_READ_BIAS64")
    store = view.word(at + 12)
    _need(store & 0xffe0ffff == (0xc8007c00 | pointer << 5 | value), "TASK_CRED_MMAP_DOWN_COUNT_STORE64")
    status = (store >> 16) & 31
    view.exact(at + 16, 0x35000000 | ((-3 & 0x7ffff) << 5) | status, "TASK_CRED_MMAP_DOWN_COUNT_RETRY")
    jump = view.word(at + 20)
    _need(jump & 0xfc000000 == 0x14000000 and _branch(at + 20, jump) in {a for a, _ in down},
          "TASK_CRED_MMAP_DOWN_COUNT_RETURN")
    extended = down + [(a, view.word(a, False)) for a in range(at, at + 24, 4)]
    _preserved_path(view, extended, pointer, argument_at, owner_at)
    up = view.function("__up_read")
    up_first_branch = min(a for a, w in up if w & 0xfc000000 == 0x14000000)
    up_saved, up_sem = _saved(view, [r for r in up if r[0] < up_first_branch], 0)
    _, _, up_owner = _load(view, up, up_sem)
    _need(up_owner == owner_offset and {v for _, v in zero64} == {0, owner_offset},
          "TASK_CRED_MMAP_RWSEM_COUNT_OWNER64")
    list_at, link, list_offset = _add(view, init, 0)
    links = [(a, ((w >> 10) & 4095) * 8) for a, w in init
             if w & 0xffc003ff == (0xf9000000 | link)]
    _need(len(links) == 2 and {v for _, v in links} == {list_offset, list_offset + 8} and
          min(v for _, v in zero32) == max(v for _, v in zero64) + 8 and
          max(v for _, v in zero32) + 4 == list_offset,
          "TASK_CRED_MMAP_RWSEM_WAIT_FIELDS")
    helper = _call(view, up, "rwsem_unset_inherit_ux")
    _mov_argument(view, up, helper, up_sem)
    tail = view.function("rwsem_unset_inherit_ux")
    read, _, tail_offset = _load(view, tail, 0)
    tail_saved, tail_sem = _saved(view, tail, 0)
    clear, _ = view.one(tail, lambda w: w == (0xf900001f | (tail_offset // 8) << 10 | tail_sem << 5),
                         "TASK_CRED_MMAP_RWSEM_TAIL_CLEAR64")
    _need(read < tail_saved < clear and tail_offset >= list_offset + 16,
          "TASK_CRED_MMAP_RWSEM_TAIL_LIFETIME")
    _preserved_path(view, tail, tail_sem, tail_saved, clear)
    initialized_tail, _ = view.one(init, lambda w: w == (0xf900001f | (tail_offset // 8) << 10 | sem << 5),
                                    "TASK_CRED_MMAP_RWSEM_TAIL_INIT64")
    _preserved_path(view, init, sem, init_saved, initialized_tail)
    for at, _ in zero64 + zero32 + links:
        view.word(at)
    # Span ends at a live initialized/consumed word; it is not a complete C sizeof.
    return offset, tail_offset + 8



# Integration fragment for runtime_field_task_cred.py. Uses existing private helpers.
# Add supported names and dispatch/owner mappings shown at the end. No capstone.


def _task_rcu(view):
    rows = view.function("put_task_struct_rcu_user")
    checked = _call(view, rows, "refcount_dec_and_test_checked")
    added, head, offset = _add(view, [r for r in rows if r[0] < checked], 0)
    _mov_argument(view, rows, checked, head)
    view.no_clobber(rows, 0, rows[0][0] - 4, added, "TASK_CRED_RCU_TASK_INPUT")
    _need(offset > 0 and 19 <= head <= 29, "TASK_CRED_RCU_REFERENCE_ADDRESS")

    wrapper = view.function("call_rcu")
    edge_at, edge = view.one(wrapper, lambda w: w & 0xfc000000 == 0x94000000,
                             "TASK_CRED_RCU_WRAPPER_DIRECT_EDGE")
    helper = _branch(edge_at, edge)
    _need(view.symbols.is_symbol_start(helper), "TASK_CRED_RCU_HELPER_ENTRY")
    stop = view.symbols.next_offset(helper)
    _need(stop is not None, "TASK_CRED_RCU_HELPER_END")
    worker = view.window(helper, stop)
    view.no_clobber(wrapper, 0, wrapper[0][0] - 4, edge_at, "TASK_CRED_RCU_WRAPPER_HEAD")
    view.no_clobber(wrapper, 1, wrapper[0][0] - 4, edge_at, "TASK_CRED_RCU_WRAPPER_CALLBACK")
    view.exact(edge_at - 4, 0x2a1f03e2, "TASK_CRED_RCU_WRAPPER_LAZY_ZERO")
    producers = [(at, word) for at, word in rows if at > checked and
                 word & 0xfc000000 == 0x94000000 and _branch(at, word) == helper]
    _need(len(producers) == 1, "TASK_CRED_RCU_PRODUCER_EDGE_UNIQUE")
    queued = producers[0][0]; view.word(queued)
    forward = _mov_argument(view, rows, queued, head)
    _preserved_path(view, rows, head, added, forward)
    gate = view.word(checked + 4)
    _need(gate & 0xfff8001f == 0x36000000 and
          checked + 4 + _signed((gate >> 5) & 0x3fff, 14) * 4 == queued + 4,
          "TASK_CRED_RCU_ZERO_GATE")

    callback = view.spelling("delayed_put_task_struct")
    body = _Image.symbol(view, callback)
    targets = {body}
    canonical = set(view.symbols.all_offsets(callback + ".cfi_jt"))
    _need(len(canonical) <= 1, "TASK_CRED_RCU_CALLBACK_CANONICAL_UNIQUE")
    for at in canonical:
        first = view.word(at)
        branch_at = at + 4 if first in (0xd503245f, 0xd50324df) else at
        word = view.word(branch_at)
        _need(word & 0xfc000000 == 0x14000000 and _branch(branch_at, word) == body,
              "TASK_CRED_RCU_CALLBACK_CANONICAL_TARGET")
        targets.add(at)
    cb_add, cb_word = view.one([r for r in rows if checked < r[0] < queued],
                               lambda w: w & 0xffc003ff == 0x91000021,
                               "TASK_CRED_RCU_CALLBACK_ADD")
    cb_page, cb_page_word = view.one([r for r in rows if checked < r[0] < cb_add],
                                    lambda w: w & 0x9f00001f == 0x90000001,
                                    "TASK_CRED_RCU_CALLBACK_PAGE")
    _need(_address(cb_page, cb_page_word) + ((cb_word >> 10) & 4095) in targets,
          "TASK_CRED_RCU_CALLBACK_IDENTITY")
    view.no_clobber(rows, 1, cb_page, cb_add, "TASK_CRED_RCU_CALLBACK_BASE")
    view.no_clobber(rows, 1, cb_add, queued, "TASK_CRED_RCU_CALLBACK_FORWARD")
    view.exact(queued - 4, 0x2a1f03e2, "TASK_CRED_RCU_PRODUCER_LAZY_ZERO")

    delayed = view.function("delayed_put_task_struct")
    inverse, inverse_word = view.one(delayed, lambda w: w & 0xffc003e0 == 0xd1000000,
                                     "TASK_CRED_RCU_CONTAINER_INVERSE")
    task = inverse_word & 31
    _need(((inverse_word >> 10) & 4095) == offset and 19 <= task <= 29,
          "TASK_CRED_RCU_CONTAINER_OFFSET")
    freed = _call(view, delayed, "__put_task_struct")
    argument = _mov_argument(view, delayed, freed, task)
    _preserved_path(view, delayed, task, inverse, argument)

    first_call = min(at for at, word in worker if word & 0xfc000000 == 0x94000000)
    saved_at, saved_head = _saved(view, [r for r in worker if r[0] < first_call], 0)
    initialized, _ = view.one(worker, lambda w: w == (0xa900041f | saved_head << 5),
                              "TASK_CRED_RCU_NEXT_CALLBACK_PAIR64")
    _need(saved_at < initialized, "TASK_CRED_RCU_HEAD_INITIALIZATION_ORDER")
    view.no_clobber(worker, 0, worker[0][0] - 4, saved_at, "TASK_CRED_RCU_HELPER_HEAD_INPUT")
    view.no_clobber(worker, 1, worker[0][0] - 4, initialized, "TASK_CRED_RCU_HELPER_CALLBACK_INPUT")
    view.no_clobber(worker, saved_head, saved_at, initialized, "TASK_CRED_RCU_HELPER_HEAD")
    enqueue = _call(view, worker, "rcu_segcblist_enqueue")
    view.exact(enqueue - 4, 0xaa0003e1 | saved_head << 16, "TASK_CRED_RCU_ENQUEUE_HEAD")
    _preserved_path(view, worker, saved_head, initialized, enqueue - 4)
    queue = view.function("rcu_segcblist_enqueue")
    view.one(queue, lambda w: w == 0xf900003f, "TASK_CRED_RCU_NEXT_NULL64")
    dequeued = view.function("rcu_cblist_dequeue")
    read, _, _ = _load(view, dequeued, 0, dest=0)
    view.one([r for r in dequeued if r[0] > read], lambda w: w & 0xffffffe0 == 0xf9400000,
             "TASK_CRED_RCU_NEXT_FOLLOW64")

    batch = view.function("rcu_do_batch")
    callbacks = []
    for pop in _calls(view, batch, "rcu_cblist_dequeue"):
        moved = view.word(pop + 4, False)
        if moved & 0xffffffe0 != 0xaa0003e0 or not 19 <= moved & 31 <= 29:
            continue
        current = moved & 31
        load_at, load_word = pop + 12, view.word(pop + 12, False)
        if load_word & 0xffffffe0 != (0xf9400400 | current << 5):
            continue
        function = load_word & 31
        invokes = [(at, word) for at, word in batch if at > load_at and
                   word == 0xd63f0000 | function << 5 and
                   view.word(at - 4, False) == (0xaa0003e0 | current << 16)]
        if len(invokes) != 1:
            continue
        invoked = invokes[0][0]
        clears = [(at, word) for at, word in batch if load_at < at < invoked and
                  word == 0xf900041f | current << 5]
        if len(clears) != 1:
            continue
        for at in (pop + 4, load_at, clears[0][0], invoked - 4, invoked):
            view.word(at)
        _preserved_path(view, batch, function, load_at, invoked)
        _preserved_path(view, batch, current, pop + 4, invoked)
        callbacks.append(invoked)
    _need(len(callbacks) == 1, "TASK_CRED_RCU_CALLBACK_CONSUMER")
    return offset


def _signal_links(view):
    released = view.function("__put_task_struct")
    saved_at, task = _saved(view, released, 0)
    checked = _call(view, released, "refcount_dec_and_test_checked")
    loaded, signal, signal_offset = _load(view, [r for r in released if saved_at < r[0] < checked], task)
    _mov_argument(view, released, checked, signal)
    frees = [at for at in _calls(view, released, "kmem_cache_free") if
             view.word(at - 4, False) == (0xaa0003e1 | signal << 16)]
    _need(len(frees) == 1, "TASK_CRED_SIGNAL_CACHE_FREE")
    freed = frees[0]
    page, cache_load = view.word(freed - 12), view.word(freed - 8)
    page_register = page & 31
    _need(page & 0x9f000000 == 0x90000000 and
          cache_load & 0xffc003ff == (0xf9400000 | page_register << 5),
          "TASK_CRED_SIGNAL_RELEASE_CACHE_GLOBAL")
    publication = _address(freed - 12, page) + ((cache_load >> 10) & 4095) * 8
    view.word(freed - 4)
    gate = view.word(checked + 4)
    _need(gate & 0xfff8001f == 0x36000000 and
          checked + 4 + _signed((gate >> 5) & 0x3fff, 14) * 4 == freed + 4,
          "TASK_CRED_SIGNAL_ZERO_GATE")
    _preserved_path(view, released, signal, loaded, freed - 4)
    signal_size = _named_slab(view, "signal_struct", "proc_caches_init", "copy_process", "signal_cache")
    initialized = view.function("proc_caches_init")
    identity = []
    for created in _calls(view, initialized, "kmem_cache_create"):
        base, store = view.word(created + 4, False), view.word(created + 8, False)
        if base & 0x9f000000 != 0x90000000 or store & 0xffc003ff != (0xf9000000 | (base & 31) << 5):
            continue
        if _address(created + 4, base) + ((store >> 10) & 4095) * 8 != publication:
            continue
        before = [r for r in initialized if r[0] < created]
        adds = [(at, word) for at, word in before if word & 0xffc003ff == 0x91000000]
        _need(bool(adds), "TASK_CRED_SIGNAL_CACHE_NAME_ADD")
        add_at, add_word = adds[-1]
        pages = [(at, word) for at, word in before if at < add_at and word & 0x9f00001f == 0x90000000]
        _need(bool(pages), "TASK_CRED_SIGNAL_CACHE_NAME_PAGE")
        name_at, name_page = pages[-1]
        name = _address(name_at, name_page) + ((add_word >> 10) & 4095)
        _need(view.image[name:name + 13] == b"signal_cache\0", "TASK_CRED_SIGNAL_RELEASE_NAMED_CACHE")
        for at in (created + 4, created + 8, add_at, name_at):
            view.word(at)
        identity.append(created)
    _need(len(identity) == 1, "TASK_CRED_SIGNAL_NAMED_RELEASE_GLOBAL")

    copy = view.function("copy_process")
    allocations = []
    for allocated in _calls(view, copy, "kmem_cache_alloc"):
        store = view.word(allocated + 4, False)
        if store & 0xffc0001f != 0xf9000000 or ((store >> 10) & 4095) * 8 != signal_offset:
            continue
        cache, base = view.word(allocated - 8, False), view.word(allocated - 12, False)
        if base & 0x9f000000 != 0x90000000 or cache & 0xffc003ff != (0xf9400000 | (base & 31) << 5):
            continue
        if _address(allocated - 12, base) + ((cache >> 10) & 4095) * 8 != publication:
            continue
        allocations.append((allocated, (store >> 5) & 31))
    _need(len(allocations) == 1, "TASK_CRED_SIGNAL_ALLOCATE_PUBLISH")
    allocated, copy_task = allocations[0]
    for at in (allocated - 12, allocated - 8, allocated + 4):
        view.word(at)
    duplicated = _call(view, copy, "dup_task_struct")
    next_call = min(at for at, word in copy if at > duplicated and word & 0xfc000000 == 0x94000000)
    duplicated_at, _ = view.one([r for r in copy if duplicated < r[0] < next_call],
                                lambda w: w == (0xaa0003e0 | copy_task),
                                "TASK_CRED_SIGNAL_TASK_ALLOCATION")
    next_call = min(at for at, word in copy if at > allocated and word & 0xfc000000 == 0x94000000)
    init = [r for r in copy if allocated < r[0] < next_call]
    pre_at, pre = view.one(init, lambda w: w & 0xffe00c00 == 0xf8000c00,
                           "TASK_CRED_SIGNAL_HEAD_PREINDEX_INIT")
    head = (pre >> 5) & 31; node = pre & 31
    head_offset = _signed((pre >> 12) & 511, 9)
    node_at, node_reg, node_offset = _add(view, [r for r in init if r[0] < pre_at], copy_task, node)
    source_at, _ = view.one([r for r in init if r[0] < pre_at], lambda w: w == (0xaa0003e0 | head),
                            "TASK_CRED_SIGNAL_HEAD_BASE_FROM_ALLOC")
    _need(head_offset > 0 and head_offset % 8 == 0 and head_offset + 16 <= signal_size,
          "TASK_CRED_SIGNAL_HEAD_EXTENT")
    view.exact(pre_at + 4, 0xf9000000 | ((head_offset + 8) // 8) << 10 | node,
               "TASK_CRED_SIGNAL_HEAD_PREV_INIT")
    for distance in (0, 8):
        at, _ = view.one(init, lambda w: w ==
                         (0xf9000000 | ((node_offset + distance) // 8) << 10 | copy_task << 5 | head),
                         "TASK_CRED_SIGNAL_NODE_INIT")
        _need(at > pre_at, "TASK_CRED_SIGNAL_NODE_HEAD_WRITEBACK")
        view.no_clobber(copy, head, pre_at, at, "TASK_CRED_SIGNAL_INITIAL_HEAD")
    view.no_clobber(copy, 0, allocated, pre_at + 4, "TASK_CRED_SIGNAL_ALLOCATED_INPUT")
    view.no_clobber(copy, head, source_at, pre_at, "TASK_CRED_SIGNAL_HEAD_BASE")
    view.no_clobber(copy, node, node_at, pre_at + 4, "TASK_CRED_SIGNAL_INITIAL_NODE")
    _preserved_path(view, copy, copy_task, duplicated_at, node_at)

    inserted = []
    for called in _calls(view, copy, "__list_add_valid"):
        sig = view.word(called - 28, False); node_add = view.word(called - 24, False)
        if sig & 0xffc003e0 != (0xf9400000 | copy_task << 5) or ((sig >> 10) & 4095) * 8 != signal_offset:
            continue
        sig_reg = sig & 31; node_reg = node_add & 31
        if node_add != (0x91000000 | node_offset << 10 | copy_task << 5 | node_reg):
            continue
        prev = view.word(called - 16, False) & 31; head_reg = view.word(called - 12, False) & 31
        expected = {
            -20: 0xaa0003e0 | node_reg << 16,
            -16: 0xf9400000 | ((head_offset + 8) // 8) << 10 | sig_reg << 5 | prev,
            -12: 0x91000000 | head_offset << 10 | sig_reg << 5 | head_reg,
            -8: 0xaa0003e2 | head_reg << 16, -4: 0xaa0003e1 | prev << 16,
            8: 0xf9000000 | (node_offset // 8) << 10 | copy_task << 5 | head_reg,
            12: 0xf9000000 | ((node_offset + 8) // 8) << 10 | copy_task << 5 | prev,
            16: 0xc89ffc00 | prev << 5 | node_reg,
            20: 0xf9000000 | ((head_offset + 8) // 8) << 10 | sig_reg << 5 | node_reg,
        }
        if any(view.word(called + delta, False) != word for delta, word in expected.items()):
            continue
        branch = view.word(called + 4)
        _need(branch & 0xfff8001f == 0x36000000, "TASK_CRED_SIGNAL_LIST_INSERT_GATE")
        for at in (called - 28, called - 24, *[called + d for d in expected]):
            view.word(at)
        _preserved_path(view, copy, copy_task, duplicated_at, called - 28)
        inserted.append(called)
    _need(len(inserted) == 1, "TASK_CRED_SIGNAL_LIST_TAIL_INSERT")

    exit_rows = view.function("__exit_signal")
    exit_saved, exit_task = _saved(view, exit_rows, 0)
    removed = []
    for called in _calls(view, exit_rows, "__list_del_entry_valid"):
        if view.word(called - 8, False) != (0x91000000 | node_offset << 10 | exit_task << 5):
            continue
        previous = view.word(called + 8, False) & 31; following = view.word(called + 12, False) & 31
        expected = {
            8: 0xf9400000 | ((node_offset + 8) // 8) << 10 | exit_task << 5 | previous,
            12: 0xf9400000 | (node_offset // 8) << 10 | exit_task << 5 | following,
            16: 0xf9000400 | following << 5 | previous,
            20: 0xf9000000 | previous << 5 | following,
        }
        if any(view.word(called + delta, False) != word for delta, word in expected.items()):
            continue
        view.word(called - 8)
        for delta in expected:
            view.word(called + delta)
        _preserved_path(view, exit_rows, exit_task, exit_saved, called - 8)
        removed.append(called)
    _need(len(removed) == 1, "TASK_CRED_SIGNAL_LIST_UNLINK")

    runtime = view.function("thread_group_cputime")
    runtime_saved, runtime_task = _saved(view, runtime, 0)
    first_current = min(at for at, word in runtime if word & 0xffffffe0 == 0xd5384100)
    _, _, runtime_signal = _load(view, [r for r in runtime if runtime_saved < r[0] < first_current], 0)
    _need(runtime_signal == signal_offset, "TASK_CRED_SIGNAL_RUNTIME_POINTER_FIELD")
    walked = []
    for at, word in runtime:
        if word & 0xffe00c00 != 0xf8400c00 or _signed((word >> 12) & 511, 9) != head_offset:
            continue
        base, current = (word >> 5) & 31, word & 31
        if view.word(at - 4, False) != (0xf9400000 | (signal_offset // 8) << 10 | runtime_task << 5 | base):
            continue
        view.exact(at + 4, 0xeb00001f | current << 16 | base << 5, "TASK_CRED_SIGNAL_LIST_EMPTY_COMPARE")
        steps = [(pos, value) for pos, value in runtime if pos > at and value == (0xf9400000 | current << 5 | current)]
        _need(len(steps) == 1, "TASK_CRED_SIGNAL_LIST_NEXT64")
        step = steps[0][0]
        view.exact(step + 4, 0xf9400000 | (signal_offset // 8) << 10 | runtime_task << 5 | base,
                   "TASK_CRED_SIGNAL_LIST_HEAD_RELOAD")
        view.exact(step + 8, 0x91000000 | head_offset << 10 | base << 5 | base,
                   "TASK_CRED_SIGNAL_LIST_HEAD_ADDRESS")
        view.exact(step + 12, 0xeb00001f | current << 16 | base << 5,
                   "TASK_CRED_SIGNAL_LIST_SENTINEL_COMPARE")
        back = view.word(step + 16)
        _need(back & 0xff00001f == 0x54000001 and
              step + 16 + _signed((back >> 5) & 0x7ffff, 19) * 4 == at + 12,
              "TASK_CRED_SIGNAL_LIST_BACKEDGE")
        for pos in (at - 4, at, step):
            view.word(pos)
        walked.append(at)
    _need(len(walked) == 1, "TASK_CRED_SIGNAL_LIST_RUNTIME_WALK")
    return signal_offset, node_offset, head_offset


def _comm(view):
    rows = view.function("__set_task_comm")
    moved, task = _saved(view, rows, 0)
    saved_source, source = _saved(view, rows, 1)
    locked, unlocked = _call(view, rows, "_raw_spin_lock"), _call(view, rows, "_raw_spin_unlock")
    lock_at, lock, lock_offset = _add(view, [r for r in rows if r[0] < moved], 0)
    _mov_argument(view, rows, locked, lock); _mov_argument(view, rows, unlocked, lock)
    length = _call(view, rows, "strlen")
    copied = _call(view, rows, "memcpy")
    _mov_argument(view, rows, length, source)
    add_at, destination, offset = _add(view, [r for r in rows if length - 16 < r[0] < length], task)
    compared, compare = view.one([r for r in rows if length < r[0] < copied],
                                 lambda w: w & 0xffc003ff == 0xf100001f, "TASK_CRED_COMM_LENGTH_COMPARE")
    bound = (compare >> 10) & 4095
    immediate_at, immediate = view.one([r for r in rows if compared < r[0] < copied],
                                       lambda w: w & 0xff800000 == 0x52800000 and
                                       ((w >> 5) & 0xffff) == bound, "TASK_CRED_COMM_COPY_BOUND")
    limit_register = immediate & 31
    selected_at, selected = view.one([r for r in rows if immediate_at < r[0] < copied],
                                     lambda w: w & 0xffffffe0 == (0x9a803000 | limit_register << 16),
                                     "TASK_CRED_COMM_MINIMUM_LENGTH")
    count = selected & 31
    _need(0 < bound < 256 and length < compared < immediate_at < selected_at < copied,
          "TASK_CRED_COMM_BOUNDED_COPY_LENGTH")
    for argument, register in ((0, destination), (1, source), (2, count)):
        at, _ = view.one([r for r in rows if selected_at < r[0] < copied],
                         lambda w: w == 0xaa0003e0 | register << 16 | argument,
                         "TASK_CRED_COMM_COPY_ARGUMENT:" + str(argument))
        view.no_clobber(rows, argument, at, copied, "TASK_CRED_COMM_COPY_FORWARD")
    terminated, _ = view.one([r for r in rows if copied < r[0] < unlocked],
                             lambda w: w == 0x3820681f | count << 16 | destination << 5,
                             "TASK_CRED_COMM_MATCHING_TERMINATOR")
    _preserved_path(view, rows, task, moved, add_at)
    _preserved_path(view, rows, source, saved_source, length)
    _preserved_path(view, rows, destination, add_at, terminated)
    _preserved_path(view, rows, count, selected_at, terminated)
    _need(locked < add_at < copied < terminated < unlocked, "TASK_CRED_COMM_LOCKED_COPY")

    getter = view.function("__get_task_comm")
    getter_saved, getter_task = _saved(view, getter, 2)
    output_saved, output = _saved(view, getter, 0)
    count_saved, counter = _saved(view, getter, 1)
    entered, exited = _call(view, getter, "_raw_spin_lock"), _call(view, getter, "_raw_spin_unlock")
    initial, getter_lock, observed_lock = _add(view, [r for r in getter if r[0] < getter_saved], 2)
    _mov_argument(view, getter, entered, getter_lock); _mov_argument(view, getter, exited, getter_lock)
    copied_from, start, observed = _add(view, [r for r in getter if entered < r[0] < exited], getter_task)
    _need(observed == offset and observed_lock == lock_offset and lock_offset == _task_mm(view)[1],
          "TASK_CRED_COMM_SAME_STORAGE_AND_LOCK")
    moved_output = view.word(copied_from + 4)
    target = moved_output & 31
    _need(moved_output == 0xaa0003e0 | output << 16 | target, "TASK_CRED_COMM_GET_OUTPUT")
    source_word = view.word(copied_from + 8); cursor = source_word & 31
    _need(source_word == 0xaa0003e0 | start << 16 | cursor, "TASK_CRED_COMM_GET_SOURCE")
    loaded = view.word(copied_from + 12); byte = loaded & 31
    _need(loaded == 0x38401400 | cursor << 5 | byte, "TASK_CRED_COMM_GET_BYTE_POSTINCREMENT")
    view.exact(copied_from + 16, 0x7100001f | byte << 5, "TASK_CRED_COMM_GET_NUL_COMPARE")
    view.exact(copied_from + 20, 0x9a800000 | cursor << 16 | start << 5 | start, "TASK_CRED_COMM_GET_NUL_PADDING")
    view.exact(copied_from + 24, 0xf1000400 | counter << 5 | counter, "TASK_CRED_COMM_GET_LENGTH_DECREMENT")
    view.exact(copied_from + 28, 0x38001400 | target << 5 | byte, "TASK_CRED_COMM_GET_OUTPUT_POSTINCREMENT")
    branch_word = view.word(copied_from + 32)
    _need(branch_word & 0xff00001f == 0x54000001 and
          copied_from + 32 + _signed((branch_word >> 5) & 0x7ffff, 19) * 4 == copied_from + 8,
          "TASK_CRED_COMM_GET_COPY_BACKEDGE")
    _preserved_path(view, getter, getter_task, getter_saved, copied_from)
    _preserved_path(view, getter, output, output_saved, copied_from + 4)
    _preserved_path(view, getter, counter, count_saved, copied_from + 24)
    return offset, bound + 1


def _trace_constant(view, rows, register, stop):
    at, word = view.one([r for r in rows if r[0] < stop],
                        lambda w: w & 0xff80001f == 0x52800000 | register or
                        w == 0x2a1f03e0 | register, "TASK_CRED_TRACE_CONSTANT:" + str(register))
    value = 0 if word == 0x2a1f03e0 | register else ((word >> 5) & 0xffff) << (((word >> 21) & 3) * 16)
    view.no_clobber(rows, register, at, stop, "TASK_CRED_TRACE_CONSTANT_FORWARD")
    return value


def _trace_text(view, rows, register, stop):
    added, word = view.one([r for r in rows if r[0] < stop],
                           lambda w: w & 0xffc003ff == 0x91000000 | register << 5 | register,
                           "TASK_CRED_TRACE_STRING_ADD")
    page_at, page = view.one([r for r in rows if r[0] < added],
                             lambda w: w & 0x9f00001f == 0x90000000 | register,
                             "TASK_CRED_TRACE_STRING_PAGE")
    address = _address(page_at, page) + ((word >> 10) & 4095)
    _need(0 <= address < len(view.image), "TASK_CRED_TRACE_STRING_BOUNDS")
    end = view.image.find(b"\0", address, min(len(view.image), address + 256))
    _need(end >= address and all(32 <= b <= 126 for b in view.image[address:end]), "TASK_CRED_TRACE_STRING_ASCII")
    view.no_clobber(rows, register, page_at, added, "TASK_CRED_TRACE_STRING_BASE")
    view.no_clobber(rows, register, added, stop, "TASK_CRED_TRACE_STRING_FORWARD")
    return address, view.image[address:end].decode("ascii")


def _trace_registration(view):
    from legacy_image_opaque_data import Facts
    relocation = Facts(view.image, view.symbols)
    view.used.update(relocation.view.used)
    relatives = list(relocation._relative())
    chosen = []
    event, event_class = view.symbol("event_sched_process_fork"), view.symbol("event_class_sched_process_fork")
    for root, logical in ((event, "event_class_sched_process_fork"),
                          (event_class, "trace_event_raw_event_sched_process_fork"),
                          (event_class, "trace_event_define_fields_sched_process_fork")):
        expected = view.symbol(logical)
        targets = {expected}
        if logical.startswith("trace_event_"):
            canonical = view.symbol(view.spelling(logical) + ".cfi_jt")
            word = view.word(canonical)
            _need(word & 0xfc000000 == 0x14000000 and _branch(canonical, word) == expected,
                  "TASK_CRED_TRACE_CANONICAL_TARGET:" + logical)
            targets.add(canonical)
        end = view.symbols.next_offset(root)
        matches = [(at, slot, addend, target) for at, slot, addend, target in relatives
                   if root <= slot < end and target in targets]
        _need(len(matches) == 1, "TASK_CRED_TRACE_REGISTERED_POINTER:" + logical)
        at, slot, addend, target = matches[0]
        raw = int.from_bytes(view.image[slot:slot + 8], "little")
        _need(raw in (0, addend), "TASK_CRED_TRACE_POINTER_BYTES")
        chosen.append(dict(recordOffset=at, slotOffset=slot, targetOffset=target,
                           rawRelaHex=view.image[at:at + 24].hex(), rawSlotHex=view.image[slot:slot + 8].hex()))
    return dict(relocationTable={key: relocation.table[key] for key in ("fileOffset", "bytes", "entryBytes")},
                bindingRecords=sorted(chosen, key=lambda row: row["slotOffset"]))


def _pid(view):
    data = _trace_registration(view)
    declarations = view.function("trace_event_define_fields_sched_process_fork")
    defined = _calls(view, declarations, "trace_define_field")
    _need(len(defined) == 4, "TASK_CRED_TRACE_FOUR_DECLARATIONS")
    first_saved, event = _saved(view, [r for r in declarations if r[0] < defined[0]], 0)
    fields = []; strings = {}
    previous = declarations[0][0] - 4
    for called in defined:
        rows = [r for r in declarations if previous < r[0] < called]
        if called == defined[0]:
            view.no_clobber(declarations, 0, declarations[0][0] - 4, called, "TASK_CRED_TRACE_FIRST_EVENT")
        else:
            forwarded = _mov_argument(view, rows, called, event)
            _preserved_path(view, declarations, event, first_saved, forwarded)
        type_at, type_name = _trace_text(view, rows, 1, called)
        name_at, name = _trace_text(view, rows, 2, called)
        strings[type_at] = type_name; strings[name_at] = name
        fields.append(dict(name=name, type=type_name, recordOffset=_trace_constant(view, rows, 3, called),
                           bytes=_trace_constant(view, rows, 4, called), signed=_trace_constant(view, rows, 5, called)))
        previous = called
    declared = {row["name"]: row for row in fields}
    _need(len(declared) == 4 and set(declared) == {"parent_comm", "parent_pid", "child_comm", "child_pid"},
          "TASK_CRED_TRACE_FIELD_NAMES")
    comm_offset, comm_bytes = _comm(view)
    for name in ("parent_comm", "child_comm"):
        row = declared[name]
        _need(row["type"] == "char[" + str(comm_bytes) + "]" and row["bytes"] == comm_bytes and row["signed"] == 0,
              "TASK_CRED_TRACE_COMM_DECLARATION")
    for name in ("parent_pid", "child_pid"):
        row = declared[name]
        _need(row["type"] == "pid_t" and row["bytes"] == 4 and row["signed"] == 1,
              "TASK_CRED_TRACE_PID_DECLARATION")
    rows = view.function("trace_event_raw_event_sched_process_fork")
    first_call = min(at for at, word in rows if word & 0xfc000000 == 0x94000000)
    parent_at, parent = _saved(view, [r for r in rows if r[0] < first_call], 1)
    child_at, child = _saved(view, [r for r in rows if r[0] < first_call], 2)
    event_at, event_file = _saved(view, [r for r in rows if r[0] < first_call], 0)
    reserved = _call(view, rows, "trace_event_buffer_reserve")
    length = _trace_constant(view, [r for r in rows if reserved - 24 < r[0] < reserved], 2, reserved)
    _need(all(row["recordOffset"] >= 0 and row["recordOffset"] + row["bytes"] <= length for row in fields),
          "TASK_CRED_TRACE_RECORD_EXTENT")
    input_at, _ = view.one([r for r in rows if reserved - 16 < r[0] < reserved],
                          lambda w: w == 0xaa0003e1 | event_file << 16, "TASK_CRED_TRACE_RESERVE_EVENT")
    _preserved_path(view, rows, event_file, event_at, input_at)
    view.no_clobber(rows, 1, input_at, reserved, "TASK_CRED_TRACE_RESERVE_EVENT_FORWARD")
    copied = _calls(view, rows, "memcpy")
    _need(len(copied) == 2, "TASK_CRED_TRACE_TWO_COMM_COPIES")
    record_at, record = _saved(view, [r for r in rows if reserved < r[0] < copied[0]], 0)
    previous = reserved
    offsets = []
    for index, (logical, task, saved_at) in enumerate((("parent", parent, parent_at), ("child", child, child_at))):
        call_at = copied[index]
        interval = [r for r in rows if previous < r[0] < call_at]
        source_at, _, source_offset = _add(view, interval, task, dest=1)
        destination_at, destination_word = view.one(interval, lambda w: w & 0xffc0001f == 0x91000000,
                                                    "TASK_CRED_TRACE_COMM_DESTINATION")
        destination_base = (destination_word >> 5) & 31
        if destination_base == 0:
            _need(index == 0, "TASK_CRED_TRACE_RESERVE_RESULT_SOURCE")
            view.no_clobber(rows, 0, reserved, destination_at, "TASK_CRED_TRACE_RESERVE_RESULT_FORWARD")
        else:
            _need(destination_base == record, "TASK_CRED_TRACE_RECORD_BASE")
            _preserved_path(view, rows, record, record_at, destination_at)
        destination_offset = (destination_word >> 10) & 4095
        _need(source_offset == comm_offset and destination_offset == declared[logical + "_comm"]["recordOffset"] and
              _trace_constant(view, interval, 2, call_at) == comm_bytes, "TASK_CRED_TRACE_COMM_COPY_IDENTITY")
        _preserved_path(view, rows, task, saved_at, source_at)
        view.no_clobber(rows, 1, source_at, call_at, "TASK_CRED_TRACE_COMM_SOURCE_FORWARD")
        view.no_clobber(rows, 0, destination_at, call_at, "TASK_CRED_TRACE_COMM_DESTINATION_FORWARD")
        loaded, value, offset = _load(view, rows, task, 4)
        stored, _ = view.one(rows, lambda w: w == 0xb9000000 |
                             (declared[logical + "_pid"]["recordOffset"] // 4) << 10 | record << 5 | value,
                             "TASK_CRED_TRACE_PID_RECORD_WRITE")
        _need(loaded > call_at and loaded < stored, "TASK_CRED_TRACE_PID_COPY_ORDER")
        _preserved_path(view, rows, task, saved_at, loaded)
        _preserved_path(view, rows, record, record_at, stored)
        view.no_clobber(rows, value, loaded, stored, "TASK_CRED_TRACE_PID_COPY_VALUE")
        offsets.append(offset); previous = call_at
    _need(offsets[0] == offsets[1], "TASK_CRED_TRACE_PID_PARENT_CHILD_FIELD")
    data.update(schema="maplesu-image-registered-trace-fields/1", fields=fields,
                stringReads=[dict(fileOffset=at, ascii=text) for at, text in sorted(strings.items())], recordBytes=length)
    return offsets[0], data


def selected_field(image, symbols, name):
    _need(name in SUPPORTED, "RUNTIME_FIELD_UNSUPPORTED:" + name)
    view = _View(image, symbols)
    owner = name.split(".")[0]
    decisive_data = None
    if name == "task_struct.comm":
        offset, width = _comm(view)
        value = (offset, width, "task-comm-locked-bounded-char-copy-and-terminator")
    elif name == "task_struct.pid":
        offset, decisive_data = _pid(view)
        value = (offset, 4, "task-pid-signed32-registered-sched-fork-parent-child-copy")
    elif name == "mm_struct.mmap_lock":
        at, span = _mmap_lock(view)
        value = (at, span, "rwsem-initialized-and-acquired-released-machine-span")
    elif name in ("task_struct.thread_info", "thread_info.flags", "thread_info.preempt_count"):
        flags, preempt, prefix = _thread_info(view)
        value = ((0, prefix, "inline-current-task-four-word-machine-prefix") if owner == "task_struct" else
                 (flags, 8, "thread-flags64-signal-set-clear-entry-return") if name.endswith(".flags") else
                 (preempt, 8, "combined-preempt64-low-count32-high-resched32"))
    elif name == "task_struct.rcu":
        value = (_task_rcu(view), 16, "rcu-next64-callback64-delayed-task-release")
    elif name in ("task_struct.signal", "task_struct.thread_node", "signal_struct.thread_head"):
        signal, node, head = _signal_links(view)
        value = ((signal, 8, "signal-cache-pointer64-checked-release") if name == "task_struct.signal" else
                 (node, 16, "thread-list-next64-prev64-initialize-insert-unlink") if name == "task_struct.thread_node" else
                 (head, 16, "signal-thread-list-next64-prev64-runtime-sentinel"))
    elif name == "cred.securebits":
        value = (_securebits(view), 4, "credential-securebits32-prctl-get-securebits")
    elif name == "cred.cap_bset":
        offset, width = _cap_bset(view)
        value = (offset, width, "credential-bounding-capability-words-prctl-bit-query")
    elif name == "cred.cap_ambient":
        value = (_cap_ambient(view), 8, "credential-ambient-capability64-prctl-clear-all")
    elif name == "cred.user_ns":
        value = (_user_ns(view), 8, "credential-user-namespace-pointer64-capable-namespace-argument")
    elif name in ("cred.group_info", "group_info.usage"):
        offset, _ = _groups(view)
        value = (offset, 8, "credential-group-info-pointer64-retain-release-publication") if owner == "cred" else \
                (0, 4, "group-info-atomic-reference32-allocation-initialized")
    elif name in ("cred.suid", "cred.sgid"):
        value = (_saved_id(view, name.endswith(".sgid")), 4, "credential-saved-id32-getres-third-output")
    elif name in ("task_struct.seccomp", "seccomp.mode", "seccomp.filter"):
        seccomp, filtered, extent = _seccomp(view)
        value = ((seccomp, extent, "inline-seccomp-mode-and-refcounted-filter-range") if owner == "task_struct" else
                 (0, 4, "prctl-seccomp-mode-signed32") if name.endswith(".mode") else
                 (filtered, 8, "seccomp-filter-pointer64-retain-release-free"))
    elif name == "task_struct.cred" or name in {"cred.uid", "cred.gid", "cred.euid", "cred.egid"}:
        task, member = _uid_getter(view, "uid" if name == "task_struct.cred" else name.split(".")[1])
        value = (task, 8, "current-credential-pointer64-id-syscall") if owner == "task_struct" else \
                (member, 4, "credential-id32-syscall-overflow-return")
    elif name in ("task_struct.real_cred", "cred.usage", "cred.non_rcu"):
        task, usage, non_rcu = _credential_reference(view)
        value = ((task, 8, "rcu-cas-retained-real-credential-pointer64") if owner == "task_struct" else
                 (usage, 4, "credential-cas-refcount32-release-zero-check") if name.endswith(".usage") else
                 (non_rcu, 4, "credential-non-rcu32-clear-on-retain-direct-release-selector"))
    elif name in ("cred.cap_inheritable", "cred.cap_permitted", "cred.cap_effective"):
        value = (_cap_output(view, name.split(".")[1]), 8, "credential-capability64-capget-caller-output")
    elif name in ("task_struct.mm", "task_struct.alloc_lock"):
        mm, lock = _task_mm(view)
        value = (mm, 8, "locked-retained-mm-pointer64") if name.endswith(".mm") else \
                (lock, 4, "qspinlock32-acquire-release8")
    elif name in ("task_struct.sighand", "sighand_struct.siglock"):
        sighand, lock = _sighand(view)
        value = (sighand, 8, "rcu-rechecked-sighand-pointer64") if owner == "task_struct" else \
                (lock, 4, "qspinlock32-irqsave-restore")
    else:
        derive, width, encoding = {
            "task_struct.flags": (_flags, 4, "task-flags32-pf-exiting-read-modify-write"),
            "task_struct.self_exec_id": (_exec_id, 8, "exec-generation64-increment-before-handler-flush"),
            "task_struct.usage": (_usage, 4, "checked-task-refcount32"),
            "task_struct.stack": (_stack, 8, "referenced-task-stack-pointer64-clear-after-free"),
            "mm_struct.mm_count": (_mm_count, 4, "atomic-mm-count32-retain-release-mmdrop"),
            "cred.fsuid": (lambda v: _fs_id(v, False), 4, "setfsuid-old-value-and-new-credential-write32"),
            "cred.fsgid": (lambda v: _fs_id(v, True), 4, "setfsgid-old-value-and-new-credential-write32"),
            "cred.user": (_cred_user, 8, "credential-refcounted-user-pointer64-free-uid"),
            "cred.security": (_cred_security, 8, "credential-lsm-blob-pointer64-prepare-free-clear"),
            "nsproxy.count": (_ns_count, 4, "atomic-nsproxy-count32-retain-release-free"),
        }[name]
        value = (derive(view), width, encoding)
    offset, width, encoding = value
    size = _owner(view, owner)
    _need(0 <= offset and width > 0 and offset + width <= size, "TASK_CRED_FIELD_EXTENT:" + name)
    result = {"schema": "maplesu-image-runtime-field/1", "origin": "input-image-machine-code",
            "kernelSha256": hashlib.sha256(image).hexdigest(), "name": name,
            "offset": offset, "bytes": width,
            "ownerExtent": {"bytes": size, "kind": "current-task-machine-access-prefix" if owner == "thread_info" else
                            "task-embedded-access-range" if owner == "seccomp" else
                            "variable-allocation-prefix" if owner == "group_info" else "slab-cache-object",
                            "completeCType": False},
            "semanticEncoding": encoding, "nominalTypeQualified": False,
            "decisiveInstructions": [{"offset": at, "word": word} for at, word in sorted(view.used.items())]}
    if decisive_data is not None:
        result["decisiveData"] = decisive_data
    return result


SUPPORTED_ADDRESSES = {"task_struct.thread_info", "mm_struct.mmap_lock"}


def selected_address(image, symbols, name):
    _need(name in SUPPORTED_ADDRESSES, "RUNTIME_ADDRESS_UNSUPPORTED:" + name)
    field = selected_field(image, symbols, name)
    return {"schema": "maplesu-image-runtime-address/1", "origin": field["origin"],
            "kernelSha256": field["kernelSha256"], "name": name, "offset": field["offset"],
            "ownerExtent": field["ownerExtent"], "semanticEncoding": field["semanticEncoding"],
            "nominalTypeQualified": False, "projectionOnly": True,
            "observedAccessSpanBytes": field["bytes"], "decisiveInstructions": field["decisiveInstructions"]}
