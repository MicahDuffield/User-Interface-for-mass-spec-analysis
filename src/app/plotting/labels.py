"""Scientific display text, with Matplotlib math formatting and no data access."""

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from matplotlib.text import Text


def scientific_text(value: str) -> str:
    """Accept inline MathText delimiters and italicize m/z outside math spans.

    Dollar-delimited formulas and LaTeX's parenthesis/bracket delimiters share
    one rendering path for titles, axes and curve labels. Plain underscores in
    filenames stay literal; formulas must be explicitly delimited.
    """
    value = re.sub(r"\\\((.*?)\\\)|\\\[(.*?)\\\]", lambda m: '$' + (m[1] if m[1] is not None else m[2]) + '$', value, flags=re.DOTALL)
    parts = re.split(r"(?<!\\)\$", value)
    for index in range(0, len(parts), 2):
        parts[index] = re.sub(r"\b(?:m/z|mz)\b", lambda _: r"$\mathit{m/z}$", parts[index])
    return "$".join(parts)


def integrated_label(ion: str, target: float) -> str:
    """Format a user ion independently of the mass range used for integration."""
    if "$" not in ion and any(c in ion for c in "\\_^{}"):
        ion = "$" + ion + "$"
    return scientific_text(f"Integrated Intensity of {ion} (m/z {target:g}) [counts]")


def bold_custom_axis(label: 'Text') -> None:
    """Use bold text and the guarded bold math font set, including scripts/Greek.

    MathText normally ignores the outer text's weight. A per-label font set
    preserves user syntax and makes nested formulas bold without an external TeX
    process. Other labels and legends retain their own font settings.
    """
    label.set_fontweight('bold')
    label.set_math_fontfamily('custom')
    # Default math letters are italic even when the surrounding Text is bold.
    # An explicit bold upright group fixes chemical formulae; nested mathit
    # remains available for intentional italic symbols such as m/z.
    parts = re.split(r"(?<!\\)\$", label.get_text())
    for index in range(1, len(parts), 2):
        parts[index] = r'\mathbf{' + parts[index] + '}'
    label.set_text('$'.join(parts))
