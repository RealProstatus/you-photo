"""Enable display-independent Qt tests on runners without a workstation."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
