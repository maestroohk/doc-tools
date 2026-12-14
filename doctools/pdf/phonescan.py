"""Fix pages photographed with a phone: find the page, flatten it, even out lighting and page sizes.

Each photo goes through the same steps:

1. find the page: the largest credible four-cornered outline (bright region or edges), corners
   refined by fitting a line to each side so torn or rounded corners do not pull them in;
2. flatten: a four-point perspective warp to a rectangle, trimming a small inset and whitening
   any background left along the edges;
3. straighten a small remaining tilt (the same text-line estimate as "Clean up scans");
4. enhance: divide by a large-scale background estimate (removes shadows and uneven light),
   set the white point, add a little contrast; colour, grey or black and white;
5. measure sharpness and flag shaky photos (a gentle unsharp mask is all we do about blur).

Every output page gets exactly the same size: the standard size closest to the median page shape
(robust to one odd page), a forced size, or page 1's shape.
"""

import io
import json
import os
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from doctools.errors import DocToolsError
from doctools.pdf import cleanup

Progress = Callable[[int, int], None] | None

# Standard sizes in points (portrait).
SIZES = {"a4": ("A4", 595.276, 841.890), "letter": ("Letter", 612.0, 792.0), "legal": ("Legal", 612.0, 1008.0)}
SIZE_CHOICES = ["auto", "a4", "letter", "legal", "first"]
MODES = ["color", "gray", "bw"]
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".gif"}

# Detection works on a copy this many pixels on the long side.
_DETECT_SIZE = 1000
# A page outline must cover at least this share of the photo ...
_MIN_AREA = 0.12
# ... and if it covers more than this, the page fills the photo and there is nothing to cut away.
_FILLS_FRAME = 0.93
# The page must be at least this much brighter (grey levels) than what surrounds it.
_MIN_CONTRAST = 18
# Trim this share of each side after flattening (rough edges, slivers of background).
_INSET = 0.01
# Look this far in from each edge for dark background left over.
_EDGE_BAND = 0.04
# When the measured shape is this close to the page's shape, stretch to fill it exactly.
_SNAP = 0.10
# Straighten only tilts in this range after flattening (degrees).
_MIN_TILT, _MAX_TILT = cleanup.MIN_SKEW, 5.0
# Sharpness below this (see sharpness()) is reported as blurry. Sharp phone photos of text score in the
# thousands; 100 is roughly a blur of 0.4 mm on the page, where small print turns soft.
BLURRY_BELOW = 100.0
# Photos are rendered (when a PDF page is not a single image) at most this big on the long side.
_MAX_RENDER = 4200
_MAX_OUTPUT_DPI = 300


def _cv2():
    return cleanup._cv2()


# ---------------------------------------------------------------- finding the page


@dataclass
class Detection:
    """Where the page is in the photo. Corners are (x, y) pixels: top-left, top-right, bottom-right, bottom-left."""

    width: int
    height: int
    corners: list[tuple[float, float]] | None = None
    note: str = ""

    @property
    def found(self) -> bool:
        return self.corners is not None

    def shape(self) -> tuple[float, float]:
        """Measured (width, height) of the page in photo pixels, corrected for perspective when possible."""
        if not self.corners:
            return float(self.width), float(self.height)
        tl, tr, br, bl = self.corners
        width, height = max(_dist(tl, tr), _dist(bl, br)), max(_dist(tl, bl), _dist(tr, br))
        aspect = true_aspect(self.corners, self.width, self.height)
        if aspect is None:
            return width, height
        longest = max(width, height)
        return (longest, longest / aspect) if aspect >= 1 else (longest * aspect, longest)

    def fractions(self) -> list[list[float]] | None:
        if not self.corners:
            return None
        return [[round(x / self.width, 4), round(y / self.height, 4)] for x, y in self.corners]


def _dist(a, b) -> float:
    return float(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5)


