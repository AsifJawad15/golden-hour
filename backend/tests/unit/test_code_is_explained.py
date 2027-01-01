"""Every function and class in the service must say what it does.

The team asked for code that anybody can open and understand. A rule that isn't checked
fades under time pressure, so this test reads the source and lists what lacks a docstring.
"""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"


def _unexplained(path: Path) -> list[str]:
    """Names in one file that have no docstring. Constructors are covered by their class."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    missing = [] if ast.get_docstring(tree) or not tree.body else [f"{path.name}: the file itself"]
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        if node.name != "__init__" and not ast.get_docstring(node):
            missing.append(f"{path.relative_to(APP).as_posix()}:{node.lineno} {node.name}")
    return missing


def test_every_function_and_class_says_what_it_does():
    missing = [name for path in sorted(APP.rglob("*.py")) for name in _unexplained(path)]
    assert not missing, f"{len(missing)} without a docstring:\n" + "\n".join(missing)
