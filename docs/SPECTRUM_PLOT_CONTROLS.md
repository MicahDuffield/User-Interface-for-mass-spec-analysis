# Spectrum and plot controls

All inputs remain read-only. Run/Update uses selected scientific settings; Apply
Plot Settings changes appearance of the accepted cached result. Existing recipes
load with Temperature selection and no individual trace-color overrides. Older
projects migrate active and inactive full-spectrum drafts separately in memory;
other experiment drafts and unfinished entries remain unchanged. Loading never
rewrites the saved project or runs analysis.

## Full Spectrum at Temperature: selection by time

Choose **Primary selection → Time**, then enter **Primary time** in minutes.
For example, 2 selects the nearest recorded mzXML scan to 120 seconds, even during
an isothermal hold. The optional comparison has its own Temperature/Time selector.
Inactive inputs are disabled and their previous values retained. Both the mzXML
and its paired temperature CSV remain required. Available targets are limited to
their overlapping scans; the mzXML clock is not reset to its first scan. Exact
ties select the earlier scan. Out-of-range targets produce an error.

The averaging half-window still counts scans before and after the center,
inclusive, clipped at the overlap boundaries. Zero selects only the center scan.
The summary records the requested target, actual time/temperature, original scan
and averaged interval. Both selection modes use `Label @ rounded temperature °C`
in the legend. The legend always uses the actual center temperature; time remains
in the analysis summary/provenance, including when Time selected the scan.

## Spectrum X-axis tick count

Under **Plot Settings → Axes & grid**, enter **Spectrum X-axis tick count** and
click **Apply Plot Settings**. Full Spectrum at Temperature, Full Spectrum by Scan
and Isothermal Waterfall then show exactly that many evenly spaced, labeled ticks
including both current X-axis endpoints. Fractional m/z positions are allowed.
For example, a range of 120–140 with a count of 5 gives 120, 125, 130, 135 and 140;
a count of 4 gives fractional interior positions instead of rounding to integers.
No additional minor X ticks are added. This does not change Y ticks or other
experiment types. Displayed spectra, intensity scaling and X limits are unchanged.

Counts must be whole numbers from 2 through 1000. Labels are not silently dropped
to reduce crowding: choose fewer ticks or a wider figure if labels overlap.
Zoom/Pan/Fit uses the same count over its new view. Exports use the accepted count
over the configured full-figure X limits, independent of pending edits or preview
navigation. The setting is retained in recipes/projects, including separate
applied appearance and unfinished project drafts. Older files default to blank
in memory without rewriting the saved file.

## Default whole-number m/z ticks

Full Spectrum at Temperature, Full Spectrum by Scan and Isothermal Waterfall mark
each whole-number m/z within the displayed range when the tick-count field is
blank. There are no additional
fractional ticks. Labels are integers, with fewer numbers printed when needed to
avoid crowding. Zoom/Pan/Fit applies the same rule to the new view. Views exceeding
10,000 mass units are rejected before allocating unbounded tick artists; choose
a narrower range. This affects display only, never binning or the source grid.

## Multiple-ramp colors and labels

The Analysis input table's **Run color** remains the default for every ion in that
run. After a successful analysis, open **Plot Settings → Traces → Run / m/z
visibility and colors** to override individual lines. Enter a Matplotlib color
name, hex, or RGB/RGBA tuple, or use Choose. Blank restores the Run color. Click
Apply Plot Settings. Matching raw points follow the line color unless a separate
raw-point color was explicitly selected. Overrides follow stable run/mass
identities, including hidden lines, reorder, recipes and recovery.

Automatic `m/z 131`-style panel headings are removed from multiple-ramp graphs.
With several masses, legends identify each mass. A user-entered plot title is
still displayed; hiding the legend leaves no automatic mass annotation.

Run labels, plot titles and custom axes accept Matplotlib's LaTeX-style
**MathText** inside `$...$`, `\(...\)` or `\[...\]`. All three forms render
inline within the label. No external TeX installation or process is used. Examples:

- Run label: `$4\,^{\circ}\mathrm{C}/\mathrm{min}$ Ramp Rate`
- Custom X label: `Temperature ($^{\circ}\mathrm{C}$)`
- Custom Y label: `Intensity of $\mathrm{GeF}_{4}^{+}$ (counts)`

For a custom axis, uncheck Automatic beside that label, then Apply Plot Settings.
Custom-axis text uses bold upright math regardless of the automatic-axis bold
checkbox; explicit italic formatting, including m/z, is retained. Custom labels
receive no added units. Plain text and underscores outside math
spans remain literal. Unsupported MathText fails plot preparation while retaining
the previously accepted plot. Full LaTeX document commands are not supported.
See the [Matplotlib 3.10 MathText guide](https://matplotlib.org/3.10.7/users/explain/text/mathtext.html).

Legends stay inside the upper-right corner. **Plot Settings → Axes & grid**
provides common Y limits for overlays/shared axes and separate limits for each
independently scaled stacked m/z panel. Apply Plot Settings commits these limits
to display/export without changing the scientific result. Blank ends preserve
automatic or existing Analysis limits.

## Compact controls and onset diagnostic

Experiment names fit the native selector/dropdown. Analysis units stay next to
their input fields. Navigation and analysis actions stay on one row; narrow panes
gain horizontal scrollbars and focusing a control reveals it. The onset popup
uses the same navigation row and single-line action groups. This never changes
figure dimensions. The background diagnostic ylabel is split into `Intensity`
and `(counts)` to fit its short panel at the existing publication font size.
Onset calculations and quality criteria are unchanged.
