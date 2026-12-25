import asyncio
import io
import json
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw

from converter.models import ModelConfig
from converter.pipeline import convert_image
from converter.preprocess import prepare_image
from converter.svg_build import extract_json_object, result_to_svg, strokes_to_svg


def make_sample_photo() -> bytes:
    image = Image.new("RGB", (320, 200), (236, 232, 220))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 319, 199), fill=(242, 239, 230))
    draw.rounded_rectangle((40, 78, 280, 122), radius=18, fill=(248, 248, 246), outline=(214, 210, 200))
    draw.ellipse((52, 86, 84, 118), fill=(28, 28, 28))
    draw.ellipse((236, 86, 268, 118), fill=(28, 28, 28))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class ConvertTests(unittest.TestCase):
    def test_prepare_image_keeps_original_and_enhanced(self):
        prepared = prepare_image(make_sample_photo())
        self.assertEqual(prepared.width, 320)
        self.assertEqual(prepared.height, 200)
        self.assertTrue(prepared.preview_original.startswith("data:image/jpeg"))
        self.assertTrue(prepared.preview_enhanced.startswith("data:image/jpeg"))
        self.assertNotEqual(prepared.original_bytes, prepared.enhanced_bytes)

    def test_strokes_become_line_svg(self):
        svg = strokes_to_svg(
            {
                "strokes": [
                    {"kind": "rect", "x": 40, "y": 78, "width": 240, "height": 44, "rx": 18},
                    {"kind": "circle", "cx": 68, "cy": 102, "r": 16},
                    {"kind": "circle", "cx": 252, "cy": 102, "r": 16},
                ]
            },
            320,
            200,
        )
        self.assertIn('fill="none"', svg)
        self.assertIn("<rect", svg)
        self.assertIn("<circle", svg)
        self.assertNotIn("<image", svg)

    def test_extract_json_from_fenced_text(self):
        data = extract_json_object("```json\n{\"summary\":\"ok\",\"strokes\":[]}\n```")
        self.assertEqual(data["summary"], "ok")

    def test_result_to_svg_from_model_json(self):
        text = json.dumps(
            {
                "summary": "白色连杆",
                "strokes": [{"kind": "line", "x1": 10, "y1": 10, "x2": 80, "y2": 10}],
            }
        )
        svg, parsed = result_to_svg(text, 100, 40)
        self.assertIn("<line", svg)
        self.assertEqual(parsed["summary"], "白色连杆")

    def test_two_pass_pipeline_with_mocked_model(self):
        prepared = prepare_image(make_sample_photo())
        responses = [
            json.dumps(
                {
                    "scene": "泡沫上的白色连杆",
                    "must_draw": ["连杆外形", "两端圆孔"],
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "summary": "画出白色连杆和两端孔",
                    "warnings": [],
                    "viewBox": [0, 0, 320, 200],
                    "strokes": [
                        {
                            "kind": "rect",
                            "x": 40,
                            "y": 78,
                            "width": 240,
                            "height": 44,
                            "rx": 18,
                        },
                        {"kind": "circle", "cx": 68, "cy": 102, "r": 16},
                        {"kind": "circle", "cx": 252, "cy": 102, "r": 16},
                    ],
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "summary": "校对后保留完整连杆",
                    "warnings": [],
                    "viewBox": [0, 0, 320, 200],
                    "strokes": [
                        {
                            "kind": "rect",
                            "x": 40,
                            "y": 78,
                            "width": 240,
                            "height": 44,
                            "rx": 18,
                        },
                        {"kind": "circle", "cx": 68, "cy": 102, "r": 16},
                        {"kind": "circle", "cx": 252, "cy": 102, "r": 16},
                    ],
                },
                ensure_ascii=False,
            ),
        ]

        async def fake_call(*_args, **_kwargs):
            return responses.pop(0)

        with patch("converter.pipeline.call_vision_model", new=AsyncMock(side_effect=fake_call)):
            result = asyncio.run(
                convert_image(
                    prepared,
                    ModelConfig(provider="openai", base_url="http://example", model="demo"),
                    mode="two_pass",
                    refine=True,
                )
            )

        self.assertIn("<rect", result["svg"])
        self.assertEqual(result["summary"], "校对后保留完整连杆")
        self.assertEqual(len(result["logs"]), 3)


if __name__ == "__main__":
    unittest.main()
