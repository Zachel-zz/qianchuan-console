"use strict";

const StreamZip = globalThis.BrandbaiStreamZip;
const DownloadNaming = globalThis.BrandbaiDownloadNaming;
const TmallModel = globalThis.BrandbaiTmallModel;
const MediaInspection = globalThis.BrandbaiMediaInspection;
const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
const encoder = new TextEncoder();
const generatedFiles = new Map();
const activeJobs = new Map();
const activeRemoteJobs = new Map();
const preparedRemoteFiles = new Map();
const pendingZipBuilds = new Map();
const TRANSFER_IDLE_TIMEOUT_MS = 60000;
const TIKTOK_IMAGE_IDLE_TIMEOUT_MS = 12000;
const TIKTOK_VIDEO_IDLE_TIMEOUT_MS = 15000;

async function removeTempEntry(root, name) {
  if (!root || !name) return;
  await root.removeEntry(name).catch(() => {});
}

async function sweepOrphanedTempFiles() {
  const root = await navigator.storage.getDirectory();
  if (typeof root?.keys !== "function") return;
  for await (const name of root.keys()) {
    if (/^brandbai-(?:single-)?[A-Za-z0-9_-]+\.(?:zip|part)$/.test(String(name || ""))) {
      await removeTempEntry(root, name);
    }
  }
}

const orphanSweepPromise = sweepOrphanedTempFiles().catch(() => {});

function waitForSettlement(promises) {
  const pending = promises.filter(Boolean).map((promise) => Promise.resolve(promise).catch(() => {}));
  if (!pending.length) return Promise.resolve();
  return Promise.allSettled(pending);
}

async function beginConsentOperation() {
  const response = await chrome.runtime.sendMessage({ type: "OFFSCREEN_CHECK_CONSENT" });
  if (!response?.ok || !response?.token) throw new Error(response?.error || RuntimePolicy.CONSENT_REQUIRED_ERROR);
  return response.token;
}

async function assertConsentOperation(expectedEpoch) {
  if (!expectedEpoch) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  const response = await chrome.runtime.sendMessage({ type: "OFFSCREEN_CHECK_CONSENT", expectedToken: expectedEpoch });
  if (!response?.ok || response?.token !== expectedEpoch) {
    throw new Error(response?.error || RuntimePolicy.CONSENT_REQUIRED_ERROR);
  }
}

async function requireCurrentDisclosureConsent() {
  return beginConsentOperation();
}

class ZipPausedError extends Error {
  constructor() {
    super("用户已暂停批量下载");
    this.name = "ZipPausedError";
  }
}

class ImageQualityError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = "ImageQualityError";
    Object.assign(this, details);
  }
}

function fromBase64(value) {
  const binary = atob(String(value || ""));
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

function asText(value) {
  return value === null || value === undefined ? "" : String(value).trim();
}

function responseTypeAccepted(response, kind) {
  const type = asText(response.headers.get("content-type")).toLowerCase().split(";", 1)[0].trim();
  if (!type || ["application/octet-stream", "binary/octet-stream"].includes(type)) return true;
  const allowed = {
    video: new Set(["video/mp4", "video/webm", "video/quicktime", "video/x-flv", "video/mp2t", "video/mpeg", "application/mp4"]),
    audio: new Set(["audio/mpeg", "audio/mp4", "audio/aac", "audio/wav", "audio/x-wav", "audio/ogg", "audio/flac", "application/ogg", "application/mp4", "video/mp4"]),
    image: new Set(["image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif", "image/avif", "image/heic", "image/heif", "image/bmp", "image/tiff"])
  };
  return kind === "cover" ? allowed.image.has(type) : Boolean(allowed[kind]?.has(type));
}

function looksLikeWebError(bytes) {
  const head = new TextDecoder().decode(bytes.slice(0, 512)).trimStart().toLowerCase();
  return head.startsWith("<!doctype html")
    || head.startsWith("<html")
    || head.startsWith("<?xml")
    || head.startsWith("{\"status_code\"")
    || head.startsWith("{\"statuscode\"");
}

function expectedExtensionsForContentType(value) {
  const type = asText(value).toLowerCase().split(";", 1)[0].trim();
  const extensions = {
    "image/jpeg": ["jpg"], "image/jpg": ["jpg"], "image/png": ["png"], "image/webp": ["webp"], "image/gif": ["gif"],
    "image/avif": ["avif"], "image/heic": ["heic"], "image/heif": ["heic"], "image/bmp": ["bmp"], "image/tiff": ["tif"],
    "video/mp4": ["mp4"], "application/mp4": ["mp4", "m4a"], "video/webm": ["webm"], "video/quicktime": ["mov"],
    "video/x-flv": ["flv"], "video/mp2t": ["ts"], "video/mpeg": ["mpg"], "audio/mpeg": ["mp3"], "audio/mp4": ["m4a", "mp4"],
    "audio/aac": ["aac"], "audio/wav": ["wav"], "audio/x-wav": ["wav"], "audio/ogg": ["ogg"], "application/ogg": ["ogg"], "audio/flac": ["flac"]
  };
  return extensions[type] || [];
}

async function readAndValidateMediaPrefix(reader, response, kind, job, expectedEpoch, armIdle) {
  const buffered = [];
  let total = 0;
  let done = false;
  let signature = null;
  while (!done && total < 65536) {
    armIdle();
    const next = await reader.read();
    armIdle();
    await assertConsentOperation(expectedEpoch);
    if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
    done = Boolean(next.done);
    if (next.value?.length) {
      const bytes = next.value instanceof Uint8Array ? next.value : new Uint8Array(next.value);
      buffered.push(bytes);
      total += bytes.length;
      signature = MediaInspection.mediaSignature(MediaInspection.concatenate(buffered, total));
    }
    if (signature && total >= 4096) break;
  }
  if (!total) throw new Error("资源地址返回了空文件");
  const prefix = MediaInspection.concatenate(buffered, total);
  if (looksLikeWebError(prefix)) throw new Error("资源地址返回了网页内容");
  signature = MediaInspection.mediaSignature(prefix);
  const expectedKind = kind === "cover" ? "image" : kind;
  signature = MediaInspection.signatureForExpectedKind(signature, expectedKind);
  if (!signature || signature.kind !== expectedKind) throw new Error(`资源内容不是可验证的${expectedKind === "image" ? "图片" : expectedKind === "video" ? "视频" : "音频"}文件`);
  // Some TikTok audio CDNs advertise an MP3 Content-Type while returning a
  // valid M4A/AAC file. The positive byte signature and expected media kind
  // are authoritative; the detected extension is used when the file is saved.
  return { buffered, done, signature, prefix };
}

async function openWeiboPageImageCandidate(url, kind, job) {
  const expectedEpoch = await beginConsentOperation();
  const response = await chrome.runtime.sendMessage({
    type: "OFFSCREEN_FETCH_WEIBO_ASSET",
    jobId: job?.payload?.jobId,
    tabId: Number(job?.payload?.tabId),
    url,
    kind: kind === "cover" ? "image" : kind
  });
  await assertConsentOperation(expectedEpoch);
  if (job.pauseRequested) throw new ZipPausedError();
  if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  if (!response?.ok) throw new Error(response?.error || "当前微博页面未能读取图片");
  const bytes = fromBase64(response.base64 || "");
  if (!bytes.length) throw new Error("微博图片传输返回了空文件");
  if (bytes.length > 16 * 1024 * 1024) throw new Error("单张微博图片超过 16MB 安全上限");
  const prefix = bytes.slice(0, Math.min(bytes.length, 65536));
  if (looksLikeWebError(prefix)) throw new Error("微博图片传输返回了网页内容");
  const signature = MediaInspection.mediaSignature(prefix);
  const expectedKind = kind === "cover" ? "image" : kind;
  if (!signature || signature.kind !== expectedKind) throw new Error("微博图片内容不是可验证的图片文件");
  const expectedExtensions = expectedExtensionsForContentType(response.contentType);
  if (expectedExtensions.length && !expectedExtensions.includes(signature.extension)) {
    throw new Error("微博图片声明类型与实际文件格式不一致");
  }
  const declaredSize = Number(response.declaredSize || bytes.length);
  const completedSignature = MediaInspection.validateMediaComplete(prefix, {
    totalBytes: bytes.length,
    eof: true,
    tail: bytes.slice(Math.max(0, bytes.length - 64)),
    declaredSize,
    signature
  });
  if (!completedSignature) throw new Error("微博图片文件不完整或不含可验证的媒体内容");
  async function* chunks() {
    await assertConsentOperation(expectedEpoch);
    if (job.pauseRequested) throw new ZipPausedError();
    if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
    yield bytes;
  }
  return {
    chunks: chunks(),
    finalUrl: response.finalUrl || url,
    contentType: response.contentType || "",
    detectedExtension: signature.extension,
    detectedFormat: signature.format,
    declaredSize
  };
}

async function openWeiboPageVideoCandidate(url, job) {
  const expectedEpoch = await beginConsentOperation();
  const probe = await chrome.runtime.sendMessage({
    type: "OFFSCREEN_FETCH_WEIBO_ASSET",
    jobId: job?.payload?.jobId,
    tabId: Number(job?.payload?.tabId),
    url,
    kind: "video",
    operation: "probe"
  });
  await assertConsentOperation(expectedEpoch);
  if (job.pauseRequested) throw new ZipPausedError();
  if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  if (!probe?.ok) throw new Error(probe?.error || "当前微博页面未能读取视频");
  const declaredSize = Number(probe.declaredSize || 0);
  if (!declaredSize || declaredSize > StreamZip.ZIP32_MAX) throw new Error("微博视频大小未知或超过 ZIP 支持上限");
  const transferUrl = probe.finalUrl || url;
  if (!RuntimePolicy.isAllowedMediaUrl(transferUrl, "weibo")) throw new Error("微博视频跳转到了不允许的媒体域名");
  const probePrefix = fromBase64(probe.base64 || "").slice(0, 65536);
  if (!probePrefix.length || looksLikeWebError(probePrefix)) throw new Error("微博视频探测结果无效");
  const signature = MediaInspection.mediaSignature(probePrefix);
  if (!signature || signature.kind !== "video") throw new Error("微博视频内容不是可验证的视频文件");
  const expectedExtensions = expectedExtensionsForContentType(probe.contentType);
  if (expectedExtensions.length && !expectedExtensions.includes(signature.extension)) {
    throw new Error("微博视频声明类型与实际文件格式不一致");
  }
  const rangeSize = 4 * 1024 * 1024;
  async function* chunks() {
    let totalBytes = 0;
    let prefix = new Uint8Array();
    let tail = new Uint8Array();
    for (let rangeStart = 0; rangeStart < declaredSize; rangeStart += rangeSize) {
      await assertConsentOperation(expectedEpoch);
      if (job.pauseRequested) throw new ZipPausedError();
      if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      const requestedSize = Math.min(rangeSize, declaredSize - rangeStart);
      const response = await chrome.runtime.sendMessage({
        type: "OFFSCREEN_FETCH_WEIBO_ASSET",
        jobId: job?.payload?.jobId,
        tabId: Number(job?.payload?.tabId),
        url: transferUrl,
        kind: "video",
        operation: "range",
        rangeStart,
        rangeSize: requestedSize
      });
      await assertConsentOperation(expectedEpoch);
      if (!response?.ok) throw new Error(response?.error || "微博视频分段读取失败");
      const bytes = fromBase64(response.base64 || "");
      if (Number(response.rangeStart) !== rangeStart || bytes.length !== requestedSize) {
        throw new Error("微博视频分段长度与请求范围不一致");
      }
      if (!rangeStart) prefix = bytes.slice(0, Math.min(bytes.length, 65536));
      totalBytes += bytes.length;
      tail = appendTail(tail, bytes);
      yield bytes;
    }
    const completedSignature = MediaInspection.validateMediaComplete(prefix.length ? prefix : probePrefix, {
      totalBytes,
      eof: true,
      tail,
      declaredSize,
      signature
    });
    if (!completedSignature) throw new Error("微博视频文件不完整或不含可验证的媒体内容");
    await assertConsentOperation(expectedEpoch);
    if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  }
  return {
    chunks: chunks(),
    finalUrl: transferUrl,
    contentType: probe.contentType || "",
    detectedExtension: signature.extension,
    detectedFormat: signature.format,
    declaredSize
  };
}

function appendTail(current, chunk, limit = 64) {
  const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk || []);
  if (bytes.length >= limit) return bytes.slice(bytes.length - limit);
  const previous = current instanceof Uint8Array ? current : new Uint8Array(current || []);
  const keep = Math.min(previous.length, limit - bytes.length);
  const tail = new Uint8Array(keep + bytes.length);
  if (keep) tail.set(previous.slice(previous.length - keep), 0);
  tail.set(bytes, keep);
  return tail;
}

