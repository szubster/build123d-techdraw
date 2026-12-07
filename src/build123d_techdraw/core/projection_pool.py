"""Process-isolated worker pool for parallel OCCT HLR view projection.

OCCT ``HLRBRep_Algo`` (via ``cadquery-ocp``) holds the Python GIL during projection
(so ``ThreadPoolExecutor`` yields ~1.0x speedup and risks OCCT shared-state contention),
and importing ``build123d`` initializes native TBB/OpenBLAS thread pools (making POSIX
``fork()`` unsafe). This module therefore maintains a lazily initialized
``forkserver``/``spawn`` worker pool using lossless ``OCP.BinTools`` binary B-Rep
serialization (~0.2-0.6 ms round-trip).
"""

from __future__ import annotations

import atexit
import io
import multiprocessing as mp
import os
import threading
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from typing import Any, Literal

from build123d.topology import Shape
from OCP.BinTools import BinTools, BinTools_FormatVersion
from OCP.TopoDS import TopoDS_Shape

from build123d_techdraw.core.view import (
    ViewType,
    _compute_view_projection,
    _ProjectedViewPayload,
)

__all__ = [
    "ProjectionOptions",
    "project_views_payloads",
    "shutdown_projection_pool",
]

_PARALLEL_WARM_FACE_THRESHOLD = 16
_PARALLEL_COLD_FACE_THRESHOLD = 120

_POOL_LOCK = threading.Lock()
_PROJECTION_POOL: ProcessPoolExecutor | None = None
_PROJECTION_POOL_WORKERS: int = 0
_ATEXIT_REGISTERED: bool = False


@dataclass(frozen=True)
class ProjectionOptions:
    """Execution options for multi-view HLR projection.

    Attributes:
        parallel: Execution mode: ``'auto'`` (default — fans out to worker processes
            when the shape has enough faces to offset startup/IPC overhead, or when
            ``BUILD123D_TECHDRAW_PARALLEL=1``), ``True`` (always project in parallel
            when more than one view is requested), or ``False`` (always sequential).
        max_workers: Optional upper bound on worker processes when projecting in
            parallel. Must be ``>= 1`` if specified.
    """

    parallel: bool | Literal["auto"] = "auto"
    max_workers: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.parallel, bool) and self.parallel != "auto":
            raise ValueError(
                f"Expected parallel to be True, False, or 'auto'; got {self.parallel!r}."
            )
        if self.max_workers is not None and self.max_workers < 1:
            raise ValueError(f"Expected max_workers >= 1 or None; got {self.max_workers!r}.")


def shutdown_projection_pool() -> None:
    """Shut down the cached parallel multi-view projection worker pool, if running."""
    global _PROJECTION_POOL, _PROJECTION_POOL_WORKERS
    with _POOL_LOCK:
        pool = _PROJECTION_POOL
        _PROJECTION_POOL = None
        _PROJECTION_POOL_WORKERS = 0
    if pool is not None:
        pool.shutdown(wait=True, cancel_futures=True)


def _get_projection_pool(requested_workers: int) -> ProcessPoolExecutor:
    """Return a lazily initialized, process-isolated worker pool for HLR projection."""
    global _PROJECTION_POOL, _PROJECTION_POOL_WORKERS, _ATEXIT_REGISTERED
    cpu_cap = max(1, os.cpu_count() or 4)
    target = max(1, min(requested_workers, cpu_cap))
    with _POOL_LOCK:
        if _PROJECTION_POOL is not None and target <= _PROJECTION_POOL_WORKERS:
            return _PROJECTION_POOL
        old_pool = _PROJECTION_POOL
        methods = mp.get_all_start_methods()
        # Never use "fork": build123d/OCCT/OpenBLAS spawns native threads on import.
        start_method = "forkserver" if "forkserver" in methods else "spawn"
        ctx = mp.get_context(start_method)
        pool_size = max(target, min(4, cpu_cap))
        pool = ProcessPoolExecutor(max_workers=pool_size, mp_context=ctx)
        _PROJECTION_POOL = pool
        _PROJECTION_POOL_WORKERS = pool_size
        if not _ATEXIT_REGISTERED:
            atexit.register(shutdown_projection_pool)
            _ATEXIT_REGISTERED = True
    if old_pool is not None:
        old_pool.shutdown(wait=False)
    return pool


def _serialize_shape_brep(shape: Any) -> bytes | None:
    """Serialize a build123d Shape to lossless IEEE-754 binary B-Rep bytes via OCP.BinTools."""
    if not isinstance(shape, Shape) or shape.wrapped is None:
        return None
    buf = io.BytesIO()
    BinTools.Write_s(
        shape.wrapped,
        buf,
        False,
        False,
        BinTools_FormatVersion.BinTools_FormatVersion_CURRENT,
    )
    return buf.getvalue()


def _project_view_worker(args: tuple[bytes, ViewType, bool]) -> _ProjectedViewPayload:
    """Top-level worker entry point for process-isolated OCCT view projection."""
    brep_bytes, view_type, show_hidden = args
    topo = TopoDS_Shape()
    BinTools.Read_s(topo, io.BytesIO(brep_bytes))
    shape = Shape.cast(topo)
    return _compute_view_projection(shape=shape, view_type=view_type, show_hidden=show_hidden)


def _should_project_in_parallel(
    shape: Any,
    num_views: int,
    parallel: bool | Literal["auto"],
) -> bool:
    """Decide whether to fan out multi-view HLR projection across worker processes."""
    if not isinstance(parallel, bool) and parallel != "auto":
        raise ValueError(f"Expected parallel to be True, False, or 'auto'; got {parallel!r}.")
    if num_views <= 1 or parallel is False:
        return False
    if parallel is True:
        return True

    env_val = os.environ.get("BUILD123D_TECHDRAW_PARALLEL", "").strip().lower()
    if env_val in ("0", "false", "off", "no"):
        return False
    if env_val in ("1", "true", "on", "yes"):
        return True

    if not isinstance(shape, Shape):
        return False
    face_count = len(shape.faces())
    threshold = (
        _PARALLEL_WARM_FACE_THRESHOLD
        if _PROJECTION_POOL is not None
        else _PARALLEL_COLD_FACE_THRESHOLD
    )
    return face_count >= threshold


def project_views_payloads(
    shape: Any,
    view_specs: Sequence[tuple[ViewType, bool]],
    *,
    options: ProjectionOptions | None = None,
) -> list[_ProjectedViewPayload]:
    """Compute view projection payloads in deterministic ``view_specs`` order."""
    opts = options if options is not None else ProjectionOptions()
    if _should_project_in_parallel(shape, len(view_specs), opts.parallel):
        brep_bytes = _serialize_shape_brep(shape)
        if brep_bytes is not None:
            workers = (
                min(len(view_specs), opts.max_workers)
                if opts.max_workers is not None
                else min(len(view_specs), os.cpu_count() or 4)
            )
            try:
                pool = _get_projection_pool(workers)
                tasks = [(brep_bytes, v_type, v_hidden) for v_type, v_hidden in view_specs]
                return list(pool.map(_project_view_worker, tasks))
            except (OSError, PermissionError, RuntimeError):
                # Clean sequential fallback in restricted/sandboxed subprocess environments.
                pass

    return [
        _compute_view_projection(shape=shape, view_type=v_type, show_hidden=v_hidden)
        for v_type, v_hidden in view_specs
    ]