def true_aspect(corners, width: int, height: int) -> float | None:
    """Width / height of the real rectangle seen as this quadrilateral, or None if it cannot be worked out.

    Zhang and He, "Whiteboard scanning and image enhancement" (2007): with the optical centre in the
    middle of the photo, the vanishing geometry of the four corners gives the camera's focal length
    and from it the rectangle's true proportions. Edge lengths alone get it wrong when the phone is
    held at an angle (the far edge looks shorter).
    """
    import numpy as np

    tl, tr, br, bl = (np.array([x - width / 2, y - height / 2, 1.0]) for x, y in corners)
    m1, m2, m3, m4 = tl, tr, bl, br
    try:
        k2 = np.dot(np.cross(m1, m4), m3) / np.dot(np.cross(m2, m4), m3)
        k3 = np.dot(np.cross(m1, m4), m2) / np.dot(np.cross(m3, m4), m2)
    except FloatingPointError:
        return None
    if not (np.isfinite(k2) and np.isfinite(k3)):
        return None
    n2, n3 = k2 * m2 - m1, k3 * m3 - m1
    sides = (np.hypot(n2[0], n2[1]), np.hypot(n3[0], n3[1]))
    if min(sides) < 1e-9:
        return None
    if abs(n2[2]) < 1e-6 or abs(n3[2]) < 1e-6:
        return None  # no perspective: edge lengths are exact
    f2 = -(n2[0] * n3[0] + n2[1] * n3[1]) / (n2[2] * n3[2])
    diagonal = float(np.hypot(width, height))
    # Phone cameras have a focal length of roughly 0.6 to 1.5 times the photo diagonal.
    if not f2 > 0 or not (0.25 * diagonal) <= f2 ** 0.5 <= (6 * diagonal):
        return None  # too little perspective to measure: edge lengths are good enough
    aspect = float(np.sqrt((n2[0] ** 2 + n2[1] ** 2 + f2 * n2[2] ** 2) / (n3[0] ** 2 + n3[1] ** 2 + f2 * n3[2] ** 2)))
    edges = max(_dist(corners[0], corners[1]), _dist(corners[3], corners[2])) / max(
        _dist(corners[0], corners[3]), _dist(corners[1], corners[2]), 1e-9)
    if not np.isfinite(aspect) or not 0.6 <= aspect / edges <= 1.6:
        return None
    return aspect


def order_corners(points) -> list[tuple[float, float]]:
    """Four points in clockwise order starting at the top-left (image coordinates, y down)."""
    import numpy as np

    pts = np.asarray(points, dtype=np.float64).reshape(4, 2)
    centre = pts.mean(axis=0)
    angles = np.arctan2(pts[:, 1] - centre[1], pts[:, 0] - centre[0])
    pts = pts[np.argsort(angles)]
    start = int(np.argmin(pts.sum(axis=1)))
    pts = np.roll(pts, -start, axis=0)
    return [(float(x), float(y)) for x, y in pts]


def _line_intersection(l1, l2):
    """Intersection of two lines given as (vx, vy, x0, y0), or None if (nearly) parallel."""
    vx1, vy1, x1, y1 = l1
    vx2, vy2, x2, y2 = l2
    det = vx1 * (-vy2) - vy1 * (-vx2)
    if abs(det) < 1e-9:
        return None
    t = ((x2 - x1) * (-vy2) - (y2 - y1) * (-vx2)) / det
    return x1 + t * vx1, y1 + t * vy1


def _refine_corners(quad, contour, diagonal: float):
    """Fit a straight line to the contour points along each side and intersect neighbouring sides.

    Torn, folded or rounded corners pull the outline's vertices inwards; the sides themselves stay
    straight, so their intersections are where the real corners are.
    """
    import numpy as np

    cv2 = _cv2()
    points = contour.reshape(-1, 2).astype(np.float64)
    lines = []
    for i in range(4):
        a, b = np.asarray(quad[i]), np.asarray(quad[(i + 1) % 4])
        side = b - a
        length = float(np.hypot(*side))
        if length < 1:
            return quad
        t = ((points - a) @ side) / (length * length)
        distance = np.abs((points - a) @ np.array([-side[1], side[0]])) / length
        near = points[(t > 0.12) & (t < 0.88) & (distance < diagonal * 0.012)]
        if len(near) < 8:
            lines.append((side[0] / length, side[1] / length, a[0], a[1]))
            continue
        vx, vy, x0, y0 = cv2.fitLine(near.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((float(vx), float(vy), float(x0), float(y0)))
    refined = []
    for i in range(4):
        corner = _line_intersection(lines[(i - 1) % 4], lines[i])
        if corner is None or _dist(corner, quad[i]) > diagonal * 0.05:
            corner = quad[i]
        refined.append((float(corner[0]), float(corner[1])))
    return refined


def _quad_from_hull(hull):
    """Four vertices approximating a convex outline, or None."""
    import numpy as np

    cv2 = _cv2()
    perimeter = cv2.arcLength(hull, True)
    for epsilon in np.linspace(0.01, 0.1, 19):
        approx = cv2.approxPolyDP(hull, epsilon * perimeter, True)
        if len(approx) == 4:
            return [tuple(map(float, p)) for p in approx.reshape(4, 2)]
        if len(approx) < 4:
            break
    # Fall back to the extreme points along the two diagonals.
    pts = hull.reshape(-1, 2).astype(np.float64)
    s, d = pts.sum(axis=1), pts[:, 0] - pts[:, 1]
    picks = [pts[np.argmin(s)], pts[np.argmax(d)], pts[np.argmax(s)], pts[np.argmin(d)]]
    if len({tuple(p) for p in picks}) < 4:
        return None
    return [tuple(map(float, p)) for p in picks]


def _angles_ok(quad) -> bool:
    import numpy as np

    pts = np.asarray(quad, dtype=np.float64)
    for i in range(4):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % 4]
        u, v = a - b, c - b
        cos = float(u @ v / (np.hypot(*u) * np.hypot(*v) + 1e-9))
        angle = np.degrees(np.arccos(np.clip(cos, -1, 1)))
        if not 35 <= angle <= 145:
            return False
    return True