function publicJob(job) {
  if (!job) return null;
  const unavailableCount = Number(job.unavailableCount || 0);
  const preflightQualityExcludedCount = Number(job.payload.preflightQualityExcludedCount || 0);
  const runtimeQualityExcludedCount = job.failures.filter((item) => item?.qualityExcluded).length;
  const qualityExcludedCount = preflightQualityExcludedCount + runtimeQualityExcludedCount;
  const failureCount = Math.max(0, job.failures.length - unavailableCount - runtimeQualityExcludedCount);
  const optionalAbsentCount = Array.isArray(job.payload.optionalAbsences) ? job.payload.optionalAbsences.length : 0;
  const successfulVideoWorkIds = new Set(
    job.successes
      .filter((item) => item?.kind === "video" && item?.workId)
      .map((item) => String(item.workId))
  );
  const audioUnavailableWithVideoCount = job.failures.filter((item) =>
    item?.unavailable
      && item?.kind === "audio"
      && item?.workId
      && successfulVideoWorkIds.has(String(item.workId))
  ).length;
  const reusedDownloadCount = job.successes.filter((item) => item?.reusedDownload).length;
  const networkDownloadCount = Math.max(0, job.successes.length - reusedDownloadCount);
  return {
    jobId: job.payload.jobId,
    tabId: Number(job.payload.tabId),
    status: job.status,
    resumable: ["running", "pausing", "paused"].includes(job.status),
    completed: job.index,
    total: job.assets.length,
    expectedCount: job.assets.length + Number(job.initialFailureCount || 0) + preflightQualityExcludedCount,
    processedCount: job.index + Number(job.initialFailureCount || 0) + preflightQualityExcludedCount,
    successCount: job.successes.length,
    networkDownloadCount,
    reusedDownloadCount,
    duplicateExcludedCount: job.duplicates.length,
    unavailableCount,
    failureCount,
    qualityExcludedCount,
    optionalAbsentCount,
    audioUnavailableWithVideoCount,
    currentName: job.currentName || "",
    currentBytes: Number(job.currentBytes || 0),
    currentTotalBytes: Number(job.currentTotalBytes || 0),
    workCount: Number(job.payload.workCount || 0),
    platform: job.payload.platform || "douyin",
    singlePackage: Boolean(job.payload.singlePackage),
    packageKind: String(job.payload.packageKind || ""),
    filename: job.outputFilename || job.payload.filename,
    partial: Boolean(job.partial),
    pendingCount: Math.max(0, job.assets.length - job.index)
  };
}

async function* validatedCommerceImageChunks(chunks, asset, inspection) {
  const buffered = [];
  let bufferedBytes = 0;
  let released = false;
  const validate = () => {
    const bytes = MediaInspection.concatenate(buffered, bufferedBytes);
    const dimensions = MediaInspection.imageDimensions(bytes);
    if (!dimensions) return null;
    const quality = TmallModel.imageQuality({
      width: dimensions.width,
      height: dimensions.height,
      url: asset.sourceUrl || asset.candidates?.[0] || ""
    }, asset.commerceImageKind);
    Object.assign(inspection, dimensions, {
      qualityReason: quality.reason || "",
      contentStatus: quality.contentStatus || "content_image"
    });
    if (!quality.usable) {
      throw new ImageQualityError(`下载后质量排除：${quality.reason}`, {
        actualWidth: dimensions.width,
        actualHeight: dimensions.height,
        qualityReason: quality.reason
      });
    }
    return dimensions;
  };
  for await (const chunk of chunks) {
    if (released) {
      yield chunk;
      continue;
    }
    const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk || []);
    buffered.push(bytes);
    bufferedBytes += bytes.length;
    const dimensions = validate();
    if (!dimensions && bufferedBytes < 524288) continue;
    if (!dimensions) throw new ImageQualityError("下载后无法读取图片真实尺寸", { qualityReason: "actual_dimensions_unreadable" });
    released = true;
    for (const part of buffered) yield part;
  }
  if (!released) {
    const dimensions = validate();
    if (!dimensions) throw new ImageQualityError("下载后无法读取图片真实尺寸", { qualityReason: "actual_dimensions_unreadable" });
    for (const part of buffered) yield part;
  }
}

function sendJobMessage(type, job, extra = {}) {
  return chrome.runtime.sendMessage({ type, ...publicJob(job), ...extra }).catch(() => {});
}

function candidateIdleTimeoutMs(platform, kind) {
  if (platform === "tiktok" && ["image", "cover"].includes(kind)) return TIKTOK_IMAGE_IDLE_TIMEOUT_MS;
  if (platform === "tiktok" && kind === "video") return TIKTOK_VIDEO_IDLE_TIMEOUT_MS;
  return TRANSFER_IDLE_TIMEOUT_MS;
}

function responseError(error, timedOut, idleTimeoutMs = TRANSFER_IDLE_TIMEOUT_MS) {
  if (timedOut) return `素材传输超过 ${Math.round(idleTimeoutMs / 1000)} 秒没有新数据`;
  return error?.message || String(error);
}

