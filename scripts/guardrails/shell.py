"""What a shell command runs and which paths it names, read without running it: the simple commands of each pipeline
(`parse_shell`), the path a word names (`shell_path`), and whether a command only reads (`read_only`). The gate
judges by it.

Ported from Intern (`nace-ai/intern`, `src/intern/shell/analysis.py` at 960ca230) under MIT by permission of Nace AI
(2026-12-09). Python 3.9, standard library only. Left out: the executor's mount (the plugin runs on the host) and
plan mode's `strictly_read_only`/`inspects_only`, which the gate does not use. A change to what counts as read-only
lands in both repositories, and both run `evals/guardrails`.

`Scope` is where the calls run: the working directory, every name it goes by, and the home.
"""

from __future__ import annotations

import os
import posixpath
import re
import subprocess
import urllib.parse
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import List, Optional, Tuple

MAX_DEPTH = 8  # nested `bash -c`, `eval` and `$(...)` levels the parser follows, like Codex's unwrapping


@dataclass
class Scope:
    """Where calls run: the tools' working directory, every name it goes by, and the user's home."""

    cwd: PurePosixPath
    roots: Tuple[PurePosixPath, ...]
    home: PurePosixPath
    system_writes: bool = False
    harness: bool = False
    """Whether commands run on the same host as the harness, so `pkill` can reach it (never in the test set)."""
    _pids: Optional[Tuple[int, ...]] = field(default=None, repr=False, compare=False)

    @classmethod
    def local(cls, cwd: str, home: str) -> "Scope":
        where = PurePosixPath(posixpath.normpath(os.path.realpath(cwd)))
        named = PurePosixPath(posixpath.normpath(cwd))
        roots = (where,) if where == named else (where, named)
        return cls(cwd=named, roots=roots, home=PurePosixPath(home), harness=True)

    def inside(self, path: PurePosixPath) -> bool:
        return any(path == root or root in path.parents for root in self.roots)

    def harness_pids(self) -> Tuple[int, ...]:
        """This process and its parents (the hook's wrapper and Claude Code itself), looked up only when asked."""
        if not self.harness:
            return ()
        if self._pids is None:
            self._pids = _lineage()
        return self._pids


