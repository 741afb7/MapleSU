"""Reproduce Issue 64's known PM facts through the complete production disk parser."""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, required=True)
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
out = args.out.resolve()
out.mkdir(parents=True, exist_ok=True)
kernel = root / 'runtime/ultra/identity/kernel'
inputs = [kernel / name for name in ('install_records.c', 'install_records.h', 'manager_apk_identity.h')]
inputs.append(Path(__file__))
hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
wrapper = out / 'parser_entry.c'
wrapper.write_text('''#include "install_records.h"
#include <stdlib.h>
#include <string.h>
int run(const unsigned char *list, size_t list_size, const unsigned char *global, size_t global_size,
        const unsigned char *user, size_t user_size, unsigned uid, char path[MSU_RECORD_PATH]) {
    struct msu_record_workspace *workspace = calloc(1, sizeof(*workspace));
    struct msu_install_record record;
    if (!workspace) return -9999;
    int rc = msu_read_install_records((struct msu_record_bytes){list, list_size},
        (struct msu_record_bytes){global, global_size}, (struct msu_record_bytes){user, user_size},
        uid, "dev.maplesu.manager", workspace, &record);
    if (!rc) {
        if (record.full_uid != uid || record.user_id != uid / 100000U || record.app_id != uid % 100000U)
            rc = -9998;
        else memcpy(path, record.apk_path, MSU_RECORD_PATH);
    }
    free(workspace);
    return rc;
}
''', encoding='utf-8')
shared = out / 'parser.so'
argv = ['cc', '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
        '-I' + str(kernel), str(kernel / 'install_records.c'), str(wrapper), '-o', str(shared)]
built = subprocess.run(argv, capture_output=True, timeout=60)
(out / 'compile.log').write_bytes(built.stdout + built.stderr)
print('compile', built.returncode, (built.stdout + built.stderr).decode(errors='replace')[-3000:], flush=True)
cases = []


class Abx:
    def __init__(self):
        self.bytes = bytearray(b'ABX\0\x10')
        self.refs = {}

    def intern(self, value):
        if value in self.refs:
            return struct.pack('>H', self.refs[value])
        raw = value.encode()
        self.refs[value] = len(self.refs)
        return b'\xff\xff' + struct.pack('>H', len(raw)) + raw

    def start(self, name, attrs):
        self.bytes += b'\x32' + self.intern(name)
        for key, value in attrs.items():
            kind = 0xc0 if value is True else 0xd0 if value is False else 0x60 if isinstance(value, int) else 0x30
            self.bytes += bytes([kind | 15]) + self.intern(key)
            if kind == 0x60:
                self.bytes += struct.pack('>I', value)
            elif kind == 0x30:
                self.bytes += self.intern(value)

    def end(self, name):
        self.bytes += b'\x33' + self.intern(name)

    def finish(self):
        return bytes(self.bytes + b'\x11')


packages = [('dev.maplesu.manager' if i == 260 else f'example.app{i}', 10000 + i) for i in range(341)]
listing = ''.join(f'{name} {uid} 0 /data/user/0/{name} default:targetSdkVersion=36 3003 none 0 1 0 @null\n'
                  for name, uid in packages).encode()
code_path = '/data/app/~~encoded/dev.maplesu.manager-random'


def documents(binary, installed=True, duplicate=False, unsafe_path=False):
    global_abx, user_abx = Abx(), Abx()
    global_abx.start('packages', {})
    global_xml = ['<packages>']
    for name, uid in packages + ([packages[260]] if duplicate else []):
        path = code_path if name == 'dev.maplesu.manager' else '/data/app/' + name
        if unsafe_path and name == 'dev.maplesu.manager':
            path += '/../replacement'
        attrs = dict(name=name, userId=uid, codePath=path, vHidden=False)
        global_abx.start('package', attrs)
        global_abx.end('package')
        global_xml.append('<package ' + ' '.join(f'{key}="{str(value).lower() if isinstance(value, bool) else value}"' for key, value in attrs.items()) + '/>')
    global_abx.end('packages')
    global_xml.append('</packages>')
    # vHidden is an OEM attribute, distinct from the actual installed field inst.
    attrs = dict(name='dev.maplesu.manager', vHidden=True, hidden=False, stopped=False)
    if installed is not None:
        attrs['inst'] = installed
    user_abx.start('package-restrictions', {})
    user_abx.start('pkg', attrs)
    user_abx.end('pkg')
    user_abx.end('package-restrictions')
    user_xml = '<package-restrictions><pkg ' + ' '.join(f'{key}="{str(value).lower() if isinstance(value, bool) else value}"' for key, value in attrs.items()) + '/></package-restrictions>'
    globals = [ ''.join(global_xml).encode(), global_abx.finish() ]
    users = [ user_xml.encode(), user_abx.finish() ]
    return globals[binary[0]], users[binary[1]]


if built.returncode == 0:
    entry = ctypes.CDLL(str(shared)).run
    entry.argtypes = [ctypes.c_char_p, ctypes.c_size_t] * 3 + [ctypes.c_uint, ctypes.c_char_p]
    entry.restype = ctypes.c_int

    def case(name, global_bytes, user_bytes, accepted, uid=10260, list_bytes=listing):
        path = ctypes.create_string_buffer(512)
        result = entry(list_bytes, len(list_bytes), global_bytes, len(global_bytes), user_bytes, len(user_bytes), uid, path)
        passed = (result == 0) == accepted and (not accepted or path.value.decode() == code_path + '/base.apk')
        cases.append(dict(case=name, code=result, accepted=accepted, passed=passed,
                          fixtureInputSha256=[hashlib.sha256(raw).hexdigest() for raw in (list_bytes, global_bytes, user_bytes)]))
        print(name, 'PASS' if passed else 'FAIL', 'code=' + str(result), flush=True)

    for formats in ((0, 0), (1, 1), (0, 1), (1, 0)):
        label = '-'.join('abx' if n else 'xml' for n in formats)
        for installed, suffix in ((True, 'installed'), (None, 'default-installed')):
            case(label + '-' + suffix, *documents(formats, installed), True)
        case(label + '-uninstalled', *documents(formats, False), False)
        case(label + '-duplicate-manager', *documents(formats, duplicate=True), False)
        case(label + '-unsafe-code-path', *documents(formats, unsafe_path=True), False)
    global_bytes, user_bytes = documents((0, 0))
    case('wrong-full-uid', global_bytes, user_bytes, False, uid=10261)
    case('shared-app-id', global_bytes, user_bytes, False, list_bytes=listing + b'example.alias 10260 0 /data/user/0/example.alias default 3003\n')
    case('truncated-global', global_bytes[:-7], user_bytes, False)
stable = all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in hashes.items())
passed = not built.returncode and len(cases) == 23 and stable and all(row['passed'] for row in cases)
(out / 'RESULT.json').write_text(json.dumps(dict(passed=passed, compileCommand=argv,
    compileExit=built.returncode, cases=cases, sourceSha256=hashes, sourceInputsStable=stable,
    scope='Complete production PM disk-record parser with the published 341-package, UID 10260, user-0 and OEM vHidden facts; XML/typed-ABX positive and negative fixtures. Actual device PM bytes, VMA offsets, kernel Owner response and init_boot loading remain distinct evidence.'), indent=2) + '\n', encoding='utf-8')
sys.exit(0 if passed else 1)
