"""Namespace fields selected by actual AArch64 Image consumers, without BTF.

Slab sizes describe the target's allocated storage, not a reconstructed C type.
The path projection describes the two pointers actually copied and referenced.
"""
import hashlib

from legacy_image_selected_abi import SCHEMA, _Image, _need, _signed


def _branch(at, word):
    return at + _signed(word & 0x3ffffff, 26) * 4


def _address(at, word):
    immediate = ((word >> 5) & 0x7ffff) << 2 | (word >> 29) & 3
    return ((at & -4096) + (_signed(immediate, 21) << 12)
            if word & 0x9f000000 == 0x90000000 else at + _signed(immediate, 21))


def _calls(view, rows, name):
    targets = set(view.symbols.all_offsets(name))
    for at in view.symbols.all_offsets(name + ".cfi_jt"):
        word = view.word(at)
        _need(word & 0xfc000000 == 0x14000000 and _branch(at, word) in targets,
              "NAMESPACE_CALL_THUNK:" + name)
        targets.add(at)
    found = [at for at, word in rows if word & 0xfc000000 == 0x94000000 and
             _branch(at, word) in targets]
    for at in found:
        view.word(at)
    return found


def _call(view, rows, name):
    found = _calls(view, rows, name)
    _need(len(found) == 1, "NAMESPACE_CALL:" + name)
    return found[0]


def _saved(view, rows, argument):
    at, word = view.one(rows, lambda w: w & 0xffffffe0 ==
                        (0xaa0003e0 | argument << 16) and 19 <= w & 31 <= 29,
                        "NAMESPACE_SAVED_ARGUMENT:" + str(argument))
    return at, word & 31


def _preserved_path(view, rows, register, start, stop):
    instructions = dict(rows)
    pending, visited = [start + 4], set()
    while pending:
        at = pending.pop()
        if at == stop:
            return
        if at in visited or at not in instructions:
            continue
        visited.add(at)
        word = instructions[at]
        try:
            view.no_clobber([(at, word)], register, at - 4, at + 4, "NAMESPACE_PATH_CLOBBER")
        except ValueError:
            continue
        if word & 0xfc000000 == 0x14000000:
            pending.append(_branch(at, word))
        elif word & 0xfe000000 == 0xd6000000:
            continue
        elif word & 0xff000010 == 0x54000000 or word & 0x7e000000 == 0x34000000:
            pending += [at + 4, at + _signed((word >> 5) & 0x7ffff, 19) * 4]
        elif word & 0x7e000000 == 0x36000000:
            pending += [at + 4, at + _signed((word >> 5) & 0x3fff, 14) * 4]
        else:
            pending.append(at + 4)
    _need(False, "NAMESPACE_PRESERVED_PATH")


def _load(view, rows, base, register=None):
    at, word = view.one(rows, lambda w: w & 0xffc003e0 == (0xf9400000 | base << 5) and
                        (register is None or w & 31 == register),
                        "NAMESPACE_LOAD:" + str(base))
    return at, word & 31, ((word >> 10) & 4095) * 8


def _mov_argument(view, rows, call, source):
    candidates = [(at, word) for at, word in rows if at < call and
                  word == 0xaa0003e0 | source << 16]
    _need(bool(candidates), "NAMESPACE_CALL_ARGUMENT")
    at, _ = candidates[-1]
    view.word(at)
    view.no_clobber(rows, 0, at, call, "NAMESPACE_CALL_ARGUMENT_CLOBBER")
    return at


