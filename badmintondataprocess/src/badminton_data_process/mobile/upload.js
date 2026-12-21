"use strict";
const $ = id => document.getElementById(id);
const meter = document.querySelector("progress");
const mib = n => (n / 1048576).toFixed(2) + " MiB";
let token = "", health, active, current, previewUrl, retries = 0;
const selected = () => $("file").files[0];

function message(text, error = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}

function controls() {
  $("auth").hidden = !!token;
  $("panel").hidden = $("logout").hidden = !token;
  for (const id of ["signin", "file", "logout", "refresh", "show"]) $(id).disabled = !!active;
  $("go").disabled = !!active || !selected();
  $("pause").disabled = !active;
  $("pending").hidden = !token || !!active || (!$("list").childElementCount && (!current || current.state === "ready"));
}

function reset() {
  current = null;
  $("result").hidden = $("preview").hidden = true;
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  $("preview").removeAttribute("src");
  $("key").textContent = "";
  $("name").textContent = selected()?.name || "尚未选择";
  $("detail").textContent = selected() ? mib(selected().size) : "大文件建议连接 Wi-Fi。暂停后可在 48 小时内续传。";
  $("percent").textContent = "";
  meter.value = 0;
  $("go").textContent = "开始上传";
  message("");
  controls();
}

function clearAccount() {
  token = "";
  $("list").replaceChildren();
  $("file").value = "";
  $("password").value = "";
  reset();
}

async function run(action) {
  if (active) return;
  const controller = active = new AbortController();
  retries = 0;
  controls();
  message("正在连接…");
  try {
    await action(controller.signal);
  } catch (e) {
    const paused = controller.signal.aborted;
    controller.abort();
    if (e.status === 401) clearAccount();
    else if (current && current.state !== "ready") renderList([current]);
    message(paused ? "已暂停。再次开始会核对服务器进度，后台处理会继续。" : e.message, !paused);
  } finally {
    active = null;
    controls();
  }
}

function wait(ms, signal) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const id = setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, ms);
    function cancel() { clearTimeout(id); reject(signal.reason); }
    signal.addEventListener("abort", cancel, {once: true});
  });
}

async function call(signal, path, method = "GET", body, hash, image = false, permit = null) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (permit) headers["X-BBA-Permit"] = permit;
  if (hash) {
    headers["Content-Type"] = "application/octet-stream";
    headers["X-Part-SHA256"] = hash;
  } else if (body) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const attempts = permit ? 2 : (path.startsWith("/auth/") ? 1 : 8);
  for (let n = 0; n < attempts; n++) {
    signal.throwIfAborted();
    const req = new AbortController();
    const cancel = () => req.abort();
    signal.addEventListener("abort", cancel, {once: true});
    const timer = setTimeout(cancel, permit ? 70000 : (hash || image ? 165000 : 30000));
    let backoff = 0, reason = "网络连接中断";
    try {
      const response = await fetch("/api/v1" + path, {
        method, body, headers, signal: req.signal, redirect: "error", cache: "no-store"
      });
      if (response.status === 204) return;
      if (response.ok) return await (image ? response.blob() : response.json());
      const error = (await response.json().catch(() => ({}))).error;
      reason = error?.message || "HTTP " + response.status;
      if (error?.retryable === false || ![408,425,429,500,502,503,504].includes(response.status)) {
        throw Object.assign(new Error(reason), {status: response.status, code: error?.code});
      }
      backoff = Number(response.headers.get("Retry-After")) * 1000 || 0;
    } catch (e) {
      signal.throwIfAborted();
      if (e.status) throw e;
    } finally {
      clearTimeout(timer);
      signal.removeEventListener("abort", cancel);
    }
    if (n === attempts - 1) throw new Error(reason + "。请稍后重试。");
    retries++;
    message(reason + "，正在重试（" + (n + 1) + "/" + (attempts - 1) + "）");
    await wait(Math.max(backoff, Math.random() * Math.min(30000, 1000 * 2 ** n) + 250), signal);
  }
}

async function refresh(signal) {
  const rows = await call(signal, "/transfers");
  renderList(rows);
}

function renderList(rows) {
  $("list").replaceChildren();
  for (const row of rows) {
    const line = document.createElement("div");
    line.className = "row";
    line.dataset.id = row.transfer_id;
    const text = document.createElement("span");
    const button = document.createElement("button");
    const ep = "/transfers/" + row.transfer_id;
    const working = ["processing","queued"].includes(row.state);
    text.textContent = row.file_name + " · " + row.received.length + "/" + row.parts +
      (row.error_code ? " · " + row.error_code : "");
    button.textContent = working ? "查看进度" : "取消上传";
    button.onclick = () => {
      if (working) return run(async s => {
        $("file").value = "";
        reset();
        await monitor(s, await call(s, ep));
      });
      if (!confirm("删除已上传的分片？\n" + row.file_name)) return;
      run(async s => {
        await call(s, ep, "DELETE");
        if (current?.transfer_id === row.transfer_id) reset();
        await refresh(s);
        message("已取消该上传。");
      });
    };
    line.append(text, button);
    $("list").append(line);
  }
}

