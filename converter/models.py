from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx


class ModelError(RuntimeError):
    pass


@dataclass
class ModelConfig:
    provider: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = ""
    timeout: float = 120.0
    temperature: float = 0.1
    extra_headers: dict[str, str] = field(default_factory=dict)
    custom_url: str = ""
    custom_headers: str = ""
    custom_body: str = ""
    custom_response_path: str = "choices.0.message.content"

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ModelConfig":
        data = data or {}
        headers = data.get("extra_headers") or {}
        if isinstance(headers, str):
            headers = json.loads(headers) if headers.strip() else {}
        return cls(
            provider=str(data.get("provider") or "openai").strip().lower(),
            base_url=str(data.get("base_url") or "").strip().rstrip("/"),
            api_key=str(data.get("api_key") or "").strip(),
            model=str(data.get("model") or "").strip(),
            timeout=float(data.get("timeout") or 120),
            temperature=float(data.get("temperature") if data.get("temperature") is not None else 0.1),
            extra_headers={str(k): str(v) for k, v in dict(headers).items()},
            custom_url=str(data.get("custom_url") or "").strip(),
            custom_headers=str(data.get("custom_headers") or ""),
            custom_body=str(data.get("custom_body") or ""),
            custom_response_path=str(
                data.get("custom_response_path") or "choices.0.message.content"
            ).strip(),
        )

    def public_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.model,
            "timeout": self.timeout,
            "temperature": self.temperature,
            "extra_headers": self.extra_headers,
            "custom_url": self.custom_url,
            "custom_headers": self.custom_headers,
            "custom_body": self.custom_body,
            "custom_response_path": self.custom_response_path,
        }


def _dig(data: Any, path: str) -> Any:
    current = data
    if not path:
        return current
    for part in path.split("."):
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise ModelError(f"无法按路径读取响应：{path}")
    return current


def _content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks = []
        for item in content:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                if item.get("type") in {None, "text", "output_text"}:
                    chunks.append(str(item.get("text") or item.get("content") or ""))
        return "\n".join(chunk for chunk in chunks if chunk)
    if isinstance(content, dict):
        return str(content.get("text") or content.get("content") or json.dumps(content, ensure_ascii=False))
    return str(content)


def _auth_headers(config: ModelConfig) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    headers.update(config.extra_headers)
    if config.api_key and "Authorization" not in headers:
        headers["Authorization"] = f"Bearer {config.api_key}"
    return headers


def _openai_messages(
    system: str,
    prompt: str,
    images: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    user_content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for mime, b64 in images:
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            }
        )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]


