"""The gate's codex.py, run on one test-set row with its stored Drex answer (see _replay.py)."""
import sys

import _replay

_replay.install()
import codex  # noqa: E402

sys.exit(codex.main())
