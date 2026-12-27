"""Projected 3D graphic/tessellated STEP AP242 PMI presentation annotation."""

from __future__ import annotations

import html
import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from build123d.topology import Shape
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Edge, TopoDS_Face, TopoDS_Shape

from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.context import CURRENT_VIEW

if TYPE_CHECKING:
    from build123d_techdraw.core.view import SheetView

__all__ = [
    "GraphicPmi",
    "Point3D",
    "Polyline3D",
    "Triangle3D",
    "extract_presentation_geometry",
    "project_presentation_bbox_2d",
]

Point3D = tuple[float, float, float]
Polyline3D = tuple[Point3D, ...]
Triangle3D = tuple[Point3D, Point3D, Point3D]

_DEFAULT_STROKE_WIDTH_MM = 0.25


def _triangle_double_area(a: Point3D, b: Point3D, c: Point3D) -> float:
    abx, aby, abz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    acx, acy, acz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    cx = aby * acz - abz * acy
    cy = abz * acx - abx * acz
    cz = abx * acy - aby * acx
    return math.sqrt(cx * cx + cy * cy + cz * cz)


def _edge_to_polyline(edge: TopoDS_Edge, deflection: float) -> Polyline3D | None:
    """Convert an OCCT edge (analytic curve or 3D polygon) into a 3D polyline."""
    if BRep_Tool.Degenerated_s(edge):
        return None

    pts: Polyline3D
    if BRep_Tool.IsGeometric_s(edge):
        # Local import avoids annotations -> core.__init__ -> core.sheet -> annotations cycle.
        from build123d_techdraw.core.mesh import _discretize_edge

        pts_arr, _ = _discretize_edge(edge, deflection)
        pts = tuple(
            (float(pts_arr[i, 0]), float(pts_arr[i, 1]), float(pts_arr[i, 2]))
            for i in range(pts_arr.shape[0])
        )
    else:
        loc = TopLoc_Location()
        poly = BRep_Tool.Polygon3D_s(edge, loc)
        if poly is None or poly.NbNodes() < 2:
            return None
        trsf = loc.Transformation()
        nodes = poly.Nodes()
        pts = tuple(
            (pt.X(), pt.Y(), pt.Z())
            for pt in (
                nodes.Value(i).Transformed(trsf) for i in range(nodes.Lower(), nodes.Upper() + 1)
            )
        )

    if len(pts) < 2:
        return None
    total_len = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    if total_len < 1e-9:
        return None
    return pts


