"""DIN 509 relief undercut standard database for turned shafts and bores.

Implements standard geometry tables and designation parsing for DIN 509 relief
undercuts (Forms E, F, G, and H) used on lathe-turned cylindrical shoulders.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DIN509Spec:
    """Standardized DIN 509 relief undercut specification.

    Attributes:
        designation: Full standard callout text (e.g. ``"DIN 509 - E 0.8 × 0.3"``).
        short_code: Form and nominal dimensions (e.g. ``"E 0.8 × 0.3"``).
        form: Undercut form letter (``"E"``, ``"F"``, ``"G"``, or ``"H"``).
        radius: Transition fillet radius ``r1`` in mm.
        depth: Radial undercut depth ``t1`` in mm.
        face_depth: Axial shoulder face undercut depth ``t2`` in mm (Forms F and H), or ``None``.
        width: Total axial undercut width ``f`` in mm.
        plunge_angle_deg: Cylindrical plunge angle in degrees (typically 15°).
        shoulder_angle_deg: Shoulder face relief angle in degrees (8° for Forms F/H), or ``None``.
        min_diameter: Lower bound of recommended nominal shaft diameter ``d1`` (mm).
        max_diameter: Upper bound of recommended nominal shaft diameter ``d1`` (mm), or ``None``.
    """

    designation: str
    short_code: str
    form: str
    radius: float
    depth: float
    face_depth: float | None
    width: float
    plunge_angle_deg: float
    shoulder_angle_deg: float | None
    min_diameter: float
    max_diameter: float | None


def _fmt(val: float) -> str:
    """Format a DIN 509 numeric parameter without redundant trailing zeros."""
    s = f"{val:.2f}".rstrip("0").rstrip(".")
    return s


def _make_spec(
    form: str,
    radius: float,
    depth: float,
    width: float,
    min_d: float,
    max_d: float | None,
    *,
    face_depth: float | None = None,
    plunge_angle_deg: float = 15.0,
    shoulder_angle_deg: float | None = None,
) -> DIN509Spec:
    short = f"{form} {_fmt(radius)} × {_fmt(depth)}"
    return DIN509Spec(
        designation=f"DIN 509 - {short}",
        short_code=short,
        form=form,
        radius=radius,
        depth=depth,
        face_depth=face_depth,
        width=width,
        plunge_angle_deg=plunge_angle_deg,
        shoulder_angle_deg=shoulder_angle_deg,
        min_diameter=min_d,
        max_diameter=max_d,
    )


# Standard DIN 509 relief undercut series (DIN 509:2006 / 2022)
_DIN_509_TABLE: tuple[DIN509Spec, ...] = (
    # Form E: relief on cylindrical surface only
    _make_spec("E", 0.2, 0.1, 1.0, 1.6, 3.0),
    _make_spec("E", 0.4, 0.2, 2.0, 3.0, 18.0),
    _make_spec("E", 0.6, 0.2, 2.0, 10.0, 18.0),
    _make_spec("E", 0.6, 0.3, 2.5, 18.0, 80.0),
    _make_spec("E", 0.8, 0.3, 2.5, 18.0, 80.0),
    _make_spec("E", 1.0, 0.2, 2.5, 18.0, 80.0),
    _make_spec("E", 1.0, 0.4, 4.0, 50.0, 80.0),
    _make_spec("E", 1.2, 0.2, 2.5, 18.0, 80.0),
    _make_spec("E", 1.2, 0.4, 4.0, 80.0, None),
    _make_spec("E", 1.6, 0.3, 4.0, 80.0, None),
    _make_spec("E", 2.5, 0.4, 5.0, 80.0, None),
    _make_spec("E", 4.0, 0.5, 7.0, 125.0, None),
    # Form F: relief on both cylindrical surface and adjacent shoulder face
    _make_spec("F", 0.2, 0.1, 1.0, 1.6, 3.0, face_depth=0.1, shoulder_angle_deg=8.0),
    _make_spec("F", 0.4, 0.2, 2.0, 3.0, 18.0, face_depth=0.1, shoulder_angle_deg=8.0),
    _make_spec("F", 0.6, 0.2, 2.0, 10.0, 18.0, face_depth=0.1, shoulder_angle_deg=8.0),
    _make_spec("F", 0.6, 0.3, 2.5, 18.0, 80.0, face_depth=0.2, shoulder_angle_deg=8.0),
    _make_spec("F", 0.8, 0.3, 2.5, 18.0, 80.0, face_depth=0.2, shoulder_angle_deg=8.0),
    _make_spec("F", 1.0, 0.2, 2.5, 18.0, 80.0, face_depth=0.1, shoulder_angle_deg=8.0),
    _make_spec("F", 1.0, 0.4, 4.0, 50.0, 80.0, face_depth=0.3, shoulder_angle_deg=8.0),
    _make_spec("F", 1.2, 0.2, 2.5, 18.0, 80.0, face_depth=0.1, shoulder_angle_deg=8.0),
    _make_spec("F", 1.2, 0.4, 4.0, 80.0, None, face_depth=0.3, shoulder_angle_deg=8.0),
    _make_spec("F", 1.6, 0.3, 4.0, 80.0, None, face_depth=0.2, shoulder_angle_deg=8.0),
    _make_spec("F", 2.5, 0.4, 5.0, 80.0, None, face_depth=0.3, shoulder_angle_deg=8.0),
    _make_spec("F", 4.0, 0.5, 7.0, 125.0, None, face_depth=0.3, shoulder_angle_deg=8.0),
    # Form G: narrow relief undercut for lightly loaded parts
    _make_spec("G", 0.4, 0.2, 1.1, 3.0, 18.0),
    _make_spec("G", 0.6, 0.2, 1.5, 18.0, 80.0),
    # Form H: larger transition radius for higher fatigue strength
    _make_spec("H", 0.8, 0.3, 2.5, 18.0, 80.0, face_depth=0.05, shoulder_angle_deg=8.0),
    _make_spec("H", 1.2, 0.3, 2.5, 80.0, None, face_depth=0.05, shoulder_angle_deg=8.0),
)

# Canonical first-choice recommendations per (form, diameter_upper_bound) per DIN 509 Table 1
_RECOMMENDED_BY_FORM: dict[str, tuple[tuple[float | None, tuple[float, float]], ...]] = {
    "E": (
        (3.0, (0.2, 0.1)),
        (18.0, (0.4, 0.2)),
        (80.0, (0.8, 0.3)),
        (None, (1.2, 0.4)),
    ),
    "F": (
        (3.0, (0.2, 0.1)),
        (18.0, (0.4, 0.2)),
        (80.0, (0.8, 0.3)),
        (None, (1.2, 0.4)),
    ),
    "G": (
        (18.0, (0.4, 0.2)),
        (None, (0.6, 0.2)),
    ),
    "H": (
        (80.0, (0.8, 0.3)),
        (None, (1.2, 0.3)),
    ),
}

_DIN509_LOOKUP: dict[tuple[str, float, float], DIN509Spec] = {
    (s.form, round(s.radius, 3), round(s.depth, 3)): s for s in _DIN_509_TABLE
}

_DIN509_RE = re.compile(
    r"^\s*(?:DIN\s*509\s*[-–]?\s*)?([EFGH])\s*(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*$",
    re.IGNORECASE,
)


def get_din509_spec(designation: str | DIN509Spec) -> DIN509Spec:
    """Look up a standard DIN 509 relief undercut specification.

    Accepts strings such as ``"E 0.8x0.3"``, ``"DIN 509 - F 1.2 × 0.4"``,
    ``"E0.4x0.2"``, or comma decimals (``"E 0,8 x 0,3"``).

    Raises:
        ValueError: If ``designation`` does not match a known DIN 509 entry.
    """
    if isinstance(designation, DIN509Spec):
        return designation

    match = _DIN509_RE.match(designation.strip())
    if not match:
        raise ValueError(
            f"Invalid DIN 509 undercut designation {designation!r}. "
            "Expected format like 'E 0.8x0.3' or 'DIN 509 - F 1.2 × 0.4'."
        )
    form = match.group(1).upper()
    radius = float(match.group(2).replace(",", "."))
    depth = float(match.group(3).replace(",", "."))
    key = (form, round(radius, 3), round(depth, 3))
    spec = _DIN509_LOOKUP.get(key)
    if spec is None:
        raise ValueError(
            f"Unknown DIN 509 undercut size {form} {_fmt(radius)} × {_fmt(depth)}. "
            "Use list_din509_undercuts() to inspect standard sizes."
        )
    return spec


def recommend_din509_undercut(diameter: float, form: str = "E") -> DIN509Spec:
    """Select the canonical DIN 509 relief undercut for a shaft diameter (mm) and form.

    Args:
        diameter: Nominal cylindrical diameter ``d1`` adjacent to the shoulder (mm).
        form: Undercut form letter: ``"E"`` (cylinder ground), ``"F"`` (cylinder and
            shoulder ground), ``"G"`` (narrow), or ``"H"`` (fatigue-resistant).

    Raises:
        ValueError: If ``diameter`` is non-positive or ``form`` is not E/F/G/H.
    """
    if diameter <= 0.0:
        raise ValueError(f"Shaft diameter must be positive, got {diameter}.")
    form_u = form.strip().upper()
    if form_u not in _RECOMMENDED_BY_FORM:
        raise ValueError(f"Unknown DIN 509 form {form!r}; expected 'E', 'F', 'G', or 'H'.")

    for upper, (r1, t1) in _RECOMMENDED_BY_FORM[form_u]:
        if upper is None or diameter <= upper:
            return _DIN509_LOOKUP[(form_u, round(r1, 3), round(t1, 3))]
    # Unreachable because final entry has upper=None, kept for type checkers
    return _DIN509_LOOKUP[(form_u, 0.8, 0.3)]


def list_din509_undercuts(form: str | None = None) -> list[DIN509Spec]:
    """Return all standard DIN 509 relief undercut entries, optionally filtered by form."""
    if form is None:
        return list(_DIN_509_TABLE)
    form_u = form.strip().upper()
    if form_u not in _RECOMMENDED_BY_FORM:
        raise ValueError(f"Unknown DIN 509 form {form!r}; expected 'E', 'F', 'G', or 'H'.")
    return [s for s in _DIN_509_TABLE if s.form == form_u]


def match_din509_undercut(
    depth: float,
    *,
    width: float | None = None,
    radius: float | None = None,
    shaft_diameter: float | None = None,
    form: str = "E",
    depth_tol: float = 0.08,
    width_tol: float = 0.6,
) -> DIN509Spec | None:
    """Find the closest standard DIN 509 undercut matching measured 3D groove geometry.

    Returns ``None`` if no standard size lies within tolerance of ``depth`` (and ``width``
    when provided).
    """
    candidates = list_din509_undercuts(form)
    preferred_spec = (
        recommend_din509_undercut(shaft_diameter, form=form)
        if shaft_diameter is not None and shaft_diameter > 0.0
        else None
    )
    best_spec: DIN509Spec | None = None
    best_score = float("inf")

    for spec in candidates:
        d_err = abs(spec.depth - depth)
        if d_err > depth_tol:
            continue
        w_err = abs(spec.width - width) if width is not None else 0.0
        if width is not None and w_err > width_tol:
            continue
        r_err = abs(spec.radius - radius) if radius is not None else 0.0
        dia_penalty = 0.0
        if shaft_diameter is not None and (
            shaft_diameter < spec.min_diameter
            or (spec.max_diameter is not None and shaft_diameter > spec.max_diameter)
        ):
            dia_penalty = 0.25
        pref_bonus = -0.05 if (preferred_spec is not None and spec == preferred_spec) else 0.0
        score = d_err * 4.0 + w_err + r_err * 2.0 + dia_penalty + pref_bonus
        if score < best_score:
            best_score = score
            best_spec = spec

    return best_spec
