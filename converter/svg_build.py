from __future__ import annotations

import json
import math
import re
from typing import Any
from xml.sax.saxutils import escape


PATH_TOKEN = re.compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
)
JSON_BLOCK = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
SVG_BLOCK = re.compile(r"<svg[\s\S]*?</svg>", re.IGNORECASE)


class SvgBuildError(ValueError):
    pass


def extract_json_object(text: str) -> dict[str, Any]:
    if not text or not str(text).strip():
        raise SvgBuildError("模型没有返回内容")

    raw = str(text).strip()
    fenced = JSON_BLOCK.search(raw)
    if fenced:
        raw = fenced.group(1).strip()

    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        snippet = raw[start : end + 1]
        try:
            data = json.loads(snippet)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError as exc:
            raise SvgBuildError(f"无法解析模型 JSON：{exc}") from exc

    raise SvgBuildError("模型返回内容里没有可用的 JSON 对象")


def extract_svg_markup(text: str) -> str | None:
    if not text:
        return None
    match = SVG_BLOCK.search(str(text))
    return match.group(0) if match else None


def _num(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _stroke_width(value: Any) -> float:
    width = _num(value, 2.0)
    return _clamp(width, 0.6, 8.0)


def _fmt(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text if text else "0"


def _sanitize_path(d: str, width: int, height: int) -> str:
    if not d or not isinstance(d, str):
        raise SvgBuildError("path 缺少 d 属性")
    tokens = PATH_TOKEN.findall(d)
    if not tokens:
        raise SvgBuildError("path 的 d 属性无效")

    cleaned: list[str] = []
    i = 0
    command = None
    arity = {
        "M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0,
    }

    while i < len(tokens):
        token = tokens[i]
        if token.isalpha():
            command = token
            cleaned.append(token)
            i += 1
            if token.upper() == "Z":
                command = token
            continue
        if command is None:
            raise SvgBuildError("path 必须以命令开头")
        needed = arity.get(command.upper())
        if needed is None:
            raise SvgBuildError(f"不支持的 path 命令：{command}")
        if needed == 0:
            raise SvgBuildError("Z 命令后不能直接跟数字")
        nums = []
        for _ in range(needed):
            if i >= len(tokens) or tokens[i].isalpha():
                raise SvgBuildError("path 参数不完整")
            nums.append(float(tokens[i]))
            i += 1
        cmd = command.upper()
        if cmd in {"M", "L", "T"}:
            nums[0] = _clamp(nums[0], -width, width * 2)
            nums[1] = _clamp(nums[1], -height, height * 2)
        elif cmd == "H":
            nums[0] = _clamp(nums[0], -width, width * 2)
        elif cmd == "V":
            nums[0] = _clamp(nums[0], -height, height * 2)
        elif cmd == "C":
            for idx in range(0, 6, 2):
                nums[idx] = _clamp(nums[idx], -width, width * 2)
                nums[idx + 1] = _clamp(nums[idx + 1], -height, height * 2)
        elif cmd in {"S", "Q"}:
            for idx in range(0, 4, 2):
                nums[idx] = _clamp(nums[idx], -width, width * 2)
                nums[idx + 1] = _clamp(nums[idx + 1], -height, height * 2)
        elif cmd == "A":
            nums[0] = abs(nums[0])
            nums[1] = abs(nums[1])
            nums[5] = _clamp(nums[5], -width, width * 2)
            nums[6] = _clamp(nums[6], -height, height * 2)
        cleaned.extend(_fmt(n) for n in nums)
        if cmd == "M":
            command = "L" if command.isupper() else "l"
    return " ".join(cleaned)


def _polyline_points(points: Any, width: int, height: int) -> str:
    if not isinstance(points, list) or len(points) < 2:
        raise SvgBuildError("polyline 至少需要两个点")
    pairs = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            raise SvgBuildError("polyline 点格式应为 [x, y]")
        x = _clamp(_num(point[0]), -width, width * 2)
        y = _clamp(_num(point[1]), -height, height * 2)
        pairs.append(f"{_fmt(x)},{_fmt(y)}")
    return " ".join(pairs)


def strokes_to_svg(payload: dict[str, Any], width: int, height: int) -> str:
    strokes = payload.get("strokes")
    if not isinstance(strokes, list) or not strokes:
        raise SvgBuildError("结果中没有 strokes")

    elements: list[str] = []
    errors: list[str] = []
    for index, stroke in enumerate(strokes):
        if not isinstance(stroke, dict):
            errors.append(f"第 {index + 1} 条不是对象")
            continue
        kind = str(stroke.get("kind") or stroke.get("type") or "").lower()
        sw = _stroke_width(stroke.get("strokeWidth") or stroke.get("stroke_width"))
        common = (
            f'fill="none" stroke="#111111" stroke-width="{_fmt(sw)}" '
            f'stroke-linecap="round" stroke-linejoin="round"'
        )
        try:
            if kind == "path":
                d = _sanitize_path(str(stroke.get("d") or ""), width, height)
                elements.append(f'<path d="{escape(d)}" {common} />')
            elif kind in {"polyline", "polygon"}:
                pts = _polyline_points(stroke.get("points"), width, height)
                closed = bool(stroke.get("closed")) or kind == "polygon"
                tag = "polygon" if closed else "polyline"
                elements.append(f'<{tag} points="{pts}" {common} />')
            elif kind == "line":
                x1 = _fmt(_clamp(_num(stroke.get("x1")), -width, width * 2))
                y1 = _fmt(_clamp(_num(stroke.get("y1")), -height, height * 2))
                x2 = _fmt(_clamp(_num(stroke.get("x2")), -width, width * 2))
                y2 = _fmt(_clamp(_num(stroke.get("y2")), -height, height * 2))
                elements.append(
                    f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" {common} />'
                )
            elif kind == "circle":
                cx = _fmt(_clamp(_num(stroke.get("cx")), -width, width * 2))
                cy = _fmt(_clamp(_num(stroke.get("cy")), -height, height * 2))
                r = _fmt(max(0.4, abs(_num(stroke.get("r"), 1))))
                elements.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" {common} />')
            elif kind == "ellipse":
                cx = _fmt(_clamp(_num(stroke.get("cx")), -width, width * 2))
                cy = _fmt(_clamp(_num(stroke.get("cy")), -height, height * 2))
                rx = _fmt(max(0.4, abs(_num(stroke.get("rx"), 1))))
                ry = _fmt(max(0.4, abs(_num(stroke.get("ry"), 1))))
                elements.append(
                    f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" {common} />'
                )
            elif kind == "rect":
                x = _fmt(_clamp(_num(stroke.get("x")), -width, width * 2))
                y = _fmt(_clamp(_num(stroke.get("y")), -height, height * 2))
                w = _fmt(max(0.4, abs(_num(stroke.get("width"), 1))))
                h = _fmt(max(0.4, abs(_num(stroke.get("height"), 1))))
                rx = _fmt(max(0.0, abs(_num(stroke.get("rx"), 0))))
                elements.append(
                    f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" {common} />'
                )
            else:
                errors.append(f"第 {index + 1} 条类型无法识别：{kind or '空'}")
        except SvgBuildError as exc:
            errors.append(f"第 {index + 1} 条无效：{exc}")

    if not elements:
        detail = "；".join(errors) if errors else "没有有效线条"
        raise SvgBuildError(detail)

    body = "\n  ".join(elements)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" fill="none">\n  {body}\n</svg>'
    )
    payload["_build_warnings"] = errors
    return svg


def sanitize_svg_markup(svg: str, width: int, height: int) -> str:
    markup = extract_svg_markup(svg) or svg
    markup = re.sub(r"<script[\s\S]*?</script>", "", markup, flags=re.IGNORECASE)
    markup = re.sub(r"on\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", markup, flags=re.IGNORECASE)
    markup = re.sub(r"<image[\s\S]*?>", "", markup, flags=re.IGNORECASE)
    markup = re.sub(r"<foreignObject[\s\S]*?</foreignObject>", "", markup, flags=re.IGNORECASE)
    if "<svg" not in markup.lower():
        raise SvgBuildError("模型没有返回 SVG")

    if "viewBox" not in markup:
        markup = re.sub(
            r"<svg\b",
            f'<svg viewBox="0 0 {width} {height}"',
            markup,
            count=1,
            flags=re.IGNORECASE,
        )
    markup = re.sub(r'\sfill="(?!none)[^"]*"', ' fill="none"', markup, flags=re.IGNORECASE)
    markup = re.sub(r"\sfill='(?!none)[^']*'", " fill='none'", markup, flags=re.IGNORECASE)
    if "stroke=" not in markup:
        markup = markup.replace("<svg", '<svg stroke="#111111"', 1)
    return markup


def result_to_svg(model_text: str, width: int, height: int) -> tuple[str, dict[str, Any]]:
    svg_markup = extract_svg_markup(model_text)
    parsed: dict[str, Any] = {}
    try:
        parsed = extract_json_object(model_text)
    except SvgBuildError:
        parsed = {}

    if parsed.get("strokes"):
        svg = strokes_to_svg(parsed, width, height)
        return svg, parsed
    if parsed.get("svg"):
        svg = sanitize_svg_markup(str(parsed.get("svg")), width, height)
        return svg, parsed
    if svg_markup:
        svg = sanitize_svg_markup(svg_markup, width, height)
        return svg, {"summary": "模型直接返回了 SVG", "raw_svg": True}

    raise SvgBuildError("模型既没有返回 strokes JSON，也没有返回 SVG")
