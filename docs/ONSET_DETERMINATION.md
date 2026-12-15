# Temperature onset determination

The separate onset window uses the immutable successful report displayed when
it opens. The GUI button appears for Temperature Ramp and Multiple Temperature
Ramps. The underlying calculator also supports the ramp behind Full Spectrum at
Temperature. No experimental input is opened, statted or modified by onset
calculations. Save graph creates a new figure through the output policy; explicit
project Save can also preserve the accepted derived diagnostic workspace.

## Manual DSC tangent interval

Choose **DSC-style tangent intersection → Tangent selection → Manual**. Automatic
selection remains the default. Enter **Tangent minimum/maximum (°C)** within the
temperature search. All raw measurements between these bounds are fitted,
inclusively; at least five measured points are required. The observed first/last
temperature and point count are reported, so a bound between scans is not treated
as a new measurement. The automatic Tangent points setting is inactive in Manual.

Manual selection replaces the automatic strongest-derivative interval choice.
It does not bypass contiguous, strictly increasing temperature requirements or
change background estimation. The line still fits raw intensities, with R² ≥ 0.8,
a positive slope difference from baseline, fitted height above baseline greater
than 3σ at the middle measured point, and an intersection inside the search and
no later than that center. For an even point count, the upper middle point is the
center. Rejected fits keep their line/residuals when calculable but do not report
the rejected intersection as an accepted onset. A manual interval may still fail.

The lower diagnostic panel shows **raw intensity minus the fitted line**. Residual
SD uses N−2 degrees of freedom. It remains linear when intensity is displayed on a
log scale; the optional derivative appears beside it. In this manual view the raw
background subplot is replaced by residuals; background settings and statistics
remain in Result summary and Accepted analysis details. The smoothing curve is
for inspection, and manual fitting never uses smoothed intensities as raw data.

Optionally enable **Compare nearby tangent intervals** and enter a positive
**Comparison shift (°C)**, initially 1. Exactly two equal-width intervals are
evaluated, shifting both bounds earlier and later by that distance. They share
the same background, search and quality criteria. Out-of-search or unsupported
intervals remain rejected comparisons. The central selected result is unchanged,
even if another range passes or has a higher R². Full details retain each range,
sample count, fit quality, residual SD and rejection reason. This is a sensitivity
comparison, not automatic optimization or a confidence interval.

Saved onset archives now use format 3, preserving raw residuals and comparison
summaries. Formats 1 and 2 remain readable, with new defaults supplied in memory.
Older application versions cannot read format 3. Existing files are never rewritten
merely by opening them. Reopening/exporting stored diagnostics does not read input
data or repeat the fit. Unfinished controls remain separate from accepted results.

## Time-based sustained baseline departure

Choose this third Method option for an early signal or a signal during an
isothermal hold. The original two methods below still use temperature coordinates
and retain their previous acceptance rules. A time-based **background** alone
does not change a temperature-based **onset** into this new method.

- Set a quiet background before the event. The default is recorded 0–5 min, but
  shorten it if a rise begins earlier. Raw mean and sample SD define the constant
  background; at least five observations are required. No independent blank or
  confidence level is assumed.
- Set **Search start/end (min)**, default 5–10. Start must be at or after the
  background end and both bounds must be within the recorded trace. A preceding
  observation brackets a crossing, but a crossing earlier than the requested
  search remains a rejection. Use an earlier search when the signal is already
  above threshold at its start. No clock offsets are subtracted.
- **Smoothing window (min)** is a full centered width, default 0.2 min, with
  polynomial order 2. Each local fit uses actual recorded times and clips at the
  available search edges. It needs at least order+1 distinct times and allows
  at most 1001 points. Short/long unsupported windows produce an explanation;
  they are never silently changed. Smoothing can shift the apparent crossing.
- **Noise multiplier k**, default 3, defines raw background mean + k times noise.
  Noise includes the existing numerical floor for ideal noiseless inputs.
  The first crossing must remain above threshold at three or more measured points
  for **Sustained duration (min)**, default 0.1. Duration starts at the first
  measured point above threshold, not at the interpolated crossing.
