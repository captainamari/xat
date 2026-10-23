"""业务文件发现规则：在实际 CLI 子进程中验证执行范围。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, name, source):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    def run_cli(self, path):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("PYTHONPATH", None)
        return subprocess.run([sys.executable, "-m", "xat", "run", str(path), "-v"],
                              cwd=self.folder, env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=20)

    def test_single_file_does_not_import_nested_namesake(self):
        self.write("business/__init__.py", "")
        self.write("business/nested/__init__.py", "")
        file = self.write("business/test_order.py", """
            from xat import XBaseCase
            class Order(XBaseCase):
                def test_selected(self): pass
        """)
        self.write("business/nested/test_order.py", 'raise RuntimeError("UNSELECTED")')
        p = self.run_cli(file)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Ran 1 test", p.stderr)
        self.assertNotIn("UNSELECTED", p.stderr)

    def test_plain_nested_directories_and_same_names_are_distinct(self):
        for folder in ("a/deeper", "b"):
            self.write(folder + "/test_order.py", """
                from xat import XBaseCase
                class Order(XBaseCase):
                    def test_one(self): pass
                    def test_two(self): pass
            """)
        self.write("b/helper.py", 'raise RuntimeError("NOT_A_TEST_FILE")')
        self.write("b/test_notes.txt", 'raise RuntimeError("NOT_PYTHON")')
        p = self.run_cli(self.folder)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Ran 4 tests", p.stderr)

    def test_only_local_subclasses_and_test_methods_without_duplicate_aliases(self):
        self.write("business/__init__.py", "")
        self.write("business/base.py", """
            from xat import XBaseCase
            class BusinessBase(XBaseCase):
                def test_inherited(self): pass
        """)
        self.write("business/test_cases.py", """
            import unittest
            from .base import BusinessBase
            from xat import XBaseCase
            class First(BusinessBase):
                def test_own(self): pass
                def testWithoutUnderscore(self): raise AssertionError('WRONG_METHOD')
            Alias = First
            class Second(XBaseCase):
                def test_second(self): pass
            class Plain(unittest.TestCase):
                def test_plain(self): raise AssertionError('WRONG_BASE')
            class RunOnly(XBaseCase):
                def runTest(self): raise AssertionError('WRONG_ENTRY')
        """)
        p = self.run_cli(self.folder)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Ran 3 tests", p.stderr)

    def test_imported_test_class_is_not_executed_again(self):
        self.write("business/__init__.py", "")
        self.write("business/test_one.py", """
            from xat import XBaseCase
            class Original(XBaseCase):
                def test_original(self): pass
        """)
        self.write("business/test_two.py", """
            from .test_one import Original
            from xat import XBaseCase
            class Second(XBaseCase):
                def test_second(self): pass
        """)
        p = self.run_cli(self.folder)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Ran 2 tests", p.stderr)

    def test_symlink_dedup_cycle_and_fresh_cli_run(self):
        file = self.write("real/test_order.py", """
            from pathlib import Path
            from xat import XBaseCase
            class Order(XBaseCase):
                def test_run(self):
                    with Path('executions.txt').open('a') as output: output.write('run\\n')
        """)
        try:
            (self.folder / "test_alias.py").symlink_to(file)
            (self.folder / "alias_dir").symlink_to(file.parent, target_is_directory=True)
            (file.parent / "cycle").symlink_to(self.folder, target_is_directory=True)
        except OSError as exc:
            self.skipTest("当前环境不能创建符号链接：%s" % exc)
        for path in (".", self.folder.resolve()):
            p = self.run_cli(path)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("Ran 1 test", p.stderr)
        self.assertEqual((self.folder / "executions.txt").read_text(), "run\nrun\n")

    def test_import_error_keeps_path_and_other_tests(self):
        broken = self.write("a/test_broken.py", 'raise RuntimeError("BROKEN_IMPORT")')
        self.write("b/test_good.py", """
            from xat import XBaseCase
            class Good(XBaseCase):
                def test_still_runs(self): pass
        """)
        p = self.run_cli(self.folder)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn(str(broken), p.stderr)
        self.assertIn("BROKEN_IMPORT", p.stderr)
        self.assertIn("test_still_runs", p.stderr)

    def test_plain_unittest_only_means_no_xat_cases(self):
        self.write("test_plain.py", """
            import unittest
            class Plain(unittest.TestCase):
                def test_one(self): pass
        """)
        p = self.run_cli(self.folder)
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("未发现测试用例", p.stderr)


if __name__ == "__main__":
    unittest.main()