def _task_member(view, anchor, release=None):
    rows = view.function(anchor)
    loaded, pointer, offset = _load(view, rows, 0)
    moved, task = _saved(view, rows, 0)
    cleared, _ = view.one(rows, lambda w: w ==
                          (0xf900001f | (offset // 8) << 10 | task << 5),
                          "NAMESPACE_TASK_DETACH:" + anchor)
    _need(loaded < moved < cleared and offset > 0, "NAMESPACE_TASK_MEMBER_ORDER")
    view.no_clobber(rows, 0, rows[0][0] - 4, loaded, "NAMESPACE_TASK_INPUT")
    view.no_clobber(rows, task, moved, cleared, "NAMESPACE_TASK_SAVED")
    if release:
        call = _call(view, rows, release)
        _need(cleared < _mov_argument(view, rows, call, pointer), "NAMESPACE_TASK_RELEASE_ORDER")
        view.no_clobber(rows, pointer, loaded, call, "NAMESPACE_TASK_MEMBER_LIFETIME")
    return offset, pointer, rows


def _task_nsproxy(view):
    rows = view.function("switch_task_namespaces")
    moved, task = _saved(view, rows, 0)
    new_at, new = _saved(view, rows, 1)
    loaded, old, offset = _load(view, rows, task)
    stored, _ = view.one(rows, lambda w: w ==
                         (0xf9000000 | (offset // 8) << 10 | task << 5 | new),
                         "NAMESPACE_NSPROXY_EXCHANGE")
    locked, unlocked = _call(view, rows, "_raw_spin_lock"), _call(view, rows, "_raw_spin_unlock")
    released = _call(view, rows, "free_nsproxy")
    _need(moved < locked < loaded < stored < unlocked < released and new_at < stored,
          "NAMESPACE_NSPROXY_EXCHANGE_ORDER")
    view.no_clobber(rows, task, moved, stored, "NAMESPACE_NSPROXY_TASK")
    view.no_clobber(rows, new, new_at, stored, "NAMESPACE_NSPROXY_NEW")
    _mov_argument(view, rows, released, old)
    return offset


def _cache_input(view, consumer):
    rows = view.function(consumer)
    call = _call(view, rows, "kmem_cache_alloc")
    move_at, move = view.one([r for r in rows if r[0] < call],
                              lambda w: w & 0xffe0ffff == 0xaa0003e0,
                              "NAMESPACE_CACHE_ARGUMENT:" + consumer)
    pointer = (move >> 16) & 31
    loads = [(at, w) for at, w in rows if at < move_at and
             w & 0xffc0001f == (0xf9400000 | pointer)]
    _need(bool(loads), "NAMESPACE_CACHE_INPUT_LOAD:" + consumer)
    load_at, load = loads[-1]
    page_register = (load >> 5) & 31
    pages = [(at, w) for at, w in rows if at < load_at and
             w & 0x9f00001f == (0x90000000 | page_register)]
    _need(bool(pages), "NAMESPACE_CACHE_INPUT_PAGE:" + consumer)
    page_at, page = pages[-1]
    for at in (move_at, load_at, page_at):
        view.word(at)
    view.no_clobber(rows, page_register, page_at, load_at, "NAMESPACE_CACHE_INPUT_ADDRESS")
    view.no_clobber(rows, pointer, load_at, move_at, "NAMESPACE_CACHE_INPUT_POINTER")
    view.no_clobber(rows, 0, move_at, call, "NAMESPACE_CACHE_INPUT_FORWARD")
    return _address(page_at, page) + ((load >> 10) & 4095) * 8


def _slab(view, owner, initializer, consumer):
    rows = view.function(initializer)
    allocators = sorted(set(_calls(view, rows, "kmem_cache_create") +
                            _calls(view, rows, "kmem_cache_create_usercopy")))
    expected = _cache_input(view, consumer)
    candidates = []
    for call in allocators:
        page, store = view.word(call + 4), view.word(call + 8)
        page_reg = page & 31
        if page & 0x9f000000 != 0x90000000 or page_reg in (0, 31) or \
                store & 0xffc003ff != (0xf9000000 | page_reg << 5):
            continue
        address = _address(call + 4, page) + ((store >> 10) & 4095) * 8
        if address != expected:
            continue
        first = max([at + 12 for at in allocators if at < call], default=rows[0][0])
        prefix = [(at, word) for at, word in rows if first <= at < call]
        name_add, name_word = view.one(prefix, lambda w: w & 0xffc003ff == 0x91000000,
                                       "NAMESPACE_CACHE_NAME_ADD:" + owner)
        name_page, page_word = view.one([r for r in prefix if r[0] < name_add],
                                        lambda w: w & 0x9f00001f == 0x90000000,
                                        "NAMESPACE_CACHE_NAME_PAGE:" + owner)
        view.no_clobber(rows, 0, name_page, name_add, "NAMESPACE_CACHE_NAME_PAGE_CLOBBER")
        view.no_clobber(rows, 0, name_add, call, "NAMESPACE_CACHE_NAME_CLOBBER")
        name = _address(name_page, page_word) + ((name_word >> 10) & 4095)
        cache_names = {owner, owner.split("_struct")[0] + "_cache"}
        _need(any(0 <= name <= len(view.image) - len(text) - 1 and
                  view.image[name:name + len(text) + 1] == text.encode("ascii") + b"\0"
                  for text in cache_names),
              "NAMESPACE_CACHE_NAME:" + owner)
        size_at, size_word = view.one(prefix, lambda w: w & 0xff80001f == 0x52800001,
                                      "NAMESPACE_CACHE_SIZE:" + owner)
        size = ((size_word >> 5) & 0xffff) << (((size_word >> 21) & 3) * 16)
        view.no_clobber(rows, 1, size_at, call, "NAMESPACE_CACHE_SIZE_CLOBBER")
        _need(size > 0, "NAMESPACE_CACHE_ZERO_SIZE")
        candidates.append(size)
    _need(len(candidates) == 1, "NAMESPACE_CACHE_PUBLICATION:" + owner)
    return candidates[0]


def _path_fields(view):
    put = view.function("path_put")
    moved, root = _saved(view, put, 0)
    dentry_at, _, dentry = _load(view, put, 0, 0)
    dput = _call(view, put, "dput")
    mount_at, _, mount = _load(view, put, root, 0)
    mntput = _call(view, put, "mntput")
    _need(moved < dentry_at < dput < mount_at < mntput and mount != dentry,
          "NAMESPACE_PATH_RELEASE_ORDER")
    view.no_clobber(put, 0, put[0][0] - 4, dentry_at, "NAMESPACE_PATH_ARGUMENT")
    view.no_clobber(put, 0, dentry_at, dput, "NAMESPACE_DENTRY_ARGUMENT")
    view.no_clobber(put, root, moved, mount_at, "NAMESPACE_PATH_SAVED")
    view.no_clobber(put, 0, mount_at, mntput, "NAMESPACE_MOUNT_ARGUMENT")
    get = view.function("path_get")
    saved_at, saved = _saved(view, get, 0)
    load_at, _, got_mount = _load(view, get, 0, 0)
    retained = _call(view, get, "mntget")
    second_at, _, got_dentry = _load(view, get, saved)
    _need(saved_at < load_at < retained < second_at and (got_mount, got_dentry) == (mount, dentry),
          "NAMESPACE_PATH_REFERENCE_PAIR")
    view.no_clobber(get, saved, saved_at, second_at, "NAMESPACE_PATH_REFERENCE_BASE")
    view.no_clobber(get, 0, load_at, retained, "NAMESPACE_PATH_REFERENCE_ARGUMENT")
    _need({mount, dentry} == {0, 8}, "NAMESPACE_PATH_POINTER_PAIR")
    return mount, dentry


def _fs_path(view, anchor):
    rows = view.function(anchor)
    saved_fs, fs = _saved(view, rows, 0)
    saved_path, path = _saved(view, rows, 1)
    get = _call(view, rows, "path_get")
    _mov_argument(view, rows, get, 1)
    loaded, pair = view.one(rows, lambda w: w & 0xffc003e0 == (0xa9400000 | path << 5),
                            "NAMESPACE_FS_PATH_LOAD")
    _need((pair >> 15) & 127 == 0, "NAMESPACE_FS_PATH_INPUT_OFFSET")
    left, right = pair & 31, (pair >> 10) & 31
    stored, word = view.one(rows, lambda w: w & 0xffc07fff ==
                            (0xa9000000 | right << 10 | fs << 5 | left),
                            "NAMESPACE_FS_PATH_STORE")
    offset = _signed((word >> 15) & 127, 7) * 8
    locked, unlocked = _call(view, rows, "_raw_spin_lock"), _call(view, rows, "_raw_spin_unlock")
    _need(saved_fs < get < locked < loaded < stored < unlocked and offset >= 0,
          "NAMESPACE_FS_PATH_COPY_ORDER")
    view.no_clobber(rows, fs, saved_fs, stored, "NAMESPACE_FS_PATH_BASE")
    view.no_clobber(rows, path, saved_path, loaded, "NAMESPACE_FS_PATH_SOURCE")
    view.no_clobber(rows, left, loaded, stored, "NAMESPACE_FS_PATH_FIRST")
    view.no_clobber(rows, right, loaded, stored, "NAMESPACE_FS_PATH_SECOND")
    return offset


def _ns_mount(view, task_ns):
    free = view.function("free_nsproxy")
    saved_at, saved = _saved(view, free, 0)
    loaded, _, offset = _load(view, free, 0, 0)
    put = _call(view, free, "put_mnt_ns")
    _need(saved_at < loaded < put, "NAMESPACE_MNT_NS_RELEASE_ORDER")
    view.no_clobber(free, 0, loaded, put, "NAMESPACE_MNT_NS_RELEASE_ARGUMENT")
    rows = view.function("create_new_namespaces")
    task_at, task = _saved(view, rows, 1)
    copied = _call(view, rows, "copy_mnt_ns")
    source_at, source_word = view.one([r for r in rows if r[0] < copied], lambda w:
        w & 0xffc003e0 == (0xf9400000 | task << 5) and ((w >> 10) & 4095) * 8 == task_ns,
        "NAMESPACE_MNT_NS_TASK_SOURCE")
    source = source_word & 31
    member_at, _, observed = _load(view, [r for r in rows if source_at < r[0] < copied], source, 1)
    _need(observed == offset and task_at < source_at, "NAMESPACE_MNT_NS_FIELD")
    view.no_clobber(rows, task, task_at, source_at, "NAMESPACE_MNT_NS_TASK")
    view.no_clobber(rows, source, source_at, member_at, "NAMESPACE_MNT_NS_OWNER")
    view.no_clobber(rows, 1, member_at, copied, "NAMESPACE_MNT_NS_COPY_ARGUMENT")
    allocated = _call(view, rows, "kmem_cache_alloc")
    new_at, new = _saved(view, [r for r in rows if allocated < r[0] < copied], 0)
    stored, _ = view.one([r for r in rows if r[0] > copied], lambda w:
        w == (0xf9000000 | (offset // 8) << 10 | new << 5), "NAMESPACE_MNT_NS_PUBLISH")
    view.no_clobber(rows, new, new_at, stored, "NAMESPACE_MNT_NS_NEW_OWNER")
    view.no_clobber(rows, 0, copied, stored, "NAMESPACE_MNT_NS_COPY_RESULT")
    return offset


def _files_count(view, task_files):
    rows = view.function("get_files_struct")
    saved_at, task = _saved(view, rows, 0)
    loaded, files, observed = _load(view, rows, task)
    _need(observed == task_files and saved_at < loaded, "NAMESPACE_FILES_GET_FIELD")
    atomic_at, word = view.one(rows, lambda w: w & 0xffffffe0 == (0x885f7c00 | files << 5),
                               "NAMESPACE_FILES_REFERENCE_LOAD")
    count = word & 31
    view.exact(atomic_at + 4, 0x11000400 | count << 5 | count, "NAMESPACE_FILES_REFERENCE_INCREMENT")
    store = view.word(atomic_at + 8)
    _need(store & 0xffe0ffff == (0x88007c00 | files << 5 | count), "NAMESPACE_FILES_REFERENCE_STORE")
    status = (store >> 16) & 31
    view.exact(atomic_at + 12, 0x35000000 | ((-3 & 0x7ffff) << 5) | status,
               "NAMESPACE_FILES_REFERENCE_RETRY")
    _preserved_path(view, rows, files, loaded, atomic_at)
    returned, _ = view.one(rows, lambda w: w == 0xd65f03c0, "NAMESPACE_FILES_RETURN")
    returned_at = _mov_argument(view, rows, returned, files)
    _preserved_path(view, rows, files, atomic_at + 12, returned_at)
    put = view.function("put_files_struct")
    moved, owner = _saved(view, put, 0)
    at, word = view.one(put, lambda w: w & 0xffffffe0 == (0x885f7c00 | owner << 5),
                        "NAMESPACE_FILES_RELEASE_LOAD")
    count = word & 31
    subtract = view.word(at + 4)
    _need(subtract & 0xffe0ffff == (0x4b000000 | count << 5 | count),
          "NAMESPACE_FILES_RELEASE_SUBTRACT")
    decrement = (subtract >> 16) & 31
    one_at, _ = view.one([r for r in put if r[0] < at], lambda w: w == (0x52800020 | decrement),
                         "NAMESPACE_FILES_RELEASE_ONE")
    _preserved_path(view, put, decrement, one_at, at)
    release = view.word(at + 8)
    _need(release & 0xffe0ffff == (0x8800fc00 | owner << 5 | count),
          "NAMESPACE_FILES_RELEASE_STORE")
    release_status = (release >> 16) & 31
    view.exact(at + 12, 0x35000000 | ((-3 & 0x7ffff) << 5) | release_status,
               "NAMESPACE_FILES_RELEASE_RETRY")
    view.exact(at + 16, 0xd5033bbf, "NAMESPACE_FILES_RELEASE_BARRIER")
    _preserved_path(view, put, owner, moved, at)
    _need(0 <= moved < at, "NAMESPACE_FILES_RELEASE_ORDER")
    return 0


def _record(view, owner, size, kind, fields):
    _need(size > 0 and all(0 <= offset and width > 0 and offset + width <= size
                          for offset, width, _ in fields.values()), "NAMESPACE_MEMBER_BOUNDS")
    return {"schema": SCHEMA, "origin": "input-image-machine-code", "structure": owner,
            "kernelSha256": hashlib.sha256(view.image).hexdigest(),
            "physicalExtent": {"bytes": size, "kind": kind, "completeCType": False},
            "members": {name: {"offset": offset, "bytes": width, "semanticEncoding": encoding}
                        for name, (offset, width, encoding) in fields.items()},
            "decisiveInstructions": [{"offset": at, "word": word} for at, word in sorted(view.used.items())]}


def selected_layout(image, symbols, type_name, members):
    supported = {"task_struct", "fs_struct", "path", "nsproxy", "files_struct"}
    if type_name not in supported:
        raise ValueError("LEGACY_IMAGE_LAYOUT_UNSUPPORTED:" + type_name)
    view = _Image(image, symbols)
    if type_name == "task_struct":
        fs, _, _ = _task_member(view, "exit_fs")
        files, _, _ = _task_member(view, "exit_files", "put_files_struct")
        ns = _task_nsproxy(view)
        size = _slab(view, type_name, "fork_init", "dup_task_struct")
        fields = {"fs": (fs, 8, "fs-struct-pointer64"), "files": (files, 8, "files-struct-pointer64"),
                  "nsproxy": (ns, 8, "nsproxy-pointer64")}
    elif type_name == "fs_struct":
        root, pwd = _fs_path(view, "set_fs_root"), _fs_path(view, "set_fs_pwd")
        _need(root + 16 <= pwd or pwd + 16 <= root, "NAMESPACE_FS_PATH_OVERLAP")
        _path_fields(view)
        size = _slab(view, type_name, "proc_caches_init", "copy_fs_struct")
        fields = {"root": (root, 16, "referenced-mount-dentry-pair"),
                  "pwd": (pwd, 16, "referenced-mount-dentry-pair")}
    elif type_name == "path":
        mount, dentry = _path_fields(view)
        _fs_path(view, "set_fs_root")
        _fs_path(view, "set_fs_pwd")
        size = max(mount, dentry) + 8
        fields = {"mnt": (mount, 8, "vfsmount-pointer64"), "dentry": (dentry, 8, "dentry-pointer64")}
    elif type_name == "nsproxy":
        task_ns = _task_nsproxy(view)
        mount = _ns_mount(view, task_ns)
        size = _slab(view, type_name, "nsproxy_cache_init", "create_new_namespaces")
        fields = {"mnt_ns": (mount, 8, "mnt-namespace-pointer64")}
    else:
        files, _, _ = _task_member(view, "exit_files", "put_files_struct")
        count = _files_count(view, files)
        size = _slab(view, type_name, "proc_caches_init", "dup_fd")
        fields = {"count": (count, 4, "atomic-add-sub-32")}
    names = sorted(set(members))
    _need(bool(names) and all(name in fields for name in names), "MEMBERS:" + type_name)
    return _record(view, type_name, size,
                   "referenced-pointer-pair" if type_name == "path" else "slab-cache-object",
                   {name: fields[name] for name in names})
