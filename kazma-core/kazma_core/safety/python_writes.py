"""What a Python snippet does with a path in Kazma's install, read from its text.

``python_exec`` on the host has no boundary of its own (its container and E2B
are theirs), so before a snippet runs there ``safety/install_edits`` asks
whether it would change Kazma's install. Two earlier readings each failed a
review:

- the first refused any snippet that writes somewhere and quotes an install
  path, so reading ``tests/data.csv`` while writing ``out.txt`` was refused
  in a workspace that is the install's folder;
- the second matched each writer it knew to the path that writer names, and
  saw nothing it did not know: ``w = open; w(T, 'w')``, ``files = [T]`` then
  ``for f in files: open(f, 'w')``, ``getattr(nt, 'remove')(T)``,
  ``nt.replace('x', T)``, a lambda, a comprehension, ``+=``,
  ``'{}/x.py'.format(...)``, ``_io.FileIO(T, 'w')``, ``np.memmap(T,
  mode='w+')``, a junction made to the install (review of the install block's
  follow-ups, 2026-12-02).

**Default deny.** Every string the snippet spells -- a literal, or one made
from literals by ``+``, ``/``, ``%``, f-strings, ``.format``, ``.join``,
``Path(...)``, ``os.path.join`` and the names they are given -- that names the
install's code may only be read: handed to a known reader (``open`` and its
kin in a reading mode, ``read_csv``, ``Path.read_text``,
``os.path.exists``, the source of a copy), compared, printed or logged, or
carried -- into a name, a container, a string or path made from it, a
function of the snippet's own -- to a place held to the same rule. Anything
else refuses: a writer, a mover, either end of a link, a call this module
does not know, an attribute or class member it is stored in. A name the
snippet defines itself (a function, a class member, a rebinding of ``open``,
a parameter) is never trusted to read. A folder that holds the install
(``.`` in a workspace that is the install's folder) may not be moved or
deleted.

Not seen here: a path built at runtime from parts the text does not spell
(``chr``, ``base64``, a folder's listing), and code the snippet writes and
then imports. The install guard in the snippet's process
(``safety/install_guard``) refuses those writes as they happen. Nothing here
runs the snippet.
"""

from __future__ import annotations

import ast
import itertools
import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

logger = logging.getLogger(__name__)

__all__ = [
    "CARRYING_CALLS",
    "COPY_SOURCES",
    "MODE_OPENERS",
    "PATH_MAKERS",
    "PATH_READERS",
    "PURE_CALLS",
    "TREE_CHANGERS",
    "PathUse",
    "install_path_use",
]

# ── what a call does with a path ─────────────────────────────────────────

#: Calls whose mode decides whether they write, with the mode each takes
#: when none is given. The path is the first argument (a path object's
#: ``.open(mode)``: the object), the mode the second or ``mode=``.
MODE_OPENERS: dict[str, str] = {
    "open": "r", "ZipFile": "r", "PyZipFile": "r", "TarFile": "r", "GzipFile": "rb",
    "BZ2File": "r", "LZMAFile": "r", "FileIO": "r", "memmap": "r+",
}

#: Receivers whose ``open`` writes when no mode is given (``shelve.open(p)``
#: makes or changes its database) and those that take ``os.open`` flags.
_OPENS_TO_WRITE = frozenset({"shelve"})
_OPENS_WITH_FLAGS = frozenset({"os", "nt", "posix"})

#: ``os.open`` flags that only read.
_READ_FLAGS = frozenset({"O_RDONLY", "O_BINARY", "O_TEXT", "O_NOINHERIT", "O_CLOEXEC",
                         "O_SEQUENTIAL", "O_RANDOM", "O_NOFOLLOW", "O_NONBLOCK", "O_NOATIME"})

#: Calls that only read the paths they are given and return what they read
#: (text, data, a yes or no): the argument goes no further.
PATH_READERS: frozenset[str] = frozenset({
    # Data and file readers.
    "read_csv", "read_table", "read_fwf", "read_excel", "read_json", "read_parquet",
    "read_feather", "read_orc", "read_pickle", "read_hdf", "read_stata", "read_sas",
    "read_spss", "read_xml", "read_html", "load", "loadtxt", "genfromtxt", "fromfile",
    "imread", "read_image", "read", "read_file", "parse", "iterparse", "getline", "getlines",
    "checkcache", "guess_type", "is_zipfile", "is_tarfile", "what", "cmp", "cmpfiles",
    "load_workbook", "open_workbook", "PdfReader",
    # os.path and os, reading.
    "exists", "lexists", "isfile", "isdir", "islink", "ismount", "isabs", "isjunction",
    "getsize", "getmtime", "getctime", "getatime", "samefile", "stat", "lstat", "access",
    "fnmatch", "fnmatchcase",
    # A path object's own readers.
    "read_text", "read_bytes", "is_file", "is_dir", "is_symlink", "is_mount", "is_junction",
    "is_block_device", "is_char_device", "is_fifo", "is_socket", "is_absolute",
    "is_relative_to", "is_reserved", "match", "owner", "group", "as_posix", "as_uri",
})

#: Calls that read a folder or a link and return paths in it: what they
#: return is the install's too (``for f in Path(T).rglob('*'): f.unlink()``).
_LISTERS = frozenset({"glob", "iglob", "rglob", "iterdir", "walk", "listdir", "scandir",
                      "readlink"})

#: Copies: the first argument (``src=``) is only read; the second is written.
#: ``dump`` has the same shape: its first argument is data (json's, pickle's),
#: its second the place written (joblib's writes the path it is given).
COPY_SOURCES: frozenset[str] = frozenset({
    "copy", "copy2", "copyfile", "copytree", "copymode", "copystat", "dump",
})

#: Calls that take their arguments as data and keep nothing of them.
PURE_CALLS: frozenset[str] = frozenset({
    "print", "len", "bool", "hash", "id", "isinstance", "issubclass", "type",
    "callable", "hasattr", "any", "all", "abs", "round", "ord",
    "debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log",
    "search", "fullmatch", "findall", "finditer", "compile", "escape",
    # Not ``dump``: json's takes an open file, but joblib's writes the path it
    # is given (an unknown call with a path in the install is refused).
    "dedent", "indent", "wrap", "fill", "shorten", "writerow", "writerows",
    "plot", "bar", "barh", "scatter", "hist", "pie", "boxplot", "violinplot", "xlabel",
    "ylabel", "title", "suptitle", "legend", "text", "annotate", "xticks", "yticks",
    "set_xlabel", "set_ylabel", "set_title", "set_xticks", "set_yticks", "set_xticklabels",
    "set_yticklabels", "figtext", "axhline", "axvline", "grid", "fill_between", "errorbar",
})

