"""Georeference aerial-model patch grids onto a field cell grid (spec §F.2 contract, §G.3).

Assumptions (stated in the UI and docs): nadir camera, flat terrain, no orthomosaic.
Each patch centre/footprint is projected to the ground from the image's GPS position,
altitude above ground, yaw (heading, degrees clockwise from north) and the camera HFOV.

Cell rules:
- A field cell is covered by a patch when the cell centre lies inside the patch footprint.
- Cell score = max over covering patches with a non-null probability.
- A cell is abstained when it is uncovered or all its covering patches are null.
- flagged = score >= threshold; then flags are dilated by `dilate` cells (8-neighbourhood).
- abstained_fraction > 0.25 -> the whole map is "abstained" and cannot drive an aerial_model plan.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely import affinity
from shapely.geometry import Point, Polygon, box, shape
from shapely.strtree import STRtree

from backend.app.services.mission_planner import LocalFrame, polygon_xy


MAX_ABSTAINED_FRACTION = 0.25
MIN_GRID_M = 1.0
MAX_GRID_M = 50.0
GRID_STEP_M = 0.5


def _field_extent(boundary: dict) -> tuple[float, float]:
    frame = LocalFrame.for_polygon(boundary)
    minx, miny, maxx, maxy = polygon_xy(boundary, frame).bounds
    return maxx - minx, maxy - miny


def _bbox_cells(width: float, height: float, grid_m: float) -> int:
    return max(1, math.ceil(width / grid_m)) * max(1, math.ceil(height / grid_m))


def bbox_cell_count(boundary: dict, grid_m: float) -> int:
    """Upper bound on the number of cells build_grid() creates (and on the cells it iterates over)."""
    return _bbox_cells(*_field_extent(boundary), grid_m)


def choose_grid_m(boundary: dict, base_grid_m: float, max_cells: int) -> float:
    """QA-06: the smallest cell size >= base_grid_m (in 0.5 m steps) whose grid has at most max_cells cells.

    Small fields keep the configured size (5 m by default). Large fields get coarser cells so the grid,
    the stored JSON and the map stay bounded. Raises ValueError when even MAX_GRID_M cells exceed the cap.
    """
    if max_cells < 1:
        raise ValueError("max_cells must be at least 1")
    width, height = _field_extent(boundary)
    grid_m = max(float(base_grid_m), MIN_GRID_M)
    if _bbox_cells(width, height, grid_m) <= max_cells:
        return grid_m
    grid_m = max(grid_m, math.sqrt(width * height / max_cells))
    grid_m = math.ceil(grid_m / GRID_STEP_M) * GRID_STEP_M
    while _bbox_cells(width, height, grid_m) > max_cells and grid_m <= MAX_GRID_M:
        grid_m += GRID_STEP_M
    if grid_m > MAX_GRID_M:
        raise ValueError(f"the field is too large for a spot map of at most {max_cells} cells of up to {MAX_GRID_M:g} m")
    return grid_m


@dataclass
class AerialObservation:
    lat: float
    lon: float
    alt_agl_m: float
    yaw_deg: float
    hfov_deg: float
    width_px: int
    height_px: int
    grid: dict | None  # {"rows", "cols", "prob": [[float|None]]}; None = whole image abstained


def gsd_cm(alt_agl_m: float, hfov_deg: float, width_px: int) -> float:
    return 2.0 * alt_agl_m * math.tan(math.radians(hfov_deg) / 2.0) / width_px * 100.0


def build_grid(boundary: dict, grid_m: float, max_cells: int | None = None) -> list[dict]:
    """North-aligned square cells (grid_m) that overlap the field; row 0 is the northernmost row.

    max_cells (QA-06) refuses grids whose bounding box has more cells, before any cell is built.
    """
    if not MIN_GRID_M <= grid_m <= MAX_GRID_M:
        raise ValueError("grid_m must be within [1, 50] m")
    frame = LocalFrame.for_polygon(boundary)
    field_xy = polygon_xy(boundary, frame)
    minx, miny, maxx, maxy = field_xy.bounds
    cols = max(1, math.ceil((maxx - minx) / grid_m))
    rows = max(1, math.ceil((maxy - miny) / grid_m))
    if max_cells is not None and rows * cols > max_cells:
        raise ValueError(f"a {grid_m:g} m grid over this field has more than {max_cells} cells")
    cells = []
    for row in range(rows):
        top = maxy - row * grid_m
        for col in range(cols):
            left = minx + col * grid_m
            square = box(left, top - grid_m, left + grid_m, top)
            if square.intersection(field_xy).area <= 1e-6:
                continue
            ring = [list(frame.to_lonlat(x, y)) for x, y in square.exterior.coords]
            cells.append({
                "id": f"r{row}c{col}",
                "polygon": {"type": "Polygon", "coordinates": [[[round(lon, 8), round(lat, 8)] for lon, lat in ring]]},
                "score": None,
                "n_images": 0,
                "flagged": False,
            })
    return cells


def patch_footprints(obs: AerialObservation, frame: LocalFrame) -> list[tuple[Polygon, float | None]]:
    """Ground polygons (local metres) for each patch of one image, with its probability."""
    if obs.grid is None:
        return []
    rows, cols = int(obs.grid["rows"]), int(obs.grid["cols"])
    prob = obs.grid["prob"]
    width = 2.0 * obs.alt_agl_m * math.tan(math.radians(obs.hfov_deg) / 2.0)
    height = width * obs.height_px / obs.width_px
    cx, cy = frame.to_xy(obs.lon, obs.lat)
    yaw = math.radians(obs.yaw_deg)
    patch_w, patch_h = width / cols, height / rows
    footprints = []
    for r in range(rows):
        for c in range(cols):
            right = ((c + 0.5) / cols - 0.5) * width      # +x right of the image
            forward = (0.5 - (r + 0.5) / rows) * height   # image top = direction of travel (yaw)
            east = right * math.cos(yaw) + forward * math.sin(yaw)
            north = -right * math.sin(yaw) + forward * math.cos(yaw)
            rect = box(-patch_w / 2, -patch_h / 2, patch_w / 2, patch_h / 2)
            rect = affinity.rotate(rect, -obs.yaw_deg, origin=(0, 0))  # clockwise heading
            rect = affinity.translate(rect, cx + east, cy + north)
            value = prob[r][c]
            footprints.append((rect, None if value is None else float(value)))
    return footprints


def score_cells(boundary: dict, cells: list[dict], observations: list[AerialObservation], *,
                threshold: float, dilate: int) -> tuple[list[dict], float]:
    """Fill score/n_images/flagged on a copy of `cells`; returns (cells, abstained_fraction)."""
    frame = LocalFrame.for_polygon(boundary)
    footprints: list[tuple[Polygon, float | None, int]] = []
    for index, obs in enumerate(observations):
        footprints.extend((poly, value, index) for poly, value in patch_footprints(obs, frame))
    tree = STRtree([f[0] for f in footprints]) if footprints else None
    scored = []
    abstained = 0
    for cell in cells:
        square = frame.geom_to_xy(shape(cell["polygon"]))
        centre = square.centroid
        values, images, covered = [], set(), False
        if tree is not None:
            for idx in tree.query(centre):
                poly, value, image_index = footprints[int(idx)]
                if poly.covers(Point(centre)):
                    covered = True
                    if value is not None:
                        values.append(value)
                        images.add(image_index)
        score = max(values) if values else None
        if score is None:
            abstained += 1
        scored.append({**cell, "score": None if score is None else round(score, 4), "n_images": len(images),
                       "flagged": bool(score is not None and score >= threshold), "covered": covered})
    if dilate > 0:
        by_rc = {}
        for cell in scored:
            row, col = cell["id"][1:].split("c")
            by_rc[(int(row), int(col))] = cell
        seeds = [rc for rc, cell in by_rc.items() if cell["flagged"]]
        for row, col in seeds:
            for dr in range(-dilate, dilate + 1):
                for dc in range(-dilate, dilate + 1):
                    neighbour = by_rc.get((row + dr, col + dc))
                    if neighbour is not None and not neighbour["flagged"]:
                        neighbour["flagged"] = True
                        neighbour["dilated"] = True
    fraction = abstained / len(scored) if scored else 1.0
    return scored, round(fraction, 4)
