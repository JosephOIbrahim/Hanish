"""Domain blindness.

Two independent defences, because they catch different failures:

  1. DEPENDENCY DIRECTION -- core imports no host code. This is the invariant.
  2. VOCABULARY GREP      -- a cheap smoke test. Catches domain nouns leaking
                             into identifiers and values, which import rules
                             never see.

The core is a lattice -- time ← past ← future ← present, with the package root
on top -- and no layer may import from a higher one. Every Python file under
hanish/ is either placed in that lattice or registered as host-side; a file in
neither place fails, so a new module joins these checks on purpose.

Every check is a function of a package root. The bite tests run those same
functions over small fake packages, so a bite test cannot drift from the gate.

The grep is not architecture. Do not mistake it for architecture.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "hanish"

# Where each top-level entry of the package sits in the core lattice. A lower
# rank may not import a higher one. The package root sits on top.
CORE_RANKS = {"time.py": 0, "past": 1, "future": 2, "present": 3, "__init__.py": 4}

# Host-side code. It may speak a host's vocabulary, and the core may never
# import it. receipts.py names git objects and is imported only by adapters
# and tests.
HOST_SIDE = {"adapters", "receipts.py"}

# Nouns from every host we have or plan. If one of these appears in core,
# the substrate has quietly become a tool for one application.
DOMAIN_NOUNS = [
    "houdini", "usd", "solaris", "karma", "node", "cook", "render",
    "shader", "frame", "sim", "vex", "commit", "git", "github", "build",
    "test_suite", "pipeline", "workflow", "runner",
]

STDLIB_OK = {
    "json", "os", "uuid", "hashlib", "dataclasses", "datetime", "enum",
    "typing", "pathlib", "__future__", "collections", "itertools",
    "msvcrt", "fcntl", "time", "contextlib", "math", "re", "difflib",
}

# A tripwire, not a sandbox: it catches the plain ways to import without an
# import statement. Determined code can still find others. __doc__ is here
# because every other check reads a docstring as prose, so code that reads
# one back at run time could keep its payload there.
DYNAMIC_NAMES = {"__import__", "exec", "eval", "compile", "__builtins__", "__doc__"}
DYNAMIC_STRINGS = {"__import__", "__builtins__", "__doc__"}


def _read(path: Path) -> str:
    with tokenize.open(path) as f:  # decode as the interpreter does, cookie and all
        return f.read()


def _top(path: Path, root: Path) -> str:
    return path.relative_to(root).parts[0]


def _rank(path: Path, root: Path) -> int | None:
    return CORE_RANKS.get(_top(path, root))


def _core_files(root: Path = ROOT) -> list[Path]:
    """Every Python file under the package that is not host-side, at any
    depth. A file that is not placed in the lattice still counts as core here,
    so it is checked while _unplaced reports it."""
    return sorted(
        p for p in root.rglob("*.py")
        if _top(p, root) not in HOST_SIDE
    )


def _label(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


UNREADABLE = {".pyw", ".pyd", ".so", ".pyc"}


def _unplaced(root: Path = ROOT) -> list[str]:
    missing = [f"{name} is missing" for name in CORE_RANKS if not (root / name).exists()]
    hidden = [
        f"{_label(p, root)} is importable but unread by G5"
        for p in root.rglob("*")
        if _top(p, root) not in HOST_SIDE and (p.is_symlink() or (
            p.suffix.lower() in UNREADABLE | {".py"} and p.suffix != ".py" and not (
                p.suffix == ".pyc" and p.parent.name == "__pycache__" and p.name.count(".") > 1)))
    ]
    return missing + hidden + [
        f"{_label(p, root)} is neither in the lattice nor host-side"
        for p in _core_files(root)
        if _rank(p, root) is None
    ]


def _relative_targets(path: Path, root: Path, node: ast.ImportFrom):
    """The package-relative module paths a relative import names, or None
    for an import that climbs above the package root."""
    base = path.relative_to(root).parent.parts
    climb = node.level - 1
    if climb > len(base):
        return [None]
    base = base[: len(base) - climb]
    if node.module:
        return [base + tuple(node.module.split("."))]
    return [base + (alias.name,) for alias in node.names]


def _is_core_module(target: tuple[str, ...] | None, root: Path) -> bool:
    if target is None:
        return False
    if target and target[0] in HOST_SIDE | {t.removesuffix(".py") for t in HOST_SIDE}:
        return False
    where = root.joinpath(*target)
    return where.with_suffix(".py").is_file() or (where / "__init__.py").is_file()


def _imports(root: Path):
    """(path, absolute names, relative targets) for every core file."""
    for path in _core_files(root):
        absolute, relative = [], []
        for node in ast.walk(ast.parse(_read(path))):
            if isinstance(node, ast.Import):
                absolute.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    absolute.append(node.module or "")
                else:
                    relative.extend(_relative_targets(path, root, node))
        yield path, absolute, relative


def _adapter_imports(root: Path = ROOT) -> list[str]:
    host_tops = {t.removesuffix(".py") for t in HOST_SIDE}
    offenders = []
    for path, absolute, relative in _imports(root):
        for name in absolute:
            if "adapter" in name:
                offenders.append(f"{_label(path, root)} imports {name}")
        for target in relative:
            if target and (target[0] in host_tops or any("adapter" in t for t in target)):
                offenders.append(f"{_label(path, root)} imports host-side {'.'.join(target)}")
    return offenders


def _dependency_offenders(root: Path = ROOT) -> list[str]:
    offenders = []
    for path, absolute, relative in _imports(root):
        for name in absolute:
            if name.split(".")[0] not in STDLIB_OK:
                offenders.append(f"{_label(path, root)}: {name}")
        for target in relative:
            if not _is_core_module(target, root):
                where = "above the package" if target is None else ".".join(target)
                offenders.append(f"{_label(path, root)}: relative import of {where}")
    return offenders


def _upward_edges(root: Path = ROOT) -> list[str]:
    offenders = []
    for path, _, relative in _imports(root):
        mine = _rank(path, root)
        if mine is None:
            continue
        for target in relative:
            theirs = CORE_RANKS.get(target[0]) if target else None
            if theirs is None and target and len(target) == 1:
                theirs = CORE_RANKS.get(target[0] + ".py")
            if theirs is not None and theirs > mine:
                offenders.append(f"{_label(path, root)} walks {'.'.join(target)} (upward edge)")
    return offenders


def _docstrings(tree: ast.AST) -> list[ast.Constant]:
    return [
        node.body[0].value for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and ast.get_docstring(node, clean=False) is not None
    ]


def _docstring_spans(src: str) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """(start, end) of each docstring as tokenize counts them: lines split on
    newline only, columns in characters, not ast's UTF-8 bytes."""
    lines = src.split("\n")

    def at(line: int, col: int) -> tuple[int, int]:
        return line, len(lines[line - 1].encode()[:col].decode())

    return [
        (at(d.lineno, d.col_offset), at(d.end_lineno, d.end_col_offset))
        for d in _docstrings(ast.parse(src))
    ]