def _contrast(gray, quad) -> float | None:
    """Median brightness inside the outline minus just outside it; None when there is no outside to compare."""
    import numpy as np

    cv2 = _cv2()
    h, w = gray.shape
    mask = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(mask, np.round(np.asarray(quad)).astype(np.int32), 255)
    reach = max(3, int(max(h, w) * 0.03))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach))
    inside = cv2.erode(mask, kernel) > 0
    ring = (cv2.dilate(mask, kernel) > 0) & (mask == 0)
    if ring.sum() < 0.01 * h * w or inside.sum() == 0:
        return None
    return float(np.median(gray[inside])) - float(np.median(gray[ring]))


def _edge_support(gradient, quad) -> tuple[float, float]:
    """(weakest side, average) share of points along the outline's sides that sit on a strong edge.

    A real page outline follows a brightness edge all the way round; a wrong outline (cutting
    through the table or the page) has at least one side with little edge under it. Sides along
    the photo's border (a page running out of the frame) count as supported.
    """
    import numpy as np

    h, w = gradient.shape
    threshold = max(20.0, 2.5 * float(np.median(gradient)))
    pts = np.asarray(quad, dtype=np.float64)
    supports = []
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        side = b - a
        length = float(np.hypot(*side))
        if length < 2:
            return 0.0, 0.0
        normal = np.array([-side[1], side[0]]) / length
        on_border = all(min(p[0], p[1], w - 1 - p[0], h - 1 - p[1]) < 3 for p in (a, b))
        if on_border:
            supports.append(0.8)
            continue
        t = np.linspace(0.08, 0.92, 80)
        samples = a + t[:, None] * side
        best = np.zeros(len(t))
        for offset in (-3, -2, -1, 0, 1, 2, 3):
            xy = samples + offset * normal
            xs = np.clip(np.round(xy[:, 0]).astype(int), 0, w - 1)
            ys = np.clip(np.round(xy[:, 1]).astype(int), 0, h - 1)
            best = np.maximum(best, gradient[ys, xs])
        supports.append(float((best > threshold).mean()))
    return min(supports), sum(supports) / 4


def find_page(rgb) -> Detection:
    """Find the page outline in a photo (RGB or grey array)."""
    import numpy as np

    cv2 = _cv2()
    h, w = rgb.shape[:2]
    result = Detection(w, h)
    gray_full = rgb if rgb.ndim == 2 else cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    scale = min(1.0, _DETECT_SIZE / max(h, w))
    small = cv2.resize(gray_full, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray_full
    sh, sw = small.shape
    area = float(sh * sw)
    diagonal = float(np.hypot(sh, sw))
    blur = cv2.GaussianBlur(small, (0, 0), 2.0)
    gradient = cv2.magnitude(cv2.Sobel(blur, cv2.CV_32F, 1, 0), cv2.Sobel(blur, cv2.CV_32F, 0, 1))
    big = max(5, int(max(sh, sw) * 0.02)) | 1
    rect = cv2.getStructuringElement(cv2.MORPH_RECT, (big, big))

    candidates = []  # (mask, retrieval mode)
    # 1. The page is usually the largest bright region: threshold, close over the text, cut thin bridges.
    _, bright = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, rect)
    bright = cv2.morphologyEx(bright, cv2.MORPH_OPEN, rect)
    candidates.append((bright, cv2.RETR_EXTERNAL))
    # 2. Edges (a page on a light or busy background, or half in shadow). Smoothing hides wood grain
    #    and paper texture; the inner outline of the joined edge ring is the page.
    smooth = cv2.GaussianBlur(small, (0, 0), 3.0)
    strength = cv2.magnitude(cv2.Sobel(smooth, cv2.CV_32F, 1, 0), cv2.Sobel(smooth, cv2.CV_32F, 0, 1))
    high = float(max(40.0, np.percentile(strength, 90)))
    for factor in (1.0, 2.0):
        edges = cv2.Canny(smooth, high * factor * 0.4, high * factor, L2gradient=True)
        edges = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)), iterations=2)
        candidates.append((edges, cv2.RETR_LIST))
    # 3. Adaptive threshold of a heavily smoothed copy catches pages under strong uneven light.
    smoother = cv2.GaussianBlur(small, (0, 0), 6.0)
    block = max(31, int(max(sh, sw) * 0.25)) | 1
    adaptive = cv2.adaptiveThreshold(smoother, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, block, -4)
    adaptive = cv2.morphologyEx(adaptive, cv2.MORPH_CLOSE, rect)
    adaptive = cv2.morphologyEx(adaptive, cv2.MORPH_OPEN, rect)
    candidates.append((adaptive, cv2.RETR_EXTERNAL))

    best = None  # (score, quad)
    for mask, mode in candidates:
        contours, _ = cv2.findContours(mask, mode, cv2.CHAIN_APPROX_NONE)
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:8]:
            hull = cv2.convexHull(contour)
            hull_area = cv2.contourArea(hull)
            if hull_area < _MIN_AREA * area:
                break
            quad = _quad_from_hull(hull)
            if quad is None:
                continue
            quad = order_corners(_refine_corners(order_corners(quad), contour, diagonal))
            pts = np.asarray(quad, dtype=np.float32)
            quad_area = abs(cv2.contourArea(pts))
            if not _MIN_AREA * area <= quad_area <= _FILLS_FRAME * area or not _angles_ok(quad):
                continue
            # A page is convex and its outline fills the four-cornered shape.
            if not cv2.isContourConvex(pts.reshape(-1, 1, 2)) or not 0.9 <= hull_area / quad_area <= 1.1:
                continue
            weakest, average = _edge_support(gradient, quad)
            if weakest < 0.5:
                continue
            contrast = _contrast(blur, quad)
            if contrast is not None and contrast < _MIN_CONTRAST:
                continue
            if contrast is None and quad_area > 0.8 * area:
                # Nearly the whole photo with no surroundings to compare against: not credible.
                continue
            score = average + 0.5 * weakest + 0.3 * quad_area / area
            if best is None or score > best[0]:
                best = (score, quad)

    if best is None:
        # Fall back to the rotated rectangle around the largest bright region.
        contours, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            largest = max(contours, key=cv2.contourArea)
            box = cv2.boxPoints(cv2.minAreaRect(largest))
            box_area = abs(cv2.contourArea(box))
            if _MIN_AREA * area <= box_area <= _FILLS_FRAME * area and cv2.contourArea(largest) > 0.85 * box_area:
                quad = order_corners(np.clip(box, 0, [sw - 1, sh - 1]))
                contrast = _contrast(blur, quad)
                if contrast is not None and contrast >= _MIN_CONTRAST and _edge_support(gradient, quad)[0] >= 0.3:
                    best = (0, quad)
                    result.note = "page outline is approximate"

    if best is None:
        result.note = "no page edges found; kept the whole photo"
        return result
    result.corners = [(x / scale, y / scale) for x, y in best[1]]
    return result