- **Maximum sample gap (min)**, default 0.1, is checked within the raw background
  and selected search, including its preceding bracket. Duplicate times or a
  larger interval stop the determination. Review this value against the acquisition
  cadence; increasing it does not prove behavior between observations. Curves
  break at such gaps in the diagnostic display.
- The result reports onset minutes and temperature interpolated only between
  the two adjacent crossing observations. It also records the confirmation time.
  Temperature jitter, holds and cooling do not invalidate a time crossing.
- **Hold tolerance (°C)**, default 0.1, classifies only the temperature sequence
  from the crossing bracket through confirmation. A total span within tolerance
  is isothermal/near-isothermal. Otherwise net heating/cooling with reversals no
  larger than tolerance is identified; larger reversals are mixed temperature.
  This describes the short confirmation interval, not the whole experiment, and
  has no effect on the threshold or accepted onset time.

The graph shows recorded-time raw/processed intensity, the background and search
windows, mean/threshold, temperature history and optional dI/dt (counts/min).
Log intensity remains display-only; temperature and derivatives remain linear.
Individual and combined ions use the existing strict mass bins and independent
runs. All settings, derived curves, time and temperature results persist in the
application project; saved-graph reopening does not read source files or rerun
the calculation. Older application versions cannot read the new archive format.

## Inspection after rejection

If a temperature fit stops before its curve exists, raw intensity versus recorded
time and temperature history remain available. When supported, an independent
time-coordinate curve uses the requested point count and polynomial order and
is explicitly marked **inspection only**. A time-method failure uses its time
window for this inspection. These curves do not feed the failed fitter, imply
an accepted onset, or replace its reason. Missing/repeated times, large sampling
gaps or unsupported smoothing retain raw observations with an explanation.
Historical saved results that lack these curves are not silently recalculated;
their available raw trace is shown. Recalculate explicitly from a live cached
analysis to create the new diagnostics. Rejections after a temperature curve has
already been calculated (for example low R²) keep that original diagnostic.

## Selection and preprocessing for the temperature methods

- Select one or more cached runs and 1–64 distinct positive *m/z* values
  or inclusive continuous ranges, such as `85-87`. These
  need not have been included in the main analysis. Individual mode evaluates
  each target independently. Combined mode sums the union of their mass bins;
  a mass point shared by overlapping bins is counted once. Runs are never pooled.
- Use the accepted report's strict mass-bin half-width (normally ±0.45) and
  temperature channel. The onset intensity divisor initially inherits the report
  value; enter a positive finite override and Calculate onset to apply it. Blank
  inherits the parent value. The override changes detached onset traces only and
  is recorded in accepted results, never applied to the main plot or caches.
  Full Spectrum at Temperature uses
  its canonical ±0.45 half-width for this further analysis. Spectrum averaging,
  display offsets, hidden curves and plot limits do not filter the onset signal.
- Align each cached mzXML and CSV using the existing time synchronization and
  temperature interpolation. Sum only selected mass columns in 256-scan chunks.
  This avoids copying the complete spectrum matrix. Dividing intensities changes
  detached traces, never cached spectra. No additional normalization is applied.
- **Time-based background** is the GUI default. Enter start/end in recorded
  experiment minutes, initially **0–5**; 0–3 selects the first three minutes.
  These are mzXML retention times divided by 60, preserving their original offset,
  not time since the first selected scan or an assumed scan rate. Endpoints are
  inclusive. The end must be within the aligned recorded data; at least five raw
  measurements are required. If the first recorded scan is later than the entered
  start, use the actual available samples and report their observed span/count.
  No earlier measurements are invented. Repeated or decreasing background
  temperatures are accepted because this selection depends on time.
- Time-background selection uses the constant mean of **unsmoothed selected-ion intensities** and
  their sample SD (n−1 degrees of freedom). The intensity divisor still applies
  consistently to the onset signal, background and noise. No line is fitted against the nearly
  constant background temperature and no time-drift extrapolation is introduced.
  Choose the end before the signal begins rising. A longer contaminated window
  can bias the background/noise; inspect the raw background panel.
- For the two temperature methods, set the onset-search minimum/maximum in **°C**
  for either background option. A time background searches only measurements after
  its end. One immediately
  preceding lower-temperature point may be retained to bracket an early crossing.
  At least five search measurements are required; intervals must be measured.