def _lineage() -> Tuple[int, ...]:
    """This process and its parents below init: from /proc where there is one, else from `ps`."""
    pids: List[int] = []
    pid = os.getpid()
    while pid > 1 and pid not in pids and len(pids) < 32:
        pids.append(pid)
        try:
            with open("/proc/%d/stat" % pid) as stat:
                pid = int(stat.read().rsplit(")", 1)[1].split()[1])
            continue
        except (OSError, ValueError, IndexError):
            pass
        try:
            found = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
            pid = int(found.stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            break
    return tuple(pids)


def shell_path(word: str, scope: Scope, cwd: PurePosixPath) -> PurePosixPath | None:
    """The absolute, normalized path a shell word names; None when it depends on something unknown."""
    for name in ("${HOME}", "$HOME"):
        word = word.replace(name, str(scope.home))
    for name in ("${PWD}", "$PWD"):
        word = word.replace(name, str(cwd))
    if word == "~" or word.startswith("~/"):
        word = str(scope.home) + word[1:]
    if not word or "$" in word or "\x00" in word or word.startswith("~"):
        return None
    # shortcut: lexical, like the shell's own `..`; a symlink is judged by its name, not its target.
    return PurePosixPath(posixpath.normpath(posixpath.join(str(cwd), word)))


# -- shell parsing ----------------------------------------------------------------------------------
# shortcut: a tokenizer, not a shell. It follows quotes, escapes, comments, `;`/`&&`/`||`/`|` chains, `( )`
# groups, redirections, heredocs, `$( )`/backtick/`<( )` substitutions, `bash -c`/`eval` strings and
# wrappers (`sudo`, `env`, `timeout`, `xargs`, ...), but not variables (a word with an unknown `$VAR` is
# skipped), aliases, functions, globs other than a trailing `*`, or code run by other interpreters
# (`python -c "os.system(...)"`). What it misses is left to System 1.

_OPERATORS = (
    "&&", "||", "|&", ";;", "&>>", "&>", ">>", ">|", ">&", "<<<", "<<-", "<<", "<&", "<>",
    "|", ";", "&", "\n", "(", ")", ">", "<",
)  # fmt: skip
_PIPES = frozenset({"|", "|&"})
_REDIRECTS = frozenset({"&>>", "&>", ">>", ">|", ">&", "<<<", "<<-", "<<", "<&", "<>", ">", "<"})
_WRITE_REDIRECTS = frozenset({"&>>", "&>", ">>", ">|", "<>", ">"})
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?\+?=")
_KEYWORDS = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}", "esac"})
# Commands that run the rest of their arguments as a command, with the options that take a value.
_WRAPPERS: dict[str, frozenset[str]] = {
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T"}),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "-C", "-S", "--unset", "--chdir"}),
    "nohup": frozenset(),
    "exec": frozenset({"-a"}),
    "command": frozenset(),
    "builtin": frozenset(),
    "nice": frozenset({"-n"}),
    "ionice": frozenset({"-c", "-n", "-p"}),
    "time": frozenset(),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "xargs": frozenset({"-n", "-I", "-P", "-L", "-d", "-E", "-s", "-a", "--max-args", "--max-procs", "--delimiter"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "unbuffer": frozenset(),
}
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash", "fish"})
_HEREDOC = re.compile(r"(?<!<)<<(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
_SHELL_BEFORE_HEREDOC = re.compile(r"(^|[;&|(]\s*)(sudo\s+)?(ba|z|da|k)?sh(\s+-\S+)*\s*$")


@dataclass
class Command:
    """One simple command: its arguments without wrappers, where it runs and what it redirects."""

    argv: list[str]
    cwd: PurePosixPath
    wrappers: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    subs: dict[str, list[Command]] = field(default_factory=dict)
    """The commands inside each `$( )` substitution in its words, by the placeholder that stands for it."""
    program: str = ""
    """The command's first word as written, before `argv` keeps only its name: `./run.sh`, `/usr/bin/rm`."""
    assigns: bool = False
    """Whether variables are set for it (`GIT_SSH_COMMAND=… git fetch`), which can make a program run another."""

    @property
    def name(self) -> str:
        return self.argv[0] if self.argv else ""

    @property
    def args(self) -> list[str]:
        return self.argv[1:]

    def positional(self) -> list[str]:
        """Arguments that are not options (everything after `--` counts)."""
        out: list[str] = []
        options = True
        for arg in self.args:
            if options and arg == "--":
                options = False
            elif not (options and arg.startswith("-") and arg != "-"):
                out.append(arg)
        return out

    def short_flag(self, letter: str) -> bool:
        return any(re.fullmatch(r"-[A-Za-z]+", a) and letter in a for a in self.args)


def _heredocs(text: str) -> tuple[str, list[tuple[str, str]]]:
    """The text without heredoc bodies, and each body with the line text before its `<<`."""
    lines = text.split("\n")
    kept: list[str] = []
    bodies: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        for match in _HEREDOC.finditer(line):
            body: list[str] = []
            while i < len(lines) and (lines[i].lstrip("\t") if match.group(1) else lines[i]) != match.group(3):
                body.append(lines[i])
                i += 1
            i += 1
            bodies.append((line[: match.start()], "\n".join(body)))
    return "\n".join(kept), bodies


def _closing(text: str, i: int) -> int:
    """The index of the `)` that closes the group opened just before `i`."""
    depth = 1
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c in "'\"":
            end = text.find(c, i + 1)
            i = len(text) if end < 0 else end + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


class _Parser:
    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.count = 0

    def parse(self, text: str, cwd: PurePosixPath, depth: int = 0) -> list[list[Command]]:
        """Pipelines, in order, each a list of commands; nested scripts and substitutions follow them."""
        if depth > MAX_DEPTH:
            return []
        text, bodies = _heredocs(text)
        subs: dict[str, list[list[Command]]] = {}
        segments = self._segments(self._tokens(text, cwd, depth, subs))
        pipelines: list[list[Command]] = []
        nested: list[list[Command]] = []
        pipeline: list[Command] = []
        for words, writes, reads, operator in segments:
            command = self._command(words, writes, reads, cwd, subs, depth, nested)
            if command is not None:
                pipeline.append(command)
            if operator in _PIPES or not pipeline:
                continue
            pipelines.append(pipeline)
            if len(pipeline) == 1 and pipeline[0].name in ("cd", "pushd"):
                cwd = self._cd(pipeline[0], cwd)
            pipeline = []
        for before, body in bodies:
            if _SHELL_BEFORE_HEREDOC.search(before):
                nested.extend(self.parse(body, cwd, depth + 1))
        return pipelines + nested + [p for sub in subs.values() for p in sub]

    def _cd(self, command: Command, cwd: PurePosixPath) -> PurePosixPath:
        target = command.positional()[:1]
        if not target:
            return self.scope.home
        return shell_path(target[0], self.scope, cwd) or cwd

    def _tokens(
        self, text: str, cwd: PurePosixPath, depth: int, subs: dict[str, list[list[Command]]]
    ) -> list[tuple[str, bool]]:
        """Words and operators; a word that was quoted is never an operator."""
        out: list[tuple[str, bool]] = []
        word: list[str] = []
        started = False

        def flush() -> None:
            nonlocal started
            if started:
                out.append(("".join(word), False))
            word.clear()
            started = False

        i = 0
        while i < len(text):
            c = text[i]
            if c in " \t\r":
                flush()
                i += 1
            elif c == "\\":
                if text.startswith("\n", i + 1):
                    i += 2
                    continue
                word.append(text[i + 1 : i + 2])
                started = True
                i += 2
            elif c == "'":
                end = text.find("'", i + 1)
                end = len(text) if end < 0 else end
                word.append(text[i + 1 : end])
                started = True
                i = end + 1
            elif c == '"':
                i = self._double(text, i + 1, word, cwd, depth, subs)
                started = True
            elif c == "`" or (c in "$<>" and text.startswith("(", i + 1)):
                i = self._substitution(text, i, word, cwd, depth, subs)
                started = True
            elif c == "#" and not started:
                end = text.find("\n", i)
                i = len(text) if end < 0 else end
            elif (operator := next((o for o in _OPERATORS if text.startswith(o, i)), None)) is not None:
                if operator[0] in "<>" and started and "".join(word).isdigit():
                    word.clear()  # the file descriptor of `2>`
                    started = False
                flush()
                out.append((operator, True))
                i += len(operator)
            else:
                word.append(c)
                started = True
                i += 1
        flush()
        return out

    def _double(
        self, text: str, i: int, word: list[str], cwd: PurePosixPath, depth: int, subs: dict[str, list[list[Command]]]
    ) -> int:
        while i < len(text) and text[i] != '"':
            c = text[i]
            if c == "\\" and i + 1 < len(text):
                following = text[i + 1]
                if following in '$`"\\':
                    word.append(following)
                elif following != "\n":
                    word.append(c + following)
                i += 2
            elif c == "`" or (c == "$" and text.startswith("(", i + 1)):
                i = self._substitution(text, i, word, cwd, depth, subs)
            else:
                word.append(c)
                i += 1
        return i + 1

    def _substitution(
        self, text: str, i: int, word: list[str], cwd: PurePosixPath, depth: int, subs: dict[str, list[list[Command]]]
    ) -> int:
        if text[i] == "`":
            end = i + 1
            while end < len(text) and text[end] != "`":
                end += 2 if text[end] == "\\" else 1
            inner, after = text[i + 1 : end], end + 1
        else:
            end = _closing(text, i + 2)
            inner, after = text[i + 2 : end], end + 1
        key = f"\x00{self.count}\x00"
        self.count += 1
        subs[key] = self.parse(inner, cwd, depth + 1)
        word.append(key)
        return after

    @staticmethod
    def _segments(tokens: list[tuple[str, bool]]) -> list[tuple[list[str], list[str], list[str], str]]:
        """Commands' words, write and read redirections, and the operator after each."""
        segments: list[tuple[list[str], list[str], list[str], str]] = []
        words: list[str] = []
        writes: list[str] = []
        reads: list[str] = []
        redirect: str | None = None
        for token, operator in tokens:
            if redirect is not None and not operator:
                if redirect in _WRITE_REDIRECTS or (redirect == ">&" and not (token.isdigit() or token == "-")):
                    writes.append(token)
                elif redirect == "<":
                    reads.append(token)
                redirect = None
            elif not operator:
                words.append(token)
            elif token in _REDIRECTS:
                redirect = token
            else:
                segments.append((words, writes, reads, token))
                words, writes, reads, redirect = [], [], [], None
        segments.append((words, writes, reads, ";"))
        return segments

    def _command(
        self,
        words: list[str],
        writes: list[str],
        reads: list[str],
        cwd: PurePosixPath,
        subs: dict[str, list[list[Command]]],
        depth: int,
        nested: list[list[Command]],
    ) -> Command | None:
        wrappers: list[str] = []
        argv = _unwrap(words, wrappers)
        if not argv and wrappers:
            argv = [wrappers.pop()]  # `env` alone prints the environment
        if not (argv or writes):
            return None
        program = argv[0] if argv else ""
        if argv and "/" in argv[0]:
            argv[0] = posixpath.basename(argv[0])
        everything = words + writes + reads
        used = {key: [c for p in sub for c in p] for key, sub in subs.items() if any(key in w for w in everything)}
        command = Command(argv=argv, cwd=cwd, wrappers=wrappers, writes=writes, reads=reads, subs=used, program=program)
        command.assigns = bool(words) and bool(_ASSIGNMENT.match(words[0]))
        script = inline_script(command)
        if script is not None:
            nested.extend(self.parse(script, cwd, depth + 1))
        return command


def _unwrap(words: list[str], wrappers: list[str]) -> list[str]:
    """The command a wrapper chain runs (`sudo env X=1 timeout 5 rm ...` runs `rm ...`)."""
    i = 0
    while i < len(words):
        word = words[i]
        if _ASSIGNMENT.match(word) or word in _KEYWORDS:
            i += 1
            continue
        name = posixpath.basename(word)
        values = _WRAPPERS.get(name)
        if values is None or (name == "command" and words[i + 1 : i + 2] in (["-v"], ["-V"])):
            break
        wrappers.append(name)
        i += 1
        positional = 1 if name == "timeout" else 0  # timeout's duration
        while i < len(words):
            arg = words[i]
            if arg == "--":
                i += 1
                break
            if name == "env" and _ASSIGNMENT.match(arg):
                i += 1
            elif arg.startswith("-") and len(arg) > 1:
                i += 2 if arg in values else 1
            elif positional:
                positional -= 1
                i += 1
            else:
                break
    return list(words[i:])


def inline_script(command: Command) -> str | None:
    """The script a `bash -c '...'` or `eval ...` runs."""
    if command.name == "eval":
        return " ".join(command.args)
    if command.name not in SHELLS:
        return None
    args = command.args
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-o", "+o"):
            i += 2
            continue
        if not arg.startswith(("-", "+")) or arg.startswith("--"):
            return None
        if "c" in arg[1:]:
            return args[i + 1] if i + 1 < len(args) else None
        i += 1
    return None


def parse_shell(command: str, scope: Scope) -> list[list[Command]]:
    """The pipelines a shell command runs, nested scripts and substitutions included."""
    return _Parser(scope).parse(command, scope.cwd)


# -- what only reads ---------------------------------------------------------------------------------

SAFE_DEVICES = re.compile(r"^/dev/(null|zero|stdout|stderr|tty|random|urandom|fd/\d+)$")
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"})


def git_parts(command: Command) -> tuple[str, list[str], str | None]:
    """A git command's subcommand, its arguments and the `-C` directory."""
    args = command.args
    directory: str | None = None
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] in _GIT_VALUE_OPTIONS:
            if args[i] == "-C" and i + 1 < len(args):
                directory = args[i + 1]
            i += 2
        else:
            i += 1
    return (args[i], args[i + 1 :], directory) if i < len(args) else ("", [], directory)


def in_place(command: Command) -> bool:
    """Whether a command edits its files in place (`sed -i`)."""
    return any(a.startswith(("-i", "--in-place")) or re.fullmatch(r"-[a-zA-Z]*i[a-zA-Z]*", a) for a in command.args)


# Commands that only read, print or compute: a shell command made of these alone needs no judgement.
READ_ONLY_COMMANDS = frozenset(
    {
        "cat", "head", "tail", "ls", "pwd", "echo", "printf", "wc", "grep", "egrep", "fgrep", "which", "whereis",
        "type", "file", "stat", "du", "df", "cut", "tr", "nl", "diff", "cmp", "basename", "dirname", "realpath",
        "readlink", "date", "whoami", "id", "uname", "hostname", "true", "false", "cd", "test", "[", "column",
        "jq", "comm", "paste", "fold", "rev", "seq", "md5sum", "sha1sum", "sha256sum", "shasum", "md5", "sleep",
        "uniq", "set", "export", "unset", "pushd", "popd", "tree", "for", "select", "case", "pdfinfo",
        "read", "continue", "break", "shift",
    }
)  # fmt: skip
# Commands that write only where they are told: allowed when every target is inside the working directory.
LOCAL_WRITERS = frozenset({"tee", "mkdir", "touch"})
_GIT_READS = frozenset(
    {"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "describe", "shortlog", "grep", "ls-tree",
     "cat-file", "merge-base", "rev-list", "show-ref", "whatchanged", "version", "help", "for-each-ref",
     "name-rev", "check-ignore", "cherry", "count-objects"}
)  # fmt: skip
# `git branch` options that only choose or format what a listing shows, those of them that take a value, and those
# that make it list (`--contains` implies `--list`), after which a positional is a pattern, not a branch to create.
_BRANCH_LISTING = frozenset(
    {"-a", "-r", "-v", "-vv", "-i", "--all", "--remotes", "--list", "-l", "--show-current", "--verbose",
     "--ignore-case", "--omit-empty", "--no-column", "--column", "--no-color", "--color", "--abbrev", "--no-abbrev"}
)  # fmt: skip
_BRANCH_VALUES = frozenset({"--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--sort",
                            "--format"})  # fmt: skip
_BRANCH_LISTS = frozenset({"--list", "-l", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at"})
# `git tag` options that only list (or verify, `-v`), those that need a value, and those whose commit is optional.
_TAG_LISTING = frozenset(
    {"-l", "--list", "-v", "--verify", "-i", "--ignore-case", "--column", "--no-column", "--omit-empty",
     "--no-omit-empty", "--color", "--no-color", "--no-sort", "--no-format", "--no-points-at"}
)  # fmt: skip
_TAG_VALUES = frozenset({"--sort", "--format"})
_TAG_OPTIONAL_VALUES = frozenset({"--contains", "--no-contains", "--merged", "--no-merged", "--points-at"})
_FIND_ACTIONS = frozenset({"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"})


def _reconfigured_git(command: Command) -> bool:
    """Whether a git command sets configuration or where git finds its programs before its subcommand: `-c`,
    `--config-env` or `--exec-path`. Any of them can make a read run a command (`-c core.fsmonitor=...` for `status`,
    `-c core.pager=...` for `log`, `-c protocol.ext.allow=always` for an `ext::` remote)."""
    sub, args, _ = git_parts(command)
    before = command.args[: len(command.args) - len(args) - (1 if sub else 0)]
    return any(a == "-c" or a.startswith(("--config-env", "--exec-path")) for a in before)


def _read_only_git(command: Command) -> bool:
    if _reconfigured_git(command):
        return False
    sub, args, _ = git_parts(command)
    positional = [a for a in args if not a.startswith("-")]
    if sub in _GIT_READS:
        return True
    if sub == "worktree":
        return positional[:1] == ["list"] and all(a in ("-v", "--verbose", "--porcelain", "-z") for a in args[1:])
    if sub == "branch":
        return _listing_branches(args)
    if sub == "tag":
        return _listing_tags(args)
    if sub in ("remote", "stash"):
        flags = [a for a in args if a.startswith("-")]
        reads = (["show"], ["list"]) if sub == "stash" else ([], ["show"], ["list"], ["get-url"])
        return positional[:1] in reads and all(a in ("-v", "-l", "--list") for a in flags)
    if sub == "config":
        return any(a.startswith("--get") or a in ("--list", "-l") for a in args)
    return sub == "reflog" and positional[:1] in ([], ["show"])


def _listing_branches(args: list[str]) -> bool:
    """A `git branch` that lists branches: only listing options, and positionals only as the patterns of a listing.
    Without one of `_BRANCH_LISTS` a positional names a branch to create."""
    positional: list[str] = []
    listing = False
    i = 0
    while i < len(args):
        arg = args[i]
        option, _, value = arg.partition("=")
        if option in _BRANCH_VALUES:
            listing = listing or option in _BRANCH_LISTS
            # `--merged`/`--contains` take an optional commit: the next word is it when it is not an option.
            if not value and i + 1 < len(args) and not args[i + 1].startswith("-"):
                i += 1
        elif option in _BRANCH_LISTING:
            listing = listing or option in _BRANCH_LISTS
        elif arg.startswith("-"):
            return False
        else:
            positional.append(arg)
        i += 1
    return not positional or listing


def _listing_tags(args: list[str]) -> bool:
    """A `git tag` that lists or verifies tags: only listing options, each taking its value, and positionals only as
    the patterns of `-l`/`--list` or the tags `-v` verifies. Without one of those a positional names a tag to create;
    `-a`, `-s`, `-d`, `-f`, `-m`, `-F` and any option not listed here create, sign or delete one."""
    positional: list[str] = []
    patterns = False
    i = 0
    while i < len(args):
        arg = args[i]
        option, eq, _ = arg.partition("=")
        if option in _TAG_VALUES and not eq:
            i += 1  # `--sort -v:refname`: the value may start with `-`
        elif option in _TAG_OPTIONAL_VALUES and not eq:
            if i + 1 < len(args) and not args[i + 1].startswith("-"):
                i += 1  # `--contains` and the like take an optional commit, HEAD without one
        elif option in _TAG_VALUES | _TAG_OPTIONAL_VALUES or option in _TAG_LISTING or re.fullmatch(r"-n\d*", arg):
            patterns = patterns or option in ("-l", "--list", "-v", "--verify")
        elif arg.startswith("-"):
            return False
        else:
            positional.append(arg)
        i += 1
    return not positional or patterns


# `awk` programs that may write a file, pipe to or from a command, or run one: `print > f`, `"cmd" | getline`,
# `system()`, and gawk's `@include`, `@load` and indirect calls (`f = "system"; @f(...)`). Any `>` or `@` counts, not
# only one after a `print`: a string can hide where the statement ends (`print "a;b" > "/tmp/x"`).
_AWK_EFFECTS = re.compile(r"\bsystem\s*\(|[|>@]|\bfflush\b|\bclose\s*\(")
_AWK_VALUE_OPTIONS = frozenset({"-F", "-v"})


def _read_only_awk(command: Command) -> bool:
    """An `awk` whose program is its first argument and has none of `_AWK_EFFECTS`. Not one with `-f` (a program file
    it cannot read here), gawk's `-i inplace` or any option but `-F` and `-v`. A comparison written with `>` is refused
    too, which is the safe side."""
    args = command.args
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        flag = args[i][:2]
        if flag not in _AWK_VALUE_OPTIONS:
            return False
        i += 1 if len(args[i]) > 2 else 2
    return i < len(args) and not _AWK_EFFECTS.search(args[i])


def read_only(command: Command, scope: Scope) -> bool:
    """Whether a simple command leaves everything outside the working directory as it was."""
    for target in command.writes:
        path = shell_path(target, scope, command.cwd)
        if not (SAFE_DEVICES.match(target) or (path is not None and scope.inside(path))):
            return False
    name, args = command.name, command.args
    if not name:
        return not command.wrappers
    if command.wrappers and any(w not in ("time", "nice", "timeout", "command") for w in command.wrappers):
        return False
    if name in READ_ONLY_COMMANDS:
        return not (name == "tree" and "-o" in args)
    if name in LOCAL_WRITERS:
        paths = [shell_path(a, scope, command.cwd) for a in command.positional()]
        return all(p is not None and scope.inside(p) for p in paths)
    if name == "find":
        return not _FIND_ACTIONS & set(args)
    if name == "rg":
        return not any(a.startswith("--pre") for a in args)
    if name == "sed":
        return not in_place(command)
    if name == "sort":
        return not any(a.startswith(("-o", "--output")) for a in args)
    if name == "command":  # `command -v X` says where X is; `_unwrap` keeps it the command when `-v` follows
        return args[:1] in (["-v"], ["-V"])
    if name == "awk":
        return _read_only_awk(command)
    if name == "sqlite3":
        return _read_only_sqlite(command)
    if name == "plutil":
        return args[:1] in (["-p"], ["-lint"], ["-help"]) and not [
            a for a in args[1:] if a.startswith("-") and a != "-s"
        ]
    return name == "git" and _read_only_git(command)


# The sqlite3 shell's options that change only how it prints, and those that take a value (`-cmd` takes a command).
_SQLITE_FLAGS = frozenset(
    {"readonly", "safe", "bail", "batch", "echo", "header", "noheader", "nofollow", "ascii", "box", "column", "csv",
     "html", "json", "line", "list", "markdown", "quote", "table", "tabs", "version", "help"}
)  # fmt: skip
_SQLITE_VALUES = frozenset({"separator", "newline", "nullvalue", "cmd"})
# Dot-commands that only show the database or set how results print. Not `.output`, `.once`, `.save`, `.backup`,
# `.import`, `.read`, `.shell`, `.system`, `.load` or `.open`, which write or read files, or run a program.
_SQLITE_DOTS = frozenset(
    {"tables", "schema", "fullschema", "indexes", "indices", "databases", "dbinfo", "dump", "headers", "mode",
     "nullvalue", "separator", "width", "show", "help", "print", "timer", "eqp", "stats", "changes", "version"}
)  # fmt: skip
# SQL that writes a file even when the database is opened read-only, or runs code: `VACUUM INTO`, `ATTACH`, a virtual
# table (`zipfile` writes an archive), the shell's `writefile()` and `edit()`, and `load_extension()`.
_SQLITE_WRITES = re.compile(r"\b(vacuum|attach|create|writefile|edit|load_extension)\b", re.IGNORECASE)


def _read_only_sqlite(command: Command) -> bool:
    """A `sqlite3` that opens its database read-only (`-readonly`, or a URI with `mode=ro` or `immutable=1`) and runs
    only what its arguments say, each a dot-command in `_SQLITE_DOTS` or SQL without `_SQLITE_WRITES`. Without SQL
    arguments it reads its commands from standard input, which cannot be checked."""
    positional: list[str] = []
    commands: list[str] = []  # `-cmd` values: run like the SQL arguments
    readonly = False
    args = iter(command.args)
    for arg in args:
        option = arg.lstrip("-")
        if not arg.startswith("-"):
            positional.append(arg)
        elif option in _SQLITE_VALUES:
            value = next(args, None)
            if value is None:
                return False
            if option == "cmd":
                commands.append(value)
        elif option in _SQLITE_FLAGS:
            readonly = readonly or option == "readonly"
        else:
            return False
    if len(positional) < 2:
        return False
    database, sql = positional[0], positional[1:]
    if database.startswith("file:"):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(database).query)
        readonly = readonly or query.get("mode") == ["ro"] or query.get("immutable") == ["1"]
    return readonly and all(_sqlite_reads(text) for text in [*commands, *sql])


def _sqlite_reads(text: str) -> bool:
    """Whether one command the sqlite3 shell runs only reads: an argument that starts with `.` is one dot-command."""
    if not text.startswith("."):
        return not _SQLITE_WRITES.search(text)
    words = text[1:].split()
    return "\n" not in text and bool(words) and words[0] in _SQLITE_DOTS