function progress(sent, total, detail) {
  meter.value = sent / total;
  $("percent").textContent = (100 * meter.value).toFixed(1) + "%";
  $("detail").textContent = detail;
}

async function fingerprint(file, signal) {
  const hasher = await hashwasm.createSHA256();
  const step = 4 * 1048576;
  message("正在核对本地文件…");
  for (let start = 0; start < file.size; start += step) {
    signal.throwIfAborted();
    hasher.update(new Uint8Array(await file.slice(start, start + step).arrayBuffer()));
    progress(Math.min(file.size, start + step), file.size, "计算整份视频的 SHA-256");
  }
  return hasher.digest("hex");
}

async function sendMissing(signal, row, file) {
  const seen = new Set(row.received);
  const missing = Array.from({length: row.parts}, (_, i) => i).filter(i => !seen.has(i));
  let next = 0, sent = row.received_bytes;
  const started = performance.now();
  let fast = Boolean(row.edge_permit), failures = 0;
  const lanes = fast ? Math.min(12, Math.max(1, row.parallelism || 3)) : 3;
  const normal = [Promise.resolve(), Promise.resolve(), Promise.resolve()];
  let slot = 0;
  async function put(i, bytes, hash) {
    if (fast) {
      try {
        const receipt = await call(signal, "/fast-parts/" + row.transfer_id + "/" + i,
          "PUT", bytes, hash, false, row.edge_permit);
        failures = 0;
        return receipt;
      } catch (e) {
        signal.throwIfAborted();
        if (e.status && ![403, 404, 405].includes(e.status)) throw e;
        if (e.status || ++failures >= 3) fast = false;
      }
    }
    // Limit fallback traffic even when multiple accelerated requests fail together.
    const n = slot++ % normal.length;
    normal[n] = normal[n].then(() => call(signal,
      "/transfers/" + row.transfer_id + "/parts/" + i, "PUT", bytes, hash));
    return normal[n];
  }
  function report() {
    progress(sent, file.size, mib(sent) + " / " + mib(file.size) +
      " · 已确认 " + seen.size + "/" + row.parts + " 片 · 重试 " + retries + " 次");
    const elapsed = (performance.now() - started) / 1000;
    const speed = (sent - row.received_bytes) / Math.max(elapsed, .01);
    const label = fast ? "加速上传" : "标准上传";
    const eta = Math.ceil((file.size - sent) / Math.max(1, speed));
    message(label + (elapsed > 3 && speed > 0 && eta > 0
      ? " · " + mib(speed) + "/s · 预计剩余 " + Math.ceil(eta / 60) + " 分钟"
      : "，请保持页面打开。"));
  }
  report();
  async function worker() {
    while (next < missing.length) {
      signal.throwIfAborted();
      const i = missing[next++], start = i * row.chunk_bytes;
      const bytes = await file.slice(start, start + row.chunk_bytes).arrayBuffer();
      const hash = await hashwasm.sha256(new Uint8Array(bytes));
      const r = await put(i, bytes, hash);
      signal.throwIfAborted();
      if (r.index !== i || r.sha256 !== hash) throw new Error("分片回执不匹配，请重试。");
      seen.add(i);
      row.received.push(i);
      sent += bytes.byteLength;
      report();
    }
  }
  await Promise.all(Array.from({length: Math.min(missing.length, lanes)}, worker));
}

async function monitor(signal, row, file) {
  const ep = "/transfers/" + row.transfer_id;
  let repairs = 0, polls = 0;
  $("name").textContent = row.file_name;
  $("go").textContent = "继续上传";
  while (true) {
    signal.throwIfAborted();
    current = row;
    if (row.state === "ready") {
      if (row.verified_sha256 !== row.sha256) throw new Error("整文件校验不一致。");
      const u = row.upload;
      progress(row.size_bytes, row.size_bytes, u.width + " × " + u.height + " · " + u.fps +
        " fps · " + u.frame_count.toLocaleString() + " 帧 · " + row.parts + " 片");
      $("key").textContent = u.upload_id;
      $("result").hidden = false;
      $("go").textContent = "重新核对";
      for (const item of Array.from($("list").children)) {
        if (item.dataset.id === row.transfer_id) item.remove();
      }
      const method = {remux: "原画重封装", nvenc: (u.gpu_count || 1) + " 卡硬件转码", cpu: "软件转码"}[u.preparation_method];
      const elapsed = Number.isFinite(u.preparation_ms) ? " · 服务端处理 " + (u.preparation_ms / 1000).toFixed(1) + " 秒" : "";
      message("校验通过，可开始标定" + (method ? " · " + method : "") + elapsed);
      return;
    }
    if (row.state === "failed") throw new Error("处理失败 · " + row.error_code +
      (row.error_code === "PROCESSING_FAILED" ? "，请点继续上传重试处理。" : "，请检查原视频后取消该上传。"));
    if (row.state === "receiving") {
      if (!file || ++repairs > 3) throw new Error("请重新选择原文件并补传缺失分片。");
      await sendMissing(signal, row, file);
      try {
        row = await call(signal, ep + "/complete", "POST", {});
      } catch (e) {
        if (e.code !== "MISSING_PARTS") throw e;
        row = await call(signal, ep);
      }
      continue;
    }
    progress(row.size_bytes, row.size_bytes, "所有分片已接收 · " + mib(row.size_bytes));
    message(row.state === "queued" ? "等待处理…" : "正在校验并准备视频，可稍后返回。");
    await wait(polls++ < 5 ? 1000 : 5000, signal);
    row = await call(signal, ep);
  }
}

