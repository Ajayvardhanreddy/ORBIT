"""Two rules from docs/ARCHITECTURE.md section 9, enforced instead of just stated.

1. Code that runs on a scheduler admin host, and the shared core, imports only the standard
   library and orbit.core.
2. Nothing under src/ imports the fault lab. The product must not know its own answers.
"""

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "orbit"
STDLIB_ONLY = ["core", "agent", "exec", "cli"]
STDLIB = set(sys.stdlib_module_names)


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # a relative import stays inside the package
                continue
            found.add(node.module or "")
    return found


def python_files(folder: Path) -> list[Path]:
    return sorted(folder.rglob("*.py")) if folder.is_dir() else []


@pytest.mark.parametrize("package", STDLIB_ONLY)
def test_privileged_and_shared_code_uses_only_the_standard_library(package):
    allowed_first_party = {"orbit", "orbit.core"} | ({f"orbit.{package}"} if package != "core" else set())
    problems = []
    for path in python_files(SRC / package):
        for module in imported_modules(path):
            top = module.split(".")[0]
            if top in STDLIB or top == "__future__":
                continue
            first_party_ok = any(
                module == name or module.startswith(name + ".") for name in allowed_first_party - {"orbit"}
            )
            if module == "orbit" or first_party_ok:
                continue
            problems.append(f"{path.relative_to(ROOT)} imports {module}")
    assert not problems, "\n".join(problems)


def test_the_core_imports_nothing_else_from_orbit():
    problems = []
    for path in python_files(SRC / "core"):
        for module in imported_modules(path):
            if module.startswith("orbit.") and not module.startswith("orbit.core"):
                problems.append(f"{path.relative_to(ROOT)} imports {module}")
    assert not problems, "\n".join(problems)


def test_the_product_never_imports_the_fault_lab():
    problems = []
    for path in python_files(SRC):
        for module in imported_modules(path):
            if module.split(".")[0] in {"lab", "tests"}:
                problems.append(f"{path.relative_to(ROOT)} imports {module}")
        text = path.read_text(encoding="utf-8")
        if "truth.json" in text and "lab/faults" in text:
            problems.append(f"{path.relative_to(ROOT)} mentions a truth file path")
    assert not problems, "\n".join(problems)


def test_only_the_server_side_may_use_third_party_packages():
    """Everything outside the server, web, store, rules, model, validate, planner, playbooks and
    report packages is covered by the stricter test above. This one catches a new package
    that nobody classified."""
    server_side = {"server", "web", "store", "rules", "model", "validate", "planner", "playbooks", "report"}
    packages = {path.name for path in SRC.iterdir() if path.is_dir() and not path.name.startswith("_")}
    assert packages == server_side | set(STDLIB_ONLY), (
        "a new package must be added to one of the two lists in this test"
    )


def test_single_file_tools_in_sbin_use_only_the_standard_library():
    problems = []
    for path in sorted((ROOT / "sbin").glob("orbit-*")):
        first_line = path.read_text(encoding="utf-8").splitlines()[0] if path.stat().st_size else ""
        if "python" not in first_line:
            continue
        for module in imported_modules(path):
            if module.split(".")[0] not in STDLIB and module != "__future__":
                problems.append(f"{path.relative_to(ROOT)} imports {module}")
    assert not problems, "\n".join(problems)
