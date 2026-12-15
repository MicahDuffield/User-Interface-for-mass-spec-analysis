# Isotopic Abundance Distribution Calculation

Available after a successful **Full Spectrum at Temperature**, **Full Spectrum by
Scan**, or **Isothermal Waterfall** analysis. This is a separate comparison window;
the main graph and all experimental files remain unchanged.

1. Open **Isotopic Abundance Distribution Calculation** from Analysis.
2. Choose the measured spectrum (primary, comparison, or a waterfall curve).
3. Set the displayed m/z range. Optional intensity limits override the shared Plot
   Settings limits for this graph. Blank intensity limits inherit those settings.
4. Enter an explicit ion formula, such as `GeF3`, and its charge (default `1`).
   Use element symbols/counts; expand groups/adducts explicitly. No hydrogen or
   other atoms are added automatically. Charge can be −10..−1 or +1..+10.
5. Set the theoretical label, Matplotlib color, opacity and bar width. Labels accept
   MathText, for example `$\mathrm{GeF_3^+}$`. Click **Add / Update**. Use **New formula**
   to add another; select a table row to edit it. Up to 16 formulas are supported.
6. Click **Calculate isotope comparison**. Formula edits require Add / Update
   first. The details tab records the actual reference and factor for every curve.
7. **Save graph** exports the accepted graph as PNG, JPEG, SVG or PDF. Pending
   edits are excluded. Existing files and source-data folders remain protected.

The tool reads the isotope table already installed with pyOpenMS. Calculations
need no internet connection or separate database download. Unsupported elements
or formulas produce a clear error. The exact database version and SHA-256 are
recorded with accepted results.

## How theory is scaled

**Measured intensities are not normalized.** They retain the divisor chosen in
the completed main analysis. Comparison/waterfall vertical offsets are excluded.

By default, the strongest predicted isotope peak is the reference. An optional
**Reference m/z** selects the nearest theoretical isotope within **Matching ±m/z**.
Within that tolerance around the theoretical centroid, the largest positive
measured height sets the theoretical reference height. Every other theoretical
bar is multiplied by the same factor, preserving predicted relative abundances.
Each formula has its own independent factor. Matching uses the cached full
spectrum; the reference may lie outside the selected display range.

For noisy or overlapping peaks, choose a clean reference and an appropriately
narrow tolerance. This is peak-height comparison, not a fit of mixture fractions.
It does not subtract a baseline, shift peaks, resample, or infer adducts. The
bundled natural/reference abundances may differ from isotope-enriched samples.

Isotopic combinations in the same nominal mass bin are represented by an
abundance-weighted mass centroid. Charge changes m/z spacing and includes the
electron-mass correction. This tool does not resolve isotope fine structure.
Extremely small floating-point tails can vanish; no deliberate tail cutoff is
used. Formula and array limits prevent excessive resource use and never silently
truncate measured data.

## Appearance and projects

The popup inherits the accepted **Plot Settings**, including fonts, physical
export dimensions, exact spectrum tick count and custom bold/MathText axis labels.
Legends remain inside the axes with no border or background. Change and apply
Plot Settings on the main window, then reopen the tool to use that appearance.

**Save Project** retains pending controls separately from the accepted comparison,
including the selected averaged spectrum, predicted curves and scaling metadata.
After loading the project, choose **Open saved isotope comparison** on Projects.
That action renders saved curves without loading experimental content or rerunning
the calculation. Normal project loading still performs its existing reference
validation/relocation. To recalculate, explicitly load/run the matching spectrum
on Analysis and reopen the tool. Existing version-1/version-2 projects still load.
Recovery keeps controls only; save the project explicitly to retain curves.

Input files are always read-only. No calculations or exports write inside an
experimental input file or source-data folder.