$("login").onsubmit = event => {
  event.preventDefault();
  run(async s => {
    health = await call(s, "/health");
    if (!health.max_resumable_bytes || !window.hashwasm) throw new Error("分片上传组件不可用，请刷新页面。");
    const auth = await call(s, "/auth/login", "POST", {
      username: $("username").value.trim(), password: $("password").value
    });
    $("password").value = "";
    token = auth.access_token;
    $("policy").textContent = "MP4、MOV、MKV、AVI · 上限 " + (health.max_resumable_bytes / 1073741824) +
      " GiB · 最长 3 小时。视频上传到分析服务器，保留 " + health.retention_days + " 天。";
    await refresh(s);
    message("");
  });
};
$("logout").onclick = () => run(async s => {
  try { await call(s, "/auth/logout", "POST", {}); } finally { clearAccount(); }
});
$("file").onchange = reset;
$("pause").onclick = () => active?.abort();
$("refresh").onclick = () => run(async s => { await refresh(s); message("已更新。"); });
$("go").onclick = () => run(async s => {
  const file = selected();
  if (!file?.size || file.size > health.max_resumable_bytes || !/\.(mp4|mkv|mov|avi)$/i.test(file.name))
    throw new Error("请选择符合大小和格式要求的比赛视频。");
  const sha256 = await fingerprint(file, s);
  let row = await call(s, "/transfers", "POST", {file_name:file.name, size_bytes:file.size, sha256});
  if (row.sha256 !== sha256 || row.size_bytes !== file.size) throw new Error("文件指纹不匹配。");
  if (row.state === "failed" && row.error_code === "PROCESSING_FAILED")
    row = await call(s, "/transfers/" + row.transfer_id + "/complete", "POST", {});
  await monitor(s, row, file);

});
// Only reuse the exact, already hashed local file when the server copied its CFR video track.
async function localFrame(signal, p) {
  const file = selected(), u = current.upload;
  const video = document.createElement("video");
  if (!file || u.preparation_method !== "remux" || !video.requestVideoFrameCallback ||
      p.upload_id !== u.upload_id || p.width !== u.width || p.height !== u.height) return null;
  const url = URL.createObjectURL(file);
  let timer;
  try {
    return await new Promise(resolve => {
      timer = setTimeout(() => resolve(null), 3000);
      video.onerror = () => resolve(null);
      video.onloadedmetadata = () => {
        if (video.videoWidth !== p.width || video.videoHeight !== p.height) return resolve(null);
        const capture = (_, info) => {
          if (signal.aborted) return resolve(null);
          if (Math.abs(info.mediaTime * u.fps - p.frame) > 0.05) {
            video.requestVideoFrameCallback(capture);
            return;
          }
          const canvas = document.createElement("canvas");
          canvas.width = p.width;
          canvas.height = p.height;
          canvas.getContext("2d").drawImage(video, 0, 0);
          canvas.toBlob(resolve, "image/png");
        };
        video.requestVideoFrameCallback(capture);
        video.currentTime = (p.frame + 0.25) / u.fps;
      };
      video.muted = video.playsInline = true;
      video.preload = "auto";
      video.src = url;
    });
  } finally {
    clearTimeout(timer);
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}

$("show").onclick = () => run(async s => {
  const p = await call(s, "/uploads/" + current.upload.upload_id + "/preview?input_kind=uncut&view_kind=overhead&image_format=jpeg");
  if (!p.image_url.startsWith("/api/v1/media/")) throw new Error("预览地址无效。");
  const local = await localFrame(s, p);
  s.throwIfAborted();
  const image = local || await call(s, p.image_url.slice(7), "GET", null, null, true);
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  $("preview").src = previewUrl = URL.createObjectURL(image);
  $("preview").hidden = false;
  message("标定预览 · 第 " + p.frame + " 帧" + (local ? " · 本地原画" : ""));
});
