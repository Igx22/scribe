import ast
from pathlib import Path
import unittest

SRC = Path(__file__).resolve().parent.parent / "src"
MODULES = {path.stem for path in SRC.glob("*.py")}


def imports(path):
    """Every import statement in a file, including the ones inside functions."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]


class ModuleImportTests(unittest.TestCase):
    def test_sibling_names_are_referenced_through_their_module(self):
        found = [f"{path.relative_to(SRC)}:{node.lineno}: from {node.module} import ..."
                 for path in sorted([*SRC.glob("*.py"), *SRC.glob("judge/*.py")])
                 for node in imports(path)
                 if isinstance(node, ast.ImportFrom) and node.level == 0
                 and node.module.split(".")[0] in MODULES]
        self.assertEqual([], found, "Import the module and qualify its names, e.g. core.say.")

    def test_core_imports_no_sibling(self):
        found = []
        for node in imports(SRC / "core.py"):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            found += [f"core.py:{node.lineno}: {name}" for name in names
                      if name.split(".")[0] in MODULES | {"judge"}]
        self.assertEqual([], found, "core.py is the shared base: siblings import it, never the reverse.")


if __name__ == "__main__":
    unittest.main()
