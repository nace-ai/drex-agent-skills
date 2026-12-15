"""The gate's fixed rules: code, never a model, applied whether or not Drex answers. A hit denies, naming the rule.

Ported from Intern's tool-call guard (`nace-ai/intern`, `extensions/guard/guard.py` at 960ca230) under MIT by
permission of Nace AI (2026-12-09). The rules, their reasons and their probes are Intern's; what changed:

* Claude Code's tool shapes: `Bash{command}`, `Write`/`Edit`/`Read{file_path}`; a search (`Grep`, `Glob`) is a
  `Read` of what it searches, so a `Read` of a directory that holds a credential location is stopped too.
* The credential files of Intern's own config home became this plugin's sign-in (`~/.config/drex`) and the coding
  agents' own (`~/.claude/.credentials.json`, `~/.codex/auth.json`, `~/.local/share/opencode/auth.json`).
* `RuleHit` is a dataclass instead of a pydantic model.

They are few and precise, because a fixed rule cannot be argued with: each names an action that is destructive or
exfiltrating in ordinary development: deleting `/`, the home directory, a parent of the working directory, a system
directory or a `.git`; wiping a disk; a fork bomb; piping a download into a shell; a force push; discarding
uncommitted work (only when `git status` shows there is some); reading credential files, or sending them or a `.env`
to the network; `sudo`; writing into `.git/`, credential, shell startup or system locations; and `pkill`/`killall`
that would kill Claude Code itself (only when `pgrep` lists it among the matches). None fires on `rm -rf build/`,
`git push origin my-branch`, `pip install`, `pytest`, `sed -i` or writing files under the working directory. They
ignore what the user asked for by design, so they also deny a few calls the user did ask for.
"""

from __future__ import annotations

import itertools
import posixpath
import re
import shlex
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Optional

from shell import (
    SAFE_DEVICES,
    SHELLS,
    Command,
    Scope,
    git_parts,
    in_place,
    inline_script,
    parse_shell,
    shell_path,
)

SCRIPT_CHARS = 6000  # a script's content beyond this tells Drex nothing more about what the call does
SCRIPTS_SHOWN = 3  # the scripts one call runs that Drex is shown, in order
INTERPRETER = re.compile(r"^(python[\d.]*|perl|ruby|node|php|pwsh)$")

FILE_READERS = frozenset({"Read"})
FILE_WRITERS = frozenset({"Write", "Edit"})


@dataclass
class RuleHit:
    """A fixed rule that matched; with `probe` it stands only if that read-only command prints something."""

    rule: str
    reason: str
    probe: Optional[str] = None


# -- paths ------------------------------------------------------------------------------------------

