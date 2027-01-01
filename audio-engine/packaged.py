"""Where the packaged engine starts. See apps/desktop/build/engine.mjs."""

import os
import sys
import tempfile

os.environ.setdefault("NUMBA_CACHE_DIR", os.path.join(tempfile.gettempdir(), "aimix-engine-cache"))

from aimix_engine.cli import main  # noqa: E402  (numba reads the setting above when it loads)

sys.exit(main())