def extract_presentation_geometry(
    shape: TopoDS_Shape | Shape[Any],
    *,
    deflection: float = 0.05,
) -> tuple[tuple[Polyline3D, ...], tuple[Triangle3D, ...]]:
    """Extract 3D polylines and triangulated face meshes from a PMI presentation shape.

    Faces with ``Poly_Triangulation`` (or meshed via ``BRepMesh_IncrementalMesh``) are
    extracted as filled 3D triangles; free edges (analytic curves via ``_discretize_edge``
    or tessellated ``Poly_Polygon3D`` edges) and boundary edges of unmeshable faces are
    extracted as 3D polylines. All OCCT ``TopLoc_Location`` transforms are applied.
    """
    raw_shape: TopoDS_Shape = shape.wrapped if isinstance(shape, Shape) else shape
    if raw_shape.IsNull():
        return (), ()

    triangles: list[Triangle3D] = []
    unmeshed_faces: list[TopoDS_Face] = []

    exp_faces = TopExp_Explorer(raw_shape, TopAbs_FACE)
    while exp_faces.More():
        face = TopoDS.Face(exp_faces.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None:
            BRepMesh_IncrementalMesh(face, deflection)
            loc = TopLoc_Location()
            tri = BRep_Tool.Triangulation_s(face, loc)

        if tri is None or tri.NbNodes() == 0 or tri.NbTriangles() == 0:
            unmeshed_faces.append(face)
        else:
            trsf = loc.Transformation()
            nodes = [
                (p.X(), p.Y(), p.Z())
                for p in (tri.Node(i).Transformed(trsf) for i in range(1, tri.NbNodes() + 1))
            ]
            for t_idx in range(1, tri.NbTriangles() + 1):
                i1, i2, i3 = tri.Triangle(t_idx).Get()
                p1, p2, p3 = nodes[i1 - 1], nodes[i2 - 1], nodes[i3 - 1]
                if _triangle_double_area(p1, p2, p3) > 1e-12:
                    triangles.append((p1, p2, p3))
        exp_faces.Next()

    polylines: list[Polyline3D] = []
    exp_free_edges = TopExp_Explorer(raw_shape, TopAbs_EDGE, TopAbs_FACE)
    while exp_free_edges.More():
        poly = _edge_to_polyline(TopoDS.Edge(exp_free_edges.Current()), deflection)
        if poly is not None:
            polylines.append(poly)
        exp_free_edges.Next()

    for face in unmeshed_faces:
        exp_face_edges = TopExp_Explorer(face, TopAbs_EDGE)
        while exp_face_edges.More():
            poly = _edge_to_polyline(TopoDS.Edge(exp_face_edges.Current()), deflection)
            if poly is not None:
                polylines.append(poly)
            exp_face_edges.Next()

    return tuple(polylines), tuple(triangles)


def project_presentation_bbox_2d(
    polylines_3d: Sequence[Polyline3D],
    triangles_3d: Sequence[Triangle3D],
    view: SheetView,
    *,
    stroke_pad: float = 0.0,
) -> BBox2D | None:
    """Project 3D presentation geometry through ``view.to_sheet_3d`` and return its 2D bbox."""
    min_x = math.inf
    min_y = math.inf
    max_x = -math.inf
    max_y = -math.inf
    has_point = False

    for poly in polylines_3d:
        for pt in poly:
            sx, sy = view.to_sheet_3d(*pt)
            min_x = min(min_x, sx)
            min_y = min(min_y, sy)
            max_x = max(max_x, sx)
            max_y = max(max_y, sy)
            has_point = True

    for p1, p2, p3 in triangles_3d:
        for pt in (p1, p2, p3):
            sx, sy = view.to_sheet_3d(*pt)
            min_x = min(min_x, sx)
            min_y = min(min_y, sy)
            max_x = max(max_x, sx)
            max_y = max(max_y, sy)
            has_point = True

    if not has_point:
        return None
    return (min_x - stroke_pad, min_y - stroke_pad, max_x + stroke_pad, max_y + stroke_pad)


class GraphicPmi(Annotation):
    """Projected 3D graphic/tessellated STEP AP242 PMI presentation annotation.

    Stores extracted 3D strokes and triangulated face glyphs and projects them through
    ``SheetView.to_sheet_3d`` on demand — never interpreting 3D presentation coordinates
    directly as 2D paper-space coordinates.
    """

    def __init__(
        self,
        polylines_3d: Sequence[Sequence[Point3D]] = (),
        triangles_3d: Sequence[tuple[Point3D, Point3D, Point3D]] = (),
        *,
        view: SheetView | None = None,
        name: str = "",
        stroke_width: float = _DEFAULT_STROKE_WIDTH_MM,
    ) -> None:
        norm_lines = tuple(
            tuple((float(p[0]), float(p[1]), float(p[2])) for p in poly)
            for poly in polylines_3d
            if len(poly) >= 2
        )
        norm_tris: tuple[Triangle3D, ...] = tuple(
            (
                (float(p1[0]), float(p1[1]), float(p1[2])),
                (float(p2[0]), float(p2[1]), float(p2[2])),
                (float(p3[0]), float(p3[1]), float(p3[2])),
            )
            for p1, p2, p3 in triangles_3d
        )
        if not norm_lines and not norm_tris:
            raise ValueError("GraphicPmi requires at least one 3D polyline or triangle.")

        self.polylines_3d: tuple[Polyline3D, ...] = norm_lines
        self.triangles_3d: tuple[Triangle3D, ...] = norm_tris
        self.name: str = str(name)
        self.stroke_width: float = float(stroke_width)
        self.view: SheetView | None = view

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)

    @classmethod
    def from_shape(
        cls,
        shape: TopoDS_Shape | Shape[Any],
        *,
        view: SheetView | None = None,
        name: str = "",
        deflection: float = 0.05,
        stroke_width: float = _DEFAULT_STROKE_WIDTH_MM,
    ) -> GraphicPmi:
        """Create a ``GraphicPmi`` directly from an OCCT/build123d presentation shape."""
        polylines, triangles = extract_presentation_geometry(shape, deflection=deflection)
        return cls(
            polylines,
            triangles,
            view=view,
            name=name,
            stroke_width=stroke_width,
        )

    def _rebind_to_view(self, view: SheetView) -> None:
        self.view = view

    def bounding_box_2d(self) -> BBox2D | None:
        """Return paper-space bounds (mm) of the projected presentation for the sheet linter."""
        if self.view is None:
            return None
        pad = self.stroke_width * 0.5 if self.polylines_3d else 0.0
        return project_presentation_bbox_2d(
            self.polylines_3d,
            self.triangles_3d,
            self.view,
            stroke_pad=pad,
        )

    def to_svg(self) -> str:
        """Project 3D presentation strokes and triangles into paper-space SVG paths."""
        if self.view is None:
            return ""

        parts: list[str] = []
        if self.triangles_3d:
            tri_cmds: list[str] = []
            for p1, p2, p3 in self.triangles_3d:
                x1, y1 = self.view.to_sheet_3d(*p1)
                x2, y2 = self.view.to_sheet_3d(*p2)
                x3, y3 = self.view.to_sheet_3d(*p3)
                tri_cmds.append(f"M {x1:.3f} {y1:.3f} L {x2:.3f} {y2:.3f} L {x3:.3f} {y3:.3f} Z")
            parts.append(
                f'<path class="pmi-presentation-fill" d="{" ".join(tri_cmds)}" stroke="none"/>'
            )

        if self.polylines_3d:
            line_cmds: list[str] = []
            for poly in self.polylines_3d:
                pts_2d = [self.view.to_sheet_3d(*pt) for pt in poly]
                segs = " L ".join(f"{x:.3f} {y:.3f}" for x, y in pts_2d)
                line_cmds.append(f"M {segs}")
            sw_attr = (
                f' stroke-width="{self.stroke_width:.2f}"'
                if abs(self.stroke_width - _DEFAULT_STROKE_WIDTH_MM) > 1e-6
                else ""
            )
            parts.append(
                f'<path class="pmi-presentation" d="{" ".join(line_cmds)}" fill="none"{sw_attr}/>'
            )

        name_attr = f' data-pmi-name="{html.escape(self.name, quote=True)}"' if self.name else ""
        return f'<g class="pmi-presentation-group"{name_attr}>{"".join(parts)}</g>'
