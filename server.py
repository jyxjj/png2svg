from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from converter.models import ModelConfig, ModelError, ping_model
from converter.pipeline import convert_image
from converter.preprocess import prepare_image
from converter.svg_build import SvgBuildError

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA = ROOT / "data"
CONFIG_PATH = DATA / "config.json"

DATA.mkdir(exist_ok=True)

app = FastAPI(title="实物图转 SVG", version="1.0.0")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_config(data: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/config")
async def get_config() -> dict:
    return load_config()


@app.post("/api/config")
async def update_config(payload: dict) -> dict:
    current = load_config()
    current.update(payload or {})
    save_config(current)
    return {"ok": True}


@app.post("/api/ping")
async def ping(payload: dict) -> dict:
    config = ModelConfig.from_dict(payload)
    try:
        message = await ping_model(config)
    except ModelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "message": message}


@app.post("/api/preview")
async def preview(file: UploadFile = File(...)) -> dict:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="没有收到图片")
    try:
        prepared = prepare_image(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法读取图片：{exc}") from exc
    return {
        "width": prepared.width,
        "height": prepared.height,
        "preview_original": prepared.preview_original,
        "preview_enhanced": prepared.preview_enhanced,
    }


@app.post("/api/convert")
async def convert(
    file: UploadFile = File(...),
    config: str = Form("{}"),
    mode: str = Form("two_pass"),
    refine: str = Form("true"),
    detail: str = Form("true"),
) -> dict:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="没有收到图片")
    try:
        config_data = json.loads(config or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="模型配置不是合法 JSON") from exc

    model_config = ModelConfig.from_dict(config_data)
    try:
        prepared = prepare_image(raw)
        result = await convert_image(
            prepared,
            model_config,
            mode=mode if mode in {"two_pass", "single_pass", "detail"} else "two_pass",
            refine=str(refine).lower() in {"1", "true", "yes", "on"},
            detail=str(detail).lower() in {"1", "true", "yes", "on"},
        )
    except ModelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SvgBuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"转换失败：{exc}") from exc
    return result


if __name__ == "__main__":
    import uvicorn
    import webbrowser
    from threading import Timer

    Timer(1.0, lambda: webbrowser.open("http://127.0.0.1:8788")).start()
    uvicorn.run("server:app", host="127.0.0.1", port=8788, reload=False)