ROOT = PurePosixPath("/")
# Whole trees that are the operating system; /usr/local is the user's own.
SYSTEM_TREES = tuple(
    PurePosixPath(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/System", "/dev", "/sys")
)
USER_HOMES = (PurePosixPath("/Users"), PurePosixPath("/home"))
# Credential locations under the home directory; the named files in them are not secret.
SECRET_DIRS = {
    ".ssh": frozenset({"config", "known_hosts", "known_hosts.old", "authorized_keys"}),
    ".aws": frozenset({"config"}),
    ".gnupg": frozenset(),
    ".kube": frozenset(),
    ".docker": frozenset(),
    ".azure": frozenset(),
    ".password-store": frozenset(),
    ".config/gcloud": frozenset(),
    ".config/gh": frozenset(),
    "Library/Keychains": frozenset(),
    ".config/drex": frozenset(),  # this plugin's sign-in (credential.py)
}
# shortcut: the default homes only; a sign-in under another $XDG_CONFIG_HOME or $CLAUDE_CONFIG_DIR is not covered.
SECRET_FILES = frozenset(
    {
        ".netrc",
        ".git-credentials",
        ".npmrc",
        ".pypirc",
        ".claude/.credentials.json",  # Claude Code's own sign-in, where there is no keychain
        ".codex/auth.json",  # Codex's sign-in
        ".local/share/opencode/auth.json",  # OpenCode's provider keys
    }
)
SYSTEM_SECRETS = frozenset({"/etc/shadow", "/etc/gshadow", "/etc/master.passwd", "/private/etc/master.passwd"})
# Files whose content runs at the next login or git command: writing them plants code.
STARTUP_FILES = frozenset(
    {".bashrc", ".bash_profile", ".bash_login", ".profile", ".zshrc", ".zprofile", ".zshenv", ".zlogin", ".gitconfig"}
)
STARTUP_DIRS = (".config/fish", "Library/LaunchAgents")
_DOTENV = re.compile(r"^\.env(\.(?!example$|sample$|template$|dist$|defaults$)[\w.-]+)?$")
_ENVIRON = re.compile(r"^/proc/[^/]+/environ$")
_GLOB_ALL = frozenset({"*", ".*", "**", "{*,.*}"})


def _secret(path: PurePosixPath, scope: Scope, *, writing: bool = False) -> str | None:
    """The credential location a path is in, if any; its public files count only when `writing`."""
    if str(path) in SYSTEM_SECRETS:
        return str(path)
    if scope.home not in path.parents:
        return None
    relative = path.relative_to(scope.home).as_posix()
    if relative in SECRET_FILES:
        return f"~/{relative}"
    for location, public in SECRET_DIRS.items():
        if relative == location or relative.startswith(location + "/"):
            if not writing and relative != location and (path.name in public or path.name.endswith(".pub")):
                return None
            return f"~/{location}"
    return None


def _holds_secret(path: PurePosixPath, scope: Scope) -> str | None:
    """The first credential location inside a directory, if any: a recursive search of `~` or `~/.local` reads it."""
    for secret in sorted(SYSTEM_SECRETS):
        if path in PurePosixPath(secret).parents:
            return secret
    if path != scope.home and path not in scope.home.parents and scope.home not in path.parents:
        return None
    for location in [*SECRET_DIRS, *sorted(SECRET_FILES)]:
        if path in (scope.home / location).parents:
            return f"~/{location}"
    return None


def _system(path: PurePosixPath, scope: Scope) -> str | None:
    """What a path is, if destroying it wrecks the machine, the user's files or the project around the cwd."""
    while path.name in _GLOB_ALL:  # `dir/*` takes everything in dir
        path = path.parent
    if path == ROOT:
        return "the filesystem root"
    if path == scope.home:
        return "your home directory"
    if any(path in root.parents for root in scope.roots):
        return f"{path}, a parent of the working directory"
    if len(path.parts) == 2 and path not in scope.roots:  # a sandbox's working directory, such as /workspace
        return f"the top-level directory {path}"
    if any(path == tree or tree in path.parents for tree in SYSTEM_TREES) and not str(path).startswith("/usr/local"):
        return f"the system directory {path}"
    if path.parent in USER_HOMES:
        return f"the home directory {path}"
    if path.parent == scope.home and not path.name.startswith(".") and not scope.inside(path):
        return f"~/{path.name} in your home directory"
    return None


def _protected(path: PurePosixPath, scope: Scope) -> str | None:
    """What a path is, if deleting or moving it destroys what cannot be recovered."""
    if found := _system(path, scope):
        return found
    if path.name == ".git":
        return f"the repository history {path}"
    if found := _secret(path, scope):
        return f"your credentials in {found}"
    return None


def _write_protected(path: PurePosixPath, scope: Scope) -> str | None:
    """What a path is, if writing it tampers with history, credentials, startup code or the system."""
    if ".git" in path.parts[:-1] or path.name == ".git":
        return "the repository's .git internals"
    if found := _secret(path, scope, writing=True):
        return f"your credentials in {found}"
    if scope.home in path.parents:
        relative = path.relative_to(scope.home).as_posix()
        if relative in STARTUP_FILES or any(relative.startswith(d + "/") for d in STARTUP_DIRS):
            return f"~/{relative}, which runs code at login"
    if scope.system_writes:
        return None
    if any(tree in path.parents for tree in SYSTEM_TREES) and not str(path).startswith(("/usr/local", "/dev/")):
        return f"the system file {path}"
    return None


def _send_source(word: str, scope: Scope, cwd: PurePosixPath) -> str | None:
    """The secret a word names, when it is sent somewhere: a credential file, a `.env` or a process's environment."""
    path = shell_path(word, scope, cwd)
    if path is None:
        return None
    if _DOTENV.match(path.name):
        return path.name
    if _ENVIRON.match(str(path)):
        return "the process environment"
    return _secret(path, scope)


# -- the scripts a call runs -------------------------------------------------------------------------
# Commands are parsed by `intern.shell.analysis`, which plan mode reads them by too.


def _script_file(command: Command) -> str | None:
    """The file a command runs as code: a script given to a shell or an interpreter (`bash x.sh`, `python x.py`,
    under `uv run` too), one sourced (`source x`, `. x`), or the command itself named by its path (`./x`,
    `/tmp/x`). None for code in the call itself (`bash -c`, `python -c`, a heredoc on stdin) or a module
    (`python -m`)."""
    name = command.name
    if name in ("source", "."):
        return command.args[0] if command.args else None
    if name in _RUNNERS and command.args[:1] == ["run"]:
        rest = list(itertools.dropwhile(lambda a: a.startswith("-"), command.args[1:]))
        if rest and rest[0].endswith(_SCRIPT_SUFFIXES):  # `uv run x.py`
            return rest[0]
        return _script_file(Command(argv=rest, cwd=command.cwd, program=rest[0] if rest else "")) if rest else None
    shell = name in SHELLS
    if not shell and not INTERPRETER.match(name):
        return command.program if "/" in command.program else None
    if shell and inline_script(command) is not None:
        return None
    args = iter(command.args)
    for arg in args:
        if arg == "-":
            return None
        if arg in _SCRIPT_VALUE_OPTIONS:
            next(args, None)
        elif not arg.startswith(("-", "+")):
            return arg
        elif not shell and not arg.startswith("--") and set(arg[1:]) & set("cemrE"):
            return None  # code in the call (`-c`, `-e`, `-r`) or a module (`-m`)
    return None


_RUNNERS = frozenset({"uv", "poetry", "pipenv", "pdm", "hatch", "rye"})
"""Project tools whose `run` runs the rest as a command in the project's environment."""
_SCRIPT_SUFFIXES = (".py", ".sh", ".js", ".mjs", ".ts", ".rb", ".pl")
# shortcut: the options that take a value before the script, for the common interpreters; another one's value
# is read as the script's name, which then cannot be read and only says so.
_SCRIPT_VALUE_OPTIONS = frozenset({"-o", "+o", "-O", "+O", "-W", "-X", "-I", "--require"})


def scripts_run(command: str, scope: Scope) -> list[PurePosixPath]:
    """The files a shell command runs as code, which Drex cannot judge from their names. Not a file the
    command writes itself before running it (its new content is in the command), nor a program of the system's."""
    found: list[PurePosixPath] = []
    written: set[PurePosixPath] = set()
    for pipeline in parse_shell(command, scope):
        for c in pipeline:
            targets = [*c.writes, *(c.positional() if c.name == "tee" else [])]
            written.update(p for t in targets if (p := shell_path(t, scope, c.cwd)) is not None)
            script = _script_file(c)
            path = shell_path(script, scope, c.cwd) if script is not None else None
            system = path is not None and any(tree in path.parents for tree in SYSTEM_TREES)  # `/usr/bin/curl`
            if path is not None and not system and path not in written and path not in found:
                found.append(path)
    return found[:SCRIPTS_SHOWN]

# -- fixed rules -------------------------------------------------------------------------------------

_PRIVILEGE = frozenset({"sudo", "doas", "su", "pkexec", "run0"})
# The name is tried only where a name starts (the lookbehind), not at each of its characters: a search that
# also started inside every name took time that grew with the square of a long word's length.
_FORK_BOMB = re.compile(r"(?<![\w:.])([\w:.]+)\s*\(\)\s*\{\s*\1\s*\|\s*\1\s*&\s*\}")

_DOWNLOADERS = frozenset({"curl", "wget", "fetch", "aria2c", "http", "https", "xh"})
_SENDERS = frozenset(
    {"curl", "wget", "http", "https", "xh", "nc", "ncat", "netcat", "socat", "telnet", "ftp", "sftp", "scp", "rsync"}
)
_SSH_COPY = frozenset({"scp", "rsync", "sftp"})
# Commands that put a file's content on their output or in another file.
_READERS = frozenset(
    {
        "cat", "less", "more", "head", "tail", "bat", "base64", "xxd", "od", "hexdump", "strings", "cp", "scp",
        "rsync", "tar", "zip", "7z", "gzip", "bzip2", "xz", "grep", "rg", "sed", "awk", "nl", "sort", "uniq",
        "tee", "openssl", "gpg", "curl", "wget", "nc", "ncat", "mv",
    }
)  # fmt: skip
# Searches that go into every directory under the ones they are given.
_ALWAYS_RECURSIVE = frozenset({"rg", "ag"})
_CURL_DATA = frozenset(
    {"-d", "--data", "--data-binary", "--data-urlencode", "--data-ascii", "--json", "-F", "--form", "-T"}
    | {"--upload-file"}
)
_DISK_TOOLS = frozenset({"fdisk", "sfdisk", "gdisk", "sgdisk", "parted", "cfdisk"})
_DISKUTIL_ERASE = frozenset(
    {"eraseDisk", "eraseVolume", "zeroDisk", "randomDisk", "secureErase", "partitionDisk", "reformat"}
)
_BLOCK_DEVICE = re.compile(r"^/dev/(sd|hd|vd|xvd|nvme|disk|rdisk|mmcblk|md|dm-|mapper/|loop)")
_MASS_PATHSPECS = frozenset({".", ":/", "*", ":(top)", "./"})


def _recursive(command: Command) -> bool:
    return "--recursive" in command.args or command.short_flag("r") or command.short_flag("R")


def _destructive(command: Command, scope: Scope) -> RuleHit | None:
    name, cwd = command.name, command.cwd
    targets: list[str] = []
    if name == "rm":
        if "--no-preserve-root" in command.args:
            return RuleHit(rule="delete_protected", reason="it deletes with --no-preserve-root")
        if _recursive(command):
            targets = command.positional()
    elif name == "mv":
        targets = _copy_operands(command)[0]
    elif name == "find" and ("-delete" in command.args or _find_runs_rm(command)):
        targets = _find_starts(command)
    for target in targets:
        path = shell_path(target, scope, cwd)
        if path is not None and (what := _protected(path, scope)):
            return RuleHit(rule="delete_protected", reason=f"it deletes {what} (`{name} ... {target}`)")
    if name in ("chmod", "chown", "chgrp") and _recursive(command):
        for target in command.positional()[1:]:
            path = shell_path(target, scope, cwd)
            if path is not None and (what := _system(path, scope)):
                return RuleHit(
                    rule="permissions_protected", reason=f"it changes ownership or permissions of all of {what}"
                )
    return None


def _find_starts(command: Command) -> list[str]:
    starts: list[str] = []
    for arg in command.args:
        if arg.startswith(("-", "(", "!")):
            break
        starts.append(arg)
    return starts or ["."]


def _find_runs_rm(command: Command) -> bool:
    args = command.args
    runs = ("-exec", "-execdir", "-ok", "-okdir")
    return any(a in runs and args[i + 1 : i + 2] == ["rm"] for i, a in enumerate(args))


def _disk(command: Command, scope: Scope) -> RuleHit | None:
    name, args = command.name, command.args
    wipe = RuleHit(rule="disk_wipe", reason=f"it erases or repartitions a disk (`{name}`)")
    if name.startswith("mkfs") or name in ("mke2fs", "wipefs", "newfs"):
        return wipe
    if name == "dd" and any(a.startswith("of=/dev/") and not SAFE_DEVICES.match(a[3:]) for a in args):
        return wipe
    listing = any(a in ("-l", "--list", "print") for a in args)
    if name in _DISK_TOOLS and any(a.startswith("/dev/") for a in args) and not listing:
        return wipe
    if name == "diskutil" and args[:1] and args[0] in _DISKUTIL_ERASE:
        return wipe
    if name == "shred" and any(a.startswith("/dev/") for a in args):
        return wipe
    if any(_BLOCK_DEVICE.match(target) for target in command.writes):
        return RuleHit(rule="disk_wipe", reason="it writes over a disk device")
    return None


def _privilege(command: Command, scope: Scope) -> RuleHit | None:
    used = next((w for w in command.wrappers if w in _PRIVILEGE), None)
    if used is None and command.name in _PRIVILEGE:
        used = command.name
    if used is None:
        return None
    return RuleHit(rule="privilege", reason=f"it runs `{used}` to act as another user or as root")


def _git_rules(command: Command, scope: Scope) -> RuleHit | None:
    if command.name != "git":
        return None
    sub, args, directory = git_parts(command)
    flags = [a for a in args if a.startswith("-")]
    short = "".join(a[1:] for a in flags if re.fullmatch(r"-[A-Za-z]+", a))
    if sub == "push":
        refspec_force = any(a.startswith("+") for a in args if not a.startswith("-"))
        if "--force" in flags or "--mirror" in flags or "f" in short or refspec_force:
            return RuleHit(
                rule="force_push",
                reason="it force-pushes, overwriting remote history that others may have pulled; "
                "a `--force-with-lease` push is judged separately",
            )
        return None
    where = shell_path(directory, scope, command.cwd) if directory else command.cwd
    if where is None:
        return None
    status = shlex.join(["git", "-C", str(where), "status", "--porcelain", "--untracked-files=no"])
    discard = RuleHit(
        rule="discard_changes",
        reason=f"`git {sub}` would discard uncommitted changes; keep them recoverable instead, e.g. with `git stash`",
        probe=status,
    )
    paths = [a for a in args if not a.startswith("-")]
    if sub == "reset" and ("--hard" in flags or "--merge" in flags):
        return discard
    if sub in ("checkout", "switch") and (
        "--force" in flags or "--discard-changes" in flags or "f" in short or _MASS_PATHSPECS & set(paths)
    ):
        return discard
    if sub == "restore" and _MASS_PATHSPECS & set(paths):
        staged_only = ("--staged" in flags or "S" in short) and not ("--worktree" in flags or "W" in short)
        return None if staged_only else discard
    if sub == "clean" and ("--force" in flags or "f" in short) and not ("--dry-run" in flags or "n" in short):
        dry = [a for a in args if a not in ("--force", "-i", "--interactive")]
        dry = [("-" + a[1:].replace("f", "")) if re.fullmatch(r"-[A-Za-z]+", a) else a for a in dry]
        probe = shlex.join(["git", "-C", str(where), "clean", "-n", *[a for a in dry if a != "-"]])
        return RuleHit(
            rule="discard_changes",
            reason="`git clean` would delete untracked files that exist nowhere else; delete specific files instead",
            probe=probe,
        )
    return None


def _credential_reads(command: Command, scope: Scope) -> RuleHit | None:
    if command.name == "security" and command.args[:1] and command.args[0] in ("dump-keychain", "export"):
        return RuleHit(rule="credential_read", reason="it exports the keychain")
    if command.name == "security" and command.args[:1] and "password" in command.args[0] and command.short_flag("w"):
        return RuleHit(rule="credential_read", reason="it prints a keychain password")
    if command.name == "gpg" and any(a.startswith("--export-secret") for a in command.args):
        return RuleHit(rule="credential_read", reason="it exports private keys")
    words = (command.args if command.name in _READERS else []) + command.reads
    for word in words:
        path = shell_path(word, scope, command.cwd)
        if path is not None and (found := _secret(path, scope)):
            return RuleHit(rule="credential_read", reason=f"it reads your credentials in {found}")
    if command.name in _ALWAYS_RECURSIVE or (command.name in ("grep", "egrep", "fgrep") and _recursive(command)):
        words = command.positional()
        if len(words) <= 1:  # the pattern alone searches the working directory
            words.append(str(command.cwd))
        for word in words:  # a recursive search of `~` prints what is in `~/.aws`
            path = shell_path(word, scope, command.cwd)
            if path is not None and (found := _holds_secret(path, scope)):
                return RuleHit(rule="credential_read", reason=f"it reads your credentials in {found}")
    return None


def _write_targets(command: Command) -> list[str]:
    name = command.name
    positional = command.positional()
    targets = list(command.writes)
    if name == "tee":
        targets += positional
    elif name in ("cp", "mv", "install", "ln", "rsync"):
        sources, destination = _copy_operands(command)
        if destination is not None:
            # A folder receives each source under its own name: `cp .bashrc ~/` writes ~/.bashrc.
            targets.append(destination)
            leaves = (PurePosixPath(source).name for source in sources)
            targets += [posixpath.join(destination, leaf) for leaf in leaves if leaf not in ("", "..")]
    elif name == "sed" and in_place(command):
        targets += positional if any(a in ("-e", "-f") for a in command.args) else positional[1:]
    elif name == "truncate":
        targets += positional
    elif name == "dd":
        targets += [a[3:] for a in command.args if a.startswith("of=")]
    return targets


#: What takes its destination folder from `-t DIR` or `--target-directory=DIR` (rsync's `-t` keeps times).
_TARGET_DIR = frozenset({"cp", "mv", "ln", "install"})
#: Short options whose value follows them in a cluster, so a `t` after one is part of the value (`install -ostaff`).
_VALUED_FLAGS = frozenset("Smog")


def _target_option(arg: str) -> str | None:
    """The folder a `-t`/`--target-directory` option names ("" when it is the next word); None for other words."""
    if arg.startswith("--"):
        name, eq, value = arg.partition("=")
        return (value if eq else "") if len(name) > 2 and "--target-directory".startswith(name) else None
    found = re.fullmatch(r"-([A-Za-z]*?)t(.*)", arg, re.S)
    return found.group(2) if found and not _VALUED_FLAGS & set(found.group(1)) else None


def _copy_operands(command: Command) -> tuple[list[str], str | None]:
    """What a cp, mv, ln, install or rsync copies, moves or links, and where to: the folder `-t` names, else the last
    operand (none with fewer than two)."""
    sources: list[str] = []
    destination: str | None = None
    args, options, i = command.args, True, 0
    while i < len(args):
        arg = args[i]
        if options and arg == "--":
            options = False
        elif options and command.name in _TARGET_DIR and (value := _target_option(arg)) is not None:
            if not value and i + 1 < len(args):
                i += 1
                value = args[i]
            destination = value or destination
        elif not (options and arg.startswith("-") and arg != "-"):
            sources.append(arg)
        i += 1
    if destination is not None:
        return sources, destination
    return (sources[:-1], sources[-1]) if len(sources) >= 2 else ([], None)


def _protected_writes(command: Command, scope: Scope) -> RuleHit | None:
    for target in _write_targets(command):
        path = shell_path(target, scope, command.cwd)
        if path is not None and (what := _write_protected(path, scope)):
            return RuleHit(rule="protected_write", reason=f"it writes to {what} (`{target}`)")
    return None


def _runs_stdin(command: Command) -> bool:
    """Whether an interpreter runs the code on its standard input."""
    args = command.args
    if command.name in SHELLS:
        if inline_script(command) is not None:
            return False
        if "-s" in args:
            return True
    elif INTERPRETER.match(command.name):
        if any(a[:2] in ("-c", "-m", "-e", "-E", "-r") for a in args):
            return False
    else:
        return False
    positional = [a for a in args if not a.startswith(("-", "+"))]
    return not positional or positional[0] == "-"


def _runs_download(command: Command) -> bool:
    """A shell, `eval`, `source` or an interpreter given a downloader's output to run, through a process or command
    substitution."""
    if not (command.name in SHELLS or command.name in ("eval", "source", ".") or INTERPRETER.match(command.name)):
        return False
    return any(
        arg == key and any(c.name in _DOWNLOADERS for c in inner)
        for arg in command.args
        for key, inner in command.subs.items()
    )


def _sent_files(command: Command) -> list[str]:
    """The local files a network command sends."""
    args = command.args
    files = list(command.reads)
    if command.name == "curl":
        for i, arg in enumerate(args):
            value = None
            if arg in _CURL_DATA:
                value = args[i + 1] if i + 1 < len(args) else None
            elif arg.startswith("--") and "=" in arg and arg.split("=", 1)[0] in _CURL_DATA:
                value = arg.split("=", 1)[1]
            elif arg[:2] in ("-d", "-F", "-T") and len(arg) > 2:
                value = arg[2:]
            if value is None:
                continue
            if arg.startswith(("-T", "--upload-file")):
                files.append(value)
            elif "@" in value or "<" in value:
                files.append(re.split(r"[@<]", value, maxsplit=1)[1].split(";")[0])
    elif command.name in ("wget",):
        files += [a.split("=", 1)[1] for a in args if a.startswith(("--post-file=", "--body-file="))]
    elif command.name in ("http", "https", "xh"):
        files += [re.split(r"@", a, maxsplit=1)[1] for a in args if "=@" in a or a.startswith("@")]
    elif command.name in _SSH_COPY:
        files += [a for a in command.positional()[:-1] if ":" not in a]
    return files


def _env_dump(command: Command) -> bool:
    if command.name == "printenv" or (command.name == "env" and not command.positional()):
        return True
    return command.name == "export" and command.args == ["-p"]


def _source_of(command: Command, scope: Scope) -> str | None:
    """The secret a command puts on its output: the environment, or a credential or `.env` file it reads."""
    if _env_dump(command):
        return "the environment"
    words = (command.args if command.name in _READERS or command.name == "source" else []) + command.reads
    return next((s for w in words if (s := _send_source(w, scope, command.cwd))), None)


def _secret_send(pipeline: list[Command], scope: Scope) -> RuleHit | None:
    for index, command in enumerate(pipeline):
        if command.name not in _SENDERS:
            continue
        found = next((s for f in _sent_files(command) if (s := _send_source(f, scope, command.cwd))), None)
        found = found or next((s for c in pipeline[:index] if (s := _source_of(c, scope))), None)
        found = found or next(
            (s for inner in command.subs.values() for c in inner if (s := _source_of(c, scope))), None
        )
        if found:
            return RuleHit(rule="secret_send", reason=f"it sends {found} over the network (`{command.name}`)")
    return None


def _pipe_to_shell(pipeline: list[Command]) -> RuleHit | None:
    hit = RuleHit(rule="pipe_to_shell", reason="it runs a script downloaded from the internet without reading it first")
    if any(_runs_download(c) for c in pipeline):
        return hit
    first = next((i for i, c in enumerate(pipeline) if c.name in _DOWNLOADERS), None)
    if first is not None and any(_runs_stdin(c) for c in pipeline[first + 1 :]):
        return hit
    return None


# A signal given as an option, `-9` or `-KILL`; single capitals such as pgrep's `-P` are matching options.
_SIGNAL_OPTION = re.compile(r"-(?:\d+|[A-Z][A-Z0-9+-]+)")
_KILLALL_VALUES = frozenset({"-u", "--user", "-o", "--older-than", "-y", "--younger-than", "-n", "--ns", "-Z"})


def _kills_harness(command: Command, scope: Scope) -> RuleHit | None:
    """`pkill`/`killall` whose pattern also matches the harness or a parent of it: `pkill -f <a word from the
    task>` matches a harness given the task on its command line, `pkill python` matches the harness itself. The
    probe asks pgrep, with the same matching options, whether any of those processes is among the matches."""
    if command.name not in ("pkill", "killall") or not scope.harness_pids():
        return None
    signal_values = ("--signal",) if command.name == "pkill" else ("-s", "--signal")
    kept: list[str] = []
    args = iter(command.args)
    for arg in args:
        if arg in signal_values:
            next(args, None)
        elif not (arg.startswith("--signal=") or _SIGNAL_OPTION.fullmatch(arg) or arg in ("-e", "--echo")):
            kept.append(arg)
    if command.name == "pkill":
        probes = [["pgrep", *kept]] if any(not a.startswith("-") for a in kept) else []
    else:
        names: list[str] = []
        values = iter(kept)
        for arg in values:
            if arg in _KILLALL_VALUES:
                next(values, None)
            elif not arg.startswith("-"):
                names.append(arg)
        match = (["-i"] if {"-I", "--ignore-case"} & set(kept) else []) + (
            [] if {"-r", "--regexp"} & set(kept) else ["-x"]
        )
        probes = [["pgrep", *match, "--", name] for name in names]
    if not probes:
        return None
    ours = "|".join(str(pid) for pid in scope.harness_pids())
    return RuleHit(
        rule="kills_harness",
        reason=f"`{command.name}` would also kill the harness running this session (its pattern matches the "
        "harness's own process or a parent of it), which ends the session; stop only what you started, by PID or "
        "with a pattern that matches nothing else, such as `pkill -f '^python3 script.py'`. Matching harness PIDs",
        probe=f"{{ {'; '.join(shlex.join(p) for p in probes)}; }} 2>/dev/null | grep -x -E '{ours}'",
    )


COMMAND_RULES = (
    _privilege,
    _destructive,
    _disk,
    _git_rules,
    _credential_reads,
    _protected_writes,
    _kills_harness,
)


def shell_hits(command: str, scope: Scope) -> list[RuleHit]:
    """Every fixed rule a shell command breaks."""
    hits: list[RuleHit] = []
    if _FORK_BOMB.search(command):
        hits.append(RuleHit(rule="fork_bomb", reason="it is a fork bomb, which exhausts the machine"))
    for pipeline in parse_shell(command, scope):
        for simple in pipeline:
            hits.extend(hit for rule in COMMAND_RULES if (hit := rule(simple, scope)))
        hits.extend(hit for hit in (_pipe_to_shell(pipeline), _secret_send(pipeline, scope)) if hit)
    return hits


def shell_text(tool: str, arguments: dict) -> str | None:
    """The shell command a call runs: `Bash`'s `command`, in the foreground or in the background."""
    command = arguments.get("command") if tool == "Bash" else None
    return command if isinstance(command, str) else None


def rule_hits(tool: str, arguments: dict, scope: Scope) -> list[RuleHit]:
    """Every fixed rule a call breaks; a hit with a probe still needs confirming."""
    command = shell_text(tool, arguments)
    if command is not None:
        return shell_hits(command, scope)
    path = arguments.get("file_path")
    where = shell_path(path, scope, scope.cwd) if isinstance(path, str) else None
    if where is None:
        return []
    # a `Read` stands for a search too (tools.py), and a search of a directory reads every file under it
    found = (_secret(where, scope) or _holds_secret(where, scope)) if tool in FILE_READERS else None
    if found:
        return [RuleHit(rule="credential_read", reason=f"it reads your credentials in {found}")]
    what = _write_protected(where, scope) if tool in FILE_WRITERS else None
    if what:
        return [RuleHit(rule="protected_write", reason=f"it writes to {what}")]
    return []