# ---------------------------------------------------------------- page sizes


@dataclass
class PageSize:
    name: str
    width: float   # points, portrait (width <= height)
    height: float

    @property
    def aspect(self) -> float:
        return self.width / self.height

    def label(self) -> str:
        if self.name:
            return self.name
        return f"{self.width * 25.4 / 72:.0f} x {self.height * 25.4 / 72:.0f} mm"

    def oriented(self, landscape: bool) -> tuple[float, float]:
        return (self.height, self.width) if landscape else (self.width, self.height)


def _portrait_aspect(shape: tuple[float, float]) -> float:
    w, h = shape
    return min(w, h) / max(w, h, 1e-9)


def choose_size(choice: str, shapes: list[tuple[float, float]]) -> PageSize:
    """The one page size for every page. `shapes` are measured (width, height) of the pages, in order."""
    import statistics

    if choice in SIZES:
        name, w, h = SIZES[choice]
        return PageSize(name, w, h)
    if not shapes:
        name, w, h = SIZES["a4"]
        return PageSize(name, w, h)
    if choice == "first":
        aspect = _portrait_aspect(shapes[0])
        long_side = SIZES["a4"][2]
        return PageSize("", long_side * aspect, long_side)
    if choice != "auto":
        raise DocToolsError(f"Page size must be one of: {', '.join(SIZE_CHOICES)}")
    # The median shape, so one badly photographed page cannot change the size of all the others.
    aspect = statistics.median(_portrait_aspect(s) for s in shapes)
    key = min(SIZES, key=lambda k: abs(SIZES[k][1] / SIZES[k][2] - aspect))
    name, w, h = SIZES[key]
    return PageSize(name, w, h)


# ---------------------------------------------------------------- image processing


@dataclass
class Options:
    size: str = "auto"
    margin_mm: float = 0.0
    mode: str = "color"
    perspective: bool = True
    enhance: bool = True
    dpi: int = 300  # rendering resolution for PDF pages that are not a single image

    def check(self) -> None:
        if self.size not in SIZE_CHOICES:
            raise DocToolsError(f"Page size must be one of: {', '.join(SIZE_CHOICES)}")
        if self.mode not in MODES:
            raise DocToolsError(f"Colour mode must be one of: {', '.join(MODES)}")
        if not 0 <= self.margin_mm <= 50:
            raise DocToolsError("Margin must be between 0 and 50 mm")
        if not 72 <= self.dpi <= 600:
            raise DocToolsError("DPI must be between 72 and 600")


@dataclass
class Fixed:
    """One finished page."""

    image: Image.Image                       # mode "1", "L" or "RGB"
    page_size: tuple[float, float]           # points, as placed (orientation applied)
    box: tuple[float, float, float, float]   # where the image goes on the page: x, y, w, h (points)
    flattened: bool
    skew: float | None          # remaining tilt measured after flattening (degrees)
    straightened: bool          # whether that tilt was corrected
    sharpness: float | None

    @property
    def blurry(self) -> bool:
        return self.sharpness is not None and self.sharpness < BLURRY_BELOW