async function openCandidate(url, kind, job, credentials = "include") {
  const platform = job?.payload?.platform || "";
  if (!RuntimePolicy.isAllowedMediaUrl(url, platform)) {
    throw new Error("素材地址不属于当前平台允许的媒体域名");
  }
  if (platform === "weibo" && ["image", "cover"].includes(kind)) return openWeiboPageImageCandidate(url, kind, job);
  if (platform === "weibo" && kind === "video") return openWeiboPageVideoCandidate(url, job);
  const expectedEpoch = await beginConsentOperation();
  const controller = new AbortController();
  const idleTimeoutMs = candidateIdleTimeoutMs(platform, kind);
  let idleTimer = 0;
  let timedOut = false;
  const clearIdle = () => {
    clearTimeout(idleTimer);
    idleTimer = 0;
  };
  const armIdle = () => {
    clearIdle();
    idleTimer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, idleTimeoutMs);
  };
  const cleanup = () => {
    clearIdle();
    if (job.abortController === controller) job.abortController = null;
  };
  job.abortController = controller;
  armIdle();
  let response;
  try {
    const requestOptions = {
      method: "GET",
      cache: "no-store",
      credentials: credentials === "omit" ? "omit" : "include",
      redirect: "follow",
      signal: controller.signal
    };
    response = await fetch(url, requestOptions);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    if (!RuntimePolicy.isAllowedMediaUrl(response.url, platform)) throw new Error("素材跳转到了当前平台以外的域名");
    if (!response.body) throw new Error("资源没有可读取的文件内容");
    if (!responseTypeAccepted(response, kind)) throw new Error(`返回了网页或接口内容（${response.headers.get("content-type") || "类型未知"}）`);
    const declaredSize = Number(response.headers.get("content-length") || 0);
    if (declaredSize > StreamZip.ZIP32_MAX) throw new Error("单个文件超过 4GB，暂不支持打包");
    const reader = response.body.getReader();
    const inspected = await readAndValidateMediaPrefix(reader, response, kind, job, expectedEpoch, armIdle);
    const actualDimensions = kind === "video"
      ? MediaInspection.videoDimensions(inspected.prefix)
      : ["image", "cover"].includes(kind) && typeof MediaInspection.imageDimensions === "function"
        ? MediaInspection.imageDimensions(inspected.prefix)
        : null;
    if (platform === "douyin" && kind === "cover"
        && actualDimensions?.width && actualDimensions?.height
        && Math.min(actualDimensions.width, actualDimensions.height) < 240) {
      await reader.cancel().catch(() => {});
      throw new Error(`封面真实尺寸仅 ${actualDimensions.width}×${actualDimensions.height}，疑似头像或图标`);
    }
    async function* chunks() {
      let totalBytes = 0;
      let tail = new Uint8Array();
      try {
        for (const part of inspected.buffered) {
          const bytes = part instanceof Uint8Array ? part : new Uint8Array(part || []);
          totalBytes += bytes.length;
          tail = appendTail(tail, bytes);
          yield bytes;
        }
        while (!inspected.done) {
          armIdle();
          const next = await reader.read();
          armIdle();
          await assertConsentOperation(expectedEpoch);
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          if (next.done) {
            inspected.done = true;
            break;
          }
          if (next.value?.length) {
            const bytes = next.value instanceof Uint8Array ? next.value : new Uint8Array(next.value);
            totalBytes += bytes.length;
            tail = appendTail(tail, bytes);
            yield bytes;
          }
        }
        const completedSignature = MediaInspection.validateMediaComplete(inspected.prefix, {
          totalBytes,
          eof: true,
          tail,
          declaredSize,
          expectedKind: kind === "cover" ? "image" : kind,
          signature: inspected.signature
        });
        if (!completedSignature) throw new Error("资源文件不完整或不含可验证的媒体内容");
        await assertConsentOperation(expectedEpoch);
        if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      } catch (error) {
        if (job.pauseRequested) throw new ZipPausedError();
        throw new Error(responseError(error, timedOut, idleTimeoutMs));
      } finally {
        cleanup();
      }
    }
    return {
      chunks: chunks(),
      finalUrl: response.url,
      contentType: response.headers.get("content-type") || "",
      detectedExtension: inspected.signature.extension,
      detectedFormat: inspected.signature.format,
      actualWidth: Number(actualDimensions?.width || 0),
      actualHeight: Number(actualDimensions?.height || 0),
      declaredSize
    };
  } catch (error) {
    cleanup();
    if (job.pauseRequested) throw new ZipPausedError();
    throw new Error(responseError(error, timedOut, idleTimeoutMs));
  }
}

function reportTransferProgress(job, asset, written, declaredSize) {
  const now = Date.now();
  job.currentBytes = written;
  job.currentTotalBytes = declaredSize;
  if (now - job.lastProgressAt < 500) return;
  job.lastProgressAt = now;
  sendJobMessage("OFFSCREEN_ZIP_PROGRESS", job, { currentName: asset.name.split("/").at(-1) });
}

function reportCandidateFallback(job, asset, error) {
  job.currentBytes = 0;
  job.currentTotalBytes = 0;
  if (!Array.isArray(job.assets) || !Array.isArray(job.successes)
      || !Array.isArray(job.duplicates) || !Array.isArray(job.failures)) return;
  const slow = /没有新数据/.test(error?.message || String(error));
  const filename = asset.name.split("/").at(-1);
  const status = slow ? "当前地址响应慢" : "当前地址不可用";
  sendJobMessage("OFFSCREEN_ZIP_PROGRESS", job, {
    currentName: `${filename} · ${status}，正在尝试下一种获取方式`
  });
}

const IMAGE_DEDUPE_BUFFER_LIMIT_BYTES = 64 * 1024 * 1024;

function replaceVideoResolutionLabel(name, width, height) {
  const actualWidth = Math.max(0, Number(width || 0));
  const actualHeight = Math.max(0, Number(height || 0));
  const label = actualWidth && actualHeight ? `${actualWidth}×${actualHeight}` : "尺寸未核验";
  return String(name || "").replace(/_视频_[^/]+(?=\.[^./]+$)/u, `_视频_${label}`);
}

async function stageVideoForDimensionInspection(opened, asset, job) {
  const root = job?.root;
  if (!root || typeof root.getFileHandle !== "function") {
    return { opened, cleanup: async () => {} };
  }
  const jobKey = asText(job?.payload?.jobId).replace(/[^A-Za-z0-9_-]/g, "-") || "job";
  const randomKey = typeof crypto?.randomUUID === "function"
    ? crypto.randomUUID().replaceAll("-", "").slice(0, 12)
    : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  const tempName = `brandbai-media-${jobKey}-${randomKey}.part`;
  const handle = await root.getFileHandle(tempName, { create: true });
  const writable = await handle.createWritable({ keepExistingData: false });
  const scanner = typeof MediaInspection.createVideoDimensionScanner === "function"
    ? MediaInspection.createVideoDimensionScanner()
    : null;
  let totalBytes = 0;
  let closed = false;
  try {
    for await (const chunk of opened.chunks) {
      const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk || []);
      if (!bytes.length) continue;
      await writable.write(bytes);
      totalBytes += bytes.length;
      scanner?.push(bytes);
      reportTransferProgress(job, asset, totalBytes, opened.declaredSize);
    }
    await writable.close();
    closed = true;
    const file = await handle.getFile();
    const dimensions = scanner?.result() || null;
    return {
      opened: {
        ...opened,
        chunks: file.stream(),
        actualWidth: Number(dimensions?.width || 0),
        actualHeight: Number(dimensions?.height || 0),
        declaredSize: Number(file.size || totalBytes)
      },
      cleanup: () => removeTempEntry(root, tempName)
    };
  } catch (error) {
    if (!closed) await writable.abort().catch(() => {});
    await removeTempEntry(root, tempName);
    throw error;
  }
}

async function digestHex(bytes) {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(digest, (value) => value.toString(16).padStart(2, "0")).join("");
}

function renumberDedupeImage(name, number) {
  const padded = String(Math.max(1, Number(number || 1))).padStart(2, "0");
  return String(name || "").replace(/(_图文_)\d+(\.[^./]+)$/u, `$1${padded}$2`);
}

async function bufferImageForDedupe(opened, asset, job) {
  const iterator = opened.chunks[Symbol.asyncIterator]();
  const parts = [];
  let total = 0;
  while (true) {
    const next = await iterator.next();
    if (next.done) return { bytes: MediaInspection.concatenate(parts, total), total };
    const bytes = next.value instanceof Uint8Array ? next.value : new Uint8Array(next.value || []);
    parts.push(bytes);
    total += bytes.length;
    reportTransferProgress(job, asset, total, opened.declaredSize);
    if (total <= IMAGE_DEDUPE_BUFFER_LIMIT_BYTES) continue;
    async function* replay() {
      for (const part of parts) yield part;
      while (true) {
        const remaining = await iterator.next();
        if (remaining.done) break;
        yield remaining.value instanceof Uint8Array ? remaining.value : new Uint8Array(remaining.value || []);
      }
    }
    return { chunks: replay(), total, dedupeSkipped: true };
  }
}

async function bufferCommerceImageForReuse(opened, asset, job, inspection) {
  const parts = [];
  let total = 0;
  for await (const chunk of validatedCommerceImageChunks(opened.chunks, asset, inspection)) {
    const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk || []);
    parts.push(bytes);
    total += bytes.length;
    reportTransferProgress(job, asset, total, opened.declaredSize);
  }
  return MediaInspection.concatenate(parts, total);
}

