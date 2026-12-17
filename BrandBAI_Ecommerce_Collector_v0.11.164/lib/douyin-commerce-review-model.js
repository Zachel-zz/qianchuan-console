(function attachDouyinCommerceReviewModel(root, factory) {
  const collector = typeof module === "object" && module.exports
    ? require("./collector-model.js") : root.BrandbaiCollectorModel;
  const api = factory(collector);
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiDouyinCommerceReviewModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildDouyinCommerceReviewModel(Collector) {
  "use strict";

  const LEASE_KEYS = Object.freeze([
    "documentToken", "contextKey", "generation", "sourceWorkId", "sourceSurfaceInstance",
    "productPanelInstanceId", "reviewSurfaceInstanceId", "filterKey"
  ]);
  const COMPLETE = "complete_visible_panel_exhausted";

  function text(value, max = 500) {
    return value === null || value === undefined ? "" : String(value).trim().slice(0, max);
  }

  function count(value) {
    if (value === null || value === undefined || value === "") return null;
    const number = Number(value);
    return Number.isFinite(number) && number >= 0 ? Math.floor(number) : null;
  }

  function normalizeLease(value) {
    if (!value || typeof value !== "object") throw new Error("请重新打开当前商品评价，再开始读取");
    const lease = {};
    for (const key of LEASE_KEYS) {
      if (typeof value[key] !== "string") throw new Error("商品评价页面身份不完整，请重新识别");
      lease[key] = text(value[key], 2048);
      if (!lease[key] || value[key].trim().length > 2048) throw new Error("商品评价页面身份不完整，请重新识别");
    }
    if (!/^\d{6,30}$/.test(lease.sourceWorkId)) throw new Error("当前作品身份未确认，请重新识别");
    return lease;
  }

  function sameLease(left, right) {
    try {
      const a = normalizeLease(left), b = normalizeLease(right);
      return LEASE_KEYS.every((key) => a[key] === b[key]);
    } catch (_error) { return false; }
  }

  async function digest(value) {
    const data = new TextEncoder().encode(String(value));
    const bytes = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", data));
    return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  async function leaseKey(lease) {
    return digest(JSON.stringify(normalizeLease(lease)));
  }

  function productSnapshot(raw, lease) {
    const product = raw || {};
    const sourceWorkId = text(product.sourceWorkId) || lease.sourceWorkId;
    if (sourceWorkId !== lease.sourceWorkId) throw new Error("商品与当前作品不匹配，请重新读取商品资料");
    const productId = /^\d{6,30}$/.test(text(product.productId)) ? text(product.productId) : "";
    return {
      productId, productKey: text(product.productKey, 2048),
      title: text(product.title, 500), shopName: text(product.shopName, 300),
      priceText: text(product.priceText, 180), sourceWorkId,
      identityStatus: productId ? "verified_product_id" : "visible_surface_only"
    };
  }

  function observedImageSource(value) {
    try {
      const url = new URL(text(value?.url || value, 8192));
      if (url.protocol !== "https:" || url.username || url.password) return null;
      if (!/(?:^|\.)(?:ecombdimg\.com|byteimg\.com|douyinpic\.com|douyinstatic\.com)$/.test(url.hostname)) return null;
      return url;
    } catch (_error) { return null; }
  }

  function publicImageLink(value) {
    const url = observedImageSource(value);
    // A signed image still proves that media exists on the page, but its
    // temporary access parameters are never persisted or exported.
    if (!url || url.search || url.hash) return "";
    return url.href;
  }

  function reviewImages(raw) {
    const sources = (Array.isArray(raw) ? raw.slice(0, 60) : []).map(observedImageSource).filter(Boolean);
    const images = [...new Set(sources.map((url) => publicImageLink(url.href)).filter(Boolean))];
    return {
      images, imageCount: sources.length,
      omittedImageLinkCount: Math.max(0, sources.length - images.length),
      // Used only inside the derived review hash. Neither the source keys
      // nor any query/hash-bearing URL are stored in normalized review rows.
      identitySources: [...new Set(sources.map((url) => `${url.origin}${url.pathname}`))]
    };
  }

  function reviewPart(value) {
    const raw = typeof value === "string" ? { content: value } : value;
    if (!raw || typeof raw !== "object") return null;
    const { images, imageCount, omittedImageLinkCount } = reviewImages(raw.images);
    const content = text(raw.content, 20000);
    if (!content && !imageCount) return null;
    return {
      content, dateText: text(raw.dateText, 180), images, imageCount, omittedImageLinkCount
    };
  }

  async function normalizeReview(raw, task, collectedAt = new Date().toISOString()) {
    if (!raw || typeof raw !== "object") return null;
    const content = text(raw.content, 20000);
    const { images, imageCount, omittedImageLinkCount, identitySources } = reviewImages(raw.images);
    const followups = (Array.isArray(raw.followups) ? raw.followups.slice(0, 30) : []).map(reviewPart).filter(Boolean);
    const merchantReply = reviewPart(raw.merchantReply);
    // An empty original body is valid when a source-validated page image
    // exists, even if its temporary URL cannot be exported. Icons and
    // untrusted URLs are not evidence of a media-only review.
    if (!content && !imageCount && !followups.length && !merchantReply) return null;
    const contentStatus = content ? "text" : imageCount ? "media_only" : "supplemental_only";
    const authorSeed = text(raw.reviewerName, 300) || "匿名评价者";
    const dateText = text(raw.dateText, 180);
    const purchasedSku = text(raw.purchasedSku, 1200);
    const platformId = /^[A-Za-z0-9_-]{1,160}$/.test(text(raw.reviewId, 200)) ? text(raw.reviewId, 200) : "";
    // Existing text reviews must retain the v155 derived key on resume.
    // Its historical image count included raw entries, while persisted
    // imageCount now describes source-validated media only. Do not migrate
    // that old identity implicitly when fixing media-only admission.
    const legacyIdentityImageCount = Array.isArray(raw.images) ? raw.images.slice(0, 60).length : 0;
    const identity = content
      ? [task.id, authorSeed, dateText, purchasedSku, content, images, legacyIdentityImageCount, null]
      : [task.id, authorSeed, dateText, purchasedSku, content, identitySources, imageCount,
        !imageCount ? [followups, merchantReply] : null];
    const reviewId = platformId || `derived_${await digest(JSON.stringify(identity))}`;
    return {
      key: `${task.id}:${platformId ? "platform" : "derived"}:${reviewId}`,
      taskId: task.id, reviewId, reviewIdType: platformId ? "platform" : "derived",
      sourceWorkId: task.lease.sourceWorkId, productId: task.product.productId || "",
      reviewerAlias: await Collector.stableAlias(`douyin-commerce-review:${task.id}:${authorSeed}`),
      dateText, purchasedSku, content, contentStatus, images, imageCount,
      omittedImageLinkCount,
      helpfulCount: count(raw.helpfulCount),
      followups, merchantReply,
      hasUnparsedFollowup: raw.hasUnparsedFollowup === true,
      followupStatus: raw.hasUnparsedFollowup === true ? "unparsed" : followups.length ? "parsed" : "not_observed",
      collectedAt
    };
  }

  function normalizeProgress(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const integer = (value) => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
    if (!["preparing", "reading", "saving", "scrolling", "waiting"].includes(raw.phase)
      || !integer(raw.sequence) || !integer(raw.elapsedMs) || !integer(raw.scrollActions)) return null;
    const snapshotCount = (value) => value === null || value === undefined ? null : integer(value) ? value : undefined;
    const visibleReviewCount = snapshotCount(raw.visibleReviewCount);
    const parsedReviewCount = snapshotCount(raw.parsedReviewCount);
    const unparsedReviewCount = snapshotCount(raw.unparsedReviewCount);
    if ([visibleReviewCount, parsedReviewCount, unparsedReviewCount].some((value) => value === undefined)) return null;
    // Telemetry is not a task patch: no status, persisted counts, percentages,
    // review content, source identity or client-supplied "saved" fields survive.
    return { sequence: raw.sequence, phase: raw.phase, elapsedMs: raw.elapsedMs, scrollActions: raw.scrollActions,
      visibleReviewCount, parsedReviewCount, unparsedReviewCount };
  }

  function initialProgress() {
    return { sequence: 0, phase: "preparing", elapsedMs: 0, scrollActions: 0,
      visibleReviewCount: null, parsedReviewCount: null, unparsedReviewCount: null,
      savedThisRun: 0, lastAddedCount: 0 };
  }

  function mergeProgress(task, raw, options = {}) {
    const previous = normalizeProgress(task?.progress);
    const incoming = normalizeProgress(raw);
    const advances = incoming && (!previous || incoming.sequence > previous.sequence);
    const next = advances ? { ...incoming,
      elapsedMs: Math.max(previous?.elapsedMs || 0, incoming.elapsedMs),
      scrollActions: Math.max(previous?.scrollActions || 0, incoming.scrollActions) }
      : previous ? { ...previous } : null;
    if (!next) return null;
    const committed = options.captureCommitted === true;
    // These options are supplied only by the storage layer after computing
    // the deduplicated row set; nothing in raw progress can increase them.
    const saved = committed ? count(options.savedCount) ?? count(task?.reviewCount) ?? 0 : count(task?.reviewCount) || 0;
    const baseline = count(task?.runInitialReviewCount) ?? count(task?.reviewCount) ?? 0;
    next.savedThisRun = Math.max(0, saved - baseline);
    next.lastAddedCount = committed ? Math.max(0, saved - (count(options.previousSavedCount) ?? count(task?.reviewCount) ?? 0))
      : count(task?.progress?.lastAddedCount) || 0;
    return next;
  }

  function finishState(task, message) {
    const requested = text(message.status);
    const saved = count(task.reviewCount) || 0;
    const visible = count(message.visibleReviewCount) ?? count(task.visibleReviewCount);
    const declared = count(message.declaredReviewCount) ?? count(task.declaredReviewCount);
    const common = { visibleReviewCount: visible, declaredReviewCount: declared };
    if (requested === "paused") return { ...common, status: "paused", completeness: "partial_user_paused", doneReason: "user_paused" };
    if (requested !== "finished") return {
      ...common, status: "interrupted", completeness: /^partial_/.test(text(message.completeness)) ? text(message.completeness) : "partial_interrupted",
      doneReason: text(message.doneReason) || "collector_interrupted"
    };
    // The header count can describe the entire product while the current
    // filter has an explicitly empty result. Require fresh empty-scope
    // evidence; neither a stale zero nor a positive visible count is empty.
    const confirmedEmptyFilter = message.emptyConfirmed === true && count(message.visibleReviewCount) === 0;
    if (!saved && ((visible || 0) > 0 || ((declared || 0) > 0 && !confirmedEmptyFilter))) return {
      ...common, status: "failed", completeness: "partial_capture_failed", doneReason: "no_reviews_captured"
    };
    if (task.hasUnparsedFollowup || message.hasUnparsedFollowup) return {
      ...common, status: "interrupted", completeness: "partial_unparsed_followup", doneReason: "unparsed_followup"
    };
    if (message.completeness !== COMPLETE || message.doneReason !== "source_exhausted" || message.exhausted !== true || (!saved && message.emptyConfirmed !== true)) return {
      ...common, status: "interrupted", completeness: "partial_unconfirmed_end", doneReason: "end_not_confirmed"
    };
    return { ...common, status: "finished", completeness: COMPLETE, doneReason: "source_exhausted", exhausted: true, emptyConfirmed: !saved && message.emptyConfirmed === true };
  }

  function pageHint(task) {
    const saved = count(task.reviewCount) || 0;
    if (task.status === "finished" && task.completeness === COMPLETE) return `当前评价面板已读取到底，已保存 ${saved} 条；不代表平台全部评价。`;
    if (task.doneReason === "worker_restarted") return `读取已中断，已保存 ${saved} 条。确认仍为原商品评价后可继续读取。`;
    if (task.doneReason === "collector_not_running") return `未连接到页面读取进程，已保存 ${saved} 条。可导出已有资料，或重新识别后继续。`;
    if (["tab_closed", "page_navigated"].includes(task.doneReason)) return `原商品评价页面已关闭或切换，已保存 ${saved} 条。可导出已有资料，新页面请重新开始读取。`;
    if (task.doneReason === "no_reviews_captured") return "页面存在评价，但本次未成功保存。请重新打开商品评价后再读取。";
    if (task.doneReason === "unparsed_followup") return `已保存 ${saved} 条，检测到暂未可靠区分的追评；请导出已有资料核对。`;
    if (task.status === "pausing") return `正在停止读取并保存进度，已保存 ${saved} 条。`;
    if (task.status === "paused") return `已暂停，已保存 ${saved} 条；原商品评价浮层未变化时可继续。`;
    if (task.status === "running") return `正在读取当前商品评价，已保存 ${saved} 条。`;
    return `读取未确认完整，已保存 ${saved} 条；可导出已有资料，或核对原商品评价后继续。`;
  }

  return { LEASE_KEYS, COMPLETE, text, count, normalizeLease, sameLease, leaseKey, productSnapshot, publicImageLink, normalizeReview,
    normalizeProgress, initialProgress, mergeProgress, finishState, pageHint };
});