def _background(channel):
    """Large-scale brightness of the paper (shadows, uneven light), ignoring the text on it."""
    import numpy as np

    cv2 = _cv2()
    h, w = channel.shape
    scale = min(1.0, 500 / max(h, w))
    small = cv2.resize(channel, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else channel
    k = max(9, int(max(small.shape) * 0.045)) | 1
    closed = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    closed = cv2.GaussianBlur(closed, (0, 0), k / 3)
    return np.maximum(cv2.resize(closed, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32), 1.0)


def sharpness(gray) -> float | None:
    """How sharp the page is, independent of how much is on it; None for a (nearly) empty page.

    Variance of the Laplacian at a fixed working size, divided by the variance of the grey levels,
    so it measures how crisp the edges are rather than how much text or contrast there is.
    """
    import numpy as np

    cv2 = _cv2()
    h, w = gray.shape
    scale = 1000 / max(h, w)
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    # Leave out the outer edge, where cropping artefacts live.
    mh, mw = small.shape
    small = small[int(mh * 0.04): int(mh * 0.96), int(mw * 0.04): int(mw * 0.96)]
    if small.size == 0:
        return None
    # Blur spreads ink out and lightens it, so "ink" here is anything clearly darker than paper.
    ink = (small < 210).mean()
    variance = float(small.astype(np.float64).var())
    if ink < 0.004 or variance < 20:
        return None
    laplacian = cv2.Laplacian(small, cv2.CV_64F, ksize=3)
    return round(100.0 * float(laplacian.var()) / variance, 1)


def _edge_residue(ratio, band: float = _EDGE_BAND):
    """Mask of dark background left along the edges: dark regions touching the edge, within the edge band."""
    import numpy as np

    cv2 = _cv2()
    h, w = ratio.shape
    dark = ratio < 0.6
    bh, bw = max(2, int(h * band)), max(2, int(w * band))
    inner = np.zeros_like(dark)
    inner[bh:h - bh, bw:w - bw] = True
    dark &= ~inner
    fringe = np.zeros_like(dark)
    # A soft grey fringe (a blurry photo of the page edge) is darker along whole rows or columns; text is not.
    rows, cols = np.median(ratio, axis=1), np.median(ratio, axis=0)
    for profile, limit, put in (
        (rows, bh // 2, lambda n: fringe.__setitem__((slice(0, n), slice(None)), True)),
        (rows[::-1], bh // 2, lambda n: fringe.__setitem__((slice(h - n, h), slice(None)), True)),
        (cols, bw // 2, lambda n: fringe.__setitem__((slice(None), slice(0, n)), True)),
        (cols[::-1], bw // 2, lambda n: fringe.__setitem__((slice(None), slice(w - n, w)), True)),
    ):
        depth = 0
        while depth < limit and profile[depth] < 0.95:
            depth += 1
        if depth:
            put(depth + 1)
    if not dark.any():
        return fringe
    count, labels = cv2.connectedComponents(dark.astype(np.uint8), connectivity=8)
    edge_labels = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    touching = np.zeros(count, dtype=bool)
    touching[edge_labels] = True
    touching[0] = False
    mask = touching[labels]
    # Take the soft fringe too.
    return (cv2.dilate(mask.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) | fringe


def _target(size: PageSize, shape: tuple[float, float], margin: float):
    """Page size (points) for a page of measured `shape`, and the box its content may use."""
    landscape = shape[0] > shape[1]
    page_w, page_h = size.oriented(landscape)
    room_w, room_h = page_w - 2 * margin, page_h - 2 * margin
    if room_w <= 10 or room_h <= 10:
        raise DocToolsError("Margin is too large for the page")
    return (page_w, page_h), (room_w, room_h)


def fix_image(image: Image.Image, detection: Detection | None, size: PageSize, options: Options) -> Fixed:
    """Flatten, straighten, enhance and size one photo of a page."""
    import numpy as np

    cv2 = _cv2()
    rgb = np.array(image.convert("RGB"))
    if detection is None and options.perspective:
        detection = find_page(rgb)
    use_corners = options.perspective and detection is not None and detection.found
    shape = detection.shape() if use_corners else (float(rgb.shape[1]), float(rgb.shape[0]))
    margin = options.margin_mm * 72 / 25.4
    page_size, (room_w, room_h) = _target(size, shape, margin)

    # Output shape: the page's own shape, or exactly the room on the page when it is close to it.
    measured = shape[0] / shape[1]
    room = room_w / room_h
    snap = abs(measured / room - 1) <= _SNAP
    out_aspect = room if snap else measured
    long_px = min(max(shape), _MAX_OUTPUT_DPI / 72 * max(room_w, room_h))
    if out_aspect >= 1:
        out_w, out_h = long_px, long_px / out_aspect
    else:
        out_w, out_h = long_px * out_aspect, long_px
    out_w, out_h = max(16, int(round(out_w))), max(16, int(round(out_h)))

    if use_corners:
        # Map the outline a little outside the output, so a thin inset of rough edge is cut away.
        dx, dy = out_w * _INSET, out_h * _INSET
        dst = np.float32([[-dx, -dy], [out_w - 1 + dx, -dy], [out_w - 1 + dx, out_h - 1 + dy], [-dx, out_h - 1 + dy]])
        matrix = cv2.getPerspectiveTransform(np.float32(detection.corners), dst)
        page = cv2.warpPerspective(rgb, matrix, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    else:
        interpolation = cv2.INTER_AREA if out_w < rgb.shape[1] else cv2.INTER_CUBIC
        page = cv2.resize(rgb, (out_w, out_h), interpolation=interpolation)
    del rgb

    gray = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
    skew = cleanup.estimate_skew(gray)
    straightened = skew is not None and _MIN_TILT <= abs(skew) <= _MAX_TILT
    if straightened:
        page = cleanup._rotate(page, skew)
        gray = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)

    background = _background(gray)
    flat_gray = np.clip(gray.astype(np.float32) / background * 255, 0, 255).astype(np.uint8)
    score = sharpness(flat_gray)
    residue = _edge_residue(gray.astype(np.float32) / background) if use_corners else None

    if options.enhance:
        if options.mode == "color":
            channels = [np.clip(page[..., c].astype(np.float32) / _background(page[..., c]) * 255, 0, 255) for c in range(3)]
            work = np.stack(channels, axis=2)
        else:
            work = flat_gray.astype(np.float32)
        lum = flat_gray
        lo = min(float(np.percentile(lum, 0.5)), 110.0)
        # Most of a page is paper: a little below its median brightness becomes pure white.
        hi = max(0.985 * float(np.percentile(lum, 50)), 190.0)
        work = np.clip((work - lo) / max(hi - lo, 1.0), 0, 1) ** 1.15 * 255
        page = work.astype(np.uint8)
    elif options.mode != "color":
        page = gray

    if options.mode != "color" and page.ndim == 3:
        page = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
    # A gentle unsharp mask; it cannot undo camera shake, only crisp up the edges a little.
    blurred = cv2.GaussianBlur(page, (0, 0), 1.0)
    page = cv2.addWeighted(page, 1.4, blurred, -0.4, 0)
    if residue is not None and residue.any():
        page[residue] = 255

    if options.mode == "bw":
        dpi = out_w / (room_w / 72)
        result = Image.fromarray(cleanup._binarize(page, dpi)).convert("1", dither=Image.Dither.NONE)
    else:
        result = Image.fromarray(page)

    # Place it: fill the room exactly when snapped, otherwise fit and centre.
    fit = min(room_w / out_w, room_h / out_h)
    w, h = (room_w, room_h) if snap else (out_w * fit, out_h * fit)
    x, y = (page_size[0] - w) / 2, (page_size[1] - h) / 2
    return Fixed(result, page_size, (x, y, w, h), use_corners, skew, straightened, score)


# ---------------------------------------------------------------- reading inputs


class _Inputs:
    """The photos to fix: the pages of one PDF, or image files."""

    def __init__(self, paths: list[Path], password: str | None, dpi: int):
        if not paths:
            raise DocToolsError("Give a PDF or one or more images")
        for path in paths:
            if not path.is_file():
                raise DocToolsError(f"File not found: {path}")
        pdfs = [p for p in paths if p.suffix.lower() == ".pdf"]
        self.dpi = dpi
        self.reader: PdfReader | None = None
        self.document = None
        if pdfs:
            if len(paths) > 1:
                raise DocToolsError("Give one PDF, or several images, not both or several PDFs")
            self.path = pdfs[0]
            try:
                self.reader = PdfReader(str(self.path))
            except Exception as error:  # noqa: BLE001 - pypdf raises many kinds
                raise DocToolsError(f"Could not read {self.path.name} as a PDF: {error}") from None
            if self.reader.is_encrypted and self.reader.decrypt(password or "") == 0:
                raise DocToolsError(f"{self.path.name} is password protected; pass --password" if not password
                                    else f"Wrong password for {self.path.name}")
            self.count = len(self.reader.pages)
            if not self.count:
                raise DocToolsError(f"{self.path.name} has no pages")
            self.document = cleanup._open_pdfium(self.path, password)
        else:
            unknown = [p.name for p in paths if p.suffix.lower() not in IMAGE_EXTENSIONS]
            if unknown:
                raise DocToolsError(f"Not a PDF or a supported image: {', '.join(unknown)}")
            self.paths = paths
            self.path = paths[0]
            self.count = len(paths)

    def load(self, number: int) -> Image.Image:
        """Photo `number` (1-based), upright, RGB."""
        from PIL import ImageOps, UnidentifiedImageError

        if self.document is None:
            path = self.paths[number - 1]
            try:
                with Image.open(path) as image:
                    image.load()
                    upright = ImageOps.exif_transpose(image)
                    return _to_rgb(upright)
            except (UnidentifiedImageError, OSError) as error:
                raise DocToolsError(f"Could not read {path.name} as an image: {error}") from None
        from doctools.pdf.operations import _original_scan

        page = self.document[number - 1]
        try:
            scan = _original_scan(page)
            if scan is not None:
                try:
                    image = Image.open(io.BytesIO(scan[0]))
                    image.load()
                    return _to_rgb(image)
                except OSError:
                    pass  # e.g. JPEG 2000 without a decoder: render instead
            width, height = page.get_size()
            scale = min(self.dpi / 72, _MAX_RENDER / max(width, height, 1))
            return page.render(scale=scale).to_pil().convert("RGB")
        finally:
            page.close()

    def close(self) -> None:
        if self.document is not None:
            self.document.close()
            self.document = None


def _to_rgb(image: Image.Image) -> Image.Image:
    """RGB copy of any image, transparency flattened onto white."""
    if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode.startswith("I;16"):
        image = image.point(lambda v: v / 256).convert("L")
    return image.convert("RGB")


# ---------------------------------------------------------------- report and writing


@dataclass
class PageReport:
    page: int
    found: bool
    corners: list[list[float]] | None
    perspective: bool
    skew: float | None
    straightened: bool
    sharpness: float | None
    blurry: bool
    width: float
    height: float
    size_name: str
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "page": self.page,
            "page_found": self.found,
            "corners": self.corners,
            "perspective_corrected": self.perspective,
            "skew": self.skew,
            "straightened": self.straightened,
            "sharpness": self.sharpness,
            "blurry": self.blurry,
            "output_size": {
                "name": self.size_name,
                "width_pt": round(self.width, 2),
                "height_pt": round(self.height, 2),
                "orientation": "landscape" if self.width > self.height else "portrait",
            },
            "note": self.note,
        }


_OFF = "perspective correction off"


def _pages_text(pages: list[int]) -> str:
    return ("page " if len(pages) == 1 else "pages ") + ", ".join(str(n) for n in pages)


@dataclass
class Result:
    output: Path
    size: PageSize
    pages: list[PageReport] = field(default_factory=list)

    @property
    def blurry(self) -> list[int]:
        return [p.page for p in self.pages if p.blurry]

    def summary(self) -> str:
        count = len(self.pages)
        parts = [f"fixed {count} page{'' if count == 1 else 's'}"]
        parts.append(f"flattened {sum(p.perspective for p in self.pages)}")
        missing = [p.page for p in self.pages if not p.found and p.note != _OFF]
        if missing:
            parts.append(f"page edges not found on {_pages_text(missing)}")
        parts.append(f"all pages {self.size.label()}")
        if self.blurry:
            parts.append(f"{len(self.blurry)} blurry: {_pages_text(self.blurry)}")
        return "; ".join(parts)

    def json(self) -> str:
        return json.dumps({
            "output": str(self.output),
            "page_size": self.size.label(),
            "summary": self.summary(),
            "pages": [p.as_dict() for p in self.pages],
        }, indent=2)


def _add_page(writer: PdfWriter, fixed: Fixed) -> None:
    page_w, page_h = fixed.page_size
    x, y, w, h = fixed.box
    page = writer.add_blank_page(width=page_w, height=page_h)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(cleanup._encode(fixed.image))})
    })
    content = DecodedStreamObject()
    content.set_data(f"q {w:.4f} 0 0 {h:.4f} {x:.4f} {y:.4f} cm /Im0 Do Q".encode())
    page[NameObject("/Contents")] = writer._add_object(content)


def _report(number: int, detection: Detection | None, fixed: Fixed, options: Options, size: PageSize) -> PageReport:
    if not options.perspective:
        found, corners, note = False, None, _OFF
    else:
        found, corners, note = detection.found, detection.fractions(), detection.note
    return PageReport(
        number, found, corners, fixed.flattened, fixed.skew, fixed.straightened, fixed.sharpness, fixed.blurry,
        fixed.page_size[0], fixed.page_size[1], size.label(), note,
    )


def _workers(count: int) -> int:
    return max(1, min(count, (os.cpu_count() or 2) - 1, 4))


def fix_photos(
    inputs: list[Path],
    output: Path,
    pages: Iterable[int] | None = None,
    options: Options | None = None,
    password: str | None = None,
    progress: Progress = None,
) -> Result:
    """Fix every photo (page of a PDF, or image) and write one PDF with pages of identical size."""
    options = options or Options()
    options.check()
    _cv2()
    source = _Inputs(inputs, password, options.dpi)
    try:
        wanted = sorted(set(pages)) if pages is not None else list(range(1, source.count + 1))
        if any(not 1 <= n <= source.count for n in wanted):
            raise DocToolsError(f"Pages must be between 1 and {source.count}")
        if not wanted:
            raise DocToolsError("No pages to fix")

        # Pass 1 (only when the size depends on the pages): find every page outline.
        detections: dict[int, Detection] = {}
        survey = []
        if options.size == "auto":
            survey = wanted
        elif options.size == "first":
            survey = wanted[:1]
        total = len(survey) + len(wanted)
        step = 0

        def tick() -> None:
            nonlocal step
            step += 1
            if progress:
                progress(step, total)

        workers = _workers(len(wanted))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            if survey:
                pending: deque[tuple[int, Future]] = deque()

                def detect(image: Image.Image) -> Detection:
                    import numpy as np

                    array = np.array(image)
                    if not options.perspective:
                        return Detection(array.shape[1], array.shape[0])
                    return find_page(array)

                for number in survey:
                    pending.append((number, pool.submit(detect, source.load(number))))
                    while len(pending) > workers * 2:
                        n, future = pending.popleft()
                        detections[n] = future.result()
                        tick()
                while pending:
                    n, future = pending.popleft()
                    detections[n] = future.result()
                    tick()
                shapes = [d.shape() for d in detections.values() if d.found] or [d.shape() for d in detections.values()]
                if options.size == "first":
                    shapes = [detections[survey[0]].shape()]
                size = choose_size(options.size, shapes)
            else:
                size = choose_size(options.size, [])

            # Pass 2: fix each page.
            fixed: dict[int, Fixed] = {}
            used: dict[int, Detection | None] = {}
            queue: deque[tuple[int, Future]] = deque()

            def work(number: int, image: Image.Image):
                import numpy as np

                detection = detections.get(number)
                if detection is None and options.perspective:
                    detection = find_page(np.array(image))
                return detection, fix_image(image, detection, size, options)

            def collect() -> None:
                n, future = queue.popleft()
                used[n], fixed[n] = future.result()
                tick()

            for number in wanted:
                queue.append((number, pool.submit(work, number, source.load(number))))
                while len(queue) > workers * 2:
                    collect()
            while queue:
                collect()

        writer = cleanup._new_writer(source.reader) if source.reader is not None else PdfWriter()
        result = Result(output, size)
        for number in wanted:
            _add_page(writer, fixed[number])
            result.pages.append(_report(number, used[number], fixed[number], options, size))
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("wb") as handle:
            writer.write(handle)
        return result
    finally:
        source.close()


# ---------------------------------------------------------------- preview


def _draw_outline(image: Image.Image, corners, colour=(37, 99, 235)) -> Image.Image:
    from PIL import ImageDraw

    image = image.copy()
    draw = ImageDraw.Draw(image)
    width = max(3, round(max(image.size) / 220))
    points = [tuple(p) for p in corners]
    draw.line(points + [points[0]], fill=colour, width=width, joint="curve")
    r = width * 2
    for x, y in points:
        draw.ellipse([x - r, y - r, x + r, y + r], outline=colour, width=width)
    return image


def render_page(fixed: Fixed, height: int) -> Image.Image:
    """The finished page as it appears in the PDF, `height` pixels tall."""
    page_w, page_h = fixed.page_size
    scale = height / page_h
    canvas = Image.new("RGB", (max(1, round(page_w * scale)), height), (255, 255, 255))
    x, y, w, h = fixed.box
    content = fixed.image.convert("RGB").resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)
    # PDF y runs up from the bottom; images are placed from the top.
    canvas.paste(content, (round(x * scale), round((page_h - y - h) * scale)))
    return canvas