async function addRemoteAsset(zip, asset, job) {
  const reuseKey = asText(asset.commerceReuseKey);
  const cached = reuseKey && job.commerceAssetCache?.get(reuseKey);
  if (cached) {
    const storedName = cached.responseExtension
      ? DownloadNaming.replaceFileExtension(asset.name, cached.responseExtension)
      : asset.name;
    const result = await zip.addBytes(storedName, cached.bytes);
    return {
      ok: true,
      ...result,
      name: storedName,
      url: asset.sourceUrl || cached.url,
      contentType: cached.contentType,
      commerceImageKind: asset.commerceImageKind || "",
      commerceMediaKind: asset.commerceMediaKind || "",
      sourceOrder: Number(asset.sourceOrder || 0),
      downloadOrder: Number(asset.downloadOrder || 0),
      skuGalleryId: asset.skuGalleryId || "",
      skuSnapshotKey: asset.skuSnapshotKey || "",
      skuSelectionLabel: asset.skuSelectionLabel || "",
      sourceUrl: asset.sourceUrl || cached.sourceUrl || "",
      actualWidth: Number(cached.actualWidth || 0),
      actualHeight: Number(cached.actualHeight || 0),
      contentStatus: cached.contentStatus || "content_image",
      kind: asset.kind,
      workId: asset.workId || "",
      assetIndex: Number(asset.assetIndex || 0),
      reusedDownload: true
    };
  }
  const errors = [];
  const candidates = asset.candidates || [];
  for (let candidateIndex = 0; candidateIndex < candidates.length; candidateIndex += 1) {
    const candidate = candidates[candidateIndex];
    const credentialModes = Array.isArray(asset.credentialModes) && asset.credentialModes.length
      ? asset.credentialModes : ["include"];
    for (let credentialIndex = 0; credentialIndex < credentialModes.length; credentialIndex += 1) {
      const credentials = credentialModes[credentialIndex];
      if (job.pauseRequested) throw new ZipPausedError();
      try {
        let opened = await openCandidate(candidate, asset.extractAudio ? "video" : asset.kind, job, credentials);
        let cleanupStagedVideo = async () => {};
        if (asset.kind === "video" && !asset.extractAudio && (!opened.actualWidth || !opened.actualHeight)) {
          const staged = await stageVideoForDimensionInspection(opened, asset, job);
          opened = staged.opened;
          cleanupStagedVideo = staged.cleanup;
        }
        try {
        if (asset.extractAudio) {
          const extractedAudio = await bufferOpenedMediaForAudio(opened, job, asset);
          const storedName = DownloadNaming.replaceFileExtension(asset.name, extractedAudio.extension);
          const result = await zip.addBytes(storedName, extractedAudio.bytes);
          return {
            ok: true,
            ...result,
            name: storedName,
            url: opened.finalUrl,
            contentType: extractedAudio.contentType,
            encoding: extractedAudio.encoding,
            encodingFallback: extractedAudio.fallback,
            kind: "audio",
            workId: asset.workId || "",
            assetIndex: Number(asset.assetIndex || 0),
            candidateIndex
          };
        }
        const responseExtension = opened.detectedExtension || DownloadNaming.extensionFromContentType(opened.contentType);
        const candidateName = Array.isArray(asset.candidateNames) && asset.candidateNames[candidateIndex]
          ? asset.candidateNames[candidateIndex]
          : asset.name;
        const resolvedCandidateName = asset.kind === "video"
          ? replaceVideoResolutionLabel(candidateName, opened.actualWidth, opened.actualHeight)
          : candidateName;
        const storedName = responseExtension
          ? DownloadNaming.replaceFileExtension(resolvedCandidateName, responseExtension)
          : resolvedCandidateName;
        if (asset.kind === "image" && asset.commerceImageKind && reuseKey) {
          const inspection = {};
          const bytes = await bufferCommerceImageForReuse(opened, asset, job, inspection);
          const result = await zip.addBytes(storedName, bytes);
          job.commerceAssetCache?.set(reuseKey, {
            bytes,
            responseExtension,
            url: opened.finalUrl,
            sourceUrl: asset.sourceUrl || candidate,
            contentType: opened.contentType,
            actualWidth: Number(opened.actualWidth || inspection.width || 0),
            actualHeight: Number(opened.actualHeight || inspection.height || 0),
            contentStatus: inspection.contentStatus || "content_image"
          });
          return {
            ok: true,
            ...result,
            name: storedName,
            url: opened.finalUrl,
            contentType: opened.contentType,
            commerceImageKind: asset.commerceImageKind || "",
            commerceMediaKind: asset.commerceMediaKind || "",
            sourceOrder: Number(asset.sourceOrder || 0),
            downloadOrder: Number(asset.downloadOrder || 0),
            skuGalleryId: asset.skuGalleryId || "",
            skuSnapshotKey: asset.skuSnapshotKey || "",
            skuSelectionLabel: asset.skuSelectionLabel || "",
            sourceUrl: asset.sourceUrl || candidate,
            actualWidth: Number(opened.actualWidth || inspection.width || 0),
            actualHeight: Number(opened.actualHeight || inspection.height || 0),
            contentStatus: inspection.contentStatus || "content_image",
            kind: asset.kind,
            workId: asset.workId || "",
            assetIndex: Number(asset.assetIndex || 0),
            candidateIndex
          };
        }
        if (asset.kind === "image" && asset.dedupeGroup) {
          const buffered = await bufferImageForDedupe(opened, asset, job);
          if (buffered.bytes) {
            const digest = await digestHex(buffered.bytes);
            const groupKey = asText(asset.dedupeGroup);
            const seen = job.seenDedupeHashes.get(groupKey) || new Map();
            const duplicateOf = seen.get(digest);
            if (duplicateOf) {
              return {
                ok: false,
                duplicateExcluded: true,
                error: "与同一作品中已保存的图片完全重复",
                duplicateOf,
                name: storedName,
                kind: asset.kind,
                workId: asset.workId || "",
                assetIndex: Number(asset.assetIndex || 0)
              };
            }
            const nextNumber = Number(job.uniqueDedupeCounts.get(groupKey) || 0) + 1;
            const uniqueName = renumberDedupeImage(storedName, nextNumber);
            const result = await zip.addBytes(uniqueName, buffered.bytes);
            seen.set(digest, uniqueName);
            job.seenDedupeHashes.set(groupKey, seen);
            job.uniqueDedupeCounts.set(groupKey, nextNumber);
            return {
              ok: true,
              ...result,
              name: uniqueName,
              url: opened.finalUrl,
              contentType: opened.contentType,
              kind: asset.kind,
              workId: asset.workId || "",
              assetIndex: Number(asset.assetIndex || 0),
              contentHash: digest
            };
          }
          const result = await zip.add(storedName, buffered.chunks, {
            onChunk: (_chunkSize, totalWritten) => reportTransferProgress(job, asset, totalWritten, opened.declaredSize)
          });
          return {
            ok: true,
            ...result,
            name: storedName,
            url: opened.finalUrl,
            contentType: opened.contentType,
            kind: asset.kind,
            workId: asset.workId || "",
            assetIndex: Number(asset.assetIndex || 0),
            dedupeSkipped: true
          };
        }
        const inspection = {};
        const chunks = asset.kind === "image" && asset.commerceImageKind
          ? validatedCommerceImageChunks(opened.chunks, asset, inspection)
          : opened.chunks;
        const result = await zip.add(storedName, chunks, {
          onChunk: (_chunkSize, totalWritten) => reportTransferProgress(job, asset, totalWritten, opened.declaredSize)
        });
        return {
          ok: true,
          ...result,
          name: storedName,
          url: opened.finalUrl,
          contentType: opened.contentType,
          commerceImageKind: asset.commerceImageKind || "",
          commerceMediaKind: asset.commerceMediaKind || "",
          sourceOrder: Number(asset.sourceOrder || 0),
          downloadOrder: Number(asset.downloadOrder || 0),
          skuGalleryId: asset.skuGalleryId || "",
          skuSnapshotKey: asset.skuSnapshotKey || "",
          skuSelectionLabel: asset.skuSelectionLabel || "",
          sourceUrl: asset.sourceUrl || candidate,
          actualWidth: Number(opened.actualWidth || inspection.width || 0),
          actualHeight: Number(opened.actualHeight || inspection.height || 0),
          contentStatus: inspection.contentStatus || "content_image",
          kind: asset.kind,
          workId: asset.workId || "",
          assetIndex: Number(asset.assetIndex || 0),
          candidateIndex,
          candidateLabel: opened.actualWidth && opened.actualHeight
            ? `${opened.actualWidth}×${opened.actualHeight}`
            : "尺寸未核验"
        };
        } finally {
          await cleanupStagedVideo();
        }
      } catch (error) {
        if (error instanceof ZipPausedError || job.pauseRequested) throw new ZipPausedError();
        if (error instanceof ImageQualityError) {
          return {
            ok: false,
            error: error.message,
            qualityExcluded: true,
            qualityReason: error.qualityReason || "downloaded_image_quality_excluded",
            actualWidth: Number(error.actualWidth || 0),
            actualHeight: Number(error.actualHeight || 0),
            commerceImageKind: asset.commerceImageKind || "",
            commerceMediaKind: asset.commerceMediaKind || "",
            sourceOrder: Number(asset.sourceOrder || 0),
            downloadOrder: Number(asset.downloadOrder || 0),
            skuGalleryId: asset.skuGalleryId || "",
            skuSnapshotKey: asset.skuSnapshotKey || "",
            skuSelectionLabel: asset.skuSelectionLabel || "",
            sourceUrl: asset.sourceUrl || candidate,
            kind: asset.kind,
            workId: asset.workId || "",
            assetIndex: Number(asset.assetIndex || 0)
          };
        }
        errors.push(`${credentials}:${error?.message || String(error)}`);
        const hasMoreAttempts = credentialIndex + 1 < credentialModes.length
          || candidateIndex + 1 < candidates.length;
        if (hasMoreAttempts) reportCandidateFallback(job, asset, error);
      }
    }
  }
  return {
    ok: false,
    error: errors.at(-1) || "没有可用的下载地址",
    attempts: errors.length,
    commerceImageKind: asset.commerceImageKind || "",
    commerceMediaKind: asset.commerceMediaKind || "",
    sourceOrder: Number(asset.sourceOrder || 0),
    downloadOrder: Number(asset.downloadOrder || 0),
    skuGalleryId: asset.skuGalleryId || "",
    skuSnapshotKey: asset.skuSnapshotKey || "",
    skuSelectionLabel: asset.skuSelectionLabel || "",
    sourceUrl: asset.sourceUrl || asset.candidates?.[0] || "",
    kind: asset.kind,
    workId: asset.workId || "",
    assetIndex: Number(asset.assetIndex || 0)
  };
}