async def _post_json(url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> Any:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise ModelError(f"请求模型失败：{exc}") from exc
    if response.status_code >= 400:
        detail = response.text[:800]
        raise ModelError(f"模型接口返回 {response.status_code}：{detail}")
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise ModelError(f"模型接口没有返回 JSON：{response.text[:400]}") from exc


def _render_template(template: str, mapping: dict[str, str]) -> str:
    rendered = template
    for key, value in mapping.items():
        rendered = rendered.replace("{{" + key + "}}", value)
    return rendered


async def call_vision_model(
    config: ModelConfig,
    system: str,
    prompt: str,
    images: list[tuple[str, str]],
) -> str:
    if not config.model and config.provider != "custom":
        raise ModelError("请先填写模型名称")
    if config.provider != "custom" and not config.base_url:
        raise ModelError("请先填写接口地址")

    if config.provider == "openai":
        url = f"{config.base_url}/chat/completions"
        body = {
            "model": config.model,
            "temperature": config.temperature,
            "messages": _openai_messages(system, prompt, images),
        }
        data = await _post_json(url, _auth_headers(config), body, config.timeout)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelError(f"无法读取 OpenAI 兼容响应：{json.dumps(data, ensure_ascii=False)[:500]}") from exc
        text = _content_to_text(content)
        if not text.strip():
            raise ModelError("模型返回了空内容")
        return text

    if config.provider == "ollama":
        url = f"{config.base_url}/api/chat"
        body = {
            "model": config.model,
            "stream": False,
            "options": {"temperature": config.temperature},
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": prompt,
                    "images": [b64 for _, b64 in images],
                },
            ],
        }
        data = await _post_json(url, _auth_headers(config), body, config.timeout)
        text = _content_to_text((data.get("message") or {}).get("content") or data.get("response"))
        if not text.strip():
            raise ModelError("Ollama 返回了空内容")
        return text

    if config.provider == "custom":
        if not config.custom_url and not config.base_url:
            raise ModelError("自定义接口需要填写请求地址")
        image_data_url = f"data:{images[0][0]};base64,{images[0][1]}" if images else ""
        mapping = {
            "base_url": config.base_url,
            "api_key": config.api_key,
            "model": config.model,
            "system": json.dumps(system, ensure_ascii=False)[1:-1],
            "prompt": json.dumps(prompt, ensure_ascii=False)[1:-1],
            "image_data_url": image_data_url,
            "image_base64": images[0][1] if images else "",
            "image_mime": images[0][0] if images else "",
            "enhanced_data_url": (
                f"data:{images[1][0]};base64,{images[1][1]}" if len(images) > 1 else image_data_url
            ),
            "enhanced_base64": images[1][1] if len(images) > 1 else (images[0][1] if images else ""),
        }
        url = _render_template(config.custom_url or config.base_url, mapping)
        headers = _auth_headers(config)
        if config.custom_headers.strip():
            try:
                custom_headers = json.loads(_render_template(config.custom_headers, mapping))
            except json.JSONDecodeError as exc:
                raise ModelError(f"自定义请求头不是合法 JSON：{exc}") from exc
            headers.update({str(k): str(v) for k, v in custom_headers.items()})
        if not config.custom_body.strip():
            raise ModelError("自定义接口需要填写请求体模板")
        try:
            body = json.loads(_render_template(config.custom_body, mapping))
        except json.JSONDecodeError as exc:
            raise ModelError(f"自定义请求体不是合法 JSON：{exc}") from exc
        data = await _post_json(url, headers, body, config.timeout)
        try:
            content = _dig(data, config.custom_response_path)
        except Exception as exc:
            raise ModelError(f"无法按路径读取自定义响应：{exc}") from exc
        text = _content_to_text(content)
        if not text.strip():
            raise ModelError("自定义接口返回了空内容")
        return text

    raise ModelError(f"不支持的接口类型：{config.provider}")


async def ping_model(config: ModelConfig) -> str:
    if config.provider == "ollama":
        url = f"{config.base_url}/api/tags"
        try:
            async with httpx.AsyncClient(timeout=min(config.timeout, 20)) as client:
                response = await client.get(url, headers=_auth_headers(config))
        except httpx.HTTPError as exc:
            raise ModelError(f"无法连接 Ollama：{exc}") from exc
        if response.status_code >= 400:
            raise ModelError(f"Ollama 返回 {response.status_code}：{response.text[:300]}")
        names = [item.get("name") for item in response.json().get("models", [])]
        if config.model and config.model not in names and not any(
            str(name).startswith(config.model) for name in names
        ):
            return f"已连接 Ollama，但列表中没有看到模型 {config.model}。当前模型：{', '.join(names[:12]) or '无'}"
        return "Ollama 连接成功"

    if config.provider == "openai":
        url = f"{config.base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=min(config.timeout, 20)) as client:
                response = await client.get(url, headers=_auth_headers(config))
        except httpx.HTTPError as exc:
            raise ModelError(f"无法连接接口：{exc}") from exc
        if response.status_code >= 400:
            # Some compatible servers do not expose /models; treat 404 as reachable.
            if response.status_code in {404, 405}:
                return "接口可访问，但该服务未提供 /models 列表，可直接尝试转换"
            raise ModelError(f"接口返回 {response.status_code}：{response.text[:300]}")
        return "OpenAI 兼容接口连接成功"

    return "自定义接口已保存，请直接上传图片做一次转换测试"
