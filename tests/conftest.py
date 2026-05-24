"""Pytest bootstrap for the bundled Windows runtime.

The source tree ships runtime dependencies under ``pdf2zh/build/site-packages``.
Adding that directory here keeps local test runs consistent with the packaged
app without requiring every developer command to set PYTHONPATH by hand.
"""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNTIME_SITE_PACKAGES = ROOT / "pdf2zh" / "build" / "site-packages"

if RUNTIME_SITE_PACKAGES.exists():
    sys.path.append(str(RUNTIME_SITE_PACKAGES))