def _dynamic_imports(root: Path = ROOT) -> list[str]:
    offenders = []
    for path in _core_files(root):
        tree = ast.parse(_read(path))
        prose = {id(d) for d in _docstrings(tree)}
        for node in ast.walk(tree):
            if id(node) in prose and node.value not in DYNAMIC_STRINGS:
                continue
            if isinstance(node, ast.Name) and node.id in DYNAMIC_NAMES:
                offenders.append(f"{_label(path, root)}:{node.lineno} {node.id}")
            elif isinstance(node, ast.Attribute) and node.attr in DYNAMIC_STRINGS:
                offenders.append(f"{_label(path, root)}:{node.lineno} .{node.attr}")
            elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
                  and any(s in node.value for s in DYNAMIC_STRINGS)):
                offenders.append(f"{_label(path, root)}:{node.lineno} {node.value!r}")
    return offenders


def _executable_source(path: Path) -> str:
    """Executable tokens, comments and docstrings dropped, in every spelling
    _spellings gives.

    Prose that MENTIONS a domain noun is harmless -- this very test file is
    full of them. An identifier or a runtime string literal containing one is
    a leak. Only the second kind is grepped. Comments and docstrings are found
    by token, so a '#' inside a string literal hides nothing and code that
    shares a docstring's line is still read. Every spelling is kept because
    each can lose a noun another finds: a split breaks `workFlow` apart, and
    NFKC glues a letter onto `\u2122render`.
    """
    src = _read(path)
    docstrings = _docstring_spans(src)
    return _spellings(" ".join(
        tok.string for tok in tokenize.generate_tokens(io.StringIO(src).readline)
        if tok.type != tokenize.COMMENT
        and not (tok.type == tokenize.STRING
                 and any(a <= tok.start and tok.end <= b for a, b in docstrings))
    ))


