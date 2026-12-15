# MZ GUI

Local mass spectrometry analysis with Python, Tkinter and Matplotlib.
**Experimental input files are always read-only.**

Version **0.50.0a1**. Supported setup: **64-bit Windows, Python 3.10.x and Conda**.
The application includes its own PyOpenMS-based mzXML reader; the original
msanalysis repository is not required. Analysis and isotope calculations run
locally after dependencies are installed.

## Install

Install 64-bit Miniconda or Anaconda, then download/extract or clone this repository.
Keep the application folder separate from experimental data. Open the repository
folder in **Anaconda PowerShell Prompt** (PowerShell 5.1 or newer).

Preview the setup without installing anything or writing files:

```powershell
.\setup_environment.ps1 -DryRun
```

Create a new environment and install the application:

```powershell
.\setup_environment.ps1
```

Internet access is needed for installation. The script creates `mz-gui` with
Python 3.10, Tk, NumPy, SciPy, Matplotlib 3.10.x, PyOpenMS 3.5.0, pandas and Pillow.
It installs the application and runs dependency/startup checks. The startup check
creates a session log and briefly initializes a hidden Tk window; it does not
load experimental data.

Setup refuses to replace an existing environment. To choose a new name:

```powershell
.\setup_environment.ps1 -Name mz-gui-new
```

Use that name in the launch command too. If Conda is not detected, open Anaconda
PowerShell Prompt or pass `-CondaPath` with the path to your `conda.exe`.
If PowerShell blocks the script, review it and run it with a policy that applies
only to this process:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup_environment.ps1
```

Setup does not update or delete existing environments, and does not run
automatically when you download the repository. Existing users with a compatible
Python 3.10 environment can continue using it. [environment.yml](environment.yml)
is a portable environment specification, not a fully pinned dependency lock.

## Start the GUI

From the repository folder:

```powershell
conda run -n mz-gui --no-capture-output python -B -I .\run_gui.py
```

In VS Code, open this folder, select the environment through **Python: Select
Interpreter**, and run `run_gui.py` using **Run Python File in Terminal**. You can
also use the command above in the integrated terminal. Start a fresh Python
process rather than importing the GUI into an existing notebook session.

## Choose an analysis

| Analysis | Inputs | Result |
| --- | --- | --- |
| Isothermal | One mzXML | Selected *m/z* intensities versus recorded time or acquisition-order scan number |
| Temperature Ramp | One mzXML and matching temperature CSV | Selected *m/z* intensities versus temperature, stacked or overlaid |
| Full Spectrum at Temperature | One mzXML and matching temperature CSV | A spectrum selected by temperature or time, with an optional comparison |
| Isothermal Waterfall | One or more mzXML references | Spectra with editable offsets, labels, colors and per-curve scan centers |
| Full Spectrum by Scan | One mzXML | Full spectra selected by zero-based scan center and averaging window |
| Multiple Temperature Ramps | Matched mzXML/CSV pairs | Stacked or overlaid run/ion traces with individual visibility and colors |
| Isothermal Integrated Intensity vs Temperature | Multiple isothermal mzXML files | Mass-band sums averaged over scan/time windows versus editable run temperatures |

Temperature inputs must be CSV files, including CSVs opened in Excel. The loader
accepts the supported 11-column LabView layout or that layout with `cold_cathode`
and `hot_cathode` appended. Native Excel workbooks are not imported.

1. Choose the experiment and select its required input files on **Analysis**.
   Hover over a parameter for its explanation, then click **Load Data / Run Analysis**.
2. Change analysis parameters and click **Update Analysis (cached)** to reuse the
   loaded data. Editing controls alone does not run analysis.
3. Change appearance on **Plot Settings**, then click **Apply Plot Settings**.
   Supported colors include Matplotlib names, hex values and RGB/RGBA tuples.
4. Use **Export Figure** to save the last successfully displayed result as a new
   PNG, JPEG, SVG or PDF. Pending parameter/style edits are not exported.

Isothermal and ramp analyses accept singles and ranges. Enter `85-87` for one
trace summing the inclusive continuous mass band, including fractional masses.
Single values retain the selected strict bin half-width. Smoothing and the
explicit intensity divisor apply to derived results; measured inputs are not
normalized or rewritten.

In a waterfall, **Reuse selected file** adds another curve reference without
copying the input. Set each curve's **Center scan (zero-based)** or leave it blank
to use the shared center. The averaging half-window remains shared.

## Plot controls and further analysis

**Fit window** scales the preview to the available space. Uncheck it for a
scrollable preview. Export uses the configured physical dimensions and DPI in
either mode. Preview navigation does not change export limits.

Legends remain inside the axes with no border or background. Use common Y limits
for overlays or independent limits for stacked panels. Custom labels support
Matplotlib MathText, such as `$\mathrm{GeF}_{3}^{+}$`; custom axis labels are bold.
The spectrum tick-count field gives an exact count of evenly spaced ticks. Leave
it blank for whole-number *m/z* ticks.

These user guides describe the available controls and interpretation:

- [Spectrum selection, ticks, trace colors and mathematical labels](docs/SPECTRUM_PLOT_CONTROLS.md)
- [Temperature onset determination](docs/ONSET_DETERMINATION.md): DSC-style tangent
  intersection, sustained baseline departure and time-based departure, with
  separate diagnostic graphs and editable background/search settings.
- [Isotopic abundance comparison](docs/ISOTOPE_COMPARISON.md): compare measured
  spectra with local theoretical isotope distributions. Theory is scaled to the
  measured reference; measured intensities are not normalized.

## Save and reopen work

**Figure Recipes** preserve analysis/plot settings and input references. Load a
recipe, edit it and use Save, or choose Save As for a new file. **Projects &
Recent** also preserves unfinished controls and accepted onset/isotope workspaces.
Save Project updates the current project only if it has not changed externally;
Save Project As creates a new project. Loading older compatible settings migrates
them in memory without rewriting the original file.

After loading a project, use **Open saved onset** or **Open saved isotope
comparison** to inspect stored diagnostics without recalculating. To recalculate,
explicitly load/run the matching experiment. Recovery preserves diagnostic
controls only; explicitly save a project to retain accepted diagnostic curves.

Source mzXML/CSV files remain external. Keep them available when reopening work;
missing references use the application's relocation prompts. Projects are not
bundles of all original experimental files.

## Files and troubleshooting

The application creates `logs/`, `config/` and `recovery/` when needed. Session log
locations are shown in the GUI and terminal. Save figures, recipes and projects
outside source-data folders. Export refuses source folders and their descendants;
use a separate output folder when prompted. Existing figure files are not
silently replaced.

If a timestamp error occurs, read the reported scan/row pair. Isothermal's
**Scan number** view can inspect scans in acquisition order; it does not repair
timestamps or reconstruct time. Onset rejections retain available diagnostics
and explain the failed criterion; a visible curve alone is not an accepted onset.

For startup or other errors, use the **Logs** tab and **Help / About**. Review any
log or diagnostic bundle before sharing it because it may contain local paths.

## Credits

GUI additions and adaptations: **Micah Duffield / CU Boulder**.
The mzXML reader and abundance-summation code have been adapted from code by
**James E. T. Smith / CU Boulder**. See the retained
[attribution and original MIT notice](src/app/THIRD_PARTY_NOTICES.txt).
