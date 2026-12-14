"""Each coding agent's tool calls in the gate's shapes: `Bash{command}`, `Write{file_path, content}`,
`Edit{file_path, old_string, new_string}` and `Read{file_path}`, Claude Code's own. Python 3.9+, standard library only.

The gate judges a call by these shapes alone, so the same call reaches the same decision from any agent. Measured on
OpenCode 1.19.5 and Codex 0.176 (CON-555):

* OpenCode: `bash{command, workdir?, timeout?, description?}`, `write{filePath, content}`,
  `edit{filePath, oldString, newString, replaceAll?}`, `read{filePath, offset?, limit?}`, and `apply_patch{patchText}`
  for the models that edit with patches.
* Codex: `Bash{command}`, and `apply_patch{command}` for every file edit; it has no read or search tool (it reads
  and searches with the shell).

Measured on the OpenHands SDK 1.68.0 and 1.21.0 (the one OpenHands CLI 1.16.0 runs) (CON-576), where the hook gets
the action's own fields:

* `terminal{command, is_input, timeout, reset}`: the command, or with `is_input` keys typed into the running
  process; both are judged as the command. An empty command (a reset, or reading more output) runs nothing.
* `file_editor{command, path, file_text, old_str, new_str, insert_line, view_range}`, and `planning_file_editor`
  with the same fields: `view` is a `Read`, `create` a `Write`, `str_replace` an `Edit`, `insert` an `Edit` that
  adds `new_str`, and `undo_edit` an `Edit` of the file with no strings (it puts back content the gate cannot see).
* `apply_patch{patch}`, `grep{pattern, path?, include?}` and `glob{pattern, path?}`, as OpenCode's.
* The Gemini-style tools: `read_file{file_path}`, `write_file{file_path, content}`,
  `edit{file_path, old_string, new_string, expected_replacements}` and `list_directory{dir_path}` (a `Read`).

Searches print what they find, so they are reads: Claude Code's `Grep{pattern, path?, glob?, ...}` and
`Glob{pattern, path?}`, and OpenCode's `grep{pattern, path?, include?}` and `glob{pattern, path?}`, become a `Read` of
the directory or file searched (the working directory when no path is given), with the pattern and file filter
kept for Drex. `grep -r . ~/.aws` prints the same credentials a `Read` of `~/.aws/credentials` is stopped for. A
glob only lists paths, but a listing of a credential directory is stopped the same way; a glob's leading literal
directories (`.aws/*` from the home directory) narrow where it looks.

A patch can touch several files, so it becomes one call per file: an added file is a `Write`, an update an `Edit` of
the lines it removes and keeps, a deleted file `rm` and a move `mv`. The gate stops the patch when it stops any one.
A tool the gate does not judge maps to no call. A tool it does judge whose arguments it cannot read raises
`Unreadable`, so the gate stops that call instead of letting it run unchecked.
"""

from __future__ import annotations

import os
import posixpath
import shlex
from typing import List, Mapping, Optional, Tuple

Call = Tuple[str, dict]

AGENTS = ("claude-code", "opencode", "codex", "openhands")
NAMES = {"claude-code": "Claude Code", "opencode": "OpenCode", "codex": "Codex", "openhands": "OpenHands"}
SHELLS = frozenset({"sh", "bash", "zsh", "dash"})


class Unreadable(ValueError):
    """A call to a tool the gate judges, with arguments it cannot read."""


def _absolute(path: object, cwd: str) -> Optional[str]:
    if not isinstance(path, str) or not path:
        return None
    return posixpath.normpath(path if posixpath.isabs(path) or path.startswith("~") else posixpath.join(cwd, path))


def _command(command: object) -> Optional[str]:
    """A shell command as text: a string as it is, or an argv list (`["bash", "-lc", "…"]` runs its script)."""
    if isinstance(command, str):
        return command
    if not isinstance(command, list) or not command or not all(isinstance(word, str) for word in command):
        return None
    if len(command) == 3 and posixpath.basename(command[0]) in SHELLS and command[1] in ("-c", "-lc"):
        return command[2]
    return shlex.join(command)


def _bash(tool: str, arguments: Mapping) -> List[Call]:
    command = _command(arguments.get("command"))
    if command is None:
        raise Unreadable(tool)
    call = {"command": command}
    description = arguments.get("description")
    if isinstance(description, str) and description:
        call["description"] = description
    return [("Bash", call)]


