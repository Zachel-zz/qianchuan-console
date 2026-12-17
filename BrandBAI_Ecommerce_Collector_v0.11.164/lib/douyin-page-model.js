(function attachDouyinPageModel(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiDouyinPageModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildDouyinPageModel() {
  "use strict";

  function text(value) {
    return String(value || "").normalize("NFKC").replace(/\s+/g, " ").trim();
  }

  function decode(value) {
    try { return decodeURIComponent(String(value || "")); }
    catch (_error) { return String(value || ""); }
  }

  function normalizeResultType(value) {
    const normalized = text(value).toLowerCase();
    if (["video", "user", "live"].includes(normalized)) return normalized;
    return "general";
  }

  function workIdFromDomEvidence(value = {}) {
    const direct = [value.awemeId, value.groupId, value.itemId]
      .map((item) => text(item))
      .find((item) => /^\d{8,}$/.test(item));
    if (direct) return direct;
    const elementId = text(value.elementId);
    const elementMatch = elementId.match(/(?:^|[_-])(?:waterfall[_-]?item|aweme|group|item)[_-]?(\d{8,})(?:$|[_-])/i)
      || elementId.match(/^waterfall_item_(\d{8,})$/i);
    if (elementMatch) return elementMatch[1];
    const href = text(value.href);
    const routeMatch = href.match(/\/(?:video|note)\/(\d{8,})/i);
    if (routeMatch) return routeMatch[1];
    try {
      const parsed = new URL(href, "https://www.douyin.com/");
      const modalId = text(parsed.searchParams.get("modal_id"));
      return /^\d{8,}$/.test(modalId) ? modalId : "";
    } catch (_error) {
      return "";
    }
  }

  function searchMode(resultType, hasCreatorEntity = false) {
    const normalized = normalizeResultType(resultType);
    if (normalized === "user") return "creator-list";
    if (normalized === "live") return "live";
    return hasCreatorEntity ? "creator-entity" : "organic";
  }

  function isBatchSearch(state = {}) {
    const resultType = normalizeResultType(state.resultType);
    return (resultType === "general" || resultType === "video")
      && text(state.searchMode || searchMode(resultType, Boolean(state.searchCreatorEntity))) === "organic";
  }

  function parseLocation(value, overrides = {}) {
    let parsed;
    try { parsed = new URL(String(value || ""), "https://www.douyin.com/"); }
    catch (_error) { parsed = new URL("https://www.douyin.com/"); }
    const path = parsed.pathname || "/";
    const creatorMatch = path.match(/^\/user\/([^/?#]+)/);
    const searchMatch = path.match(/(?:^|\/)search\/([^/?#]+)/);
    const directMatch = path.match(/^\/(video|note)\/(\d{8,})/);
    const rawModalId = /^\d{8,}$/.test(parsed.searchParams.get("modal_id") || "")
      ? parsed.searchParams.get("modal_id") : "";
    const creatorId = creatorMatch ? decode(creatorMatch[1]) : "";
    const keyword = text(overrides.keyword || decode(
      parsed.searchParams.get("keyword")
      || parsed.searchParams.get("q")
      || parsed.searchParams.get("search_keyword")
      || searchMatch?.[1]
      || ""
    ));
    let shell = "root";
    if (directMatch) shell = "direct";
    else if (creatorId) shell = "creator";
    else if (/^\/jingxuan(?:\/|$)/.test(path)) shell = "jingxuan";
    else if (/^\/follow(?:\/|$)/.test(path)) shell = "follow";
    else if (/^\/friend(?:\/|$)/.test(path)) shell = "friend";
    else if (/^\/root(?:\/|$)/.test(path)) shell = "recommend";
    else if (!/^\/(?:search|discover)(?:\/|$)/.test(path) && path !== "/") shell = "other";

    let searchOrigin = "";
    if (searchMatch || overrides.hasSearchSurface) {
      searchOrigin = creatorId ? "creator" : shell === "root" ? "global" : shell;
    }
    const resultType = normalizeResultType(overrides.resultType || parsed.searchParams.get("type"));
    // A direct detail route or modal_id is the clicked work's control-plane
    // identity. DOM/React discovery may enrich that work, but a whole-page
    // candidate must never replace an explicit route identity: search cards,
    // related works and comment avatars can stay mounted beside the player.
    const routeWorkId = directMatch?.[2] || rawModalId;
    const overlayWorkId = text(overrides.overlayWorkId);
    const workId = routeWorkId || overlayWorkId;
    const isOverlayWork = Boolean(workId && !directMatch);
    const workIdentitySource = directMatch ? "direct-route"
      : rawModalId ? "modal-route"
        : overlayWorkId ? "dom-overlay" : "";
    const workSurfaceVisible = Boolean(directMatch) || overrides.workSurfaceVisible === true;
    let surface = "unsupported";
    if (workId) surface = "work-detail";
    else if (searchOrigin) surface = "search-results";
    else if (shell === "creator") surface = "creator-grid";
    else if (["root", "recommend", "jingxuan", "follow", "friend"].includes(shell)) surface = "feed";

    return {
      shell,
      surface,
      searchOrigin,
      creatorId,
      keyword,
      resultType,
      workId,
      workKind: directMatch?.[1] || "",
      isOverlayWork,
      workIdentitySource,
      workSurfaceVisible,
      path
    };
  }

  function contextKey(state = {}) {
    const surface = text(state.surface);
    const isSearch = surface === "search-results";
    const isWork = surface === "work-detail";
    const parts = [
      surface,
      text(state.shell),
      isSearch ? text(state.searchOrigin) : "",
      text(state.creatorId),
      isSearch ? text(state.keyword) : "",
      isSearch ? normalizeResultType(state.resultType) : "",
      isSearch ? text(state.searchMode) : "",
      isWork ? text(state.workId || state.awemeId) : ""
    ];
    const surfaceInstance = isWork ? text(state.surfaceInstance || state.surfaceGeneration) : "";
    if (surfaceInstance) parts.push(surfaceInstance);
    return parts.join("|");
  }

  function sortGeometry(rows) {
    return [...(Array.isArray(rows) ? rows : [])].sort((left, right) => {
      const leftTop = Number(left?.top ?? left?.rect?.top ?? 0);
      const rightTop = Number(right?.top ?? right?.rect?.top ?? 0);
      const leftHeight = Math.max(1, Number(left?.height ?? left?.rect?.height ?? 1));
      const rightHeight = Math.max(1, Number(right?.height ?? right?.rect?.height ?? 1));
      const tolerance = Math.max(12, Math.min(30, Math.min(leftHeight, rightHeight) * .16));
      if (Math.abs(leftTop - rightTop) > tolerance) return leftTop - rightTop;
      const leftPos = Number(left?.left ?? left?.rect?.left ?? 0);
      const rightPos = Number(right?.left ?? right?.rect?.left ?? 0);
      return leftPos - rightPos || Number(left?.domIndex || 0) - Number(right?.domIndex || 0);
    });
  }

  function visibleCardMetadata(rawLines, creatorName = "") {
    const lines = (Array.isArray(rawLines) ? rawLines : [])
      .map((value) => text(value))
      .filter((value) => value && !/^(?:下载|数据)$/.test(value));
    const relativeOrCalendarTime = /^(?:刚刚|昨天|前天|\d+(?:分钟|小时|天|周|个月|月|年)前|\d{1,2}月\d{1,2}日|\d{4}年\d{1,2}月\d{1,2}日)$/;
    const durationPattern = /^\d{1,2}:\d{2}(?::\d{2})?$/;
    const compactCountPattern = /^\d[\d,]*(?:\.\d+)?(?:万|亿|[wW])?$/;
    let author = "";
    let publishTimeText = "";

    for (const line of lines) {
      if (!line.startsWith("@")) continue;
      const body = text(line.replace(/^@\s*/, ""));
      const split = body.match(new RegExp(`^(.*?)(?:\\s*[·•]\\s*)(${relativeOrCalendarTime.source.slice(1, -1)})$`));
      author = text(split?.[1] || body).slice(0, 120);
      if (split?.[2]) publishTimeText = text(split[2]);
      if (author) break;
    }

    if (!publishTimeText) {
      for (const line of lines) {
        const candidate = text(line.replace(/^[·•]\s*/, ""));
        if (relativeOrCalendarTime.test(candidate)) {
          publishTimeText = candidate;
          break;
        }
      }
    }

    const durationIndex = lines.findIndex((line) => durationPattern.test(line));
    const durationText = durationIndex >= 0 ? lines[durationIndex] : "";
    const countAfterDuration = durationIndex >= 0 ? lines[durationIndex + 1] : "";
    const diggCountText = compactCountPattern.test(countAfterDuration)
      ? countAfterDuration
      : lines.find((line) => compactCountPattern.test(line)
        && !durationPattern.test(line)
        && !relativeOrCalendarTime.test(line)) || "";

    return {
      author: author || text(creatorName).slice(0, 120),
      publishTimeText,
      durationText,
      diggCountText
    };
  }

  function classifySearchCard(value = {}) {
    const width = Number(value.width || 0);
    const height = Number(value.height || 0);
    const viewportWidth = Math.max(1, Number(value.viewportWidth || 0));
    const cardText = text(value.text);
    const resultType = normalizeResultType(value.resultType);
    if (value.rendered === false || width < 180 || height < 220) return { zone: "inactive", batchEligible: false };
    if (resultType === "user" || value.hasCreatorOnlyRoute) return { zone: "creator-list", batchEligible: false };
    if (resultType === "live" || value.hasLiveBadge || value.hasLiveRoute) return { zone: "live", batchEligible: false };
    if (value.isRelatedSearch || (/相关搜索/.test(cardText) && Number(value.mediaCount || 0) === 0)) {
      return { zone: "related-search", batchEligible: false };
    }
    const creatorEntity = width >= viewportWidth * .62
      && Boolean(value.hasCreatorRoute)
      && (value.hasCreatorMetrics || /(?:粉丝|获赞|抖音号)/.test(cardText));
    if (creatorEntity) return { zone: "creator-entity", batchEligible: false };
    const hasWorkSurface = Number(value.mediaCount || 0) > 0
      || Boolean(value.hasWorkRoute || value.hasWorkId || value.hasDuration || value.isImagePost);
    return hasWorkSurface
      ? { zone: "organic-work", batchEligible: true }
      : { zone: "non-work", batchEligible: false };
  }

  function chooseLoadedCover(candidates) {
    return [...(Array.isArray(candidates) ? candidates : [])]
      .filter((item) => text(item?.url)
        && item?.allowed !== false
        && item?.rendered !== false
        && Number(item?.opacity ?? 1) > .05
        && (item?.kind === "video" || Number(item?.naturalWidth || 0) > 0))
      .sort((left, right) => {
        const leftLoaded = left.kind === "video" || Number(left.naturalWidth || 0) > 0 ? 1 : 0;
        const rightLoaded = right.kind === "video" || Number(right.naturalWidth || 0) > 0 ? 1 : 0;
        return rightLoaded - leftLoaded || Number(right.area || 0) - Number(left.area || 0);
      })[0] || null;
  }

  return {
    workIdFromDomEvidence,
    normalizeResultType,
    searchMode,
    isBatchSearch,
    parseLocation,
    contextKey,
    sortGeometry,
    visibleCardMetadata,
    classifySearchCard,
    chooseLoadedCover
  };
});
