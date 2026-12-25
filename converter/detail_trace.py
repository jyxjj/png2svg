from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from PIL import Image, ImageEnhance, ImageFilter, ImageOps


SCALE = 4


@dataclass
class TraceResult:
    svg: str
    width: int
    height: int
    part_count: int
    outer_count: int
    hole_count: int
    detail_count: int


def _is_part(r: int, g: int, b: int) -> bool:
    mx, mn = max(r, g, b), min(r, g, b)
    sat = 0 if mx == 0 else (mx - mn) / mx
    val = mx / 255.0
    white = val >= 0.74 and sat <= 0.22 and mn >= 138
    yellow = r >= 210 and g >= 175 and (g - b) >= 42 and (r - b) >= 42
    return white or yellow


def _n4(x: int, y: int):
    return ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))


def _n8(x: int, y: int):
    return (
        (x + 1, y),
        (x - 1, y),
        (x, y + 1),
        (x, y - 1),
        (x + 1, y + 1),
        (x + 1, y - 1),
        (x - 1, y + 1),
        (x - 1, y - 1),
    )


def _flood(mask, visited, start, w, h):
    q = deque([start])
    visited[start[1]][start[0]] = True
    cells = []
    while q:
        x, y = q.popleft()
        cells.append((x, y))
        for nx, ny in _n4(x, y):
            if 0 <= nx < w and 0 <= ny < h and mask[ny][nx] and not visited[ny][nx]:
                visited[ny][nx] = True
                q.append((nx, ny))
    return cells


def _rdp(points, epsilon):
    if len(points) < 3:
        return points

    def dist(p, a, b):
        ax, ay = a
        bx, by = b
        px, py = p
        dx, dy = bx - ax, by - ay
        if dx == 0 and dy == 0:
            return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        qx, qy = ax + t * dx, ay + t * dy
        return ((px - qx) ** 2 + (py - qy) ** 2) ** 0.5

    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        start, end = stack.pop()
        best_d, best_i = -1.0, None
        for i in range(start + 1, end):
            d = dist(points[i], points[start], points[end])
            if d > best_d:
                best_d, best_i = d, i
        if best_i is not None and best_d > epsilon:
            keep.add(best_i)
            stack.append((start, best_i))
            stack.append((best_i, end))
    return [points[i] for i in sorted(keep)]


def _trace_contour(cmask, w, h):
    start = None
    for y in range(h):
        xs = [x for x in range(w) if cmask[y][x]]
        if xs:
            start = (xs[0], y)
            break
    if not start:
        return []
    dirs = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
    contour = [start]
    x, y = start
    prev = 0
    for _ in range(w * h * 4):
        moved = False
        for i in range(8):
            nd = (prev + 6 + i) % 8
            nx, ny = x + dirs[nd][0], y + dirs[nd][1]
            if 0 <= nx < w and 0 <= ny < h and cmask[ny][nx]:
                x, y, prev = nx, ny, nd
                contour.append((x, y))
                moved = True
                break
        if not moved:
            break
        if (x, y) == start and len(contour) > 12:
            break
    return contour


def _fmt(v: float) -> str:
    text = f"{v:.2f}".rstrip("0").rstrip(".")
    return text if text else "0"


def _path_from_points(points, scale, epsilon, closed):
    if len(points) < (8 if closed else 4):
        return ""
    pts = _rdp(points, epsilon)
    if len(pts) < 2:
        return ""
    cmds = [f"M {_fmt(pts[0][0] / scale)} {_fmt(pts[0][1] / scale)}"]
    cmds.extend(f"L {_fmt(x / scale)} {_fmt(y / scale)}" for x, y in pts[1:])
    if closed:
        cmds.append("Z")
    return " ".join(cmds)


def _neighbors_on(mask, x, y, w, h):
    out = []
    for nx, ny in _n8(x, y):
        if 0 <= nx < w and 0 <= ny < h and mask[ny][nx]:
            out.append((nx, ny))
    return out


