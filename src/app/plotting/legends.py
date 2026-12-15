"""Shared inside-upper-right legends, without changing scientific data limits."""

from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.artist import Artist
    from matplotlib.legend import Legend
    from app.models import PlotParameters


def upper_right_legend(axis: Axes, settings: PlotParameters, *,
                       handles: Sequence[Artist] | None = None, columns: int = 1) -> Legend:
    """Keep legends inside the upper-right corner; manual Y limits provide headroom."""
    options = {} if handles is None else {'handles': handles}
    return axis.legend(**options, loc='upper right', ncols=columns,
                       prop={'family': settings.font_family, 'size': settings.legend_size},
                       labelcolor=settings.text_color, frameon=False,
                       facecolor='none', edgecolor='none')
