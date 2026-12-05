"""用例路径发现与模块加载；执行生命周期由 unittest 管理。"""
import fnmatch
import hashlib
import importlib
import importlib.util
import os
from pathlib import Path
import sys
import unittest

from xat.case import get_case_meta, is_case_class


def test_files(target, pattern):
    """按规范化绝对路径去重；目录链接也可遍历，但不会循环。"""
    if target.is_file():
        yield target
        return
    seen_dirs, seen_files = set(), set()

    def fail(error):
        raise error

    for folder, dirs, files in os.walk(target, followlinks=True, onerror=fail):
        directory = Path(folder).resolve()
        if directory in seen_dirs:
            dirs[:] = []
            continue
        seen_dirs.add(directory)
        dirs.sort()
        for name in sorted(files):
            if name == "__init__.py" or not name.endswith(".py") or not fnmatch.fnmatchcase(name, pattern):
                continue
            path = (directory / name).resolve()
            if path not in seen_files:
                seen_files.add(path)
                yield path


def load_module(path):
    # 正常 Python 包沿用包名，保留相对导入和模块 fixture。
    top = path.parent
    while (top / "__init__.py").is_file():
        top = top.parent
    if top != path.parent:
        if str(top) not in sys.path:
            sys.path.insert(0, str(top))
        name = ".".join(path.relative_to(top).with_suffix("").parts)
        module = importlib.import_module(name)
        module_file = getattr(module, "__file__", None)
        if not module_file or Path(module_file).resolve() != path:
            raise ImportError("模块名冲突，请为业务包使用唯一名称：%s" % path)
        return module
    # 普通目录无需 __init__.py；不同目录的同名文件使用不同模块名。
    name = "_xat_" + hashlib.sha256(str(path).encode()).hexdigest()
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def discover(paths, pattern="test*.py"):
    """先验证全部入口，再跨入口按实际文件路径去重；不导入测试模块。"""
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    targets = [Path(path).resolve() for path in paths]
    for target in targets:
        if not target.exists():
            raise ValueError("路径不存在：%s" % target)
        if target.is_file():
            if target.suffix != ".py" or target.name == "__init__.py":
                raise ValueError("请指定测试目录或 Python 测试文件：%s" % target)
        elif not target.is_dir():
            raise ValueError("请指定普通文件或目录：%s" % target)
    files, seen = [], set()
    for target in targets:
        for file in test_files(target, pattern):
            file = file.resolve()
            if file not in seen:
                seen.add(file)
                files.append(file)
    return files


def collect(path, pattern="test*.py"):
    return collect_files(discover(path, pattern))


def _matches_filters(test, identifier, *, keyword=None, tags=()):
    if not keyword and not tags:
        return True
    meta = get_case_meta(test)
    if keyword:
        playbook_id = str(meta.get("playbook_id", ""))
        if keyword.lower() not in identifier.lower() and keyword.lower() not in playbook_id.lower():
            return False
    if tags:
        case_tags = {t.strip() for t in meta.get("tags", ()) if isinstance(t, str)}
        wanted_tags = {t.strip() for t in tags if isinstance(t, str) and t.strip()}
        if not wanted_tags.issubset(case_tags):
            return False
    return True


def collect_files(files, case_id=None, *, keyword=None, tags=()):
    suite = unittest.TestSuite()
    loader = unittest.TestLoader()
    loader.testMethodPrefix = "test_"
    for file in files:
        try:
            module = load_module(file)
            seen_classes = set()
            for value in vars(module).values():
                if (is_case_class(value)
                        and value.__module__ == module.__name__
                        and value not in seen_classes):
                    seen_classes.add(value)
                    # 只选 test_*；不触发 unittest 对 runTest 的回退。
                    for name in loader.getTestCaseNames(value):
                        identifier = f"{value.__module__}.{value.__qualname__}.{name}"
                        if case_id is not None and identifier != case_id:
                            continue
                        case = value(name)
                        if case_id is None and not _matches_filters(case, identifier, keyword=keyword, tags=tags):
                            continue
                        case._xat_source_file = str(file)
                        suite.addTest(case)
        except (Exception, SystemExit) as exc:
            # 让导入错误进入原生结果，显示路径，并继续收集其他文件。
            def failed_import(error=exc):
                raise error
            case = unittest.FunctionTestCase(failed_import, description="加载失败：%s" % file)
            case._xat_import_path = str(file)
            suite.addTest(case)
    return suite
