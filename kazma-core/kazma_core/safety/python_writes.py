"""Which paths a Python snippet writes, read from its text.

``python_exec`` on the host has no boundary of its own, so before it runs a
snippet ``safety/install_edits`` asks which paths the snippet would write
and refuses one in Kazma's install. Reading the whole text for any quoted
path that a snippet which writes somewhere also mentions refused a snippet
that read ``tests/data.csv`` and wrote ``out.txt`` (a workspace that is the
install's folder has a ``tests`` folder of code), and missed the library
writers: ``df.to_csv(...)``, ``plt.savefig(...)``, ``np.save(...)``
(review of the install block, 2026-12-02).

So the snippet is parsed and each call that writes is matched to the
argument that names what it writes: ``open`` and its kin in a writing mode,
a path object's own writers (``Path(...).write_text()``), the ``os`` and
``shutil`` writers, and the libraries' savers (:data:`FIRST_ARGUMENT_WRITERS`).
A path is followed through plain assignments, ``Path(...)``, ``/``,
``os.path.join`` and f-strings of known parts; one built at runtime from
anything else is not seen. Nothing here runs the snippet.
"""

from __future__ import annotations

import ast
import itertools
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "FIRST_ARGUMENT_WRITERS",
    "MODE_OPENERS",
    "MOVERS",
    "PATH_METHOD_WRITERS",
    "SECOND_ARGUMENT_WRITERS",
    "written_paths",
]

#: Calls whose mode decides whether they write (``open(p, "w")``,
#: ``zipfile.ZipFile(p, "a")``, ``tarfile.open(p, "w:gz")``,
#: ``dbm.open(p, "c")``); the path is the first argument, the mode the
#: second (a path object's ``.open(mode)``: the object and the first).
MODE_OPENERS: frozenset[str] = frozenset({
    "open", "ZipFile", "PyZipFile", "TarFile", "GzipFile", "BZ2File", "LZMAFile",
})

#: A path object's own writers, and their ``os`` and ``shutil`` namesakes:
#: the object (``Path(p).unlink()``) or the first argument (``os.unlink(p)``).
PATH_METHOD_WRITERS: frozenset[str] = frozenset({
    "write_text", "write_bytes", "touch", "unlink", "remove", "mkdir", "makedirs", "rmdir",
    "removedirs", "rmtree", "chmod", "lchmod", "chown", "truncate", "utime", "symlink_to",
    "hardlink_to", "mkfifo", "mknod",
})

#: Writers that change both the path they start from and the one they name
#: (``os.rename(a, b)``, ``shutil.move(a, b)``, ``Path(a).rename(b)``).
MOVERS: frozenset[str] = frozenset({"rename", "renames", "replace", "move"})

#: Writers whose second argument is what they write (``shutil.copy(src, dst)``,
#: ``os.symlink(src, dst)``, ``urlretrieve(url, filename)``,
#: ``zf.extract(member, path)``).
SECOND_ARGUMENT_WRITERS: frozenset[str] = frozenset({
    "copy", "copy2", "copyfile", "copytree", "copymode", "copystat", "symlink", "link",
    "urlretrieve", "extract",
})

#: The libraries' savers: what they write is their first argument
#: (``df.to_csv(p)``, ``plt.savefig(p)``, ``np.save(p, a)``, ``img.save(p)``,
#: ``logging.FileHandler(p)``, ``zf.extractall(p)``).
FIRST_ARGUMENT_WRITERS: frozenset[str] = frozenset({
    "to_csv", "to_excel", "to_json", "to_parquet", "to_pickle", "to_feather", "to_hdf",
    "to_stata", "to_html", "to_latex", "to_markdown", "to_xml", "to_orc", "to_file",
    "savefig", "imsave", "imwrite", "save", "savez", "savez_compressed", "savetxt", "tofile",
    "write_html", "write_image", "extractall", "ExcelWriter", "PdfPages", "Workbook",
    "FileHandler", "RotatingFileHandler", "TimedRotatingFileHandler", "WatchedFileHandler",
})

#: Keyword arguments that name what a writer writes.
_PATH_KEYWORDS = frozenset({
    "path", "path_or_buf", "fname", "file", "filename", "fp", "dst", "target", "excel_writer",
    "buf", "fid", "filepath", "file_name", "outfile", "dest", "database",
})

#: Calls that make a path from their arguments (each argument a part).
_PATH_MAKERS = frozenset({
    "Path", "PurePath", "PosixPath", "WindowsPath", "PurePosixPath", "PureWindowsPath",
    "join", "joinpath", "abspath", "expanduser", "normpath", "realpath", "fspath", "str",
    "resolve", "absolute",
})

#: ``os.open`` flags that write.
_WRITE_FLAGS = frozenset({"O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND", "O_TRUNC"})

_MOST = 32  # strings followed per name or expression


def _join(left: str, right: str) -> str:
    if not left or right.startswith(("/", "\\")) or right[1:2] == ":":
        return right
    return left.rstrip("/\\") + "/" + right


def _combine(parts: list[list[str]], joiner) -> list[str]:
    out: list[str] = []
    for combo in itertools.islice(itertools.product(*parts), _MOST):
        text = combo[0]
        for part in combo[1:]:
            text = joiner(text, part)
        out.append(text)
    return out