def _zhang_suen(mask, w, h):
    img = [row[:] for row in mask]
    changed = True
    while changed:
        changed = False
        for step in (0, 1):
            remove = []
            for y in range(1, h - 1):
                for x in range(1, w - 1):
                    if not img[y][x]:
                        continue
                    p2 = img[y - 1][x]
                    p3 = img[y - 1][x + 1]
                    p4 = img[y][x + 1]
                    p5 = img[y + 1][x + 1]
                    p6 = img[y + 1][x]
                    p7 = img[y + 1][x - 1]
                    p8 = img[y][x - 1]
                    p9 = img[y - 1][x - 1]
                    vals = [p2, p3, p4, p5, p6, p7, p8, p9]
                    bp = sum(1 for v in vals if v)
                    if bp < 2 or bp > 6:
                        continue
                    seq = vals + [p2]
                    ap = sum(1 for i in range(8) if (not seq[i]) and seq[i + 1])
                    if ap != 1:
                        continue
                    if step == 0:
                        if p2 and p4 and p6:
                            continue
                        if p4 and p6 and p8:
                            continue
                    else:
                        if p2 and p4 and p8:
                            continue
                        if p2 and p6 and p8:
                            continue
                    remove.append((x, y))
            if remove:
                changed = True
                for x, y in remove:
                    img[y][x] = False
    return img


def _trace_skeleton(skel, w, h):
    unused = {(x, y) for y in range(h) for x in range(w) if skel[y][x]}
    polylines = []

    def walk(start, nxt):
        line = [start, nxt]
        unused.discard(start)
        unused.discard(nxt)
        prev, cur = start, nxt
        while True:
            cand = [p for p in _neighbors_on(skel, cur[0], cur[1], w, h) if p != prev]
            cand = [p for p in cand if p in unused or p == start]
            if not cand:
                break
            # Prefer continuing forward.
            cand.sort(key=lambda p: abs(p[0] - cur[0]) + abs(p[1] - cur[1]))
            nxtp = cand[0]
            if nxtp == start:
                line.append(start)
                break
            if nxtp not in unused:
                break
            unused.discard(nxtp)
            line.append(nxtp)
            prev, cur = cur, nxtp
            if len(_neighbors_on(skel, cur[0], cur[1], w, h)) != 2:
                break
        return line

    endpoints = [
        p
        for p in list(unused)
        if len(_neighbors_on(skel, p[0], p[1], w, h)) == 1
    ]
    for start in endpoints:
        if start not in unused:
            continue
        nbrs = [p for p in _neighbors_on(skel, start[0], start[1], w, h) if p in unused]
        if not nbrs:
            unused.discard(start)
            continue
        polylines.append(walk(start, nbrs[0]))

    while unused:
        start = unused.pop()
        nbrs = _neighbors_on(skel, start[0], start[1], w, h)
        if not nbrs:
            continue
        unused.add(start)
        polylines.append(walk(start, nbrs[0]))
    return [line for line in polylines if len(line) >= 5]


def _percentile(values, p):
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100) * (len(ordered) - 1)))))
    return ordered[idx]


def _crop_mask(mask, x0, y0, x1, y1):
    cw, ch = x1 - x0 + 1, y1 - y0 + 1
    out = [[False] * cw for _ in range(ch)]
    for y in range(ch):
        for x in range(cw):
            out[y][x] = mask[y0 + y][x0 + x]
    return out, cw, ch


def _offset_points(points, x0, y0):
    return [(x + x0, y + y0) for x, y in points]