function commerceFailureTrace(item) {
  const kind = String(item?.commerceImageKind || item?.commerceMediaKind || "").trim();
  if (!kind) return "";
  const kindLabel = {
    main_image: "商品主图",
    detail_image: "商品详情图",
    product_image: "抖音商品图",
    video: "商品视频"
  }[kind] || kind;
  const details = [`素材类型：${kindLabel}`];
  const sourceOrder = Number(item?.sourceOrder || 0);
  if (sourceOrder > 0) details.push(`页面顺序：${sourceOrder}`);
  if (kind !== "video") {
    const sourceUrl = TmallModel.safeMediaUrl(item?.sourceUrl, "image");
    if (sourceUrl) details.push(`公开来源URL：${sourceUrl}`);
  }
  return details.length ? `｜${details.join("｜")}` : "";
}

function failureReportLine(item, index) {
  return `${index + 1}. ${item.name}｜${item.error}${commerceFailureTrace(item)}`;
}

function downloadReport(payload, successes, failures, state = {}) {
  const partial = Boolean(state.partial);
  const pendingCount = Number(state.pendingCount || 0);
  const duplicates = Array.isArray(state.duplicates) ? state.duplicates : [];
  const qualityExcluded = failures.filter((item) => item?.qualityExcluded);
  const preflightQualityExcludedCount = Number(payload.preflightQualityExcludedCount || 0);
  const totalQualityExcludedCount = preflightQualityExcludedCount + qualityExcluded.length;
  const unavailable = failures.filter((item) => item?.unavailable && !item?.qualityExcluded);
  const failed = failures.filter((item) => !item?.unavailable && !item?.qualityExcluded);
  const optionalAbsences = Array.isArray(payload.optionalAbsences) ? payload.optionalAbsences : [];
  const successfulVideoWorkIds = new Set(
    successes
      .filter((item) => item?.kind === "video" && item?.workId)
      .map((item) => String(item.workId))
  );
  const audioUnavailableWithVideoCount = unavailable.filter((item) =>
    item?.kind === "audio"
      && item?.workId
      && successfulVideoWorkIds.has(String(item.workId))
  ).length;
  const contentPlatformName = payload.platform === "tiktok" ? "TikTok" : "抖音";
  const contentTaskName = payload.singlePackage ? "单作品下载说明" : "批量下载说明";
  const videoTargetShortEdge = Number(payload.videoTargetShortEdge) === 720 ? 720 : 1080;
  const videoQualityLine = Number(payload.videoAssetCount || 0) > 0
    ? `视频画质：本批优先 ${videoTargetShortEdge}p；页面没有目标档时使用最接近的可用候选。`
    : "";
  const commerceAnchor = payload.singlePackage && payload.platform === "douyin" && payload.commerceAnchor?.status
    ? payload.commerceAnchor
    : null;
  const commerce = payload.singlePackage && payload.platform === "douyin" && payload.commerce?.status
    ? payload.commerce
    : null;
  const outcome = globalThis.BrandbaiBatchOutcome.classify({
    partial,
    pendingCount,
    unavailableCount: unavailable.length,
    failureCount: failed.length,
    qualityExcludedCount: totalQualityExcludedCount
  });
  if (payload.reportText) {
    const lines = [String(payload.reportText || ""), "", "## 本次任务状态", "",
      `- 任务状态：${outcome.hasRealGap ? (partial ? "用户暂停后导出当前成果（部分完成）" : "本批任务处理完成，但存在资料缺口") : "本批任务已完成"}`,
      `- 成功写入：${successes.length} 个素材文件`, `- 质量排除：${totalQualityExcludedCount} 个素材文件`, `- 页面未提供：${unavailable.length} 个素材文件`,
      `- 内容去重：${duplicates.length} 个同作品重复图片（不计为资料缺口）`,
      `- 下载失败：${failed.length} 个素材文件`,
      `- 可选内容未展示：${optionalAbsences.length} 项（不计为资料缺口）`,
      `- 尚未处理：${pendingCount} 个素材文件`];
    if (audioUnavailableWithVideoCount) {
      lines.push(`- 成片音频说明：${audioUnavailableWithVideoCount} 项未能从成片视频提取完整音频；对应作品视频已正常保存，可直接播放检查声音。`);
    }
    if (partial) lines.push("- 本 ZIP 为暂停时的阶段成果，不代表所选素材已全部处理。");
    if (outcome.qualityOnly && successes.length) {
      lines.push(`- 结果说明：全部可用资料已保存；${totalQualityExcludedCount} 项平台图标、提示图、分隔条或低质量素材已自动过滤，不计为资料缺口，不影响后续分析与使用。`);
    } else if (outcome.qualityOnly) {
      lines.push(`- 结果说明：处理已完成，${totalQualityExcludedCount} 项无效素材已自动过滤；未发现可收录素材，请查看过滤明细。`);
    }
    if (preflightQualityExcludedCount) {
      lines.push(`- 其中 ${preflightQualityExcludedCount} 个图片在下载前已按真实来源尺寸或页面质量规则排除。`);
    }
    if (qualityExcluded.length || preflightQualityExcludedCount) {
      lines.push("", "## 已过滤的无效素材", "");
      if (preflightQualityExcludedCount) lines.push(`- 下载前按页面尺寸或质量规则过滤：${preflightQualityExcludedCount} 项。`);
      qualityExcluded.forEach((item, index) => lines.push(`${index + 1}. ${item.name}｜${item.error}`));
    }
    if (duplicates.length) {
      lines.push("", "## 已排除的同作品重复图片", "");
      duplicates.forEach((item, index) => lines.push(`${index + 1}. ${item.name}｜与 ${item.duplicateOf} 内容完全相同`));
    }
    if (optionalAbsences.length) {
      lines.push("", "## 正常未提供的可选内容", "");
      optionalAbsences.forEach((item, index) => lines.push(`${index + 1}. ${item.name}｜${item.reason}`));
    }
    if (unavailable.length || failed.length) {
      lines.push("", "## 页面未提供或下载失败项", "");
      [...unavailable, ...failed].forEach((item, index) => lines.push(failureReportLine(item, index)));
    }
    return lines.join("\r\n");
  }
  const lines = [
    `BrandBAI ${contentPlatformName} ${contentTaskName}`,
    "",
    `生成时间：${new Date().toISOString()}`,
    `任务状态：${outcome.hasRealGap ? (partial ? "用户暂停后导出当前成果（部分完成）" : "本批任务处理完成，但存在资料缺口") : "本批任务已完成"}`,
    `所选作品：${payload.workCount} 条`,
    `成功写入：${successes.length} 个素材文件`,
    `内容去重：${duplicates.length} 个同作品重复图片（不计为资料缺口）`,
    `质量过滤：${totalQualityExcludedCount} 个素材文件`,
    `页面未提供：${unavailable.length} 个素材文件`,
    `下载失败：${failed.length} 个素材文件`,
    `可选内容未展示：${optionalAbsences.length} 项（不计为资料缺口）`,
    `尚未处理：${pendingCount} 个素材文件`,
    "",
    "文件结构：",
    "01_作品清单.xlsx：本批次作品与基础数据",
    "02_下载说明.txt：本次完成情况、页面未提供项与下载失败项",
    "03_作品素材：按作品分别归档的视频、图文、封面、音频和发布文案",
    ...(videoQualityLine ? [videoQualityLine] : []),
    "",
    `数据边界：仅包含当前登录账号在 ${contentPlatformName} 网页端已加载、可访问并成功获取的内容。`
  ];
  if (commerce || commerceAnchor) {
    lines.push("", "单作品可见小黄车：");
    const anchorStatus = commerceAnchor?.status;
    lines.push(`商品入口状态：${anchorStatus === "visible_direct_link" ? "页面可见，已留存直接链接" : anchorStatus === "visible_name_only" ? "页面可见" : "本次页面未观察到公开商品入口"}`);
    lines.push(`商品资料状态：${commerce?.status === "detail_observed" ? "已读取当前商品卡公开资料" : commerce?.status === "anchor_observed" ? "尚未读取商品详情" : "未观察"}`);
    const products = Array.isArray(commerce?.products) ? commerce.products : [];
    lines.push(`已记录商品数：${products.length}`);
    products.slice(0, 20).forEach((product, index) => {
      lines.push(`商品${index + 1}：${product.title || product.shortTitle || "标题未观察到"}`);
      if (product.shopName) lines.push(`店铺：${product.shopName}`);
      if (product.priceTexts?.length) lines.push(`页面可见价格：${product.priceTexts.join("、")}`);
      if (product.images?.length) lines.push(`页面可见商品图：${product.images.length} 张（链接见作品数据表）`);
    });
    if (!products.length && commerceAnchor?.displayName) lines.push(`页面展示名：${commerceAnchor.displayName}`);
    if (commerce?.observedAt || commerceAnchor?.observedAt) lines.push(`观察时间：${commerce?.observedAt || commerceAnchor.observedAt}`);
    lines.push("边界：商品详情仅在用户主动读取后记录；动态价格、销量、物流和评价是观察时点快照。不从作品文案或画面推断商品，不猜测隐藏商品ID、佣金或成交数据。");
  }
  if (audioUnavailableWithVideoCount) {
    lines.push(`${audioUnavailableWithVideoCount} 项成片音频无法提取；对应作品视频已正常保存，可直接播放检查声音。`);
  }
  if (partial) lines.push("本 ZIP 为暂停时的阶段成果，不代表所选素材已全部处理。");
  if (outcome.qualityOnly && successes.length) {
    lines.push(`全部可用资料已保存；${totalQualityExcludedCount} 项无效素材已自动过滤，不计为资料缺口，不影响后续分析与使用。`);
  } else if (outcome.qualityOnly) {
    lines.push(`处理已完成，${totalQualityExcludedCount} 项无效素材已自动过滤；未发现可收录素材，请查看过滤明细。`);
  }
  if (qualityExcluded.length) {
    lines.push("", "已过滤的无效素材：");
    qualityExcluded.forEach((item, index) => lines.push(`${index + 1}. ${item.name}｜${item.error}`));
  }
  if (duplicates.length) {
    lines.push("", "已排除的同作品重复图片：");
    duplicates.forEach((item, index) => lines.push(`${index + 1}. ${item.name}｜与 ${item.duplicateOf} 内容完全相同`));
  }
  if (optionalAbsences.length) {
    lines.push("", "正常未提供的可选内容：");
    optionalAbsences.forEach((item, index) => lines.push(`${index + 1}. ${item.name}｜${item.reason}`));
  }
  if (unavailable.length || failed.length) {
    lines.push("", "页面未提供或下载失败项（可保持原页面打开后单独重试）：");
    [...unavailable, ...failed].forEach((item, index) => lines.push(failureReportLine(item, index)));
  } else if (!partial) {
    if (!totalQualityExcludedCount) lines.push("", "本次所选素材均已写入压缩包。");
  }
  return lines.join("\r\n");
}