def preview(
    inputs: list[Path],
    number: int,
    output: Path,
    options: Options | None = None,
    password: str | None = None,
    height: int = 1400,
) -> PageReport:
    """Write a side-by-side before/after JPEG of one photo, with the detected outline drawn on the "before" side.

    With size "auto" or "first" the page uses the standard size closest to its own shape.
    """
    options = options or Options()
    options.check()
    _cv2()
    source = _Inputs(inputs, password, options.dpi)
    try:
        if not 1 <= number <= source.count:
            raise DocToolsError(f"Page {number} is outside 1-{source.count}")
        image = source.load(number)
    finally:
        source.close()

    import numpy as np

    detection = find_page(np.array(image)) if options.perspective else Detection(image.width, image.height)
    size = choose_size(options.size if options.size in SIZES else "auto", [detection.shape()])
    fixed = fix_image(image, detection, size, options)

    scale = min(1.0, height / image.height)
    before = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.Resampling.LANCZOS)
    if options.perspective and detection.found:
        before = _draw_outline(before, [(x * scale, y * scale) for x, y in detection.corners])
    after = render_page(fixed, before.height)
    gap = max(8, before.width // 40)
    canvas = Image.new("RGB", (before.width + gap + after.width, before.height), (205, 205, 205))
    canvas.paste(before, (0, 0))
    canvas.paste(after, (before.width + gap, 0))
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, "JPEG", quality=85)
    return _report(number, detection, fixed, options, size)