class _Reader:
    """Reads one parsed snippet: the strings each name may hold, then the
    paths its writing calls name."""

    def __init__(self, tree: ast.AST) -> None:
        self.tree = tree
        self.names: dict[str, list[str]] = {}

    # -- what an expression may spell -----------------------------------

    def strings(self, node: ast.AST | None) -> list[str]:
        if node is None:
            return []
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) and node.value else []
        if isinstance(node, ast.Name):
            return self.names.get(node.id, [])
        if isinstance(node, ast.JoinedStr):
            parts: list[list[str]] = []
            for value in node.values:
                if isinstance(value, ast.Constant):
                    parts.append([str(value.value)])
                elif isinstance(value, ast.FormattedValue):
                    known = self.strings(value.value)
                    if not known:
                        return []  # built at runtime
                    parts.append(known)
            return _combine(parts, lambda a, b: a + b) if parts else []
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            left, right = self.strings(node.left), self.strings(node.right)
            if not left or not right:
                return []
            joiner = _join if isinstance(node.op, ast.Div) else (lambda a, b: a + b)
            return _combine([left, right], joiner)
        if isinstance(node, ast.Call):
            name = _call_name(node)
            if name in _PATH_MAKERS:
                parts = []
                if isinstance(node.func, ast.Attribute) and name in ("joinpath", "resolve",
                                                                    "absolute", "expanduser"):
                    receiver = self.strings(node.func.value)
                    if receiver:
                        parts.append(receiver)
                for arg in node.args:
                    known = self.strings(arg)
                    if not known:
                        return []
                    parts.append(known)
                return _combine(parts, _join) if parts else []
        return []

    def learn_names(self) -> None:
        """Every string a name is given by plain assignment or a loop over
        literals; twice, so a name made from another is known."""
        for _ in range(2):
            for node in ast.walk(self.tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    values = self.strings(node.value)
                    for target in targets:
                        self._learn(target, values)
                elif isinstance(node, ast.For) and isinstance(node.iter, (ast.List, ast.Tuple, ast.Set)):
                    values = [s for elt in node.iter.elts for s in self.strings(elt)]
                    self._learn(node.target, values)

    def _learn(self, target: ast.AST, values: list[str]) -> None:
        if isinstance(target, ast.Name) and values:
            known = self.names.setdefault(target.id, [])
            for value in values:
                if value not in known and len(known) < _MOST:
                    known.append(value)

    # -- what a call writes -------------------------------------------------

    def written(self, call: ast.Call) -> list[ast.AST]:
        """The argument nodes naming what *call* writes (the object of a
        path's own method included); [] for a call that does not write."""
        name = _call_name(call)
        receiver = call.func.value if isinstance(call.func, ast.Attribute) else None
        module = receiver.id if isinstance(receiver, ast.Name) else ""
        keywords = [kw.value for kw in call.keywords if kw.arg in _PATH_KEYWORDS]
        first = call.args[:1]
        if name in MODE_OPENERS:
            if receiver is not None and module not in ("io", "codecs", "gzip", "bz2", "lzma",
                                                        "tarfile", "zipfile", "dbm", "wave",
                                                        "aifc", "sunau", "shelve", "os",
                                                        "builtins") and self.strings(receiver):
                mode = call.args[0] if call.args else _keyword(call, "mode")
                return [receiver] if self._writes_mode(mode, missing=False) else []
            if module == "shelve":
                return first + keywords
            if module == "os":
                flags = call.args[1] if len(call.args) > 1 else _keyword(call, "flags")
                return first + keywords if _writing_flags(flags) else []
            mode = call.args[1] if len(call.args) > 1 else (_keyword(call, "mode")
                                                            or _keyword(call, "flag"))
            return first + keywords if self._writes_mode(mode, missing=False) else []
        if name in PATH_METHOD_WRITERS:
            return ([receiver] if receiver is not None else []) + first + keywords
        if name in MOVERS:
            if name == "replace" and module != "os" and len(call.args) != 1:
                return []  # str.replace(old, new)
            return ([receiver] if receiver is not None else []) + call.args[:2] + keywords
        if name in SECOND_ARGUMENT_WRITERS:
            return call.args[1:2] + keywords
        if name in FIRST_ARGUMENT_WRITERS:
            return first + keywords
        if name == "connect" and module == "sqlite3":
            return first + keywords
        if name == "basicConfig":
            return keywords
        return []

    def _writes_mode(self, mode: ast.AST | None, *, missing: bool) -> bool:
        if mode is None:
            return missing
        spelled = self.strings(mode)
        if not spelled:
            return True  # a mode made at runtime may write
        return any(set(text.split(":")[0]) & set("waxcn+") for text in spelled)


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def _keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _writing_flags(flags: ast.AST | None) -> bool:
    if flags is None:
        return False
    names = {n.attr for n in ast.walk(flags) if isinstance(n, ast.Attribute)}
    names |= {n.id for n in ast.walk(flags) if isinstance(n, ast.Name)}
    return bool(names & _WRITE_FLAGS) or not names


def written_paths(code: str, *, _depth: int = 0) -> list[str] | None:
    """The paths *code* would write, as it spells them (relative ones as
    given), in the order met; None when it does not parse (it cannot run).
    A string handed to ``exec``/``compile`` is read too."""
    try:
        tree = ast.parse(code or "")
    except (SyntaxError, ValueError):
        return None
    reader = _Reader(tree)
    reader.learn_names()
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _call_name(node) in ("exec", "compile", "eval") and node.args and _depth < 3:
            for inner in reader.strings(node.args[0]):
                found.extend(written_paths(inner, _depth=_depth + 1) or [])
            continue
        for arg in reader.written(node):
            for text in reader.strings(arg):
                if text not in found:
                    found.append(text)
    return found
