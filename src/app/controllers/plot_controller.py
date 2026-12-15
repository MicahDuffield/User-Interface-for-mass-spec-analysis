"""Prepare display-only figures from successful analysis reports, never source files."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
import warnings

from app.models import PlotParameters
from app.models.spectrum import SpectrumResult
from app.models.scan_spectrum import ScanSpectrumResult
from app.models.waterfall import WaterfallResult
from app.models.multi_ramp import MultiRampResult
from app.models.integrated_intensity import IntegratedIntensityResult
from app.plotting.abundance_plot import build_abundance_figure
from app.plotting.runtime import PlottingError, plotting_context
from .gui_workflow import RunReport

if TYPE_CHECKING:
    from matplotlib.figure import Figure


@dataclass(frozen=True, eq=False)
class PreparedPlot:
    """A fully drawn candidate figure, its precise analysis provenance, and a note."""

    report: RunReport | None  # Saved onset diagnostics carry their own provenance.
    figure: Figure
    note: str
    settings: PlotParameters


def preview_size(settings: PlotParameters) -> tuple[int, int]:
    """Return safe 100-pixel/inch preview dimensions, independent of export DPI.

    Limit each dimension to 2–30 inches before allocating an Agg/Tk buffer. This
    is a GUI preview resource limit, not a change to scientific data or export.
    """
    if not isinstance(settings, PlotParameters):
        raise PlottingError("Validated plot settings are required.")
    if any(not 2 <= value <= 30 for value in (settings.figure_width, settings.figure_height)):
        raise PlottingError("For the desktop preview, figure width and height must each be between 2 and 30 inches.")
    return round(settings.figure_width * 100), round(settings.figure_height * 100)


def prepare_plot(report: RunReport, *, width_pixels: int, height_pixels: int,
                 settings: PlotParameters | None = None) -> PreparedPlot:
    """Build and dry-render a candidate before replacing the previous GUI display.

    Rendering failure leaves the caller's current plot/report unchanged. This
    function performs no scientific recalculation, source reads, or file output.
    """
    if not isinstance(report, RunReport) or report.completed.state.current_result is None:
        raise PlottingError("A successful analysis report is required before plotting.")
    result = report.completed.state.current_result
    parameters = report.completed.parameters
    if report.request.parameters != parameters or report.request.experiment_id != report.completed.experiment_id:
        raise PlottingError("The requested plot provenance does not match the successful run.")
    style = PlotParameters() if settings is None else settings
    if not isinstance(style, PlotParameters):
        raise PlottingError("Validated plot settings are required.")
    font_note = ""
    with plotting_context():
        from matplotlib import font_manager
        from matplotlib.backends.backend_agg import FigureCanvasAgg

        try:
            font_manager.findfont(font_manager.FontProperties(family=[style.font_family]), fallback_to_default=False)
            render_style = style
        except ValueError:
            render_style = replace(style, font_family="DejaVu Sans")
            font_note = f" Font '{style.font_family}' is unavailable; preview uses DejaVu Sans."
        figure = build_abundance_figure(result, parameters, render_style,
                                        size_inches=(width_pixels / 100, height_pixels / 100))
        # Refuse a collapsed layout instead of publishing a clipped preview.
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("error", message="constrained_layout not applied.*", category=UserWarning)
                FigureCanvasAgg(figure).draw()
        except UserWarning as error:
            raise PlottingError("These labels/panels do not fit the figure. Increase width/height or reduce font sizes.") from error
    left, right = figure.axes[0].get_xlim()
    if result.x.max() < left or result.x.min() > right:
        note = ("Display limits do not overlap the data. Clear Minimum/Maximum X or enter a range "
                f"covering {result.x.min():.6g} to {result.x.max():.6g}, then Update Analysis.")
    else:
        if isinstance(result, IntegratedIntensityResult):
            note = ("Each point is an isothermal scan-window mean summed over the selected m/z band. "
                    "Review file temperatures and series settings in Analysis, then Update Analysis. "
                    "Raw-point, per-m/z color and stacked-axis controls do not apply to this single-panel plot.")
        elif isinstance(result, MultiRampResult):
            note = ("Paired runs use independent temperature coordinates. Choose stacked or overlay in Plot Settings. "
                    "Set run labels, default colors and limits in Analysis, then Update Analysis. "
                    "Plot Settings → Traces controls individual run/m/z colors and visibility.")
        elif isinstance(result, WaterfallResult):
            note = ("Waterfall scan averages on each file's own m/z grid. Offsets are display only. "
                    "Edit file order/labels/colors above and settings in Analysis, then Update Analysis. "
                    "Raw points, per-m/z colors and stacked-axis scaling do not apply.")
        elif isinstance(result, ScanSpectrumResult):
            note = ("Full spectra from zero-based scan centers, without binning or smoothing. "
                    "Edit scans, averaging, labels/colors, offset and limits in Analysis, then Update Analysis. "
                    "Raw-point and per-m/z style controls apply to abundance traces only.")
        elif isinstance(result, SpectrumResult):
            note = ("Full-spectrum scan averages, without binning or smoothing. Temperature/time selection, curve labels/colors, "
                    "offset and limits are set in Analysis, then Update Analysis. Raw-point and per-m/z style controls apply to abundance traces only.")
        elif not style.show_raw_data:
            note = "Smoothed abundance lines; raw points hidden. Scroll to see all panels."
        elif style.raw_match_trace_color:
            note = "Faint points (at default opacity): raw abundance. Matching lines: smoothed abundance. Scroll to see all panels."
        else:
            note = "Raw points use a separate color; m/z-colored lines show smoothed abundance. Scroll to see all panels."
    if result.x_variable == 'scan_number':
        note += " X is one-based acquisition scan number; elapsed time is not reconstructed."
    return PreparedPlot(report, figure, note + font_note, style)