def _local_detail_mask(gray, interior, x0, y0, x1, y1):
    crop = gray.crop((x0, y0, x1 + 1, y1 + 1))
    crop = ImageOps.autocontrast(crop, cutoff=1)
    crop = ImageEnhance.Contrast(crop).enhance(1.8)
    crop = crop.filter(ImageFilter.GaussianBlur(radius=1.0))
    cw, ch = crop.size
    mag = _sobel_mag(crop, cw, ch)
    values = []
    for y in range(ch):
        for x in range(cw):
            if interior[y0 + y][x0 + x]:
                values.append(mag[y][x])
    if len(values) < 30:
        return None, 0, 0
    thr = max(22, _percentile(values, 73))
    edge = [[False] * cw for _ in range(ch)]
    for y in range(ch):
        for x in range(cw):
            if interior[y0 + y][x0 + x] and mag[y][x] >= thr:
                edge[y][x] = True
    edge = _dilate(edge, cw, ch, 1)
    edge = _erode(edge, cw, ch, 1)
    for y in range(ch):
        for x in range(cw):
            if edge[y][x] and not interior[y0 + y][x0 + x]:
                edge[y][x] = False
    return edge, cw, ch


def _sobel_mag(gray, w, h):
    mag = [[0] * w for _ in range(h)]
    px = gray.load()
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            gx = (
                -px[x - 1, y - 1]
                + px[x + 1, y - 1]
                - 2 * px[x - 1, y]
                + 2 * px[x + 1, y]
                - px[x - 1, y + 1]
                + px[x + 1, y + 1]
            )
            gy = (
                -px[x - 1, y - 1]
                - 2 * px[x, y - 1]
                - px[x + 1, y - 1]
                + px[x - 1, y + 1]
                + 2 * px[x, y + 1]
                + px[x + 1, y + 1]
            )
            mag[y][x] = abs(gx) + abs(gy)
    return mag


def _erode(mask, w, h, rounds=1):
    cur = mask
    for _ in range(rounds):
        nxt = [[False] * w for _ in range(h)]
        for y in range(h):
            for x in range(w):
                if not cur[y][x]:
                    continue
                if all(0 <= nx < w and 0 <= ny < h and cur[ny][nx] for nx, ny in _n4(x, y)):
                    nxt[y][x] = True
        cur = nxt
    return cur


def _dilate(mask, w, h, rounds=1):
    cur = mask
    for _ in range(rounds):
        nxt = [row[:] for row in cur]
        for y in range(h):
            for x in range(w):
                if cur[y][x]:
                    continue
                if any(0 <= nx < w and 0 <= ny < h and cur[ny][nx] for nx, ny in _n4(x, y)):
                    nxt[y][x] = True
        cur = nxt
    return cur


def _fill_holes(cmask, w, h, bbox):
    x0, y0, x1, y1 = bbox
    reach = [[False] * w for _ in range(h)]
    q = deque()
    for x in range(x0, x1 + 1):
        for y in (y0, y1):
            if not cmask[y][x] and not reach[y][x]:
                reach[y][x] = True
                q.append((x, y))
    for y in range(y0, y1 + 1):
        for x in (x0, x1):
            if not cmask[y][x] and not reach[y][x]:
                reach[y][x] = True
                q.append((x, y))
    while q:
        x, y = q.popleft()
        for nx, ny in _n4(x, y):
            if x0 <= nx <= x1 and y0 <= ny <= y1 and not cmask[ny][nx] and not reach[ny][nx]:
                reach[ny][nx] = True
                q.append((nx, ny))
    filled = [row[:] for row in cmask]
    holes = []
    seen = [[False] * w for _ in range(h)]
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if cmask[y][x] or reach[y][x] or seen[y][x]:
                continue
            cells = []
            hq = deque([(x, y)])
            seen[y][x] = True
            while hq:
                cx, cy = hq.popleft()
                cells.append((cx, cy))
                filled[cy][cx] = True
                for nx, ny in _n4(cx, cy):
                    if x0 <= nx <= x1 and y0 <= ny <= y1 and not cmask[ny][nx] and not reach[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx] = True
                        hq.append((nx, ny))
            if len(cells) >= 18:
                holes.append(cells)
    return filled, holes


