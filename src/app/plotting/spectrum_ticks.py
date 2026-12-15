"""Dynamic whole-mass or exact-count spectrum ticks, with bounded display-only work."""

import math
from typing import TYPE_CHECKING

from .runtime import PlottingError
from app.models.plot_parameters import validate_spectrum_tick_count

if TYPE_CHECKING:
    from matplotlib.axes import Axes


def spectrum_mass_ticks(axis: 'Axes', count: int | None = None) -> None:
    """Install exact evenly spaced endpoint ticks, or preserve the integer default.

    The locator follows current view limits during zoom, pan, resize and export.
    Label every tick without silently thinning the requested count. Calculated
    spectra and X limits are never changed. Use inside plotting_context.
    """
    count = validate_spectrum_tick_count(count)
    if count is None:
        integer_mass_ticks(axis)
        return

    import numpy as np
    from matplotlib.ticker import Locator, NullLocator, ScalarFormatter

    class EndpointLocator(Locator):
        def __call__(self) -> np.ndarray:
            low, high = sorted(self.axis.get_view_interval())
            # Convex interpolation avoids overflowing high-low for extreme
            # finite limits. Explicit endpoints avoid endpoint rounding drift.
            fraction = np.linspace(0., 1., count)
            with np.errstate(over='ignore', invalid='ignore'):
                ticks = (1. - fraction) * low + fraction * high
            ticks[0], ticks[-1] = low, high
            if not np.all(np.isfinite(ticks)) or np.any(ticks[1:] <= ticks[:-1]):
                raise PlottingError('This spectrum range cannot represent distinct evenly spaced ticks. '
                                    'Widen the X range or reduce the tick count.')
            return ticks

    axis.xaxis.set_major_locator(EndpointLocator())
    axis.xaxis.set_major_formatter(ScalarFormatter(useOffset=False))
    axis.xaxis.set_minor_locator(NullLocator())


def integer_mass_ticks(axis: 'Axes') -> None:
    """Install dynamic whole-mass ticks for preview navigation and export alike.

    Every visible integer is marked; only printed numbers are thinned to fit.
    Reject extreme views before allocating unbounded tick artists.
    Call inside the application's guarded plotting context.
    """
    import numpy as np
    from matplotlib.ticker import Locator, FuncFormatter, NullLocator

    class WholeMassLocator(Locator):
        def __call__(self) -> np.ndarray:
            low, high = sorted(self.axis.get_view_interval())
            first, last = math.ceil(low), math.floor(high)
            if last - first > 10000:
                raise PlottingError('Narrow the spectrum view to at most 10,000 m/z for integer tick marks.')
            return np.arange(first, last + 1, dtype=float)

    def label(value: float, position: int) -> str:
        low, high = sorted(axis.get_xlim())
        digits = max(len(str(round(low))), len(str(round(high))))
        font = axis.xaxis.get_major_ticks(1)[0].label1.get_fontsize()
        required = max(24., (digits + 1) * font * axis.figure.dpi / 72 * .65)
        capacity = max(2, int(axis.bbox.width / required))
        step = max(1, math.ceil((high - low) / capacity))
        return str(round(value)) if round(value) % step == 0 else ''

    axis.xaxis.set_major_locator(WholeMassLocator())
    axis.xaxis.set_major_formatter(FuncFormatter(label))
    axis.xaxis.set_minor_locator(NullLocator())