def patch_calls(text: object, cwd: str) -> List[Call]:
    """The calls a `*** Begin Patch` … `*** End Patch` text makes (Codex's and OpenCode's `apply_patch`). Text the
    parser cannot follow becomes one `Bash` call of the whole patch, so Drex still judges it."""
    if not isinstance(text, str):
        return []
    calls: List[Call] = []
    lines = text.splitlines()
    path: Optional[str] = None
    kind = ""
    added: List[str] = []
    old: List[str] = []
    new: List[str] = []
    moved: Optional[str] = None

    def flush() -> None:
        if path is None:
            return
        if kind == "add":
            calls.append(("Write", {"file_path": path, "content": "\n".join(added) + ("\n" if added else "")}))
        elif kind == "delete":
            calls.append(("Bash", {"command": f"rm -- {shlex.quote(path)}"}))
        elif kind == "update":
            if moved is not None:
                calls.append(("Bash", {"command": f"mv -- {shlex.quote(path)} {shlex.quote(moved)}"}))
            if old or new:
                calls.append(("Edit", {"file_path": moved or path, "old_string": "\n".join(old), "new_string": "\n".join(new)}))

    for line in lines:
        if line.startswith("*** Begin Patch") or line.startswith("*** End Patch") or line == "*** End of File":
            continue
        header = None
        for prefix, name in (("*** Add File: ", "add"), ("*** Delete File: ", "delete"), ("*** Update File: ", "update")):
            if line.startswith(prefix):
                header = (name, line[len(prefix):].strip())
        if header is not None:
            flush()
            kind, path = header[0], _absolute(header[1], cwd)
            added, old, new, moved = [], [], [], None
            continue
        if line.startswith("*** Move to: ") and kind == "update":
            moved = _absolute(line[len("*** Move to: "):].strip(), cwd)
            continue
        if path is None:
            continue
        if kind == "add":
            added.append(line[1:] if line.startswith("+") else line)
        elif kind == "update":
            if line.startswith("@@"):
                if old or new:
                    old.append("...")
                    new.append("...")
                continue
            if line.startswith("-"):
                old.append(line[1:])
            elif line.startswith("+"):
                new.append(line[1:])
            else:
                old.append(line[1:] if line.startswith(" ") else line)
                new.append(line[1:] if line.startswith(" ") else line)
    flush()
    if not calls and text.strip():
        return [("Bash", {"command": text})]
    return calls


def call_cwd(agent: str, tool: object, arguments: object, cwd: str) -> str:
    """Where the call runs: OpenCode's `bash` takes its own `workdir`."""
    if agent == "opencode" and tool == "bash" and isinstance(arguments, Mapping):
        workdir = arguments.get("workdir")
        return _absolute(os.path.expanduser(workdir) if isinstance(workdir, str) else None, cwd) or cwd
    return cwd


def _patch(tool: str, text: object, cwd: str) -> List[Call]:
    if not isinstance(text, str) or not text.strip():
        raise Unreadable(tool)
    return patch_calls(text, cwd)


def _file(tool: str, arguments: Mapping, cwd: str) -> str:
    path = _absolute(arguments.get("filePath"), cwd)
    if path is None:
        raise Unreadable(tool)
    return path


_GLOB_MAGIC = frozenset("*?[{")


def _glob_base(pattern: str, path: str) -> str:
    """The directory a glob looks in: `path` joined with the pattern's leading literal directories."""
    parts = pattern.split("/")
    literal: List[str] = []
    for part in parts[:-1]:
        if any(ch in _GLOB_MAGIC for ch in part):
            break
        literal.append(part)
    if not literal:
        return path
    prefix = "/".join(literal) or "/"
    return _absolute(prefix, path) or path


def _search(tool: str, arguments: Mapping, cwd: str) -> List[Call]:
    """A search as the `Read` of what it searches, with what it looks for."""
    pattern = arguments.get("pattern")
    if not isinstance(pattern, str):
        raise Unreadable(tool)
    given = arguments.get("path")
    if given is not None and not isinstance(given, str):
        raise Unreadable(tool)
    path = _absolute(given, cwd) or cwd
    call = {"file_path": path}
    if tool in ("Glob", "glob"):
        call["file_path"] = _glob_base(pattern, path)
        call["glob"] = pattern
        return [("Read", call)]
    call["grep"] = pattern
    files = arguments.get("glob") if tool == "Grep" else arguments.get("include")
    if isinstance(files, str) and files:
        call["glob"] = files
    return [("Read", call)]


