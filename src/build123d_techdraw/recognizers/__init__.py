"""Feature recognition subpackage for automated CAD drawing generation."""

from build123d_techdraw.recognizers.features import (
    RecognizedBoltCircle,
    RecognizedHole,
    recognize_bolt_circles,
    recognize_holes,
)
from build123d_techdraw.recognizers.sheet_metal import (
    K_FACTOR_PRESETS,
    BendDirection,
    FlatPattern,
    PunchType,
    RecognizedBend,
    RecognizedFlange,
    RecognizedPunch,
    compute_bend_allowance,
    compute_bend_deduction,
    compute_outside_setback,
    detect_sheet_thickness,
    din6935_k_factor,
    recognize_flat_punches,
    resolve_k_factor,
    unfold_sheet_metal,
)
from build123d_techdraw.recognizers.turned import (
    RecognizedChamfer,
    RecognizedShaftSegment,
    RecognizedTurnedPart,
    RecognizedUndercut,
    recognize_turned_part,
)

__all__ = [
    "BendDirection",
    "FlatPattern",
    "K_FACTOR_PRESETS",
    "PunchType",
    "RecognizedBend",
    "RecognizedBoltCircle",
    "RecognizedChamfer",
    "RecognizedFlange",
    "RecognizedHole",
    "RecognizedPunch",
    "RecognizedShaftSegment",
    "RecognizedTurnedPart",
    "RecognizedUndercut",
    "compute_bend_allowance",
    "compute_bend_deduction",
    "compute_outside_setback",
    "detect_sheet_thickness",
    "din6935_k_factor",
    "recognize_bolt_circles",
    "recognize_flat_punches",
    "recognize_holes",
    "recognize_turned_part",
    "resolve_k_factor",
    "unfold_sheet_metal",
]
