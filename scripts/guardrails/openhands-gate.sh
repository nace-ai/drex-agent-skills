#!/bin/sh
# The Drex command gate for OpenHands: install it into ~/.openhands, check it, take it out, or sign it in to Drex.
#   sh openhands-gate.sh install | status | uninstall | login
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null || {
  echo "The Drex command gate needs python3 3.9 or later." >&2
  exit 1
}
case "${1:-status}" in
  install | status | uninstall) exec python3 "$here/openhands_install.py" "${1:-status}" ;;
  login) exec python3 "$here/login.py" wait ;;
  *) echo "usage: sh openhands-gate.sh install | status | uninstall | login" >&2; exit 2 ;;
esac
