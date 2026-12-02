"""Exercise actual Root workers with a stale parent channel and real child request framing."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, required=True)
args = parser.parse_args()
out = args.out.resolve()
out.mkdir(parents=True, exist_ok=True)
paths = [
    'runtime/tests/ultra_su_root_worker_cache_test.cpp',
    'scripts/tests/test-su-root-worker-cache.py',
    'runtime/maplesu-sdk/sdk/src/kernel_request/module_base_kernel_request.cpp',
    'runtime/maplesu-sdk/sdk/src/maplesu_core/maplesu_root.cpp',
    'runtime/maplesu-sdk/sdk/src/maplesu/process/fork_pipe.cpp',
    'runtime/ultra/authorization/kernel_read.cpp',
    'runtime/ultra/authorization/request_context.cpp',
    'runtime/maplesu-sdk/sdk/include/maplesu_process_cleanup_private.h',
    'runtime/maplesu-sdk/sdk/include/maplesu_root_command_private.h',
    'runtime/maplesu-sdk/sdk/include/maplesu_request_private.h',
    'runtime/maplesu-sdk/sdk/include/maplesu_operation_fork_private.h',
    'runtime/maplesu-sdk/sdk/include/maplesu_operation_wait_private.h',
]

def snapshot():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in paths}

before = snapshot()
(out / 'kernel_module_kit_umbrella.h').write_text('#pragma once\n#include "module_err_def.h"\n', encoding='utf-8')
(out / 'module_base_kernel_mem.h').write_text(
    '#pragma once\n#include <cstdint>\nnamespace kernel_module { uint32_t get_page_size(); }\n', encoding='utf-8')
docker = ['docker', 'run', '--rm', '--pull', 'never', '--network', 'none', '--read-only',
          '--tmpfs', '/tmp:rw,exec,size=64m', '-e', 'ASAN_OPTIONS=detect_leaks=1',
          '-e', 'UBSAN_OPTIONS=halt_on_error=1', '--mount',
          f'type=bind,source={ROOT},target=/repo,readonly', '--mount',
          f'type=bind,source={out},target=/work', '-w', '/work',
          'sha256:272ada1e61c525116032246df2a790d1ccec1804b7a9e0b09203c5e650dcb78e']
compile_command = [
    'g++', '-std=c++20', '-O1', '-g', '-pthread', '-fsanitize=address,undefined',
    '-fno-omit-frame-pointer', '-fno-pie', '-no-pie', '-DMAPLESU_KERNEL_READ_CANONICAL',
    '-I/work', '-I/repo/runtime/maplesu-sdk/sdk/include', '-I/repo/runtime/maplesu-sdk/include',
    '/repo/runtime/tests/ultra_su_root_worker_cache_test.cpp',
    '/repo/runtime/ultra/authorization/kernel_read.cpp',
    '/repo/runtime/ultra/authorization/request_context.cpp',
    '/repo/runtime/maplesu-sdk/sdk/src/maplesu/process/fork_pipe.cpp',
    '-Wl,--wrap=syscall,--wrap=getuid,--wrap=geteuid,--wrap=fork,--wrap=popen',
    '-o', 'root-worker-cache',
]
commands = []
for label, command in [('compile', compile_command), ('run', ['./root-worker-cache'])]:
    result = subprocess.run(docker + command, capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=60)
    log = result.stdout + result.stderr
    (out / (label + '.log')).write_text(log, encoding='utf-8')
    commands.append(dict(label=label, argv=docker + command, exitCode=result.returncode))
    print(label, result.returncode, log[-5000:], flush=True)
    if result.returncode:
        break
stable = before == snapshot()
passed = len(commands) == 2 and all(row['exitCode'] == 0 for row in commands) and stable
(out / 'RESULT.json').write_text(json.dumps(dict(
    utc=datetime.now(timezone.utc).isoformat(), passed=passed, inputsUnchanged=stable,
    sourceSha256=before, commands=commands, deviceExecuted=False,
    scope='Actual m023/m060, fork/pipe, operation deadline and process cleanup; kernel replies and final Root environment are fixtures. Stale parent metadata does not block the fresh child request; real child denial, missing completion and original expired deadline remain failures without replay.'), indent=2) + '\n', encoding='utf-8')
raise SystemExit(0 if passed else 1)