#: Calls whose result holds their arguments: what they return is held to the
#: same rule (``str(T)``, ``sorted([T])``, ``json.dumps(T)``).
CARRYING_CALLS: frozenset[str] = frozenset({
    "str", "repr", "ascii", "format", "list", "tuple", "set", "frozenset", "dict", "sorted", "reversed",
    "enumerate", "zip", "iter", "next", "min", "max", "dumps", "sub", "subn", "chain",
    "DataFrame", "Series", "Index", "array", "asarray", "Counter", "OrderedDict", "deque",
    "copy", "deepcopy", "basename", "split", "splitext", "splitdrive",
})

#: Calls that make a path from their arguments (each argument a part). A path
#: object's makers return one; ``os.path``'s return a string.
PATH_MAKERS: frozenset[str] = frozenset({
    "Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath", "PureWindowsPath",
    "join", "joinpath", "abspath", "normpath", "realpath", "expanduser", "expandvars",
    "relpath", "dirname", "fspath", "commonpath", "commonprefix", "normcase", "with_name",
    "with_suffix", "with_stem", "with_segments", "resolve", "absolute", "relative_to",
    "fsencode", "fsdecode",
})
_PATH_OBJECT_MAKERS = frozenset({"Path", "PurePath", "PosixPath", "WindowsPath",
                                 "PurePosixPath", "PureWindowsPath"})
_PATH_METHOD_MAKERS = frozenset({"joinpath", "with_name", "with_suffix", "with_stem",
                                 "with_segments", "resolve", "absolute", "relative_to",
                                 "expanduser"})

#: Calls that move or delete a whole folder: one that holds the install may
#: not be their source (``shutil.rmtree('.')`` in the install's folder).
TREE_CHANGERS: frozenset[str] = frozenset({
    "rmtree", "removedirs", "rename", "renames", "replace", "move", "rmdir",
})

#: Calls that apply a function they are given to their data: a path in a
#: container they read could be handed to it (``sorted(files, key=os.remove)``).
_APPLIES_A_FUNCTION = frozenset({"key", "func", "function", "default", "callback", "hook",
                                 "opener"})

#: A reader's keywords that decide whether it writes after all
#: (``np.load(p, mmap_mode='r+')``), and the values that only read.
_READER_MODES: dict[str, tuple[str, ...]] = {
    "mmap_mode": ("r", "c", "readonly", "copyonwrite"),
    "mode": ("r", "rb", "rt", "br", "tr"),
    "flag": ("r",),
}

#: A file object's members that are the path it was opened on.
_FILE_NAMES = frozenset({"name", "filename"})

#: A path object's attributes that are a part of its name only.
_NAME_PARTS = frozenset({"name", "stem", "suffix", "suffixes", "drive", "root", "anchor"})
#: A path object's attributes that are a path again.
_PATH_PARTS = frozenset({"parent", "parents", "parts"})

#: A string's methods that answer a question about it (the rest return text
#: made from it).
_STR_QUESTIONS = frozenset({
    "count", "endswith", "find", "index", "rfind", "rindex", "startswith", "isalnum",
    "isalpha", "isascii", "isdecimal", "isdigit", "isidentifier", "islower", "isnumeric",
    "isprintable", "isspace", "istitle", "isupper",
})
_STR_METHODS = frozenset(name for name in dir(str) if not name.startswith("_"))
_CONTAINER_METHODS = frozenset(
    name for kind in (list, dict, set, tuple, frozenset) for name in dir(kind)
    if not name.startswith("_")
)
#: Container methods that put their argument into the container.
_CONTAINER_TAKERS = frozenset({"append", "extend", "insert", "add", "update", "setdefault",
                               "union", "fromkeys"})
#: Container methods that hand back what the container holds.
_CONTAINER_GIVERS = frozenset({"copy", "pop", "popitem", "get", "setdefault", "items",
                               "keys", "values", "union", "intersection", "difference",
                               "symmetric_difference"})
#: Names both a container (or a string) and a path or ``os`` have, for which
#: the receiver decides: ``names.remove('tests')`` is a list's,
#: ``os.remove('tests')`` deletes. A keyword argument a path writer does not
#: take (``df.rename(columns=...)``) is data.
_CONFLICTED = frozenset({"replace", "remove", "rename", "discard", "pop", "clear"})
_PATH_KEYWORDS = frozenset({
    "path", "path_or_buf", "fname", "file", "filename", "fp", "src", "dst", "target", "name",
    "excel_writer", "buf", "fid", "filepath", "file_name", "outfile", "dest", "database",
    "root_dir", "base_dir", "extract_dir", "dir", "top", "base_name",
})

_STR, _PATH, _CONTAINER, _FILE, _MODULE, _FUNCTION, _OTHER, _UNKNOWN = (
    "str", "path", "container", "file", "module", "function", "other", "unknown")

_MOST = 32  # strings followed per name or expression
_ROUNDS = 12  # passes of the name and function fixpoint


@dataclass(frozen=True)
class PathUse:
    """A use of a path in the install that is not known to only read it."""

    path: str
    use: str
    line: int


# ── spelling ─────────────────────────────────────────────────────────────


def _join(left: str, right: str) -> str:
    if not left or right.startswith(("/", "\\")) or right[1:2] == ":":
        return right
    return left.rstrip("/\\") + "/" + right


