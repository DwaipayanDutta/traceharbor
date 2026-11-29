"""TraceHarbor - local-first observability and replay workbench for AI agents.

Importing ``tracenest`` only loads the lightweight, standard-library SDK.
The server and CLI dependencies are imported lazily by their own modules.
"""

from tracenest._version import __version__
from tracenest.sdk import (
    diagnostics,
    flush,
    get_current_span,
    init,
    observe,
    shutdown,
    start_span,
    trace,
)

__all__ = [
    "__version__",
    "diagnostics",
    "flush",
    "get_current_span",
    "init",
    "observe",
    "shutdown",
    "start_span",
    "trace",
]
