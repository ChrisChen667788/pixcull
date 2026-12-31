"""Report exporters.

v2.40.2 — ``export_html`` was removed, not implemented.  It was a V0.3
stub that raised NotImplementedError, yet sat in ``__all__`` as public
API: anyone who found it got a guaranteed crash.  The HTML report it was
a placeholder for has existed for years as the review workspace
(``pixcull/report/templates/results.html``, served by ``pixcull serve``),
so the stub was advertising a gap that isn't one.
"""

from typing import TYPE_CHECKING

__all__ = ["export_csv"]

if TYPE_CHECKING:
    from pixcull.report.csv import export_csv


def __getattr__(name: str):
    # Importing the local HTTP server should not initialise pandas or Arrow.
    if name == "export_csv":
        from pixcull.report.csv import export_csv

        return export_csv
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
