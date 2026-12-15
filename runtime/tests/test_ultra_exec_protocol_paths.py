"""Execute the real host argv transformation without running compilers or SDK calls."""
import ast
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import sys
import unittest

SCRIPT = Path(__file__).with_name('ultra_exec_protocol_test.py')


def host_commands(root, out, commands):
    tree = ast.parse(SCRIPT.read_text(encoding='utf-8-sig'))
    definitions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    branch = next(node for node in tree.body if isinstance(node, ast.If)
                  and isinstance(node.test, ast.Attribute) and node.test.attr == 'host')
    docker = ['docker', 'run', '--fixture-prefix']
    namespace = dict(args=SimpleNamespace(host=True), root=PurePosixPath(root), out=PurePosixPath(out),
                     commands=[[*docker, '-c', 'exec "$@"', 'sh', *command] for command in commands],
                     docker=docker, sys=sys)
    exec(compile(ast.Module(body=definitions + [branch], type_ignores=[]), str(SCRIPT), 'exec'), namespace)
    return namespace['commands']


class UltraExecHostPathTest(unittest.TestCase):
    def test_github_runner_root_is_not_rewritten_by_work_output_mapping(self):
        root = '/home/runner/work/MapleSU/MapleSU'
        out = '/home/runner/work/_temp/su-protocol-relay'
        self.assertEqual([['g++', '-Wno-error=volatile', '-I' + root + '/runtime/src',
                           root + '/runtime/src/su_session.cpp', '-o', out + '/runtime-probe']],
                         host_commands(root, out, [['g++', '-I/repo/runtime/src',
                             '/repo/runtime/src/su_session.cpp', '-o', '/work/runtime-probe']]))

    def test_inserted_paths_with_repo_and_work_are_only_mapped_once(self):
        pairs = [('/repo/checkout/work/tree', '/work/results/repo/run'),
                 ('/home/runner/work/repo/source', '/home/runner/repo/work/_temp/run')]
        for root, out in pairs:
            with self.subTest(root=root, out=out):
                self.assertEqual([[root + '/source.cpp', out + '/probe']],
                    host_commands(root, out, [['/repo/source.cpp', '/work/probe']]))

    def test_include_arguments_map_the_original_virtual_prefix(self):
        root, out = '/home/runner/work/source', '/home/runner/repo/work/results'
        self.assertEqual([['g++', '-Wno-error=volatile', '-I' + root + '/include', '-I' + out + '/generated']],
            host_commands(root, out, [['g++', '-I/repo/include', '-I/work/generated']]))

    def test_nonvirtual_arguments_and_prefix_boundaries_remain_exact(self):
        values = ['/home/runner/work/MapleSU/file.cpp', '/repository/file', '/worktree/file',
                  '-Wl,-rpath,/work/lib', '-DORIGIN=/repo/source', 'echo /repo/source', 'payload/work/data']
        self.assertEqual([values], host_commands('/root/source', '/root/result', [values]))

    def test_exact_virtual_directories_are_translated_once(self):
        self.assertEqual([['/repo/source', '/work/output', '-I/repo/source', '-I/work/output']],
            host_commands('/repo/source', '/work/output', [['/repo', '/work', '-I/repo', '-I/work']]))

    def test_host_python_and_gcc_dispatch_are_preserved(self):
        self.assertEqual([[sys.executable, '/home/runner/work/source/test.py', '--inside', '/home/runner/work/out/probe'],
                          ['g++', '-Wno-error=volatile', '-std=c++20', '-o', '/home/runner/work/out/probe']],
            host_commands('/home/runner/work/source', '/home/runner/work/out',
                [['python3', '/repo/test.py', '--inside', '/work/probe'],
                 ['g++', '-std=c++20', '-o', '/work/probe']]))


if __name__ == '__main__':
    unittest.main()