_EDITORS = ("file_editor", "planning_file_editor")


def _openhands(tool: str, arguments: Mapping, cwd: str) -> List[Call]:
    """An OpenHands action in the gate's shapes (its searches and patches are handled with OpenCode's)."""
    if tool == "terminal":
        command = arguments.get("command")
        if not isinstance(command, str):
            raise Unreadable(tool)
        return [("Bash", {"command": command})] if command.strip() else []
    if tool in _EDITORS:
        path = _absolute(arguments.get("path"), cwd)
        operation = arguments.get("command")
        if path is None or not isinstance(operation, str):
            raise Unreadable(tool)

        def text(name: str) -> str:
            value = arguments.get(name)
            return value if isinstance(value, str) else ""

        if operation == "view":
            return [("Read", {"file_path": path})]
        if operation == "create":
            return [("Write", {"file_path": path, "content": text("file_text")})]
        if operation == "str_replace":
            return [("Edit", {"file_path": path, "old_string": text("old_str"), "new_string": text("new_str")})]
        if operation == "insert":
            return [("Edit", {"file_path": path, "old_string": "", "new_string": text("new_str")})]
        if operation == "undo_edit":
            return [("Edit", {"file_path": path, "old_string": "", "new_string": ""})]
        raise Unreadable(tool)
    field = {"read_file": "file_path", "list_directory": "dir_path", "write_file": "file_path", "edit": "file_path"}[tool]
    path = _absolute(arguments.get(field), cwd)
    if path is None:
        raise Unreadable(tool)
    if tool in ("read_file", "list_directory"):
        return [("Read", {"file_path": path})]
    if tool == "write_file":
        content = arguments.get("content")
        return [("Write", {"file_path": path, "content": content if isinstance(content, str) else ""})]
    call = {"file_path": path, "old_string": arguments.get("old_string") or "", "new_string": arguments.get("new_string") or ""}
    replacements = arguments.get("expected_replacements")
    if isinstance(replacements, int) and replacements > 1:
        call["replace_all"] = True
    return [("Edit", call)]


def gate_calls(agent: str, tool: object, arguments: object, cwd: str) -> List[Call]:
    """The gate's calls for one tool call of `agent`: none when the gate does not judge that tool, `Unreadable` when
    it does but cannot read the arguments."""
    if not isinstance(tool, str):
        return []
    judged = {"claude-code": ("Bash", "Write", "Edit", "Read", "Grep", "Glob"), "codex": ("Bash", "apply_patch"),
              "opencode": ("bash", "write", "edit", "read", "apply_patch", "grep", "glob"),
              "openhands": ("terminal", "file_editor", "planning_file_editor", "apply_patch", "grep", "glob",
                            "read_file", "write_file", "edit", "list_directory")}.get(agent, ())
    if tool not in judged:
        return []
    if not isinstance(arguments, Mapping):
        raise Unreadable(tool)
    if tool in ("Grep", "Glob", "grep", "glob"):
        return _search(tool, arguments, cwd)
    if tool == "apply_patch":
        return _patch(tool, arguments.get("command") or arguments.get("input") or arguments.get("patchText")
                      or arguments.get("patch"), cwd)
    if agent == "openhands":
        return _openhands(tool, arguments, cwd)
    if agent == "claude-code":
        return [(tool, dict(arguments))]
    if tool in ("Bash", "bash"):
        return _bash(tool, arguments)
    path = _file(tool, arguments, cwd)
    if tool == "write":
        content = arguments.get("content")
        return [("Write", {"file_path": path, "content": content if isinstance(content, str) else ""})]
    if tool == "edit":
        call = {"file_path": path, "old_string": arguments.get("oldString") or "", "new_string": arguments.get("newString") or ""}
        if arguments.get("replaceAll"):
            call["replace_all"] = True
        return [("Edit", call)]
    return [("Read", {"file_path": path})]
