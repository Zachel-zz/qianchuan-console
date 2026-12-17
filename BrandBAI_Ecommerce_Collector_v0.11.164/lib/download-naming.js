(function attachDownloadNaming(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiDownloadNaming = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildDownloadNaming() {
  "use strict";

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).trim();
  }

  function decodeTextComponent(value) {
    let decoded = asText(value);
    for (let attempt = 0; attempt < 2 && /%[0-9a-f]{2}/i.test(decoded); attempt += 1) {
      try {
        const next = decodeURIComponent(decoded);
        if (next === decoded) break;
        decoded = next;
      } catch (_error) {
        break;
      }
    }
    return decoded;
  }

  function sanitizeComponent(value, fallback = "未命名", maxLength = 56) {
    const cleaned = decodeTextComponent(value)
      .normalize("NFKC")
      .replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_")
      .replace(/\s+/g, " ")
      .replace(/_+/g, "_")
      .replace(/^[. _]+|[. _]+$/g, "");
    const safe = cleaned || fallback;
    return Number.isFinite(maxLength) && maxLength > 0 ? safe.slice(0, maxLength) : safe;
  }

  function safeWorkId(value) {
    return sanitizeComponent(value, "作品ID未知", Number.POSITIVE_INFINITY);
  }

  function chinaDateStamp(value) {
    const parsed = new Date(value || "");
    if (!Number.isFinite(parsed.getTime())) return "日期未知";
    const china = new Date(parsed.getTime() + 8 * 60 * 60 * 1000);
    return `${china.getUTCFullYear()}${String(china.getUTCMonth() + 1).padStart(2, "0")}${String(china.getUTCDate()).padStart(2, "0")}`;
  }

  function localDateTimeStamp(value = new Date()) {
    const parsed = value instanceof Date ? value : new Date(value);
    const date = Number.isFinite(parsed.getTime()) ? parsed : new Date();
    return [
      date.getFullYear(),
      String(date.getMonth() + 1).padStart(2, "0"),
      String(date.getDate()).padStart(2, "0"),
      "_",
      String(date.getHours()).padStart(2, "0"),
      String(date.getMinutes()).padStart(2, "0"),
      String(date.getSeconds()).padStart(2, "0")
    ].join("");
  }

  function stripTrailingDateTokens(value) {
    return asText(value)
      .replace(/[\s_-]+20\d{6}(?:[\s_-]+\d{6})?$/u, "")
      .replace(/[\s_-]+$/u, "")
      .trim();
  }

  function workFileBase(work, index = 1) {
    const sequence = String(Math.max(1, Number(index) || 1)).padStart(3, "0");
    const published = chinaDateStamp(work?.createTime);
    const author = sanitizeComponent(work?.author, "作者未知", 24);
    const title = sanitizeComponent(work?.title, "未命名作品", 36);
    return `${sequence}_${published}_${author}_${title}_${safeWorkId(work?.awemeId)}`;
  }

  function workFolder(work, index = 1) {
    const sequence = String(Math.max(1, Number(index) || 1)).padStart(3, "0");
    const published = chinaDateStamp(work?.createTime);
    const author = sanitizeComponent(work?.author, "作者未知", 24);
    return `${sequence}_${published}_${author}_${safeWorkId(work?.awemeId)}`;
  }

  function downloadFolder(works, pageType, value = new Date()) {
    const list = Array.isArray(works) ? works.filter(Boolean) : [];
    const first = list[0] || {};
    const platform = first.platform === "tiktok" ? "TikTok" : "抖音";
    if (list.length === 1) {
      return `BrandBAI/${singleArchiveBase(first)}`;
    }
    return `BrandBAI/${batchArchiveBase(list, pageType, value)}`;
  }

  function singleArchiveBase(work) {
    const platform = work?.platform === "tiktok" ? "TikTok" : "抖音";
    return `BrandBAI_${platform}单作品_${sanitizeComponent(work?.author, "作者未知", 28)}_${safeWorkId(work?.awemeId)}`;
  }

  function batchArchiveBase(works, pageType, value = new Date()) {
    const list = Array.isArray(works) ? works.filter(Boolean) : [];
    const first = list[0] || {};
    const platform = first.platform === "tiktok" ? "TikTok" : "抖音";
    const isSearch = pageType === "search";
    const scope = isSearch
      ? list.find((work) => asText(work?.sourceKeyword))?.sourceKeyword || "搜索结果"
      : first.author || "达人作品";
    return `BrandBAI_${platform}批量下载_${isSearch ? "搜索" : "达人"}_${sanitizeComponent(scope, isSearch ? "搜索结果" : "达人作品", 32)}_${localDateTimeStamp(value)}`;
  }

  function xiaohongshuArchiveBase(options = {}, value = new Date()) {
    const scope = asText(options.scope).toLowerCase();
    const timestamp = localDateTimeStamp(value);
    if (scope === "note") {
      const task = options.includeData === false ? "单篇素材" : "单篇下载";
      const subject = sanitizeComponent(options.subject, "小红书笔记", 34);
      const noteId = sanitizeComponent(options.noteId, "笔记ID未知", 40);
      return `BrandBAI_小红书${task}_${subject}_${noteId}_${timestamp}`;
    }
    if (scope === "profile") {
      return `BrandBAI_小红书批量下载_达人_${sanitizeComponent(options.subject, "达人主页", 34)}_${timestamp}`;
    }
    if (scope === "project") {
      const subject = sanitizeComponent(stripTrailingDateTokens(options.subject), "多关键词研究", 38);
      return `BrandBAI_小红书跨关键词研究_${subject}_${timestamp}`;
    }
    return `BrandBAI_小红书批量下载_搜索_${sanitizeComponent(options.subject, "搜索结果", 34)}_${timestamp}`;
  }

  function xiaohongshuWorkbookFilename(options = {}, value = new Date()) {
    const scope = asText(options.scope).toLowerCase();
    const timestamp = localDateTimeStamp(value);
    if (scope === "note") {
      const subject = sanitizeComponent(options.subject, "小红书笔记", 30);
      const noteId = sanitizeComponent(options.noteId, "笔记ID未知", 40);
      return `BrandBAI_小红书笔记数据_${subject}_${noteId}_${timestamp}.xlsx`;
    }
    if (scope === "profile") {
      return `BrandBAI_小红书笔记清单_达人_${sanitizeComponent(options.subject, "达人主页", 34)}_${timestamp}.xlsx`;
    }
    return `BrandBAI_小红书笔记清单_搜索_${sanitizeComponent(options.subject, "搜索结果", 34)}_${timestamp}.xlsx`;
  }

  function xiaohongshuCommentFilename(options = {}, value = new Date()) {
    const subject = sanitizeComponent(options.subject, "小红书笔记", 30);
    const noteId = sanitizeComponent(options.noteId, "笔记ID未知", 40);
    const range = sanitizeComponent(options.range, "", 36);
    const rangePart = range ? `_${range}` : "";
    return `BrandBAI_小红书评论_${subject}_${noteId}${rangePart}_${localDateTimeStamp(value)}.xlsx`;
  }

  function assetFilename(work, index, kind, details = {}) {
    const base = workFileBase(work, index);
    if (kind === "video") return `${base}_视频_${sanitizeComponent(details.label, "原始清晰度", 24)}.${details.extension || "mp4"}`;
    if (kind === "image") return `${base}_图文_${String(Math.max(1, Number(details.imageIndex) || 1)).padStart(2, "0")}.${details.extension || "jpg"}`;
    if (kind === "cover") return `${base}_封面.${details.extension || "jpg"}`;
    if (kind === "audio") return `${base}_音频.${details.extension || "aac"}`;
    if (kind === "caption") return `${base}_发布文案.txt`;
    return `${base}_${sanitizeComponent(kind, "素材", 20)}.${details.extension || "bin"}`;
  }

  function extensionFromContentType(value) {
    const type = asText(value).toLowerCase().split(";", 1)[0];
    const mappings = {
      "image/jpeg": "jpg",
      "image/jpg": "jpg",
      "image/png": "png",
      "image/webp": "webp",
      "image/avif": "avif",
      "image/gif": "gif",
      "video/mp4": "mp4",
      "audio/mpeg": "mp3",
      "audio/mp4": "m4a"
    };
    return mappings[type] || "";
  }

  function contentTypeForMedia(extension, kind, declaredType = "") {
    const ext = asText(extension).toLowerCase().replace(/[^a-z0-9]/g, "");
    const normalizedKind = kind === "cover" ? "image" : asText(kind).toLowerCase();
    const mappings = {
      jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp", avif: "image/avif",
      gif: "image/gif", heic: "image/heic", bmp: "image/bmp", tif: "image/tiff", tiff: "image/tiff",
      mp4: "video/mp4", mov: "video/quicktime", webm: "video/webm", flv: "video/x-flv", ts: "video/mp2t", mpg: "video/mpeg",
      mp3: "audio/mpeg", m4a: "audio/mp4", aac: "audio/aac", wav: "audio/wav", ogg: "audio/ogg", flac: "audio/flac"
    };
    if (mappings[ext]) return mappings[ext];
    const declared = asText(declaredType).toLowerCase().split(";", 1)[0].trim();
    return declared.startsWith(`${normalizedKind}/`) ? declared : "application/octet-stream";
  }

  function replaceFileExtension(value, extension) {
    const name = asText(value);
    const safeExtension = asText(extension).toLowerCase().replace(/[^a-z0-9]/g, "");
    if (!name || !safeExtension) return name;
    return /\.[a-z0-9]{1,8}$/i.test(name)
      ? name.replace(/\.[a-z0-9]{1,8}$/i, `.${safeExtension}`)
      : `${name}.${safeExtension}`;
  }

  return {
    assetFilename,
    batchArchiveBase,
    chinaDateStamp,
    decodeTextComponent,
    downloadFolder,
    localDateTimeStamp,
    contentTypeForMedia,
    extensionFromContentType,
    replaceFileExtension,
    safeWorkId,
    sanitizeComponent,
    singleArchiveBase,
    stripTrailingDateTokens,
    xiaohongshuArchiveBase,
    xiaohongshuCommentFilename,
    xiaohongshuWorkbookFilename,
    workFileBase,
    workFolder
  };
});