def _combine(parts: list[list[str]], joiner: Callable[[str, str], str]) -> list[str]:
    out: list[str] = []
    for combo in itertools.islice(itertools.product(*parts), _MOST):
        text = combo[0]
        for part in combo[1:]:
            text = joiner(text, part)
        out.append(text)
    return out


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def _dotted(node: ast.AST) -> str:
    """``a.b.c`` for a chain of names, else ``""``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f"{inner}.{node.attr}" if inner else ""
    return ""


def _keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


#: Modules whose ``replace`` and ``rename`` move files.
_MOVING_MODULES = frozenset({"os", "nt", "posix", "shutil"})


def _item_base(target: ast.Subscript) -> str | None:
    """The name an item store lands in (``d['k']``, ``d['a']['b']``), or
    None when it is an attribute's or a call's."""
    base: ast.AST = target
    while isinstance(base, ast.Subscript):
        base = base.value
    return base.id if isinstance(base, ast.Name) else None


def _spreads(call: ast.Call) -> bool:
    """Whether *call* spreads arguments made at runtime (``*a``, ``**kw``):
    its mode or its target cannot be read."""
    return any(isinstance(a, ast.Starred) for a in call.args) or any(
        kw.arg is None for kw in call.keywords)


def _const_args(call: ast.Call) -> list[object] | None:
    if call.keywords or not all(isinstance(a, ast.Constant) for a in call.args):
        return None
    return [a.value for a in call.args]


_STR_RESHAPERS = frozenset({"lower", "upper", "casefold", "strip", "lstrip", "rstrip",
                            "replace", "removeprefix", "removesuffix", "title", "swapcase"})


class _Snippet:
    """One parsed snippet: what its names may spell, hold and be."""

    def __init__(self, tree: ast.AST, classify: Callable[[str], str | None]) -> None:
        self.tree = tree
        self.classify = classify
        self.parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self.parents[child] = node
        self.sequences: dict[str, list[list[str]]] = {}
        self.spelled: dict[str, list[str]] = {}
        self.kinds: dict[str, set[str]] = {}
        self.bound: set[str] = set()  # names the snippet binds itself
        self.imported: dict[str, str] = {}  # a name from ``from m import n`` -> n
        self.attrs: set[str] = set()  # attribute and member names it defines
        self.functions: dict[str, ast.AST] = {}
        self.not_functions: set[str] = set()
        self.tainted: dict[str, str] = {}  # name -> a path in the install it holds
        self.returns: dict[str, str] = {}  # function -> a path it returns
        self.files: dict[str, str] = {}  # name of a file opened on a path in the install
        self._seen: dict[int, str | None] = {}
        self._class_scope = self._class_members()

    # -- what a name or expression may spell -------------------------------

    def strings(self, node: ast.AST | None) -> list[str]:
        if node is None:
            return []
        if isinstance(node, ast.Constant):
            value = node.value
            if isinstance(value, bytes):
                try:
                    value = value.decode("utf-8")
                except UnicodeDecodeError:
                    return []
            return [value] if isinstance(value, str) and value else []
        if isinstance(node, ast.Name):
            return self.spelled.get(node.id, [])
        if isinstance(node, ast.JoinedStr):
            parts: list[list[str]] = []
            for value in node.values:
                if isinstance(value, ast.Constant):
                    parts.append([str(value.value)])
                elif isinstance(value, ast.FormattedValue):
                    known = self.strings(value.value)
                    if not known:
                        return []
                    parts.append(known)
            return _combine(parts, lambda a, b: a + b) if parts else []
        if isinstance(node, ast.BinOp):
            return self._binop_strings(node)
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            return self._sliced(node)
        if isinstance(node, ast.Call):
            return self._call_strings(node)
        return []

    def _binop_strings(self, node: ast.BinOp) -> list[str]:
        left = self.strings(node.left)
        if isinstance(node.op, ast.Mod) and left:
            right = ([self.strings(e) for e in node.right.elts]
                     if isinstance(node.right, ast.Tuple) else [self.strings(node.right)])
            if not all(right):
                return []
            out = []
            for template in left:
                for combo in itertools.islice(itertools.product(*right), _MOST):
                    try:
                        out.append(template % combo)
                    except (TypeError, ValueError):
                        continue
            return out[:_MOST]
        if isinstance(node.op, (ast.Div, ast.Add)):
            right = self.strings(node.right)
            if not left or not right:
                return []
            joiner = _join if isinstance(node.op, ast.Div) else (lambda a, b: a + b)
            return _combine([left, right], joiner)
        return []

    def _sliced(self, node: ast.Subscript) -> list[str]:
        bounds = []
        for part in (node.slice.lower, node.slice.upper, node.slice.step):
            if part is None:
                bounds.append(None)
            elif isinstance(part, ast.Constant) and isinstance(part.value, int):
                bounds.append(part.value)
            elif (isinstance(part, ast.UnaryOp) and isinstance(part.op, ast.USub)
                  and isinstance(part.operand, ast.Constant)
                  and isinstance(part.operand.value, int)):
                bounds.append(-part.operand.value)
            else:
                return []
        try:
            return [text[slice(*bounds)] for text in self.strings(node.value)]
        except ValueError:
            return []

    def _sequence(self, node: ast.AST) -> list[list[str]]:
        # Snapshot values during binding. Recursing through an arbitrary
        # name here could cycle back through a list's own expression.
        if isinstance(node, ast.Name):
            return self.sequences.get(node.id, [])
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self.strings(e) for e in node.elts]
        return []

    def _call_strings(self, node: ast.Call) -> list[str]:
        name = _call_name(node)
        if isinstance(node.func, ast.Name):
            name = self.imported.get(node.func.id, name)
        receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
        if name in ("str", "repr") and receiver is None and len(node.args) == 1 \
                and not node.keywords:
            return [text if name == "str" else repr(text) for text in self.strings(node.args[0])]
        if name == "format" and receiver is not None:
            args = [self.strings(a) for a in node.args]
            if node.keywords or not all(args):
                return []
            out = []
            for template in self.strings(receiver):
                for combo in itertools.islice(itertools.product(*args), _MOST):
                    try:
                        out.append(template.format(*combo))
                    except (IndexError, KeyError, ValueError):
                        continue
            return out[:_MOST]
        if name == "join" and receiver is not None and isinstance(receiver, ast.Constant):
            if len(node.args) == 1:
                parts = self._sequence(node.args[0])
                if parts and all(parts):
                    sep = (receiver.value.decode("utf-8", "replace") if isinstance(receiver.value, bytes)
                           else str(receiver.value))
                    return _combine(parts, lambda a, b, s=sep: a + s + b)
            return []
        if name in _STR_RESHAPERS and receiver is not None:
            args = _const_args(node)
            if args is None:
                return []
            out = []
            for text in self.strings(receiver):
                try:
                    out.append(getattr(text, name)(*args))
                except (TypeError, ValueError):
                    continue
            return out
        if name in PATH_MAKERS:
            parts = []
            if isinstance(node.func, ast.Attribute) and name in _PATH_METHOD_MAKERS:
                receiver_text = self.strings(node.func.value)
                if receiver_text:
                    parts.append(receiver_text)
            for arg in node.args:
                if isinstance(arg, ast.Starred):
                    expanded = self._sequence(arg.value)
                    if not expanded or not all(expanded):
                        return []
                    parts.extend(expanded)
                    continue
                known = self.strings(arg)
                if not known:
                    return []
                parts.append(known)
            return _combine(parts, _join) if parts else []
        return []

    # -- what the snippet binds ----------------------------------------------

    def _class_members(self) -> set[int]:
        """The ids of assignments made in a class body (its members)."""
        out: set[int] = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ClassDef):
                for statement in node.body:
                    out.add(id(statement))
        return out

    def bindings(self) -> Iterator[tuple[ast.AST, ast.AST | None, str]]:
        """Every (target, value, how) the snippet binds a name with."""
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    yield from self._unpack(target, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                yield from self._unpack(node.target, node.value)
            elif isinstance(node, ast.AugAssign):
                yield node.target, node, "augmented"
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                yield node.target, node.iter, "element"
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        yield item.optional_vars, item.context_expr, "with"
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                args = node.args
                every = [*args.posonlyargs, *args.args, *args.kwonlyargs]
                for extra in (args.vararg, args.kwarg):
                    if extra is not None:
                        every.append(extra)
                for arg in every:
                    yield ast.Name(id=arg.arg, ctx=ast.Store()), None, "parameter"
                positional = [*args.posonlyargs, *args.args]
                for arg, default in zip(positional[len(positional) - len(args.defaults):],
                                        args.defaults, strict=False):
                    yield ast.Name(id=arg.arg, ctx=ast.Store()), default, "default"
                for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=False):
                    if default is not None:
                        yield ast.Name(id=arg.arg, ctx=ast.Store()), default, "default"
            elif isinstance(node, ast.ExceptHandler) and node.name:
                yield ast.Name(id=node.name, ctx=ast.Store()), None, "except"

    def _unpack(self, target: ast.AST, value: ast.AST) -> Iterator[tuple[ast.AST, ast.AST | None, str]]:
        if (isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List))
                and len(target.elts) == len(value.elts)
                and not any(isinstance(e, ast.Starred) for e in target.elts)):
            for inner_target, inner_value in zip(target.elts, value.elts, strict=True):
                yield from self._unpack(inner_target, inner_value)
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            for inner in target.elts:
                if isinstance(inner, ast.Starred):
                    yield inner.value, value, "value"
                else:
                    yield inner, value, "element"
            return
        yield target, value, "value"

    def learn(self) -> None:
        """What each name spells, what kind of thing it holds, and which
        names, attributes and functions the snippet makes itself."""
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.bound.add(node.name)
                inside_class = isinstance(self.parents.get(node), ast.ClassDef)
                if inside_class or isinstance(node, ast.ClassDef):
                    self.attrs.add(node.name)
                if (isinstance(node, ast.ClassDef) or node.decorator_list or inside_class
                        or self.functions.get(node.name, node) is not node):
                    self.not_functions.add(node.name)
                else:
                    self.functions[node.name] = node
                self.kinds.setdefault(node.name, set()).add(_FUNCTION)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    if isinstance(node, ast.ImportFrom):
                        self.imported[local] = alias.name
                    else:
                        self.bound.add(local)  # a module called is no reader
                    self.not_functions.add(local)
                    self.kinds.setdefault(local, set()).add(_MODULE)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                self.bound.update(node.names)
            elif isinstance(node, ast.Call):
                self._learn_dynamic_attrs(node)
        for _ in range(2):
            for target, value, how in self.bindings():
                self._learn_binding(target, value, how)

    def _learn_dynamic_attrs(self, call: ast.Call) -> None:
        """``setattr(x, 'read_text', ...)`` and ``type('X', (), {'read': ...})``
        define attributes by name."""
        name = _call_name(call)
        if name == "setattr" and len(call.args) >= 2 and isinstance(call.args[1], ast.Constant):
            self.attrs.add(str(call.args[1].value))
        if name == "type" and len(call.args) == 3 and isinstance(call.args[2], ast.Dict):
            self.attrs.update(str(k.value) for k in call.args[2].keys
                              if isinstance(k, ast.Constant))

    def _learn_binding(self, target: ast.AST, value: ast.AST | None, how: str) -> None:
        if isinstance(target, ast.Starred):
            target = target.value
        if isinstance(target, ast.Attribute):
            self.attrs.add(target.attr)
            return
        if isinstance(target, ast.Subscript):
            key, base = target.slice, target.value
            namespace = (isinstance(base, ast.Call) and _call_name(base) in ("globals", "vars",
                                                                             "locals")) or (
                _dotted(base).endswith(("__dict__", "__builtins__")))
            if namespace and isinstance(key, ast.Constant) and isinstance(key.value, str):
                self.attrs.add(key.value)  # globals()['open'] = ..., cls.__dict__[...]
                self.bound.add(key.value)
            return
        if not isinstance(target, ast.Name):
            return
        name = target.id
        self.bound.add(name)
        if how == "value" and isinstance(value, ast.Lambda) and                 self.functions.get(name, value) is value:
            self.functions[name] = value
        else:
            self.not_functions.add(name)
        kinds = self.kinds.setdefault(name, set())
        if how in ("parameter", "except"):
            kinds.add(_UNKNOWN if how == "parameter" else _OTHER)
            return
        if how == "augmented":
            if not isinstance(value, ast.AugAssign):
                return
            joined = self.strings(ast.BinOp(left=ast.Name(id=name, ctx=ast.Load()),
                                            op=value.op, right=value.value))
            self._spell(name, joined)
            kinds.update(self.kind(value.value))
            return
        if how == "element":
            kinds.update(self._element_kinds(value))
            if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
                for element in value.elts:
                    self._spell(name, self.strings(element))
            return
        if how == "with":
            kinds.update(self.kind(value))
            return
        if value is not None and (parts := self._sequence(value)):
            self.sequences[name] = parts
        self._spell(name, self.strings(value))
        kinds.update(self.kind(value))

    def _spell(self, name: str, values: list[str]) -> None:
        known = self.spelled.setdefault(name, [])
        for value in values:
            if value not in known and len(known) < _MOST:
                known.append(value)

    def _element_kinds(self, iterable: ast.AST | None) -> set[str]:
        if isinstance(iterable, (ast.List, ast.Tuple, ast.Set)):
            out: set[str] = set()
            for element in iterable.elts:
                out |= self.kind(element)
            return out or {_UNKNOWN}
        if iterable is not None and self.kind(iterable) == {_STR}:
            return {_STR}
        return {_UNKNOWN}

    def kind(self, node: ast.AST | None) -> set[str]:
        """What *node* may be: a string, a path object, a container, a file,
        a module, a function, something else, or unknown."""
        if node is None:
            return {_UNKNOWN}
        if isinstance(node, ast.Constant):
            return {_STR} if isinstance(node.value, (str, bytes)) else {_OTHER}
        if isinstance(node, ast.JoinedStr):
            return {_STR}
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Div):
                return {_PATH}
            sides = self.kind(node.left) | self.kind(node.right)
            if isinstance(node.op, ast.Mod) and _STR in self.kind(node.left):
                return {_STR}
            if sides <= {_STR}:
                return {_STR}
            if sides <= {_CONTAINER}:
                return {_CONTAINER}
            return {_UNKNOWN}
        if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict, ast.ListComp, ast.SetComp,
                             ast.DictComp, ast.GeneratorExp)):
            return {_CONTAINER}
        if isinstance(node, ast.Name):
            return set(self.kinds.get(node.id) or {_UNKNOWN})
        if isinstance(node, ast.Lambda):
            return {_FUNCTION}
        if isinstance(node, (ast.IfExp,)):
            return self.kind(node.body) | self.kind(node.orelse)
        if isinstance(node, ast.BoolOp):
            out: set[str] = set()
            for value in node.values:
                out |= self.kind(value)
            return out
        if isinstance(node, ast.NamedExpr):
            return self.kind(node.value)
        if isinstance(node, ast.Subscript):
            return {_STR} if self.kind(node.value) == {_STR} else {_UNKNOWN}
        if isinstance(node, ast.Attribute):
            if node.attr in _PATH_PARTS and self.kind(node.value) == {_PATH}:
                return {_CONTAINER} if node.attr in ("parents", "parts") else {_PATH}
            return {_UNKNOWN}
        if isinstance(node, ast.Call):
            return self._call_kind(node)
        return {_UNKNOWN}

    def _call_kind(self, node: ast.Call) -> set[str]:
        name = _call_name(node)
        if isinstance(node.func, ast.Name):
            if node.func.id in self.bound:
                return {_UNKNOWN}
            name = self.imported.get(node.func.id, name)  # from pathlib import Path as P
        receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
        if name in _PATH_OBJECT_MAKERS:
            return {_PATH}
        if receiver is not None and name in _PATH_METHOD_MAKERS and self.kind(receiver) == {_PATH}:
            return {_PATH}
        if name in PATH_MAKERS or name in ("str", "repr", "ascii", "format", "chr", "dumps"):
            return {_STR}
        if name in MODE_OPENERS:
            return {_FILE}
        if name in ("list", "tuple", "set", "frozenset", "dict", "sorted", "reversed",
                    "enumerate", "zip", "split", "rsplit", "splitlines", "keys", "values",
                    "items", "partition", "rpartition", "splitext", "splitdrive", "range",
                    "writer", "DictWriter") or name in _LISTERS:
            return {_CONTAINER} if name not in ("writer", "DictWriter") else {_FILE}
        if receiver is not None and name in _STR_METHODS and self.kind(receiver) == {_STR}:
            return {_OTHER} if name in _STR_QUESTIONS else {_STR}
        return {_UNKNOWN}

    # -- which values hold a path in the install -----------------------------

    def held(self, node: ast.AST) -> str | None:
        """A path in the install *node* may hold (as the snippet spells it),
        or None. Read again on every pass of the fixpoint."""
        key = id(node)
        if key in self._seen:
            return self._seen[key]
        self._seen[key] = None  # a cycle holds nothing new
        found = self._held(node)
        self._seen[key] = found
        return found

    def _held(self, node: ast.AST) -> str | None:
        for text in self.strings(node):
            if self.classify(text) == "code":
                return text
            # SQL, file URIs, shell operands and embedded interpreter arguments.
            for part in re.split(r"""[\s'"<>|();,=?]+""", text):
                candidate = part.removeprefix("file:")
                if candidate != text and ("/" in candidate or "\\" in candidate):
                    if self.classify(candidate) == "code":
                        return candidate
        if isinstance(node, ast.Name):
            return self.tainted.get(node.id)
        if isinstance(node, ast.Starred):
            return self.held(node.value)
        if isinstance(node, (ast.NamedExpr, ast.Await)):
            return self.held(node.value)
        if isinstance(node, ast.IfExp):
            return self.held(node.body) or self.held(node.orelse)
        if isinstance(node, ast.BoolOp):
            return next((h for h in map(self.held, node.values) if h), None)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return next((h for h in map(self.held, node.elts) if h), None)
        if isinstance(node, ast.Dict):
            return next((h for h in map(self.held, [*node.keys, *node.values]) if h), None)
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return self.held(node.elt)
        if isinstance(node, ast.DictComp):
            return self.held(node.key) or self.held(node.value)
        if isinstance(node, ast.JoinedStr):
            return next((h for h in (self.held(v.value) for v in node.values
                                     if isinstance(v, ast.FormattedValue)) if h), None)
        if isinstance(node, ast.BinOp):
            return self.held(node.left) or self.held(node.right)
        if isinstance(node, ast.Subscript):
            return self.held(node.value) if self.kind(node.value) != {_STR} else None
        if isinstance(node, ast.Attribute):
            if self._is_callee(node):
                return None  # the call holds it or not (call_verdict)
            if node.attr in _FILE_NAMES:
                opened = self._file_of(node.value)
                if opened:
                    return opened  # f = open(T); f.name is T
            held = self.held(node.value)
            if held and self._attribute_carries(node):
                return held
            return None
        if isinstance(node, ast.Call):
            return self._call_held(node)
        return None

    def _file_of(self, node: ast.AST) -> str | None:
        """The path in the install a file object *node* was opened on
        (``open(T)``, a name given one), or None."""
        if isinstance(node, ast.Name):
            return self.files.get(node.id)
        if not isinstance(node, ast.Call) or _call_name(node) not in MODE_OPENERS:
            return None
        if isinstance(node.func, ast.Attribute) and self.kind(node.func.value) == {_PATH}:
            return self.held(node.func.value)
        path = node.args[0] if node.args else next(
            (kw.value for kw in node.keywords if kw.arg in ("file", "filename", "name", "path")),
            None)
        return self.held(path) if path is not None else None

    def _is_callee(self, node: ast.AST) -> bool:
        parent = self.parents.get(node)
        return isinstance(parent, ast.Call) and parent.func is node

    def _attribute_carries(self, node: ast.Attribute) -> bool:
        """Whether reading ``x.attr`` (not calling it) hands on what x holds."""
        kinds = self.kind(node.value)
        if node.attr in _NAME_PARTS and kinds <= {_PATH}:
            return False
        return not (kinds <= {_STR} and node.attr in _STR_QUESTIONS)

    def _call_held(self, node: ast.Call) -> str | None:
        if isinstance(node.func, ast.Name) and node.func.id in self.returns:
            return self.returns[node.func.id]
        for part in self._call_parts(node):
            held = self.held(part)
            if held and self.call_verdict(node, part) == "carry":
                return held
        return None

    def _call_parts(self, node: ast.Call) -> list[ast.AST]:
        parts: list[ast.AST] = [*node.args, *(kw.value for kw in node.keywords)]
        if isinstance(node.func, ast.Attribute):
            parts.append(node.func.value)
        return parts

    # -- what a call does with what it is given --------------------------------

    def call_verdict(self, call: ast.Call, given: ast.AST) -> str:
        """What *call* does with *given* (one of its arguments or its
        receiver): ``read`` (only reads it or takes it as data), ``carry``
        (its result, or the container it is put in, holds it), ``function``
        (a function of the snippet's own takes it) or a reason it may change
        it."""
        func = call.func
        shown = (_dotted(func) or _call_name(call) or "a call") + "()"
        name, refused = self._callee(func, _call_name(call), shown)
        if refused:
            return refused
        receiver = func.value if isinstance(func, ast.Attribute) else None
        if given is receiver:
            return self._method_on(call, name, shown)
        if name in ("exec", "eval", "compile"):
            return f"{shown}, which runs code"
        if name in ("map", "filter", "reduce", "starmap", "apply") and isinstance(func, ast.Name):
            return f"{shown}, which hands it to a function"
        if name in MODE_OPENERS or name in COPY_SOURCES:
            return self._path_argument(call, name, given, shown)
        others_apply = any(kw.arg in _APPLIES_A_FUNCTION for kw in call.keywords)
        if name in PATH_READERS:
            return self._reader(call, shown)
        if (name in PURE_CALLS and not others_apply) or (
                name.endswith(("Error", "Exception", "Warning")) and isinstance(func, ast.Name)):
            return "read"  # read, printed, logged, an exception's message
        if name in _LISTERS or name in PATH_MAKERS or (name in CARRYING_CALLS
                                                       and not others_apply):
            return "carry"
        if receiver is not None:
            keyword = next((kw.arg for kw in call.keywords if kw.value is given), None)
            return self._argument_of_method(call, name, receiver, keyword, others_apply, shown)
        return f"{shown}, which the check does not know only reads it"

    def _callee(self, func: ast.AST, name: str, shown: str) -> tuple[str, str | None]:
        """The name a call is read by (an imported one's own), and a refusal
        when the snippet made the callee itself or it has no name."""
        if isinstance(func, ast.Name):
            local = func.id
            if local in self.functions and local not in self.not_functions:
                return name, "function"
            if local in self.bound:
                return name, f"{shown}, a name the snippet binds itself"
            return self.imported.get(local, local), None
        if isinstance(func, ast.Attribute):
            if name in self.attrs:
                return name, f"{shown}, a member the snippet defines itself"
            return name, None
        return name, "a call the check cannot name"

    def _path_argument(self, call: ast.Call, name: str, given: ast.AST, shown: str) -> str:
        """An opener or a copy given the path: its mode or its place decides."""
        spread = isinstance(given, ast.Starred) or any(
            kw.arg is None and kw.value is given for kw in call.keywords)
        if spread or _spreads(call):
            return f"{shown}, with arguments spread at runtime"
        keyword = next((kw.arg for kw in call.keywords if kw.value is given), None)
        position = next((i for i, a in enumerate(call.args) if a is given), None)
        if name in COPY_SOURCES:
            return "read" if position == 0 or keyword == "src" else f"{shown}, which writes it"
        receiver = call.func.value if isinstance(call.func, ast.Attribute) else None
        return self._opener(call, name, receiver, position, keyword, shown)

    def _argument_of_method(self, call: ast.Call, name: str, receiver: ast.AST,
                            keyword: str | None, others_apply: bool, shown: str) -> str:
        """A method of something else given the path as an argument."""
        kinds = self.kind(receiver)
        if kinds <= {_FILE} and name in ("write", "writelines", "writestr", "add", "print"):
            return "read"  # data written into a file opened elsewhere
        if name in _CONTAINER_TAKERS:
            # The container holds it now: followed when it is a name.
            if isinstance(receiver, ast.Name) and receiver.id not in self.attrs:
                return "carry"
            return f"{shown}, which puts it into something the check does not follow"
        if name in _CONFLICTED:
            if kinds <= {_STR, _CONTAINER} or (keyword and keyword not in _PATH_KEYWORDS):
                return "carry" if name == "replace" else "read"
            return f"{shown}, which may move or delete it"
        if name in (_STR_METHODS | _CONTAINER_METHODS) - {"sort"} and not others_apply:
            return "carry" if name not in _STR_QUESTIONS else "read"
        return f"{shown}, which the check does not know only reads it"

    def _reader(self, call: ast.Call, shown: str) -> str:
        """A reader given the path: it reads, unless a keyword turns on a
        write (``mmap_mode='r+'``, ``mode='w'``) or hands it an opener."""
        if _keyword(call, "opener") is not None or _spreads(call):
            return f"{shown}, with an opener or arguments made at runtime"
        for keyword, reading in _READER_MODES.items():
            value = _keyword(call, keyword)
            if value is None or (isinstance(value, ast.Constant) and value.value is None):
                continue
            spelled = self.strings(value)
            if not spelled or any(text not in reading for text in spelled):
                return f"{shown}, with {keyword} that may write"
        return "read"

    def _opener(self, call: ast.Call, name: str, receiver: ast.AST | None,
                position: int | None, keyword: str | None, shown: str) -> str:
        if _keyword(call, "opener") is not None:
            return f"{shown}, with an opener function"
        if receiver is not None and self.kind(receiver) == {_PATH}:
            mode = call.args[0] if call.args else _keyword(call, "mode")
        else:
            if position not in (None, 0) and keyword is None:
                return "read"  # the mode, the encoding: not the path
            if keyword not in (None, "file", "filename", "name", "path", "fileobj"):
                return "read"
            mode = call.args[1] if len(call.args) > 1 else (
                _keyword(call, "mode") or _keyword(call, "flag"))
        module = _dotted(receiver).rsplit(".", 1)[-1] if receiver is not None else ""
        if module in _OPENS_WITH_FLAGS:
            flags = call.args[1] if len(call.args) > 1 else _keyword(call, "flags")
            return "read" if self._flags_only_read(flags) else f"{shown}, which opens it to write"
        default = "c" if module in _OPENS_TO_WRITE else MODE_OPENERS.get(name, "r")
        if mode is None:
            spelled = [default]
        else:
            spelled = self.strings(mode)
            if not spelled:
                return f"{shown}, with a mode made at runtime"
        if name == "memmap":
            writes = any(text not in ("r", "c", "readonly", "copyonwrite") for text in spelled)
        else:
            writes = any(set(text.split(":")[0]) & set("waxcn+") for text in spelled)
        return f"{shown}, which opens it to write" if writes else "read"

    @staticmethod
    def _flags_only_read(flags: ast.AST | None) -> bool:
        if flags is None:
            return False
        names = {n.attr for n in ast.walk(flags) if isinstance(n, ast.Attribute)}
        names |= {n.id for n in ast.walk(flags) if isinstance(n, ast.Name) and n.id.startswith("O_")}
        constants = [n for n in ast.walk(flags) if isinstance(n, ast.Constant)]
        if constants:
            return all(isinstance(c.value, int) and c.value == 0 for c in constants) and (
                names <= _READ_FLAGS)
        return bool(names) and names <= _READ_FLAGS

    def _method_on(self, call: ast.Call, name: str, shown: str) -> str:
        """A method called on what holds the path."""
        receiver = call.func.value  # type: ignore[attr-defined]
        kinds = self.kind(receiver)
        applies = any(kw.arg in _APPLIES_A_FUNCTION for kw in call.keywords)
        if kinds <= {_STR}:
            return "read" if name in _STR_QUESTIONS else "carry"
        if kinds <= {_CONTAINER}:
            if name in _CONTAINER_METHODS and not applies and name != "sort":
                return "carry" if name in _CONTAINER_GIVERS else "read"
            return f"{shown}, which the check does not know only reads it"
        if kinds <= {_PATH}:
            if name == "open":
                if _spreads(call):
                    return f"{shown}, with arguments spread at runtime"
                return self._opener(call, "open", receiver, None, None, shown)
            if name in PATH_READERS:
                return self._reader(call, shown)
            if name in _PATH_METHOD_MAKERS or name in _LISTERS:
                return "carry"
            return f"{shown}, which may change it"
        # Could be a string or a path object: what reads both, only.
        if name in _STR_QUESTIONS or name in ("exists", "is_file", "is_dir"):
            return "read"
        return f"{shown}, on something that may be a path object"

    # -- the fixpoint --------------------------------------------------------

    def settle(self) -> None:
        """Which names and functions hold a path in the install: every
        binding, argument and return, until nothing new is learnt."""
        for _ in range(_ROUNDS):
            before = (dict(self.tainted), dict(self.returns), dict(self.files))
            self._seen.clear()
            for target, value, how in self.bindings():
                if isinstance(target, ast.Name) and how in ("value", "with") and value is not None:
                    opened = self._file_of(value)
                    if opened:
                        self.files.setdefault(target.id, opened)
                if value is None or how == "with":
                    continue
                held = self.held(value.value if how == "augmented" else value)  # type: ignore[union-attr]
                if how == "element" and held and self.kind(value) == {_STR}:
                    held = None  # the characters of a string
                if held:
                    self._taint_target(target, held)
            for node in ast.walk(self.tree):
                if isinstance(node, ast.Call):
                    self._taint_call(node)
                elif isinstance(node, ast.Try):
                    for statement in node.body:
                        if isinstance(statement, ast.Raise) and isinstance(statement.exc, ast.Call):
                            for argument in statement.exc.args:
                                if held := self.held(argument):
                                    for handler in node.handlers:
                                        if handler.name:
                                            self.tainted.setdefault(handler.name, held)
                elif isinstance(node, (ast.Return, ast.Yield, ast.YieldFrom)) and node.value:
                    held = self.held(node.value)
                    owner = self._enclosing_function(node)
                    if held and owner is not None:
                        self.returns.setdefault(owner, held)
                elif isinstance(node, ast.Lambda):
                    held = self.held(node.body)
                    owner = next((n for n, f in self.functions.items() if f is node), None)
                    if held and owner is not None:
                        self.returns.setdefault(owner, held)
            if (self.tainted, self.returns, self.files) == before:
                return

    def _taint_target(self, target: ast.AST, held: str) -> None:
        if isinstance(target, ast.Starred):
            target = target.value
        if isinstance(target, ast.Subscript):
            base = _item_base(target)
            if base is not None:
                self.tainted.setdefault(base, held)  # d['k'] = T: d holds it
        elif isinstance(target, ast.Name):
            self.tainted.setdefault(target.id, held)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._taint_target(element, held)

    def _taint_call(self, call: ast.Call) -> None:
        """A function of the snippet's own given a path: its parameters hold
        it. A container given one (``names.append(T)``) holds it."""
        if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
            if call.func.attr in _CONTAINER_TAKERS:
                held = next((h for h in map(self.held, self._call_parts(call)[:-1]) if h), None)
                if held:
                    self.tainted.setdefault(call.func.value.id, held)
            return
        if not isinstance(call.func, ast.Name):
            return
        function = self.functions.get(call.func.id)
        if function is None or call.func.id in self.not_functions:
            return
        args = function.args  # type: ignore[attr-defined]
        positional = [a.arg for a in (*args.posonlyargs, *args.args)]
        for index, given in enumerate(call.args):
            held = self.held(given)
            if not held:
                continue
            if isinstance(given, ast.Starred) or index >= len(positional):
                for name in positional + [a.arg for a in args.kwonlyargs]:
                    self.tainted.setdefault(name, held)
                if args.vararg is not None:
                    self.tainted.setdefault(args.vararg.arg, held)
            else:
                self.tainted.setdefault(positional[index], held)
        for kw in call.keywords:
            held = self.held(kw.value)
            if not held:
                continue
            names = [kw.arg] if kw.arg else positional + [a.arg for a in args.kwonlyargs]
            for name in names:
                self.tainted.setdefault(name, held)
            if args.kwarg is not None:
                self.tainted.setdefault(args.kwarg.arg, held)

    def _enclosing_function(self, node: ast.AST) -> str | None:
        current = self.parents.get(node)
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if current.name in self.functions and current.name not in self.not_functions:
                    return current.name
                return None
            if isinstance(current, (ast.Lambda, ast.ClassDef)):
                return None
            current = self.parents.get(current)
        return None

    # -- every place a held path goes ------------------------------------------

    def first_use(self) -> PathUse | None:
        """The first use of a path in the install that is not a read."""
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.expr) or self._is_callee(node):
                continue
            if isinstance(node, (ast.Name, ast.Attribute, ast.Subscript)) and not isinstance(
                    node.ctx, ast.Load):
                continue
            held = self.held(node)
            if not held:
                continue
            refused = self._refused_use(node)
            if refused:
                return PathUse(held, refused, getattr(node, "lineno", 0))
        return self._tree_changers()

    def _refused_use(self, node: ast.expr) -> str | None:
        parent = self.parents.get(node)
        if isinstance(parent, ast.keyword):
            parent = self.parents.get(parent)
        if parent is None:
            return None
        if isinstance(parent, (ast.Yield, ast.YieldFrom)):
            return None if self._enclosing_function(parent) else (
                "a generator the check does not follow")
        if isinstance(parent, ast.expr) and not isinstance(parent, (ast.Call, ast.Attribute,
                                                                    ast.Lambda)):
            # Compared, looked up, or carried: what carries it (a string, a
            # path, a container made from it) is asked in its turn.
            return None
        if isinstance(parent, ast.Attribute):
            return self._attribute_use(parent, node)
        if isinstance(parent, ast.Call):
            if parent.func is node:
                return "a call of it"
            verdict = self.call_verdict(parent, node)
            return None if verdict in ("read", "carry", "function") else verdict
        if isinstance(parent, ast.Lambda):
            owner = next((n for n, f in self.functions.items() if f is parent), None)
            return None if owner and owner not in self.not_functions else (
                "a function the check does not follow")
        if isinstance(parent, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            if id(parent) in self._class_scope:
                return "a member of a class"
            targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
            return next((r for r in map(self._store_refusal, targets) if r), None)
        if isinstance(parent, ast.Return):
            return None if self._enclosing_function(parent) else (
                "a function the check does not follow")
        if isinstance(parent, (ast.For, ast.AsyncFor, ast.comprehension)):
            return None if parent.iter is node or node in getattr(parent, "ifs", []) else (
                "a loop the check does not follow")
        if isinstance(parent, (ast.If, ast.While, ast.Assert, ast.Expr, ast.Delete,
                               ast.arguments)):
            return None
        if isinstance(parent, ast.withitem):
            return "a with statement"
        return f"a {type(parent).__name__.lower()} the check does not follow"

    def _store_refusal(self, target: ast.AST) -> str | None:
        """Why storing a held path in *target* is not followed, or None (a
        name, or an item of a container that is a name)."""
        if isinstance(target, ast.Starred):
            target = target.value
        if isinstance(target, (ast.Tuple, ast.List)):
            return next((r for r in map(self._store_refusal, target.elts) if r), None)
        if isinstance(target, ast.Attribute):
            return f"the attribute .{target.attr}"
        if isinstance(target, ast.Subscript) and _item_base(target) is None:
            return "an item of something the check does not follow"
        return None

    def _attribute_use(self, attribute: ast.Attribute, node: ast.expr) -> str | None:
        call = self.parents.get(attribute)
        if isinstance(call, ast.Call) and call.func is attribute:
            verdict = self.call_verdict(call, node)
            return None if verdict in ("read", "carry", "function") else verdict
        if isinstance(attribute.ctx, ast.Store):
            return f"the attribute .{attribute.attr}"
        kinds = self.kind(node)
        if kinds <= {_PATH} and attribute.attr in _NAME_PARTS | _PATH_PARTS:
            return None
        if kinds <= {_STR, _CONTAINER} and (attribute.attr in _STR_METHODS
                                            or attribute.attr in _CONTAINER_METHODS):
            return None
        return f".{attribute.attr}, which the check does not know only reads it"

    def _tree_changers(self) -> PathUse | None:
        """A folder holding the install handed to a call that moves or
        deletes a whole folder (``shutil.rmtree('.')``, ``os.rename('.', x)``,
        ``Path('.').rename(x)``). ``replace`` and ``rename`` count only on a
        module or a path object: ``text.replace('.', '')`` is a string's."""
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call) or _call_name(node) not in TREE_CHANGERS:
                continue
            receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
            kinds = self.kind(receiver) if receiver is not None else {_FUNCTION}
            if _call_name(node) in ("replace", "rename") and receiver is not None and not (
                    kinds <= {_MODULE, _PATH}
                    or _dotted(receiver).rsplit(".", 1)[-1] in _MOVING_MODULES):
                continue
            sources = [] if kinds == {_PATH} else node.args[:1]
            sources += [kw.value for kw in node.keywords if kw.arg in ("src", "path", "old")]
            if kinds == {_PATH}:
                sources.append(receiver)
            for source in sources:
                for text in self.strings(source):
                    if self.classify(text) in ("code", "holds"):
                        shown = (_dotted(node.func) or _call_name(node)) + "()"
                        return PathUse(text, f"{shown}, which moves or deletes a folder "
                                             "holding it", node.lineno)
        return None


def install_path_use(
    code: str, classify: Callable[[str], str | None], *, _depth: int = 0,
) -> PathUse | None:
    """The first use *code* makes of a path in Kazma's install other than
    reading it, or None. *classify* answers for a string as the snippet
    spells it: ``"code"`` (it names the install's code), ``"holds"`` (a
    folder that holds it) or None. A string handed to ``exec``, ``eval`` or
    ``compile`` is read as code too. Raises ``SyntaxError`` (or
    ``ValueError``) for code that does not parse: it cannot run."""
    tree = ast.parse(code or "")
    snippet = _Snippet(tree, classify)
    snippet.learn()
    snippet.settle()
    found = snippet.first_use()
    if found is not None or _depth >= 3:
        return found
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _call_name(node) in ("exec", "eval", "compile") \
                and node.args:
            for inner in snippet.strings(node.args[0]):
                try:
                    found = install_path_use(inner, classify, _depth=_depth + 1)
                except (SyntaxError, ValueError):
                    continue
                if found is not None:
                    return found
    return None