async function appendCommerceFinalFiles(job, partial, pendingCount) {
  const finalization = job.payload.commerceFinalization;
  if (!finalization || job.commerceFinalFilesWritten) return;
  const response = await chrome.runtime.sendMessage({
    type: "OFFSCREEN_FINALIZE_TMALL_PACKAGE",
    ...finalization,
    rootFolder: job.payload.rootFolder,
    successes: job.successes,
    failures: job.failures,
    optionalAbsences: Array.isArray(job.payload.optionalAbsences) ? job.payload.optionalAbsences : [],
    preflightQualityExcludedCount: Number(job.payload.preflightQualityExcludedCount || 0),
    partial: Boolean(partial),
    pendingCount: Number(pendingCount || 0)
  });
  if (!response?.ok) throw new Error(response?.error || "商品资料清单生成失败");
  for (const file of response.staticFiles || []) {
    if (!file?.name) continue;
    const bytes = file.base64 !== undefined ? fromBase64(file.base64) : encoder.encode(String(file.text || ""));
    await job.zip.addBytes(file.name, bytes);
  }
  job.commerceFinalFilesWritten = true;
}

async function appendContentFinalFiles(job, partial, pendingCount) {
  const finalization = job.payload.contentFinalization;
  if (!finalization || job.contentFinalFilesWritten) return;
  const response = await chrome.runtime.sendMessage({
    type: "OFFSCREEN_FINALIZE_CONTENT_PACKAGE",
    ...finalization,
    rootFolder: job.payload.rootFolder,
    successes: job.successes,
    failures: job.failures,
    duplicates: job.duplicates,
    duplicateExcludedCount: job.duplicates.length,
    requestedVideoShortEdge: Number(job.payload.videoTargetShortEdge || 0),
    videoAssetCount: Number(job.payload.videoAssetCount || 0),
    partial: Boolean(partial),
    pendingCount: Number(pendingCount || 0)
  });
  if (!response?.ok) throw new Error(response?.error || "作品资料清单生成失败");
  for (const file of response.staticFiles || []) {
    if (!file?.name) continue;
    const bytes = file.base64 !== undefined ? fromBase64(file.base64) : encoder.encode(String(file.text || ""));
    await job.zip.addBytes(file.name, bytes);
  }
  job.contentFinalFilesWritten = true;
}

async function finalizeZip(job, partial) {
  await requireCurrentDisclosureConsent();
  if (!["running", "paused"].includes(job.status)) throw new Error("当前批量任务无法导出");
  const requiredMediaKinds = job.payload.requiredMediaKinds || [];
  if (requiredMediaKinds.length && !job.successes.some((item) => requiredMediaKinds.includes(item.kind))) {
    throw new Error("本次没有成功保存任何所选主要素材，未生成 ZIP。请检查失败提示后重试；仅需要清单可使用“导出作品数据”。");
  }
  job.partial = Boolean(partial);
  job.status = "exporting";
  job.currentName = partial ? "正在整理当前已下载内容" : "正在完成 ZIP 目录";
  job.currentBytes = 0;
  job.currentTotalBytes = 0;
  await sendJobMessage("OFFSCREEN_ZIP_PROGRESS", job);
  const pendingCount = Math.max(0, job.assets.length - job.index);
  await appendCommerceFinalFiles(job, partial, pendingCount);
  await appendContentFinalFiles(job, partial, pendingCount);
  await requireCurrentDisclosureConsent();
  if (job.payload.includeReportFile !== false) {
    await job.zip.addBytes(
      `${job.payload.rootFolder}/${job.payload.reportName || "02_下载说明.txt"}`,
      encoder.encode(downloadReport(job.payload, job.successes, job.failures, { partial, pendingCount, unavailableCount: job.unavailableCount, duplicates: job.duplicates }))
    );
  }
  await requireCurrentDisclosureConsent();
  const completedZip = await job.zip.close();
  await requireCurrentDisclosureConsent();
  const file = await job.handle.getFile();
  const blobUrl = URL.createObjectURL(file);
  const baseFilename = String(job.payload.filename || "BrandBAI_批量下载.zip").replace(/\.zip$/i, "");
  job.outputFilename = partial ? `${baseFilename}_部分完成_${job.successes.length}项.zip` : `${baseFilename}.zip`;
  job.status = "saving";
  job.currentName = partial ? "正在保存当前成果" : "正在保存完整 ZIP";
  generatedFiles.set(job.payload.jobId, { blobUrl, root: job.root, tempName: job.tempName });
  await requireCurrentDisclosureConsent();
  try {
    const response = await chrome.runtime.sendMessage({
      type: "OFFSCREEN_ZIP_READY",
      ...publicJob(job),
      blobUrl,
      filename: job.outputFilename,
      workCount: job.payload.workCount,
      successCount: job.successes.length,
      networkDownloadCount: publicJob(job).networkDownloadCount,
      reusedDownloadCount: publicJob(job).reusedDownloadCount,
      unavailableCount: Number(job.unavailableCount || 0),
      failureCount: publicJob(job).failureCount,
      qualityExcludedCount: publicJob(job).qualityExcludedCount,
      duplicateExcludedCount: job.duplicates.length,
      zipEntries: completedZip.entries,
      zipSize: completedZip.size,
      partial: Boolean(partial),
      pendingCount
    });
    if (!response?.ok) throw new Error(response?.error || "浏览器未确认压缩包保存任务");
  } catch (error) {
    await cleanup(job.payload.jobId);
    throw error;
  }
}

async function failJob(job, error) {
  job.status = "failed";
  job.currentName = "批量任务中断";
  await job.writable?.abort().catch(() => {});
  await removeTempEntry(job.root, job.tempName);
  activeJobs.delete(job.payload.jobId);
  await chrome.runtime.sendMessage({
    type: "OFFSCREEN_ZIP_FAILED",
    ...publicJob(job),
    error: error?.message || String(error)
  }).catch(() => {});
}

