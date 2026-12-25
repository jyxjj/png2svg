const $ = (id) => document.getElementById(id);

const state = {
  file: null,
  svg: "",
};

function setStatus(text, isError = false) {
  const badge = $("statusBadge");
  badge.textContent = text;
  badge.classList.toggle("error", isError);
}

function configPayload() {
  return {
    provider: $("provider").value,
    base_url: $("baseUrl").value.trim(),
    api_key: $("apiKey").value.trim(),
    model: $("modelName").value.trim(),
    timeout: Number($("timeout").value || 120),
    temperature: Number($("temperature").value || 0.1),
    custom_url: $("customUrl").value.trim(),
    custom_headers: $("customHeaders").value,
    custom_body: $("customBody").value,
    custom_response_path: $("customPath").value.trim() || "choices.0.message.content",
  };
}

function fillConfig(data) {
  if (!data) return;
  $("provider").value = data.provider || "openai";
  $("baseUrl").value = data.base_url || "";
  $("apiKey").value = data.api_key || "";
  $("modelName").value = data.model || "";
  $("timeout").value = data.timeout || 120;
  $("temperature").value = data.temperature ?? 0.1;
  $("customUrl").value = data.custom_url || "";
  $("customHeaders").value = data.custom_headers || "";
  $("customBody").value = data.custom_body || "";
  $("customPath").value = data.custom_response_path || "choices.0.message.content";
  toggleCustom();
}

function toggleCustom() {
  $("customBox").open = $("provider").value === "custom";
}

function showImage(stageId, src) {
  const stage = $(stageId);
  stage.innerHTML = "";
  const img = document.createElement("img");
  img.src = src;
  img.alt = stageId;
  stage.appendChild(img);
}

function showSvg(svg) {
  const stage = $("svgStage");
  stage.innerHTML = svg;
}

async function readError(response) {
  try {
    const data = await response.json();
    return data.detail || JSON.stringify(data);
  } catch {
    return await response.text();
  }
}

async function loadConfig() {
  const response = await fetch("/api/config");
  if (response.ok) fillConfig(await response.json());
}

async function saveConfig() {
  const response = await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(configPayload()),
  });
  if (!response.ok) throw new Error(await readError(response));
  setStatus("配置已保存");
}

async function ping() {
  setStatus("正在测试连接...");
  const response = await fetch("/api/ping", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(configPayload()),
  });
  if (!response.ok) {
    setStatus(await readError(response), true);
    return;
  }
  const data = await response.json();
  setStatus(data.message || "连接成功");
}

async function previewFile(file) {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch("/api/preview", { method: "POST", body: form });
  if (!response.ok) throw new Error(await readError(response));
  const data = await response.json();
  showImage("originalStage", data.preview_original);
  showImage("enhancedStage", data.preview_enhanced);
}

async function onFile(file) {
  if (!file) return;
  state.file = file;
  $("fileName").textContent = `${file.name}  (${Math.round(file.size / 1024)} KB)`;
  $("convertBtn").disabled = false;
  setStatus("正在生成预览...");
  try {
    await previewFile(file);
    setStatus("图片已就绪，可以转换");
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function convert() {
  if (!state.file) return;
  $("convertBtn").disabled = true;
  $("downloadBtn").disabled = true;
  $("copyBtn").disabled = true;
  setStatus("正在调用多模态模型识别并描线...");
  $("progressHint").textContent = "请稍候，模型需要先看原图和增强图。";

  const form = new FormData();
  form.append("file", state.file);
  form.append("config", JSON.stringify(configPayload()));
  form.append("mode", $("mode").value);
  form.append("refine", $("refine").checked ? "true" : "false");
  form.append("detail", $("detail").checked ? "true" : "false");

  try {
    const response = await fetch("/api/convert", { method: "POST", body: form });
    if (!response.ok) throw new Error(await readError(response));
    const data = await response.json();
    state.svg = data.svg || "";
    showImage("originalStage", data.preview_original);
    showImage("enhancedStage", data.preview_enhanced);
    showSvg(state.svg);
    $("resultSummary").textContent = data.summary || "转换完成";
    $("resultWarnings").textContent = (data.warnings || []).join("；");
    $("logBox").textContent = JSON.stringify(
      { structure: data.structure, geometry: data.geometry, logs: data.logs },
      null,
      2
    );
    $("downloadBtn").disabled = !state.svg;
    $("copyBtn").disabled = !state.svg;
    setStatus("转换完成");
    $("progressHint").textContent = "可下载 SVG，或根据原始输出判断是否需要换更强的视觉模型。";
  } catch (error) {
    setStatus(error.message, true);
    $("progressHint").textContent = "转换失败。请检查模型是否支持看图，以及接口地址、模型名是否正确。";
  } finally {
    $("convertBtn").disabled = !state.file;
  }
}

function downloadSvg() {
  if (!state.svg) return;
  const blob = new Blob([state.svg], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const base = (state.file?.name || "trace").replace(/\.[^.]+$/, "");
  link.href = url;
  link.download = `${base}.svg`;
  link.click();
  URL.revokeObjectURL(url);
}

async function copySvg() {
  if (!state.svg) return;
  await navigator.clipboard.writeText(state.svg);
  setStatus("SVG 已复制");
}

$("provider").addEventListener("change", toggleCustom);
$("saveBtn").addEventListener("click", () => saveConfig().catch((error) => setStatus(error.message, true)));
$("pingBtn").addEventListener("click", () => ping().catch((error) => setStatus(error.message, true)));
$("convertBtn").addEventListener("click", convert);
$("downloadBtn").addEventListener("click", downloadSvg);
$("copyBtn").addEventListener("click", copySvg);
$("fileInput").addEventListener("change", (event) => onFile(event.target.files[0]));

const dropzone = $("dropzone");
["dragenter", "dragover"].forEach((name) => {
  dropzone.addEventListener(name, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
});
["dragleave", "drop"].forEach((name) => {
  dropzone.addEventListener(name, (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
  });
});
dropzone.addEventListener("drop", (event) => onFile(event.dataTransfer.files[0]));

loadConfig().catch(() => {});
toggleCustom();
