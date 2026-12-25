from __future__ import annotations

import base64
import json
from typing import Any

import io

from PIL import Image

from converter.detail_trace import trace_parts_with_details
from converter.models import ModelConfig, call_vision_model
from converter.preprocess import PreparedImage
from converter.prompts import (
    REFINE_SYSTEM,
    REFINE_USER,
    SINGLE_PASS_USER,
    STRUCTURE_SYSTEM,
    STRUCTURE_USER,
    TRACE_SYSTEM,
    TRACE_USER,
)
from converter.svg_build import extract_json_object, result_to_svg


def _images_payload(prepared: PreparedImage) -> list[tuple[str, str]]:
    return [
        (prepared.original_mime, base64.b64encode(prepared.original_bytes).decode("ascii")),
        (prepared.enhanced_mime, base64.b64encode(prepared.enhanced_bytes).decode("ascii")),
    ]


async def convert_image(
    prepared: PreparedImage,
    config: ModelConfig,
    mode: str = "two_pass",
    refine: bool = True,
    detail: bool = True,
) -> dict[str, Any]:
    images = _images_payload(prepared)
    logs: list[dict[str, str]] = []
    structure: dict[str, Any] = {}
    parsed: dict[str, Any] = {}
    svg = ""

    if mode == "detail":
        traced = trace_parts_with_details(Image.open(io.BytesIO(prepared.original_bytes)))
        logs.append(
            {
                "stage": "detail",
                "output": (
                    f"零件 {traced.part_count}，外轮廓 {traced.outer_count}，"
                    f"孔 {traced.hole_count}，内部细节 {traced.detail_count}"
                ),
            }
        )
        return {
            "svg": traced.svg,
            "width": prepared.width,
            "height": prepared.height,
            "summary": f"已提取 {traced.part_count} 个零件，并补全内部孔、槽和加强筋",
            "warnings": [],
            "structure": {
                "scene": "仅保留零件",
                "must_draw": ["零件外轮廓", "内部孔槽齿和加强筋"],
                "must_not_draw": ["包装", "文字", "背景"],
            },
            "geometry": {
                "part_count": traced.part_count,
                "outer_count": traced.outer_count,
                "hole_count": traced.hole_count,
                "detail_count": traced.detail_count,
            },
            "logs": logs,
            "preview_original": prepared.preview_original,
            "preview_enhanced": prepared.preview_enhanced,
        }

    if mode == "single_pass":
        prompt = SINGLE_PASS_USER.format(width=prepared.width, height=prepared.height)
        raw = await call_vision_model(config, TRACE_SYSTEM, prompt, images)
        logs.append({"stage": "single_pass", "output": raw})
        svg, parsed = result_to_svg(raw, prepared.width, prepared.height)
    else:
        structure_raw = await call_vision_model(
            config, STRUCTURE_SYSTEM, STRUCTURE_USER, images
        )
        logs.append({"stage": "structure", "output": structure_raw})
        try:
            structure = extract_json_object(structure_raw)
        except Exception:
            structure = {"raw": structure_raw}

        trace_prompt = TRACE_USER.format(
            structure_json=json.dumps(structure, ensure_ascii=False, indent=2),
            width=prepared.width,
            height=prepared.height,
        )
        trace_raw = await call_vision_model(config, TRACE_SYSTEM, trace_prompt, images)
        logs.append({"stage": "trace", "output": trace_raw})
        svg, parsed = result_to_svg(trace_raw, prepared.width, prepared.height)

        if refine:
            refine_prompt = REFINE_USER.format(
                current_json=json.dumps(parsed, ensure_ascii=False, indent=2),
                structure_json=json.dumps(structure, ensure_ascii=False, indent=2),
                width=prepared.width,
                height=prepared.height,
            )
            try:
                refine_raw = await call_vision_model(
                    config, REFINE_SYSTEM, refine_prompt, images
                )
                logs.append({"stage": "refine", "output": refine_raw})
                svg, parsed = result_to_svg(refine_raw, prepared.width, prepared.height)
            except Exception as exc:
                logs.append({"stage": "refine", "output": f"校对跳过：{exc}"})

    if detail:
        try:
            traced = trace_parts_with_details(Image.open(io.BytesIO(prepared.original_bytes)))
            if traced.part_count > 0 and traced.detail_count > 0:
                svg = traced.svg
                parsed = {
                    "summary": f"已按零件提取外轮廓和内部细节，共 {traced.part_count} 个零件",
                    "part_count": traced.part_count,
                    "hole_count": traced.hole_count,
                    "detail_count": traced.detail_count,
                }
                logs.append(
                    {
                        "stage": "detail",
                        "output": (
                            f"零件 {traced.part_count}，外轮廓 {traced.outer_count}，"
                            f"孔 {traced.hole_count}，内部细节 {traced.detail_count}"
                        ),
                    }
                )
        except Exception as exc:
            logs.append({"stage": "detail", "output": f"内部细节提取跳过：{exc}"})

    warnings = []
    if isinstance(parsed.get("warnings"), list):
        warnings.extend(str(item) for item in parsed["warnings"])
    if parsed.get("_build_warnings"):
        warnings.extend(str(item) for item in parsed["_build_warnings"])

    return {
        "svg": svg,
        "width": prepared.width,
        "height": prepared.height,
        "summary": parsed.get("summary") or structure.get("scene") or "",
        "warnings": warnings,
        "structure": structure,
        "geometry": {k: v for k, v in parsed.items() if not str(k).startswith("_")},
        "logs": logs,
        "preview_original": prepared.preview_original,
        "preview_enhanced": prepared.preview_enhanced,
    }