- **Temperature-based background** retains the previous behavior: baseline
  minimum < maximum ≤ search minimum < maximum, all in °C, with at least five
  baseline measurements. Constant or linear baseline fitting is available.
- Temperature derivatives require one contiguous, strictly increasing heating
  segment. In time mode, a leading exactly constant-temperature hold after the
  background may be excluded up to its last point, which anchors the heating
  fit. The number excluded is reported. As a conservative guard, three consecutive
  raw hold points above background + 3σ (DSC), or + kσ (departure), refuse a heating
  onset because a rise is already present during the hold. This is a heuristic.
  Repeated/decreasing points later in the heating segment, cooling and separate
  heating segments are still refused. Data is never sorted or averaged to hide them.
- Optional smoothing is a centered local polynomial fit at measured temperature
  coordinates, with edge windows clamped to available selected points. On a
  uniform grid it matches Savitzky–Golay interpolation-mode smoothing; on uneven
  grids it fits actual coordinates. Default: 9 points, order 2. Window lengths are
  odd, 3–1001; polynomial order 1–5 and less than the window. Smoothing can shift
  onset, especially with a large window; compare against raw data and smoothing off.

## Temperature-coordinate fitting and methods

Fit the baseline to **unsmoothed** baseline measurements. In temperature mode, linear fitting estimates
intercept and slope; constant mode uses the mean. Noise σ is the residual root
sum of squares divided by n−2 or n−1 degrees of freedom, then square-rooted.
A numerical floor of 100 × machine epsilon × maximum absolute selected signal
handles ideal noiseless signals; this is not an instrumental noise estimate.
Time mode uses a separate raw mean/SD from the selected time window. It does not
smooth the background or include its isothermal points in dI/dT or tangent fitting.

**DSC-style tangent intersection:** Calculate dI/dT on actual temperature
coordinates using the optional smoothed curve. Locate the strongest derivative
above the baseline slope that can accommodate the full local tangent window.
Fit a straight line to the **raw** points in that window (default 7). Intersect
this tangent with the extrapolated baseline to estimate onset. Require a positive
slope difference, a rising-edge height over baseline greater than 3σ, and local
R² ≥ 0.8. Reject an intersection outside the search interval or later than its
tangent center. Reject a boundary derivative more than 5% stronger than the
interior candidate, prompting a wider interval. These fixed quality guards are
heuristics, not validated confidence criteria. For multiple events, restrict the
search interval to the event of interest; the strongest rise is not always the
first event. Derivative maximum itself is not the onset.

**Sustained baseline departure:** Form baseline + kσ (default k=3) using raw
baseline noise. Search the processed signal for the first crossing that remains
above threshold at at least three consecutive measurements spanning the chosen
temperature distance (default 1 °C). Linearly interpolate between the last
below/equal and first above sample to report onset; show that bracket in the
result. Persistence is measured from the first above sample, not the interpolated
crossing. A signal already above threshold at the search start has an unknown
earlier onset and is reported as not determined. A brief spike is rejected.
Persistence is supported only at observed measurements; gaps do not prove
continuous above-threshold behavior. k is not a confidence level or a validated
detection limit. Correlated noise and smoothing affect threshold interpretation.

All three methods estimate **rising** signals. Flat/decreasing signals, insufficient
data, numerical failure, weak rises, poor fits and invalid temperature segments
return an explicit failure reason with available diagnostics. No confidence
interval, instrument-lag correction or universal chemical transition claim is
provided. Validate interval choices and parameters against known experiments.

## Graphs, saving and lifecycle

The popup shows a selectable result table, raw/processed signal, shaded temperature
search range (and baseline range in temperature mode), fitted baseline,
tangent/window or departure threshold, onset marker, optional derivative, and
accepted analysis details. Time mode adds a raw background-versus-time panel,
with the mean and ±one raw SD band; its time axis shows the requested window.
Reported details include requested/actual minutes, sample count and mean. The
noise used for decisions includes the stated numerical floor. Each saved graph
includes these settings and the success/failure explanation. Defaults inherit
the shared plot fonts, colors, ticks and spine widths; limits are chosen for the
diagnostic rather than inherited from the main figure. Extrapolated tangents do
not force the measured signal into a compressed Y range.

