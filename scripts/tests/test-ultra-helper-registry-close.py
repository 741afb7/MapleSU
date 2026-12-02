"""Exercise actual helper framing with a contended SDK registry at both parent closes."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, required=True)
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
out = args.out.resolve()
out.mkdir(parents=True, exist_ok=False)
sources = ['runtime/ultra/bridge/sdk_call_scope.cpp', 'runtime/ultra/bridge/sdk_call_scope.h',
           'runtime/ultra/bridge/installed_helper_readback.cpp', 'runtime/ultra/bridge/installed_helper_readback.h',
           'runtime/ultra/bridge/manager_owner_root_probe.h', 'runtime/ultra/bridge/manager_owner_identity.h',
           'runtime/tests/ultra_helper_registry_close_test.cpp',
           'runtime/tests/ultra_helper_readback_transport_test.cpp',
           'runtime/maplesu-sdk/sdk/include/maplesu_deadline_private.h',
           'runtime/maplesu-sdk/sdk/include/maplesu_operation_fork_private.h',
           'runtime/maplesu-sdk/sdk/include/maplesu_operation_wait_private.h',
           'scripts/tests/test-ultra-helper-registry-close.py']
before = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in sources}
(out / 'kernel_module_kit_umbrella.h').write_text('#pragma once\n#include "module_err_def.h"\n'
    '#include "module_base_kernel_mem.h"\nnamespace kernel_module { uint32_t get_page_size(); }\n')
docker = ['docker', 'run', '--rm', '--pull', 'never', '--network', 'none', '--read-only',
          '--cpus', '1', '--memory', '512m', '--tmpfs', '/tmp:rw,size=32m',
          '--mount', f'type=bind,source={root},target=/repo,readonly',
          '--mount', f'type=bind,source={out},target=/case', '-w', '/case',
          'sha256:272ada1e61c525116032246df2a790d1ccec1804b7a9e0b09203c5e650dcb78e']
compile_argv = ['g++', '-std=c++17', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
                '-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections',
                '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-fno-pie', '-no-pie',
                '-I/case', '-I/repo/runtime/maplesu-sdk/sdk/include', '-I/repo/runtime/maplesu-sdk/include',
                '/repo/runtime/tests/ultra_helper_registry_close_test.cpp',
                *[f'-Wl,--wrap={name}' for name in ('pipe2', 'fork', 'waitpid', 'close', 'write', 'open', 'fstat', 'lstat', 'getresuid')],
                '-pthread', '-lrt', '-o', 'helper-registry-close']
records = []
for label, argv in [('compile', compile_argv), ('run-write-end', ['./helper-registry-close', '1']),
                    ('run-read-end', ['./helper-registry-close', '2'])]:
    started = time.monotonic()
    try:
        result = subprocess.run(docker + argv, capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=55)
        output, exit_code = result.stdout + result.stderr, result.returncode
    except subprocess.TimeoutExpired as error:
        output = (error.stdout or b'').decode('utf-8', errors='replace') + (error.stderr or b'').decode('utf-8', errors='replace')
        output += '\nHost command exceeded 55 seconds; no behavioral test verdict.\n'
        exit_code = 124
    (out / f'{label}.log').write_text(output, encoding='utf-8')
    print(output, end='')
    records.append(dict(stage=label, argv=docker + argv, exitCode=exit_code,
                        seconds=time.monotonic() - started))
    if label == 'compile' and exit_code:
        break
after = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in sources}
passed = len(records) == 3 and all(stage['exitCode'] == 0 for stage in records) and before == after
(out / 'RESULT.json').write_text(json.dumps(dict(recordedAt=datetime.now(timezone.utc).isoformat(),
    passed=passed, stages=records, inputsBefore=before, inputsAfter=after, sourcesStable=before == after,
    deviceOperations=0, formalBuild=False,
    scope='Real SDK pipe/close/fork/wait wrappers, registry lock, complete helper producer, framing, '
          'consumer, EOF and child cleanup. An event holds the registry mutex at each parent close; '
          'the holder releases after a bounded test wait or close return. No operation retries, '
          'Android Root or device qualification. Owner authentication/Root '
          'remain the existing transport fixture seams.'), indent=2) + '\n', encoding='utf-8')
raise SystemExit(0 if passed else 1)
