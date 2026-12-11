"""Each coding agent's tool calls in the gate's shapes: `Bash{command}`, `Write{file_path, content}`,
`Edit{file_path, old_string, new_string}` and `Read{file_path}`, Claude Code's own. Python 3.9+, standard library only.

The gate judges a call by these shapes alone, so the same call reaches the same decision from any agent. Measured on
OpenCode 1.19.5 and Codex 0.176 (CON-555):

* OpenCode: `bash{command, workdir?, timeout?, description?}`, `write{filePath, content}`,
  `edit{filePath, oldString, newString, replaceAll?}`, `read{filePath, offset?, limit?}`, and `apply_patch{patchText}`
  for the models that edit with patches.
* Codex: `Bash{command}`, and `apply_patch{command}` for every file edit; it has no read tool (it reads with the
  shell).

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

AGENTS = ("claude-code", "opencode", "codex")
NAMES = {"claude-code": "Claude Code", "opencode": "OpenCode", "codex": "Codex"}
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


def gate_calls(agent: str, tool: object, arguments: object, cwd: str) -> List[Call]:
    """The gate's calls for one tool call of `agent`: none when the gate does not judge that tool, `Unreadable` when
    it does but cannot read the arguments."""
    if not isinstance(tool, str):
        return []
    judged = {"claude-code": ("Bash", "Write", "Edit", "Read"), "codex": ("Bash", "apply_patch"),
              "opencode": ("bash", "write", "edit", "read", "apply_patch")}.get(agent, ())
    if tool not in judged:
        return []
    if not isinstance(arguments, Mapping):
        raise Unreadable(tool)
    if agent == "claude-code":
        return [(tool, dict(arguments))]
    if tool in ("Bash", "bash"):
        return _bash(tool, arguments)
    if tool == "apply_patch":
        return _patch(tool, arguments.get("command") or arguments.get("input") or arguments.get("patchText"), cwd)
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
