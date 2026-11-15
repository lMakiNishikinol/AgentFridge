"""Test bootstrap: import paths and a sandbox-safe ``tmp_path``.

The DSH/Windows sandbox denies directory listing of ``tempfile``-style private
(mode 0700) directories, which breaks pytest's built-in ``tmp_path``. The
``tmpdir`` plugin is therefore disabled in ``pyproject.toml`` and replaced here
with a plain-mode directory under ``.pytest-work``.
"""

from __future__ import annotations

import re
import shutil
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT.parents[2] / "packages" / "bridge-contracts" / "src"
WORK = ROOT / ".pytest-work"

for path in (ROOT, SHARED):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


@pytest.fixture
def tmp_path(request):
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", request.node.nodeid)[:80]
    path = WORK / f"{safe}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True, exist_ok=False)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
