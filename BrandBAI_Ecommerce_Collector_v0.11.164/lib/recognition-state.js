(function attachRecognitionState(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiRecognitionState = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildRecognitionState() {
  "use strict";

  const MODULE_STATUSES = new Set(["not_requested", "reading", "observed", "partial", "not_observed", "failed", "stale"]);
  const IDENTITY_STATUSES = new Set(["verified", "partial", "missing", "conflict", "stale"]);
  const DOWNLOAD_STATUSES = new Set(["blocked", "partial", "ready", "running", "complete", "complete_with_gaps", "failed"]);

  function asText(value, maxLength = 500) {
    return value === null || value === undefined
      ? ""
      : String(value).replace(/\s+/g, " ").trim().slice(0, maxLength);
  }

  function count(values) {
    return Array.isArray(values) ? values.length : Math.max(0, Number(values || 0) || 0);
  }

  function moduleState(status, moduleCount = 0, reason = "") {
    const normalizedStatus = MODULE_STATUSES.has(asText(status, 40)) ? asText(status, 40) : "not_observed";
    return {
      status: normalizedStatus,
      count: count(moduleCount),
      reason: asText(reason, 300)
    };
  }

  function identityState(status, reason = "") {
    const normalizedStatus = IDENTITY_STATUSES.has(asText(status, 40)) ? asText(status, 40) : "missing";
    return { status: normalizedStatus, reason: asText(reason, 300) };
  }

  function downloadState(status, reason = "") {
    const normalizedStatus = DOWNLOAD_STATUSES.has(asText(status, 40)) ? asText(status, 40) : "blocked";
    return { status: normalizedStatus, reason: asText(reason, 300) };
  }

  function createSurfaceLease(value = {}) {
    return Object.freeze({
      subject: asText(value.subject, 40) || "work",
      sourceId: asText(value.sourceId || value.source_id, 100),
      sourceSurfaceInstance: asText(value.sourceSurfaceInstance || value.source_surface_instance, 240),
      contextKey: asText(value.contextKey || value.context_key, 1000),
      generation: asText(value.generation, 300),
      phase: "reading",
      startedAt: asText(value.startedAt || value.started_at, 60) || new Date().toISOString()
    });
  }

  function surfaceLeaseStatus(leaseValue, currentValue = {}) {
    const lease = createSurfaceLease(leaseValue || {});
    const current = {
      sourceId: asText(currentValue.sourceId || currentValue.source_id, 100),
      sourceSurfaceInstance: asText(currentValue.sourceSurfaceInstance || currentValue.source_surface_instance, 240),
      contextKey: asText(currentValue.contextKey || currentValue.context_key, 1000),
      generation: asText(currentValue.generation, 300)
    };
    for (const [field, label] of [
      ["sourceId", "作品"],
      ["sourceSurfaceInstance", "页面实例"],
      ["contextKey", "页面上下文"],
      ["generation", "识别代次"]
    ]) {
      if (!lease[field] || !current[field] || lease[field] !== current[field]) {
        return { current: false, status: "stale", reason: `${label}已经变化` };
      }
    }
    return { current: true, status: "reading", reason: "" };
  }

  function douyinWork(work = {}, options = {}) {
    const type = work.type === "图文" ? "图文" : "视频";
    const mediaCount = type === "图文" ? count(work.imageCandidates) : count(work.videoVariants);
    const metadataCount = [work.title, work.author, work.createTime || work.publishTimeText].filter((value) => asText(value)).length;
    const coverCount = count(work.coverCandidates);
    const audioCount = count(work.musicCandidates);
    const surfaceBound = Boolean(asText(work.sourceSurfaceInstance));
    const idPresent = Boolean(asText(work.awemeId));
    const networkObserved = asText(work.availability) === "network";
    const identity = identityState(
      idPresent && surfaceBound ? "verified" : idPresent ? "partial" : "missing",
      idPresent && !surfaceBound ? "尚未绑定稳定页面实例" : !idPresent ? "尚未确认作品ID" : ""
    );
    const modules = {
      metadata: moduleState(metadataCount === 3 && (options.requireNetwork === false || networkObserved) ? "observed" : metadataCount ? "partial" : "not_observed", metadataCount,
        metadataCount < 3 ? "标题、作者或发布时间仍有字段待补" : !networkObserved && options.requireNetwork !== false ? "网络详情仍在补充" : ""),
      media: moduleState(mediaCount ? "observed" : "not_observed", mediaCount, mediaCount ? "" : `尚未取得可下载${type}素材`),
      cover: moduleState(coverCount ? "observed" : "not_observed", coverCount),
      audio: moduleState(type === "图文" ? "not_requested" : audioCount ? "observed" : "not_observed", audioCount),
      commerce: moduleState(work.commerce?.products?.length || /^visible_/.test(asText(work.commerceAnchor?.status)) ? "observed" : "not_observed",
        work.commerce?.products?.length || 0)
    };
    const complete = identity.status === "verified" && modules.metadata.status === "observed" && modules.media.status === "observed";
    const eligibility = mediaCount ? (complete ? "ready" : "partial") : "blocked";
    return {
      subject: "work",
      sourceId: asText(work.awemeId, 100),
      identity,
      modules,
      phase: complete ? "ready" : idPresent ? "partial" : "idle",
      download: downloadState(eligibility, eligibility === "partial" ? "素材可下载，但作品资料尚未补齐" : eligibility === "blocked" ? "尚未取得作品素材" : ""),
      summary: complete ? `${type}资料已就绪` : mediaCount ? `${type}可下载 · 资料待补` : `正在补全${type}`
    };
  }

  function douyinProduct(product = {}) {
    const detailed = asText(product.observationStatus) === "detail_observed";
    const strongIdentity = Boolean(asText(product.productId || product.detailUrl));
    const titlePresent = Boolean(asText(product.title || product.shortTitle));
    const overviewCount = [
      product.title || product.shortTitle,
      product.shopName,
      count(product.priceTexts),
      count(product.salesTexts),
      product.reviewCountText
    ].filter(Boolean).length;
    const skuGroups = Array.isArray(product.skuGroups) ? product.skuGroups : [];
    const skuOptions = skuGroups.flatMap((group) => Array.isArray(group?.options) ? group.options : []);
    const selectedGroups = skuGroups.filter((group) => (group.options || []).filter((option) => !option.disabled
      && (option.selected === true || (asText(group.selectedValue) && asText(option.value) === asText(group.selectedValue)))).length === 1);
    const allGroupsSelected = skuGroups.length > 0 && selectedGroups.length === skuGroups.length;
    const parameterCount = count(product.parameters);
    const imageCount = count(product.images);
    const identity = identityState(
      strongIdentity ? "verified" : detailed || titlePresent ? "partial" : "missing",
      strongIdentity ? "" : detailed ? "商品ID与可复用链接未由页面公开提供" : "尚未确认商品身份"
    );
    const skuStatus = allGroupsSelected ? "observed" : skuOptions.length || product.skuObservationStatus === "current_snapshot" ? "partial" : "not_observed";
    const modules = {
      overview: moduleState(detailed && overviewCount ? "observed" : overviewCount ? "partial" : "not_observed", overviewCount),
      sku: moduleState(skuStatus, skuOptions.length, skuStatus === "partial" ? "已读取可见规格，但当前选择尚未确认" : ""),
      parameters: moduleState(parameterCount ? "observed" : "not_observed", parameterCount),
      images: moduleState(imageCount ? "observed" : "not_observed", imageCount),
      shop: moduleState(asText(product.shopName) ? "observed" : "not_observed", asText(product.shopName) ? 1 : 0),
      price: moduleState(count(product.priceTexts) ? "observed" : "not_observed", count(product.priceTexts))
    };
    const hasVisibleDeliverable = detailed && Boolean(overviewCount || imageCount || skuOptions.length || parameterCount);
    const deliveryReady = hasVisibleDeliverable && skuStatus !== "partial";
    const eligibility = deliveryReady ? "ready" : hasVisibleDeliverable ? "partial" : "blocked";
    const parts = [
      detailed ? "商品详情已读取" : titlePresent ? "商品入口已发现" : "商品未识别",
      imageCount ? `${imageCount}张图` : "",
      skuOptions.length ? allGroupsSelected ? skuGroups.length > 1 ? `${skuGroups.length}组规格 · ${skuOptions.length}个选项` : `${skuOptions.length}个规格` : "规格待确认" : ""
    ].filter(Boolean);
    return {
      subject: "product",
      sourceId: asText(product.productId || product.promotionId || product.productKey, 300),
      identity,
      modules,
      phase: deliveryReady ? "ready" : hasVisibleDeliverable || titlePresent ? "partial" : "idle",
      download: downloadState(eligibility, eligibility === "partial" ? modules.sku.reason : eligibility === "blocked" ? "尚未读取商品详情" : ""),
      summary: parts.join(" · ")
    };
  }

  function tmallProduct(product = {}) {
    const rawStates = product.moduleStates && typeof product.moduleStates === "object" ? product.moduleStates : {};
    const modules = Object.fromEntries(Object.entries(rawStates).map(([name, value]) => [
      name,
      moduleState(value?.status, value?.count, value?.reason)
    ]));
    const itemId = asText(product.itemId || product.productId, 100);
    const identity = identityState(itemId ? asText(product.completionState) === "partial_product_identity" ? "partial" : "verified" : "missing");
    const materialPartial = asText(product.materialStatus).startsWith("partial")
      || Object.values(modules).some((state) => ["partial", "failed", "stale"].includes(state.status));
    const hasMaterial = count(product.media?.images) + count(product.media?.videos) > 0;
    const eligibility = hasMaterial ? materialPartial ? "partial" : "ready" : "blocked";
    return {
      subject: "product",
      sourceId: itemId,
      identity,
      modules,
      phase: eligibility === "ready" && identity.status === "verified" ? "ready" : itemId ? "partial" : "idle",
      download: downloadState(eligibility),
      summary: eligibility === "ready" ? "商品资料已就绪" : eligibility === "partial" ? "部分商品资料可用" : "正在识别商品资料"
    };
  }

  const SOCIAL_LABELS = Object.freeze({
    xiaohongshu: { entity: "笔记", media: "素材" },
    weibo: { entity: "微博", media: "素材" },
    tiktok: { entity: "作品", media: "素材" }
  });

  function socialIdentity(sourceId, canonicalUrl, expectedSourceId = "") {
    const id = asText(sourceId, 160);
    const expected = asText(expectedSourceId, 160);
    if (!id) return identityState("missing", "尚未确认当前内容编号");
    if (expected && expected !== id) return identityState("conflict", "页面内容已经变化");
    const bound = Boolean(expected === id || (canonicalUrl && asText(canonicalUrl, 1200).includes(id)));
    return identityState(bound ? "verified" : "partial", bound ? "" : "尚未绑定当前详情页");
  }

  function socialContent(platform, item = {}, options = {}) {
    const normalizedPlatform = asText(platform, 40).toLowerCase();
    const labels = SOCIAL_LABELS[normalizedPlatform] || { entity: "内容", media: "素材" };
    const isXhs = normalizedPlatform === "xiaohongshu";
    const isWeibo = normalizedPlatform === "weibo";
    const isTiktok = normalizedPlatform === "tiktok";
    const sourceId = asText(isXhs ? item.noteId : isWeibo ? item.postId : item.awemeId, 160);
    const canonicalUrl = asText(item.canonicalUrl || item.sourceUrl, 1200);
    const expectedSourceId = asText(options.currentSourceId || options.noteId || options.postId || options.awemeId, 160);
    const identity = socialIdentity(sourceId, canonicalUrl, expectedSourceId);
    const imageCount = isTiktok ? count(item.imageCandidates) : count(item.images);
    const videoCount = isTiktok ? count(item.videoVariants) : count(item.videos);
    const coverCount = isTiktok ? count(item.coverCandidates) : (item.cover ? 1 : item.previewUrl ? 1 : imageCount ? 1 : 0);
    const audioCount = isTiktok ? count(item.musicCandidates) : 0;
    const mediaCount = imageCount + videoCount;
    // A title copied from the body is one content fact, not two independent
    // metadata fields. Readiness needs content, author, and publication time.
    const contentText = item.contentTextObserved === false ? "" : item.title || item.body;
    const metadataValues = isTiktok
      ? [item.title, item.author, item.createTime || item.publishTimeText]
      : [contentText, item.authorName, item.publishedAtText];
    const metadataCount = metadataValues.filter((value) => asText(value)).length;
    const kind = asText(item.noteType || item.postType || item.type) || labels.entity;
    const expectsVideo = /视频|动态照片|^video$/i.test(kind) || Boolean(item.hasBlobVideo);
    const expectsImages = !expectsVideo && /图文|图集|图片|^photo$|^image$/i.test(kind);
    const textOnly = !isTiktok && !mediaCount && !expectsVideo && kind === "文字";
    const blobGap = Boolean(item.hasBlobVideo && !videoCount);
    const galleryGap = isTiktok && asText(item.imageCompleteness) === "visible_preview_only";
    const declaredGap = /partial/.test(asText(item.completionState));
    const expectedMediaGap = expectsVideo ? !videoCount : expectsImages ? !imageCount : !mediaCount && !textOnly;
    const knownGap = blobGap || galleryGap || declaredGap || expectedMediaGap;
    const metadataReason = metadataCount < 3
      ? `${[!asText(metadataValues[0]) ? "标题或正文" : "", !asText(metadataValues[1]) ? "作者" : "", !asText(metadataValues[2]) ? "发布时间" : ""].filter(Boolean).join("、")}仍待补充`
      : "";
    const mediaReason = blobGap ? "页面仅提供临时播放地址，视频未完整取得"
      : galleryGap ? "当前仅取得可见预览，完整图集仍待补"
        : expectedMediaGap ? `尚未取得可下载${expectsVideo ? "视频" : expectsImages ? "图片" : labels.media}`
          : declaredGap ? "当前采集结果仍有未完成项" : "";
    const modules = {
      metadata: moduleState(metadataCount === 3 ? "observed" : metadataCount ? "partial" : "not_observed", metadataCount, metadataReason),
      media: moduleState(mediaCount ? knownGap ? "partial" : "observed" : textOnly ? "not_requested" : "not_observed", mediaCount,
        mediaReason),
      cover: moduleState(coverCount ? "observed" : "not_observed", coverCount),
      audio: moduleState(isTiktok ? audioCount ? "observed" : "not_observed" : "not_requested", audioCount),
      comments: moduleState("not_requested", 0, "评论为独立下载任务")
    };
    const hasDeliverable = identity.status !== "conflict" && Boolean(sourceId) && Boolean(metadataCount || mediaCount);
    const complete = identity.status === "verified" && hasDeliverable && !knownGap
      && modules.metadata.status === "observed"
      && ["observed", "not_requested"].includes(modules.media.status);
    const eligibility = complete ? "ready" : hasDeliverable ? "partial" : "blocked";
    return {
      subject: isXhs ? "note" : isWeibo ? "post" : "work",
      platform: normalizedPlatform,
      sourceId,
      identity,
      modules,
      phase: complete ? "ready" : hasDeliverable ? "partial" : "idle",
      download: downloadState(eligibility,
        eligibility === "partial" ? identity.reason || modules.media.reason || modules.metadata.reason || "部分资料仍待补充"
          : eligibility === "blocked" ? identity.reason || `尚未读取${labels.entity}资料` : ""),
      summary: complete ? `${kind}资料已就绪` : hasDeliverable ? `部分${labels.entity}资料可用` : `正在识别${labels.entity}`
    };
  }

  function socialCollection(platform, records = [], options = {}) {
    const normalizedPlatform = asText(platform, 40).toLowerCase();
    const labels = SOCIAL_LABELS[normalizedPlatform] || { entity: "内容" };
    const rows = Array.isArray(records) ? records.filter(Boolean) : [];
    const idField = normalizedPlatform === "xiaohongshu" ? "noteId" : normalizedPlatform === "weibo" ? "postId" : "awemeId";
    const identifiedCount = rows.filter((row) => asText(row?.[idField])).length;
    const previewCount = rows.filter((row) => asText(row?.coverUrl) || count(row?.coverCandidates)).length;
    const selectedCount = Math.min(rows.length, count(options.selectedCount));
    const modules = {
      list: moduleState(rows.length && identifiedCount === rows.length ? "observed" : rows.length ? "partial" : "not_observed", identifiedCount,
        rows.length && identifiedCount !== rows.length ? "部分列表项尚未取得稳定编号" : ""),
      previews: moduleState(previewCount === rows.length && rows.length ? "observed" : previewCount ? "partial" : "not_observed", previewCount),
      selection: moduleState(selectedCount ? "observed" : "not_requested", selectedCount)
    };
    const ready = rows.length > 0 && identifiedCount === rows.length;
    return {
      subject: "collection",
      platform: normalizedPlatform,
      sourceId: asText(options.contextId || options.keyword, 300),
      identity: identityState(ready ? "verified" : rows.length ? "partial" : "missing"),
      modules,
      phase: ready ? "ready" : rows.length ? "partial" : "idle",
      download: downloadState(ready ? "ready" : rows.length ? "partial" : "blocked"),
      summary: rows.length ? `${identifiedCount}条${labels.entity}已识别` : `正在识别${labels.entity}列表`
    };
  }

  function xiaohongshuNote(note = {}, options = {}) {
    return socialContent("xiaohongshu", note, options);
  }

  function weiboPost(post = {}, options = {}) {
    return socialContent("weibo", post, options);
  }

  function tiktokWork(work = {}, options = {}) {
    return socialContent("tiktok", work, options);
  }

  return {
    createSurfaceLease,
    douyinProduct,
    douyinWork,
    downloadState,
    identityState,
    moduleState,
    socialCollection,
    socialContent,
    surfaceLeaseStatus,
    tiktokWork,
    tmallProduct,
    weiboPost,
    xiaohongshuNote
  };
});