async function processZipJob(job) {
  await requireCurrentDisclosureConsent();
  if (job.processingPromise) return job.processingPromise;
  job.processingPromise = (async () => {
    try {
      job.status = "running";
      while (job.index < job.assets.length) {
        if (job.pauseRequested) throw new ZipPausedError();
        const asset = job.assets[job.index];
        job.currentName = asset.name.split("/").at(-1);
        job.currentBytes = 0;
        job.currentTotalBytes = 0;
        await sendJobMessage("OFFSCREEN_ZIP_PROGRESS", job);
        let result;
        if (asset.text !== undefined) {
          result = await job.zip.addBytes(asset.name, encoder.encode(String(asset.text || "")))
            .then((value) => ({ ok: true, ...value }))
            .catch((error) => ({ ok: false, error: error?.message || String(error) }));
        } else {
          result = await addRemoteAsset(job.zip, asset, job);
        }
        if (result.ok) job.successes.push({ ...result, name: result.name || asset.name, size: result.size });
        else if (result.duplicateExcluded) job.duplicates.push({ ...result, name: result.name || asset.name });
        else job.failures.push({
          ...result,
          name: asset.name,
          error: result.error,
          kind: result.kind || asset.kind,
          workId: result.workId || asset.workId || ""
        });
        job.index += 1;
        job.currentBytes = 0;
        job.currentTotalBytes = 0;
        await sendJobMessage("OFFSCREEN_ZIP_PROGRESS", job);
      }
      await finalizeZip(job, false);
    } catch (error) {
      if (job.consentRevoked) {
        await job.writable.abort().catch(() => {});
        await job.root.removeEntry(job.tempName).catch(() => {});
        activeJobs.delete(job.payload.jobId);
        return;
      }
      if (error instanceof ZipPausedError || job.pauseRequested) {
        job.status = "paused";
        job.pauseRequested = false;
        job.abortController = null;
        job.currentBytes = 0;
        job.currentTotalBytes = 0;
        job.currentName = "任务已暂停，当前进度已保留";
        await sendJobMessage("OFFSCREEN_ZIP_PAUSED", job);
      } else {
        await failJob(job, error);
      }
    }
  })().finally(() => {
    job.processingPromise = null;
  });
  return job.processingPromise;
}