def _spellings(text: str) -> str:
    """As written and NFKC-normalised, each also camel-split and then
    acronym-split, lowered: no spelling an earlier gate read is dropped."""
    views = []
    for t in (text, unicodedata.normalize("NFKC", text)):
        camel = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", t)
        views += [t, camel, re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", camel)]
    return "\n".join(views).lower()


def _noun_pattern(noun: str) -> str:
    """The noun with no letter touching it, plural allowed: `cook_duration`,
    `node_id`, `nodes` and `cookDuration` match; `rebuild` and `digits` do not."""
    return rf"(?<![a-z]){re.escape(noun)}(?:e?s)?(?![a-z])"


def _vocabulary_offenders(root: Path = ROOT) -> list[str]:
    offenders = []
    for path in _core_files(root):
        text = _executable_source(path) + "\n" + _spellings(_label(path, root))
        for noun in DOMAIN_NOUNS:
            if re.search(_noun_pattern(noun), text):
                offenders.append(f"{_label(path, root)}: {noun!r}")
    return offenders


def test_every_module_is_placed():
    """A new module joins the lattice, or is registered host-side, on purpose."""
    offenders = _unplaced()
    assert not offenders, "; ".join(offenders)


def test_core_imports_no_adapter():
    """The invariant. Dependency flows one way: host-side code imports core,
    never the reverse."""
    offenders = _adapter_imports()
    assert not offenders, "; ".join(offenders)


def test_core_has_no_third_party_dependencies():
    """The core depends on the standard library, its own layers, and nothing
    else. A substrate with a dependency tree is a substrate that rots. Every
    relative import must name a core Python module."""
    offenders = _dependency_offenders()
    assert not offenders, "; ".join(offenders)


def test_core_has_no_dynamic_imports():
    """A tripwire for imports that dodge the import statement."""
    offenders = _dynamic_imports()
    assert not offenders, "; ".join(offenders)


def test_lattice_flows_forward():
    """The lattice is time ← past ← future ← present, and it is load-bearing:
    no layer imports from a higher one. An upward edge is a law drift."""
    offenders = _upward_edges()
    assert not offenders, "; ".join(offenders)


def test_core_contains_no_domain_vocabulary():
    """Smoke test over executable source and module paths, never prose. Cheap,
    and it catches what import rules cannot: a domain noun baked into an
    identifier, a value, or a file name."""
    offenders = _vocabulary_offenders()
    assert not offenders, "domain vocabulary in core: " + "; ".join(offenders)


_BASE_PACKAGE = {
    "__init__.py": "",
    "time.py": "",
    "past/__init__.py": "",
    "past/events.py": "",
    "future/__init__.py": "",
    "future/claims.py": "",
    "present/__init__.py": "",
    "present/substrate.py": "",
}


def _fake_package(tmp_path: Path, files: dict[str, str]) -> Path:
    """A small package shaped like hanish/, with `files` laid over it."""
    root = tmp_path / "pkg"
    for rel, text in {**_BASE_PACKAGE, **files}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# Every known way to get past G5. Each one must be caught by the same
# function the real gate runs.
ESCAPES = [
    ("snake-case-noun", {"past/events.py": "cook_duration = 1\n"},
     _vocabulary_offenders),
    ("noun-before-id", {"past/events.py": "node_id = 1\n"},
     _vocabulary_offenders),
    ("plural-noun", {"future/claims.py": "nodes = []\n"},
     _vocabulary_offenders),
    ("camel-case-noun", {"present/substrate.py": "cookDuration = 1\n"},
     _vocabulary_offenders),
    ("hash-inside-a-string", {"past/events.py": 'mark = "#"; node = 1\n'},
     _vocabulary_offenders),
    ("nested-directory",
     {"past/sub/__init__.py": "", "past/sub/leak.py": "node = 1\n"},
     _vocabulary_offenders),
    ("package-init-file", {"past/__init__.py": "node = 1\n"},
     _vocabulary_offenders),
    ("new-top-level-module", {"query.py": "node = 1\n"},
     _vocabulary_offenders),
    ("unplaced-top-level-module", {"query.py": "x = 1\n"},
     _unplaced),
    ("non-utf8-locale", {"past/events.py": '"""time \u2190 past"""\nnode = 1\n'},
     _vocabulary_offenders),
    ("relative-native-import", {"past/events.py": "from .._native import fast\n"},
     _dependency_offenders),
    ("module-less-adapter-import",
     {"past/events.py": "from .. import adapters\n", "adapters/__init__.py": ""},
     _adapter_imports),
    ("core-imports-host-side-module",
     {"present/substrate.py": "from ..receipts import y\n", "receipts.py": "y = 1\n"},
     _adapter_imports),
    ("module-less-upward-import", {"past/events.py": "from .. import present\n"},
     _upward_edges),
    ("dunder-import", {"past/events.py": '__import__("ctypes")\n'},
     _dynamic_imports),
    ("exec-of-an-import", {"past/events.py": 'exec("import ctypes")\n'},
     _dynamic_imports),
    ("camel-split-noun", {"past/events.py": "workFlow = HouDini = 1\n"}, _vocabulary_offenders),
    ("acronym-camel", {"past/events.py": "USDStage = 1\n"}, _vocabulary_offenders),
    ("docstring-shares-line", {"past/events.py": 'def cook_duration(): "d"\n'},
     _vocabulary_offenders),
    ("line-desync", {"past/events.py": "# a\x0cb\ncook_duration = 1\n# c\n"},
     _vocabulary_offenders),
    ("nfkc-identifier", {"past/events.py": "\uff43\uff4f\uff4f\uff4b_duration = 1\n"},
     _vocabulary_offenders),
    ("pycache-source", {"past/__pycache__/leak.py": "import ctypes\n",
                        "past/events.py": "from .__pycache__.leak import x\n"},
     _dependency_offenders),
    ("native-shadow", {"past/events.so": "", "past/events.pyd": ""}, _unplaced),
    ("pyw-module", {"past/leak.pyw": "node = 1\n"}, _unplaced),
    ("attribute-import",
     {"past/events.py": "import os\nos.sys.modules['builtins'].__import__('x')\n"},
     _dynamic_imports),
    ("relative-adapter-named-module",
     {"past/events.py": "from .adapter_shim import x\n", "past/adapter_shim.py": "x = 1\n"},
     _adapter_imports),
    ("acronym-plural", {"past/events.py": "stageUSDs = 1\n"}, _vocabulary_offenders),
    ("nfkc-glues-a-letter", {"past/events.py": 'x = "\u2122render"\n'},
     _vocabulary_offenders),
    ("docstring-is-the-payload",
     {"past/events.py": '"""__import__"""\nimport os\n'
                        'getattr(os.sys.modules["builtins"], __doc__)("x")\n'},
     _dynamic_imports),
    ("docstring-read-by-position",
     {"past/events.py": '"""__import__"""\nimport os\n'
                        'getattr(os.sys.modules["builtins"], list(globals().values())[1])("x")\n'},
     _dynamic_imports),
    ("docstring-read-back",
     {"past/events.py": '"""  __import__  """\nimport os\n'
                        'getattr(os.sys.modules["builtins"], __doc__.strip())("x")\n'},
     _dynamic_imports),
    ("function-docstring-read-back",
     {"past/events.py": 'import os\ndef f():\n    """ __import__ """\n'
                        'getattr(os.sys.modules["builtins"], f.__doc__.strip())("x")\n'},
     _dynamic_imports),
    ("docstring-read-by-name",
     {"past/events.py": 'import os\ndef f():\n    """ __import__ """\n'
                        'name = getattr(f, "__doc__").strip()\n'
                        'getattr(os.sys.modules["builtins"], name)("x")\n'},
     _dynamic_imports),
    ("upper-case-suffix", {"past/leak.PYW": "node = 1\n"}, _unplaced),
    ("upper-case-source", {"past/leak.PY": "x = 1\n"}, _unplaced),
    ("coding-cookie", {"past/events.py": "# coding: utf-7\n# +AAo-import ctypes\n"},
     _dependency_offenders),
    ("noun-in-a-file-name", {"past/render_queue.py": "x = 1\n"}, _vocabulary_offenders),
    ("annotation-eval", {"past/events.py": "def f(x: \"__import__('x')\"): pass\n"},
     _dynamic_imports),
]

# What the gate must NOT flag, so tightening never turns into noise.
NEAR_MISSES = [
    ("prose-mentions",
     {"past/events.py": '"""A docstring mentioning commit is fine."""\n'
                        "x = 1  # a comment about a node\n"},
     _vocabulary_offenders),
    ("words-that-contain-a-noun",
     {"past/events.py": "rebuild = digits = simple = framework = convex = 1\n"},
     _vocabulary_offenders),
    ("host-side-code-speaks-its-host",
     {"adapters/__init__.py": "", "adapters/ci.py": "commit_sha = 1\n",
      "receipts.py": "commit_sha = 1\n"},
     _vocabulary_offenders),
    ("relative-imports-of-core-modules",
     {"future/claims.py": "from ..time import now\nfrom ..past import events\n"},
     _dependency_offenders),
    ("downward-imports",
     {"future/claims.py": "from ..past import events\n",
      "__init__.py": "from .present import substrate\n"},
     _upward_edges),
    ("odd-docstrings",
     {"past/events.py": '("""mentions commit""")\n',
      "future/claims.py": '"""a""" """mentions node and __import__"""\nx = "\uff02"\n'},
     _vocabulary_offenders),
    ("docstring-mentions-import", {"past/events.py": '"""Never call __import__."""\n'},
     _dynamic_imports),
    ("host-side-native-code", {"adapters/__init__.py": "", "adapters/fast.pyd": ""},
     _unplaced),
    ("getattr-is-allowed", {"past/events.py": "x = getattr(object, 'y', None)\n"},
     _dynamic_imports),
]


@pytest.mark.parametrize(
    "files, check", [(f, c) for _, f, c in ESCAPES], ids=[i for i, _, _ in ESCAPES]
)
def test_each_known_escape_is_caught(tmp_path, files, check):
    """A test that never fails is not a test. Every escape must be caught by
    the function the real gate runs, never by a look-alike."""
    assert check(_fake_package(tmp_path, files))


@pytest.mark.parametrize(
    "files, check", [(f, c) for _, f, c in NEAR_MISSES], ids=[i for i, _, _ in NEAR_MISSES]
)
def test_near_misses_are_not_caught(tmp_path, files, check):
    assert check(_fake_package(tmp_path, files)) == []


def test_a_missing_package_is_not_green(tmp_path):
    assert _unplaced(tmp_path / "nowhere")


def test_a_stale_bytecode_cache_is_not_flagged(tmp_path):
    root = _fake_package(tmp_path, {"past/__pycache__/events.cpython-312.pyc": ""})
    assert _unplaced(root) == []