def trace_parts_with_details(image: Image.Image) -> TraceResult:
    src = image.convert("RGB")
    width, height = src.size
    hi = src.resize((width * SCALE, height * SCALE), Image.Resampling.LANCZOS)
    hi = hi.filter(ImageFilter.MedianFilter(3))
    w, h = hi.size
    px = hi.load()

    mask = [[False] * w for _ in range(h)]
    y0 = int(h * 0.30)
    y1 = int(h * 0.64)
    x0 = int(w * 0.04)
    x1 = int(w * 0.96)
    for y in range(y0, y1):
        for x in range(x0, x1):
            mask[y][x] = _is_part(*px[x, y])

    mask = _dilate(_erode(mask, w, h, 1), w, h, 1)
    split_mask = _erode(mask, w, h, 2)

    visited = [[False] * w for _ in range(h)]
    claimed = [[False] * w for _ in range(h)]
    components = []
    min_area = 70 * SCALE * SCALE // 4
    for y in range(h):
        for x in range(w):
            if split_mask[y][x] and not visited[y][x]:
                seed = _flood(split_mask, visited, (x, y), w, h)
                if len(seed) < min_area:
                    continue
                cells = []
                q = deque()
                for sx, sy in seed:
                    if claimed[sy][sx]:
                        continue
                    claimed[sy][sx] = True
                    cells.append((sx, sy))
                    q.append((sx, sy))
                while q:
                    cx, cy = q.popleft()
                    for nx, ny in _n4(cx, cy):
                        if 0 <= nx < w and 0 <= ny < h and mask[ny][nx] and not claimed[ny][nx]:
                            claimed[ny][nx] = True
                            cells.append((nx, ny))
                            q.append((nx, ny))
                if len(cells) >= min_area:
                    components.append(cells)

    gray = ImageOps.grayscale(hi)

    outer_paths = []
    hole_paths = []
    detail_paths = []

    for cells in components:
        xs = [p[0] for p in cells]
        ys = [p[1] for p in cells]
        bx0, bx1 = max(0, min(xs) - 3), min(w - 1, max(xs) + 3)
        by0, by1 = max(0, min(ys) - 3), min(h - 1, max(ys) + 3)
        cmask = [[False] * w for _ in range(h)]
        for x, y in cells:
            cmask[y][x] = True
        filled, holes = _fill_holes(cmask, w, h, (bx0, by0, bx1, by1))

        outer = _path_from_points(_trace_contour(filled, w, h), SCALE, 1.15, True)
        if outer:
            outer_paths.append(outer)

        for hole in holes:
            hmask = [[False] * w for _ in range(h)]
            for hx, hy in hole:
                hmask[hy][hx] = True
            hp = _path_from_points(_trace_contour(hmask, w, h), SCALE, 0.9, True)
            if hp:
                hole_paths.append(hp)

        interior = _erode(filled, w, h, 2)
        edge, cw, ch = _local_detail_mask(gray, interior, bx0, by0, bx1, by1)
        if not edge:
            continue
        skel = _zhang_suen(edge, cw, ch)
        for line in _trace_skeleton(skel, cw, ch):
            if len(line) < 8:
                continue
            dp = _path_from_points(_offset_points(line, bx0, by0), SCALE, 0.8, False)
            if dp:
                detail_paths.append(dp)

    def stroke_block(paths, width_px):
        return "\n  ".join(
            f'<path d="{d}" fill="none" stroke="#111111" stroke-width="{width_px}" '
            f'stroke-linecap="round" stroke-linejoin="round" />'
            for d in paths
        )

    chunks = []
    if outer_paths:
        chunks.append('  <g id="outers" data-role="outer">\n  ' + stroke_block(outer_paths, 2.05) + "\n  </g>")
    if hole_paths:
        chunks.append('  <g id="holes" data-role="hole">\n  ' + stroke_block(hole_paths, 1.35) + "\n  </g>")
    if detail_paths:
        chunks.append('  <g id="details" data-role="detail">\n  ' + stroke_block(detail_paths, 0.9) + "\n  </g>")

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" fill="none">\n'
        + "\n".join(chunks)
        + "\n</svg>\n"
    )
    return TraceResult(
        svg=svg,
        width=width,
        height=height,
        part_count=len(components),
        outer_count=len(outer_paths),
        hole_count=len(hole_paths),
        detail_count=len(detail_paths),
    )