async function buildZip(payload, expectedEpoch) {
  const pending = {
    jobId: payload.jobId,
    expectedEpoch,
    root: null,
    tempName: `brandbai-${payload.jobId}.zip`,
    writable: null,
    revoked: false,
    operationPromise: null
  };
  if (activeJobs.has(payload.jobId) || pendingZipBuilds.has(payload.jobId)) {
    throw new Error("任务已经存在");
  }
  // Reserve the job before the first await. This makes duplicate BUILD
  // requests atomic even when two extension entry points click at once.
  pendingZipBuilds.set(payload.jobId, pending);
  const operation = Promise.resolve().then(async () => {
    let job = null;
    try {
      await assertConsentOperation(expectedEpoch);
      await orphanSweepPromise;
      if (pending.revoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      const root = await navigator.storage.getDirectory();
      pending.root = root;
      await assertConsentOperation(expectedEpoch);
      if (pending.revoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      const tempName = pending.tempName;
      const handle = await root.getFileHandle(tempName, { create: true });
      await assertConsentOperation(expectedEpoch);
      if (pending.revoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      const writable = await handle.createWritable({ keepExistingData: false });
      pending.writable = writable;
      await assertConsentOperation(expectedEpoch);
      if (pending.revoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      const zip = new StreamZip.StoredZipWriter(writable);
      const initialFailures = Array.isArray(payload.initialFailures)
        ? payload.initialFailures.map((item) => ({ ...item, unavailable: item?.unavailable !== false }))
        : [];
      job = {
        payload,
        root,
        tempName,
        handle,
        writable,
        zip,
        assets: Array.isArray(payload.assets) ? payload.assets : [],
        successes: [],
        duplicates: [],
        failures: initialFailures,
        initialFailureCount: initialFailures.length,
        unavailableCount: initialFailures.filter((item) => item.unavailable && !item.qualityExcluded).length,
        index: 0,
        status: "running",
        currentName: payload.platform === "commerce" ? "正在写入商品资料" : "正在写入作品清单",
        currentBytes: 0,
        currentTotalBytes: 0,
        lastProgressAt: 0,
        pauseRequested: false,
        consentRevoked: false,
        abortController: null,
        initializationPromise: operation,
        processingPromise: null,
        partial: false,
        commerceFinalFilesWritten: false,
        contentFinalFilesWritten: false,
        seenDedupeHashes: new Map(),
        uniqueDedupeCounts: new Map(),
        commerceAssetCache: new Map(),
        outputFilename: ""
      };
      if (pending.revoked) job.consentRevoked = true;
      pendingZipBuilds.delete(payload.jobId);
      activeJobs.set(payload.jobId, job);
      if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      if (Array.isArray(payload.staticFiles) && payload.staticFiles.length) {
        for (const file of payload.staticFiles) {
          if (!file?.name) continue;
          await assertConsentOperation(expectedEpoch);
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          const bytes = file.base64 !== undefined ? fromBase64(file.base64) : encoder.encode(String(file.text || ""));
          await zip.addBytes(file.name, bytes);
          await assertConsentOperation(expectedEpoch);
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        }
      } else if (payload.workbookBase64) {
        await assertConsentOperation(expectedEpoch);
        if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
        await zip.addBytes(`${payload.rootFolder}/01_作品清单.xlsx`, fromBase64(payload.workbookBase64));
        await assertConsentOperation(expectedEpoch);
        if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      }
      processZipJob(job).catch(() => {});
    } catch (error) {
      pendingZipBuilds.delete(payload.jobId);
      if (job) {
        job.consentRevoked = error?.message === RuntimePolicy.CONSENT_REQUIRED_ERROR || pending.revoked;
        await job.writable?.abort().catch(() => {});
        await removeTempEntry(job.root, job.tempName);
        activeJobs.delete(payload.jobId);
      } else {
        await pending.writable?.abort().catch(() => {});
        await removeTempEntry(pending.root, pending.tempName);
      }
      throw error;
    }
  });
  pending.operationPromise = operation;
  return operation;
}

async function pauseZip(jobId) {
  const job = activeJobs.get(jobId);
  if (!job) throw new Error("批量任务已不在运行，请重新创建任务");
  if (job.status === "paused") return publicJob(job);
  if (job.status !== "running") throw new Error("当前批量任务无法暂停");
  job.pauseRequested = true;
  job.status = "pausing";
  job.currentName = "正在暂停并保存当前进度";
  await sendJobMessage("OFFSCREEN_ZIP_PAUSING", job);
  job.abortController?.abort();
  if (job.processingPromise) {
    await Promise.race([
      job.processingPromise,
      new Promise((resolve) => setTimeout(resolve, 15000))
    ]);
  }
  return publicJob(job);
}

async function resumeZip(jobId) {
  const job = activeJobs.get(jobId);
  if (!job) throw new Error("上次批量下载进度已失效，请重新创建任务");
  if (job.status !== "paused") throw new Error(job.status === "running" ? "批量任务已经在继续下载" : "当前批量任务无法继续");
  job.pauseRequested = false;
  job.status = "running";
  job.currentName = job.assets[job.index]?.name?.split("/").at(-1) || "正在继续批量下载";
  await sendJobMessage("OFFSCREEN_ZIP_RESUMED", job);
  processZipJob(job).catch(() => {});
  return publicJob(job);
}

async function exportPartialZip(jobId) {
  const job = activeJobs.get(jobId);
  if (!job) throw new Error("上次批量下载进度已失效，无法导出当前成果");
  if (job.status === "running") await pauseZip(jobId);
  if (job.status === "pausing" && job.processingPromise) await job.processingPromise;
  if (job.status !== "paused") throw new Error("任务仍在安全暂停，请稍后再导出当前成果");
  await finalizeZip(job, true);
  return publicJob(job);
}

async function cleanup(jobId) {
  const job = activeJobs.get(jobId);
  if (job) {
    job.pauseRequested = true;
    job.abortController?.abort();
    if (job.processingPromise) {
      await Promise.race([
        job.processingPromise,
        new Promise((resolve) => setTimeout(resolve, 5000))
      ]).catch(() => {});
    }
    await job.writable?.abort().catch(() => {});
    job.writable = null;
    await removeTempEntry(job.root, job.tempName);
    activeJobs.delete(jobId);
  }
  const generated = generatedFiles.get(jobId);
  if (generated) {
    URL.revokeObjectURL(generated.blobUrl);
    await generated.root.removeEntry(generated.tempName).catch(() => {});
    generatedFiles.delete(jobId);
  }
}

async function cleanupRemoteJob(job, options = {}) {
  if (!job) return;
  job.consentRevoked = Boolean(job.consentRevoked || options.revoked);
  job.pauseRequested = Boolean(job.pauseRequested || options.revoked);
  job.abortController?.abort();
  await job.writable?.abort().catch(() => {});
  job.writable = null;
  if (job.blobUrl) {
    URL.revokeObjectURL(job.blobUrl);
    job.blobUrl = "";
  }
  await removeTempEntry(job.root, job.tempName);
  preparedRemoteFiles.delete(job.payload?.jobId);
}

async function decodeCompleteAudio(file) {
  const AudioContextClass = globalThis.AudioContext || globalThis.webkitAudioContext;
  if (!AudioContextClass || !globalThis.BrandbaiAudioExtraction?.audioBufferToDownload) {
    throw new Error("当前 Chrome 无法在本机提取成片音频");
  }
  const context = new AudioContextClass({ latencyHint: "playback" });
  try {
    const mediaBytes = await file.arrayBuffer();
    const decoded = await context.decodeAudioData(mediaBytes);
    return await BrandbaiAudioExtraction.audioBufferToDownload(decoded, globalThis);
  } catch (error) {
    throw new Error(`成片音频提取失败：${error?.message || String(error)}`);
  } finally {
    await context.close().catch(() => {});
  }
}

async function bufferOpenedMediaForAudio(opened, job, progressAsset = null) {
  const root = await navigator.storage.getDirectory();
  const tempName = `brandbai-audio-source-${job.payload?.jobId || Date.now()}-${crypto.randomUUID().slice(0, 8)}.part`;
  const handle = await root.getFileHandle(tempName, { create: true });
  const writable = await handle.createWritable();
  let total = 0;
  try {
    for await (const chunk of opened.chunks) {
      await requireCurrentDisclosureConsent();
      if (job.pauseRequested) throw new ZipPausedError();
      if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk || []);
      await writable.write(bytes);
      total += bytes.length;
      if (progressAsset) reportTransferProgress(job, progressAsset, total, opened.declaredSize);
    }
    await writable.close();
    const file = await handle.getFile();
    return await decodeCompleteAudio(file);
  } catch (error) {
    await writable.abort().catch(() => {});
    throw error;
  } finally {
    await root.removeEntry(tempName).catch(() => {});
  }
}

async function downloadRemoteFile(payload) {
  const kind = new Set(["video", "audio", "image", "cover"]).has(payload.kind) ? payload.kind : "";
  if (!kind) throw new Error("下载任务缺少有效的素材类型");
  const job = {
    payload: { jobId: payload.jobId, tabId: Number(payload.tabId), platform: payload.platform },
    abortController: null,
    pauseRequested: false,
    consentRevoked: false,
    root: null,
    tempName: "",
    writable: null,
    blobUrl: "",
    operationPromise: null
  };
  activeRemoteJobs.set(payload.jobId, job);
  const operation = Promise.resolve().then(async () => {
    const failures = [];
    try {
      await orphanSweepPromise;
      await requireCurrentDisclosureConsent();
      if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
      for (let index = 0; index < (payload.candidates || []).length; index += 1) {
        try {
          const opened = await openCandidate(payload.candidates[index], payload.extractAudio ? "video" : kind, job, "include");
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          const root = await navigator.storage.getDirectory();
          job.root = root;
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          const tempName = `brandbai-single-${payload.jobId}-${index}.part`;
          job.tempName = tempName;
          const handle = await root.getFileHandle(tempName, { create: true });
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          const writable = await handle.createWritable();
          job.writable = writable;
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          let total = 0;
          for await (const chunk of opened.chunks) {
            await requireCurrentDisclosureConsent();
            if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
            const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk || []);
            await writable.write(bytes);
            if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
            total += bytes.length;
          }
          await requireCurrentDisclosureConsent();
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          await writable.close();
          job.writable = null;
          await requireCurrentDisclosureConsent();
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          const file = await handle.getFile();
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          const extractedAudio = payload.extractAudio ? await decodeCompleteAudio(file) : null;
          const detectedExtension = payload.extractAudio ? extractedAudio.extension : opened.detectedExtension;
          const mediaType = payload.extractAudio ? extractedAudio.contentType : DownloadNaming.contentTypeForMedia(detectedExtension, kind, opened.contentType);
          const blobUrl = URL.createObjectURL(payload.extractAudio
            ? new Blob([extractedAudio.bytes], { type: mediaType })
            : new Blob([file], { type: mediaType }));
          job.blobUrl = blobUrl;
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          await requireCurrentDisclosureConsent();
          if (job.consentRevoked) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
          preparedRemoteFiles.set(payload.jobId, job);
          return {
            accepted: true,
            jobId: payload.jobId,
            blobUrl,
            detectedExtension,
            candidateIndex: index,
            bytes: payload.extractAudio ? extractedAudio.bytes.byteLength : total,
            encoding: payload.extractAudio ? extractedAudio.encoding : "",
            encodingFallback: payload.extractAudio ? extractedAudio.fallback : false,
            finalUrl: opened.finalUrl
          };
        } catch (error) {
          await cleanupRemoteJob(job, { revoked: job.consentRevoked || error?.message === RuntimePolicy.CONSENT_REQUIRED_ERROR });
          job.root = null;
          job.tempName = "";
          if (error?.message === RuntimePolicy.CONSENT_REQUIRED_ERROR || job.consentRevoked) throw error;
          failures.push(`${index + 1}:${error?.message || String(error)}`);
        }
      }
      throw new Error(`全部 ${(payload.candidates || []).length} 个下载地址均失败（${failures.join("；")}）`);
    } finally {
      activeRemoteJobs.delete(payload.jobId);
    }
  });
  job.operationPromise = operation;
  return operation;
}

async function revokeConsentWork() {
  const pendingBuilds = Array.from(pendingZipBuilds.values());
  const zipJobs = Array.from(activeJobs.values());
  const remoteJobs = Array.from(activeRemoteJobs.values());
  for (const pending of pendingBuilds) {
    pending.revoked = true;
    await pending.writable?.abort().catch(() => {});
    await removeTempEntry(pending.root, pending.tempName);
  }
  for (const job of zipJobs) {
    job.consentRevoked = true;
    job.pauseRequested = true;
    job.abortController?.abort();
    await job.writable?.abort().catch(() => {});
    await removeTempEntry(job.root, job.tempName);
  }
  for (const job of remoteJobs) {
    job.consentRevoked = true;
    job.pauseRequested = true;
    job.abortController?.abort();
    await cleanupRemoteJob(job, { revoked: true });
  }
  await waitForSettlement([
    ...pendingBuilds.map((pending) => pending.operationPromise),
    ...zipJobs.flatMap((job) => [job.initializationPromise, job.processingPromise]),
    ...remoteJobs.map((job) => job.operationPromise)
  ]);
  for (const pending of pendingBuilds) {
    await pending.writable?.abort().catch(() => {});
    await removeTempEntry(pending.root, pending.tempName);
    pendingZipBuilds.delete(pending.jobId);
  }
  for (const job of zipJobs) {
    await job.writable?.abort().catch(() => {});
    await removeTempEntry(job.root, job.tempName);
    activeJobs.delete(job.payload.jobId);
  }
  for (const job of remoteJobs) {
    await cleanupRemoteJob(job, { revoked: true });
    activeRemoteJobs.delete(job.payload.jobId);
  }
  for (const [jobId] of generatedFiles) await cleanup(jobId);
  for (const job of Array.from(preparedRemoteFiles.values())) await cleanupRemoteJob(job, { revoked: true });
  await sweepOrphanedTempFiles().catch(() => {});
}

async function handleOffscreenMessage(message) {
  if (message?.type === "OFFSCREEN_DOWNLOAD_REMOTE") {
    return downloadRemoteFile(message.payload || {});
  }
  if (message?.type === "OFFSCREEN_BUILD_ZIP") {
    try {
      const epoch = await beginConsentOperation();
      await buildZip(message.payload, epoch);
      await assertConsentOperation(epoch);
      return { accepted: true, jobId: message.payload?.jobId };
    } catch (error) {
      return { accepted: false, jobId: message.payload?.jobId, error: error?.message || String(error) };
    }
  }
  if (message?.type === "OFFSCREEN_GET_ZIP_JOB") {
    return { ok: true, job: publicJob(activeJobs.get(message.jobId)) };
  }
  if (message?.type === "OFFSCREEN_PAUSE_ZIP") {
    await requireCurrentDisclosureConsent();
    return { ok: true, job: await pauseZip(message.jobId) };
  }
  if (message?.type === "OFFSCREEN_RESUME_ZIP") {
    await requireCurrentDisclosureConsent();
    return { ok: true, job: await resumeZip(message.jobId) };
  }
  if (message?.type === "OFFSCREEN_EXPORT_ZIP") {
    await requireCurrentDisclosureConsent();
    return { ok: true, job: await exportPartialZip(message.jobId) };
  }
  if (message?.type === "OFFSCREEN_CLEANUP_ZIP") {
    await cleanup(message.jobId);
    return { cleaned: true };
  }
  if (message?.type === "OFFSCREEN_CLEANUP_REMOTE") {
    const jobId = String(message.jobId || "");
    const job = preparedRemoteFiles.get(jobId) || activeRemoteJobs.get(jobId);
    const cleanupPromise = job
      ? cleanupRemoteJob(job, { revoked: false })
      : navigator.storage.getDirectory().then((root) => Promise.all(
          Array.from({ length: 32 }, (_value, index) => removeTempEntry(root, `brandbai-single-${jobId}-${index}.part`))
        ));
    await cleanupPromise;
    return { cleaned: true };
  }
  if (message?.type === "OFFSCREEN_REVOKE_CONSENT") {
    await revokeConsentWork();
    return { cleaned: true };
  }
  return { accepted: false, ok: false, error: "未知的压缩模块指令" };
}

if (typeof globalThis.BrandbaiOffscreenInstall !== "function") {
  throw new Error("压缩模块启动程序未加载");
}
globalThis.BrandbaiOffscreenInstall(handleOffscreenMessage);
