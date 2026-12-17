(function attachCollectorModel(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  root.BrandbaiCollectorModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildCollectorModel() {
  "use strict";

  const ROOT_COMMENT_MARKERS = [
    "/aweme/v1/web/comment/list/",
    "/comment/list/"
  ];
  const REPLY_MARKERS = [
    "/aweme/v1/web/comment/list/reply/",
    "/comment/list/reply/"
  ];

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).trim();
  }

  function asNumber(value, fallback = 0) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function pick(object, keys, fallback = "") {
    if (!object || typeof object !== "object") return fallback;
    for (const key of keys) {
      const value = object[key];
      if (value !== undefined && value !== null && value !== "") return value;
    }
    return fallback;
  }

  function findScalar(value, keys, depth = 0) {
    if (depth > 8 || value === null || value === undefined) return undefined;
    if (Array.isArray(value)) {
      for (const item of value) {
        const found = findScalar(item, keys, depth + 1);
        if (found !== undefined) return found;
      }
      return undefined;
    }
    if (typeof value !== "object") return undefined;
    for (const key of keys) {
      if (Object.prototype.hasOwnProperty.call(value, key)) return value[key];
    }
    for (const nested of Object.values(value)) {
      const found = findScalar(nested, keys, depth + 1);
      if (found !== undefined) return found;
    }
    return undefined;
  }

  function findCommentList(value, depth = 0) {
    if (depth > 8 || value === null || value === undefined) return [];
    if (Array.isArray(value)) {
      if (value.some((item) => item && typeof item === "object" && pick(item, ["cid", "comment_id"]))) {
        return value;
      }
      for (const item of value) {
        const found = findCommentList(item, depth + 1);
        if (found.length) return found;
      }
      return [];
    }
    if (typeof value !== "object") return [];
    for (const key of ["comments", "comment_list", "items"]) {
      if (Array.isArray(value[key])) {
        const candidate = value[key];
        if (!candidate.length || candidate.some((item) => item && typeof item === "object")) {
          return candidate;
        }
      }
    }
    for (const nested of Object.values(value)) {
      const found = findCommentList(nested, depth + 1);
      if (found.length) return found;
    }
    return [];
  }

  function parseQuery(url) {
    try {
      return new URL(url).searchParams;
    } catch (_error) {
      return new URLSearchParams();
    }
  }

  function classifyPayload(url, payload) {
    const lower = asText(url).toLowerCase();
    const query = parseQuery(url);
    if (REPLY_MARKERS.some((marker) => lower.includes(marker)) || query.get("comment_id")) {
      return "reply";
    }
    if (ROOT_COMMENT_MARKERS.some((marker) => lower.includes(marker))) return "comment";
    const comments = findCommentList(payload);
    return comments.length ? "comment" : "";
  }

  function awemeIdFromUrl(value) {
    const url = asText(value);
    try {
      const parsed = new URL(url);
      const modal = parsed.searchParams.get("modal_id");
      if (/^\d{8,}$/.test(modal || "")) return modal;
    } catch (_error) {
      // Fall through to path matching.
    }
    const match = url.match(/\/(?:video|note|photo)\/(\d{8,})/);
    return match ? match[1] : "";
  }

  function awemeIdForPayload(url, fallbackAwemeId) {
    const query = parseQuery(url);
    return asText(query.get("aweme_id") || query.get("item_id") || query.get("itemId") || fallbackAwemeId);
  }

  function authorSeed(item) {
    const user = item && typeof item.user === "object" ? item.user : {};
    return asText(pick(user, ["sec_uid", "secUid", "uid", "id", "unique_id", "uniqueId", "short_id", "nickname"], "匿名评论者"));
  }

  async function sha256(value) {
    const input = new TextEncoder().encode(asText(value));
    const buffer = await crypto.subtle.digest("SHA-256", input);
    return Array.from(new Uint8Array(buffer), (byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  async function stableAlias(seed) {
    const digest = await sha256(seed || "匿名评论者");
    return `评论者_${digest.slice(0, 10)}`;
  }

  function domAuthorSeed(item) {
    const rawUrl = asText(item && item.userUrl);
    if (rawUrl) {
      try {
        const parsed = new URL(rawUrl, "https://www.douyin.com/");
        const match = parsed.pathname.match(/\/user\/([^/?#]+)/);
        if (match) return decodeURIComponent(match[1]);
        const tiktok = parsed.pathname.match(/^\/@([^/?#]+)/);
        if (tiktok) return decodeURIComponent(tiktok[1]);
      } catch (_error) {
        // Fall back to the visible nickname below.
      }
    }
    return asText(item && item.nickname) || "匿名评论者";
  }

  function normalizedNickname(value) {
    return asText(value).replace(/(?:的)?头像$/u, "").replace(/\s+/g, " ").trim();
  }

  async function commentFingerprint(awemeId, authorToken, text) {
    const normalizedText = asText(text)
      .normalize("NFKC")
      .toLowerCase()
      .replace(/\[[^\]]{1,16}\]/gu, "")
      .replace(/[^\p{L}\p{N}]+/gu, "") || "__symbol_only__";
    return `fingerprint_${(await sha256(`${awemeId}|${authorToken}|${normalizedText}`)).slice(0, 32)}`;
  }

  function unixTimeText(value) {
    const seconds = asNumber(value, 0);
    if (!seconds) return "";
    try {
      return new Date(seconds * 1000).toISOString();
    } catch (_error) {
      return "";
    }
  }

  async function normalizeNetworkComment(item, context) {
    if (!item || typeof item !== "object") return null;
    const text = asText(pick(item, ["text", "content", "comment_text"]));
    if (!text) return null;
    const awemeId = asText(context.awemeId);
    const platformId = asText(pick(item, ["cid", "comment_id"]));
    const seed = authorSeed(item);
    const user = item && typeof item.user === "object" ? item.user : {};
    const fingerprintAuthor = normalizedNickname(user.nickname) || seed;
    const authorAlias = await stableAlias(seed);
    const generated = platformId || `generated_${(await sha256(`${awemeId}|${seed}|${text}|${pick(item, ["create_time"], "")}`)).slice(0, 20)}`;
    return {
      key: `${context.taskId}:${generated}`,
      taskId: context.taskId,
      awemeId,
      commentId: generated,
      idSource: platformId ? "platform" : "generated",
      text,
      authorAlias,
      fingerprint: await commentFingerprint(awemeId, fingerprintAuthor, text),
      authorName: "",
      createTime: unixTimeText(pick(item, ["create_time", "createTime"], 0)),
      likeCount: asNumber(pick(item, ["digg_count", "like_count", "likeCount"], 0)),
      replyCount: asNumber(pick(item, ["reply_comment_total", "reply_count", "replyCount"], 0)),
      ipLabel: asText(pick(item, ["ip_label", "ipLabel"])),
      source: "browser_response",
      capturedAt: new Date().toISOString()
    };
  }

  async function normalizeDomComment(item, context) {
    if (!item || typeof item !== "object") return null;
    const text = asText(item.text);
    if (!text) return null;
    const seed = domAuthorSeed(item);
    const fingerprintAuthor = normalizedNickname(item.nickname) || seed;
    const authorAlias = await stableAlias(seed);
    const commentId = asText(item.commentId) || `generated_${(await sha256(`${context.awemeId}|${seed}|${text}`)).slice(0, 20)}`;
    return {
      key: `${context.taskId}:${commentId}`,
      taskId: context.taskId,
      awemeId: asText(context.awemeId),
      commentId,
      idSource: asText(item.commentId) ? "platform_dom" : "generated_dom",
      text,
      authorAlias,
      fingerprint: await commentFingerprint(asText(context.awemeId), fingerprintAuthor, text),
      authorName: "",
      createTime: asText(pick(item, ["createTime", "timeText", "displayTime"])),
      likeCount: asNumber(item.likeCount, 0),
      replyCount: asNumber(item.replyCount, 0),
      ipLabel: asText(item.ipLabel),
      source: "visible_dom_fallback",
      capturedAt: new Date().toISOString()
    };
  }

  function terminalState(payload) {
    const raw = findScalar(payload, ["has_more", "hasMore", "more"]);
    if (raw === undefined || raw === null) return { terminalKnown: false, hasMore: null };
    const hasMore = raw === true || raw === 1 || raw === "1" || raw === "true";
    return { terminalKnown: true, hasMore };
  }

  function cursorValue(payload) {
    const raw = findScalar(payload, ["cursor", "max_cursor"]);
    return raw === undefined || raw === null ? "" : String(raw);
  }

  return {
    asNumber,
    asText,
    awemeIdForPayload,
    awemeIdFromUrl,
    classifyPayload,
    cursorValue,
    findCommentList,
    normalizeDomComment,
    normalizeNetworkComment,
    stableAlias,
    terminalState
  };
});
