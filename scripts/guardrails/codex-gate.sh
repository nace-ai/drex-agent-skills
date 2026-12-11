#!/bin/sh
# The Drex command gate for Codex: install it into $CODEX_HOME, check it, take it out, or sign it in to Drex.
#   sh codex-gate.sh install | status | uninstall | login
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null || {
  echo "The Drex command gate needs python3 3.9 or later." >&2
  exit 1
}
case "${1:-status}" in
  install | status | uninstall) exec python3 "$here/codex_install.py" "${1:-status}" ;;
  login) exec python3 "$here/login.py" wait ;;
  *) echo "usage: sh codex-gate.sh install | status | uninstall | login" >&2; exit 2 ;;
esac