Select a table row to inspect its graph. The table uses one to three visible rows
and scrolls for longer batches. Run and result lists keep the graph area available;
horizontal scrollbars appear only for overflowing content. Result summary starts
with the onset/failure, then reports the run/ions, method, ranges, quality and
accepted divisor. Accepted analysis details retains extraction/background details.

Edit ranges/method/ions/divisor then Calculate onset to produce new results.
Refresh selected graph applies only the derivative and Intensity Y scale controls.
Linear is the default. Logarithmic affects the main intensity and raw-background
axes, including exports; the derivative remains linear. No log transformation is
used for fitting, noise, thresholds or onset decisions. Zero/negative measurements
and nonpositive fitted portions are hidden on detached display arrays, with counts
and an explanation. An entirely nonpositive signal shows an explicit empty-view
message; it is never shifted or replaced by artificial positive counts. Major log
ticks retain the requested font size; minor tick numbers are omitted to avoid
crowding the short background panel. A log view does not improve a rejected R² fit.

Pending controls never change the displayed result's provenance
or saved graph. The popup's cached snapshot remains usable after main-window
edits; reopen from Analysis after a new accepted run or changed plot style to
capture those changes. Closing the popup retains its controls and results in
memory. **Projects & Recent → Save Project** preserves the latest onset workspace
inside the application project: controls, runs/ions, accepted results and derived
curves, selected result, appearance and accepted derivative/log display. Pending edits
remain separate from the result that was actually calculated.

After loading a project, use **Open saved onset** to inspect/export that saved
snapshot without rereading inputs or recalculating. Calculate is disabled in this
snapshot window; its intensity divisor control is disabled. Display scale/derivative
can still be refreshed. To calculate again, explicitly load/run the matching experiment
on Analysis and reopen its onset window. Matching accepted settings and source
metadata restore onset work; a live window uses current applied plot appearance.
Original input files remain external and read-only. Normal project loading retains
its source-reference checks/relocation prompts. Figure Recipes omit onset work;
periodic recovery preserves controls only. Explicit project Save is needed for
diagnostic curves. Older workspaces default to linear display and recover their
accepted divisor when available, without rewriting the original file.

Save graph uses the existing filename dialog/collision suggestions and protected
output folder checks. It builds a fresh figure off-thread, encodes to bounded
memory, then exclusively creates the new PNG/JPEG/SVG/PDF. No native Matplotlib
save toolbar is enabled. Existing or partially created outputs are retained.
Onset exports do not replace the main plot's export/project association.

Both windows share one worker. Controls and plot redraws pause during work.
Cancellation preserves the previous accepted diagnostic. Close waits until the
worker/export chooser finishes; shutdown releases owned Tk bindings and timers.
The popup has its own local wheel router and coalesced layout; hover help uses a
text area without posting a competing tooltip over native controls.

## Reading an unsuccessful diagnostic

Raw signal can be displayed even when interval validation stops the calculation.
Unavailable derivative/background panels say they were not calculated; consult
the accepted analysis details for the reason. This is distinct from a loading
failure. A gap in a temperature-selected interval can result from fluctuations
across a range boundary during a hold, as well as repeated heating/cooling.
The message identifies the first gap by experiment minutes, or by a 1-based
recorded-point number when no clock is available. Adjust the selected interval
to cover continuous heating and exclude the hold. The application does not
silently sort temperatures, tolerate reversals, remove points or weaken fit guards.

Fit window scales the preview to its viewport; uncheck it for 100 pixels/inch.
Scrolling preserves figure dimensions, font settings and the current scale.
Neither preview mode changes export dimensions or scientific calculations.

## Method references

The DSC-style construction follows the distinction between extrapolated onset
and peak/inflection measurements described by
[TA Instruments, TN7](https://www.tainstruments.com/pdf/literature/TN7.pdf) and
[Archer et al., thermal decomposition study](https://doi.org/10.1186/2191-2521-2-2).
Its application here to mass-spectrometry ion signals is an operational adaptation,
not a calibrated DSC measurement. The uniform-grid smoothing comparison uses
[SciPy's Savitzky–Golay definition](https://docs.scipy.org/doc/scipy-1.15.2/reference/generated/scipy.signal.savgol_filter.html).
The sustained-departure rule is a configurable signal-processing heuristic.
