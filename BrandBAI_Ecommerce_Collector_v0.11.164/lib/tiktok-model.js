(function attachTiktokModel(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiTiktokModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildTiktokModel() {
  "use strict";

  const PAGE_HOSTS = new Set(["www.tiktok.com"]);
  const MEDIA_SUFFIXES = [
    ".tiktokcdn.com", ".tiktokcdn-us.com", ".tiktokv.com", ".tiktokv.us", ".tiktok.com"
  ];

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).replace(/\s+/g, " ").trim();
  }

  function contentTitle(value) {
    const text = asText(value);
    if (!text) return "";
    if (/^(?:TikTok(?:\s*-\s*Make Your Day)?|Make Your Day)$/i.test(text)) return "";
    const withoutPlatformSuffix = text.replace(/\s*\|\s*TikTok$/i, "").trim();
    return /^(?:TikTok(?:\s*-\s*Make Your Day)?|Make Your Day)$/i.test(withoutPlatformSuffix)
      ? ""
      : withoutPlatformSuffix;
  }

  function detailContentTitle(container) {
    const description = container?.querySelector?.('[data-e2e="browse-video-desc"],[data-e2e="video-desc"]');
    return contentTitle(description?.textContent || "");
  }

  function asNumber(value, fallback = 0) {
    if (typeof value === "string") {
      const normalized = value.trim().replaceAll(",", "");
      const suffix = normalized.slice(-1).toLowerCase();
      const multiplier = suffix === "k" ? 1_000 : suffix === "m" ? 1_000_000 : suffix === "b" ? 1_000_000_000 : 1;
      const parsed = Number(multiplier === 1 ? normalized : normalized.slice(0, -1));
      return Number.isFinite(parsed) ? Math.round(parsed * multiplier) : fallback;
    }
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function countOrNull(value) {
    if (value === null || value === undefined || value === "") return null;
    const parsed = asNumber(value, Number.NaN);
    return Number.isFinite(parsed) && parsed >= 0 ? Math.round(parsed) : null;
  }

  function booleanOrNull(value) {
    if (value === true || value === false) return value;
    if (value === 1 || value === "1" || value === "true") return true;
    if (value === 0 || value === "0" || value === "false") return false;
    return null;
  }

  function visibleCommentTimeText(value) {
    const lines = (Array.isArray(value) ? value : String(value || "").split(/\r?\n/))
      .map(asText)
      .filter(Boolean);
    const replyIndex = lines.findIndex((line) => /^(回复|reply)$/i.test(line));
    const upperBound = replyIndex < 0 ? lines.length : replyIndex;
    const timePattern = /^(?:刚刚|昨天|前天|today|yesterday|now|\d+\s*(?:秒|分钟|小时|天|周|月|年)前|\d+\s*(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago|\d+[smhdw](?:\s+ago)?|\d{1,4}[-/]\d{1,2}(?:[-/]\d{1,4})?)$/i;
    return lines.find((line, index) => index > 0 && index < upperBound && timePattern.test(line)) || "";
  }

  function commentMetricSnapshot(value = {}) {
    return {
      pageCommentCount: countOrNull(value.pageCommentCount),
      panelCommentCount: countOrNull(value.panelCommentCount),
      loadedFirstLevelCount: countOrNull(value.loadedFirstLevelCount) || 0,
      unexpandedReplyCount: countOrNull(value.unexpandedReplyCount) || 0,
      surfaceAvailable: Boolean(value.surfaceAvailable),
      pageState: asText(value.pageState) || "unknown",
      scrollRounds: countOrNull(value.scrollRounds) || 0,
      idleRounds: countOrNull(value.idleRounds) || 0,
      reachedVisibleEnd: Boolean(value.reachedVisibleEnd)
    };
  }

  function commentCompletion(value = {}, signals = {}) {
    const metrics = commentMetricSnapshot(value);
    const terminalFromNetwork = Boolean(signals.terminalKnown) && signals.hasMore === false;
    const visibleCoverage = metrics.loadedFirstLevelCount + metrics.unexpandedReplyCount;
    const panelExhausted = metrics.reachedVisibleEnd
      && metrics.panelCommentCount !== null
      && visibleCoverage >= metrics.panelCommentCount;
    const verifiedEmpty = metrics.pageState === "available"
      && metrics.pageCommentCount === 0
      && metrics.panelCommentCount === 0;
    if (terminalFromNetwork || panelExhausted || verifiedEmpty) {
      return {
        complete: true,
        completeness: "complete_visible_panel_exhausted",
        reason: verifiedEmpty ? "source_empty" : "source_exhausted"
      };
    }
    if (metrics.pageState === "unavailable" || metrics.pageState === "blank") {
      return { complete: false, completeness: "failed_page_unavailable", reason: `page_${metrics.pageState}` };
    }
    if (!metrics.surfaceAvailable) {
      return { complete: false, completeness: "failed_visible_surface", reason: "comment_surface_unavailable" };
    }
    return { complete: false, completeness: "partial_interrupted", reason: "browser_idle" };
  }

  function pick(object, keys, fallback = "") {
    if (!object || typeof object !== "object") return fallback;
    for (const key of keys) {
      const value = object[key];
      if (value !== undefined && value !== null && value !== "") return value;
    }
    return fallback;
  }

  function unique(values) {
    return Array.from(new Set((values || []).map(asText).filter(Boolean)));
  }

  function itemIdFromUrl(value) {
    try {
      const url = new URL(asText(value), "https://www.tiktok.com/");
      if (!PAGE_HOSTS.has(url.hostname.toLowerCase())) return "";
      const match = url.pathname.match(/\/(?:video|photo)\/(\d{8,})/);
      return match ? match[1] : asText(url.searchParams.get("item_id") || url.searchParams.get("id"));
    } catch {
      return "";
    }
  }

  function authorHandleFromUrl(value) {
    try {
      const url = new URL(asText(value), "https://www.tiktok.com/");
      if (!PAGE_HOSTS.has(url.hostname.toLowerCase())) return "";
      const match = url.pathname.match(/^\/@([^/?#]+)/);
      return match ? decodeURIComponent(match[1]) : "";
    } catch {
      return "";
    }
  }

  function pageContext(value) {
    try {
      const url = new URL(asText(value), "https://www.tiktok.com/");
      if (!PAGE_HOSTS.has(url.hostname.toLowerCase())) return { pageType: "unsupported", itemId: "", keyword: "", searchTab: "" };
      const itemId = itemIdFromUrl(url.href);
      const isProfile = /^\/@[^/]+\/?$/.test(url.pathname);
      const isSearch = url.pathname.startsWith("/search");
      const searchTab = url.pathname.split("/").filter(Boolean)[1] || "general";
      return {
        pageType: itemId ? "work" : isProfile ? "creator" : isSearch ? "search" : "feed",
        itemId,
        authorHandle: authorHandleFromUrl(url.href),
        keyword: asText(url.searchParams.get("q")),
        searchTab,
        contextUrl: itemId
          ? canonicalItemUrl({ itemId, authorHandle: authorHandleFromUrl(url.href), contentType: /\/photo\//.test(url.pathname) ? "photo" : "video" })
          : `${url.origin}${url.pathname}${isSearch && url.searchParams.get("q") ? `?q=${encodeURIComponent(url.searchParams.get("q"))}` : ""}`
      };
    } catch {
      return { pageType: "unsupported", itemId: "", keyword: "", searchTab: "" };
    }
  }

  function canonicalItemUrl(value) {
    const itemId = asText(typeof value === "object" ? value.itemId || value.awemeId : itemIdFromUrl(value));
    if (!/^\d{8,}$/.test(itemId)) return "";
    const handle = asText(typeof value === "object" ? value.authorHandle || value.author : authorHandleFromUrl(value)).replace(/^@/, "");
    const contentType = asText(typeof value === "object" ? value.contentType || value.type : "").toLowerCase();
    const route = contentType === "photo" || contentType === "图文" ? "photo" : "video";
    return handle ? `https://www.tiktok.com/@${handle}/${route}/${itemId}` : `https://www.tiktok.com/${route}/${itemId}`;
  }

  function safeMediaUrl(value) {
    try {
      const url = new URL(asText(value));
      const host = url.hostname.toLowerCase();
      if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443")) return "";
      if (!MEDIA_SUFFIXES.some((suffix) => host === suffix.slice(1) || host.endsWith(suffix))) return "";
      return url.href;
    } catch {
      return "";
    }
  }

  function imageCandidateKey(row) {
    for (const value of Array.isArray(row) ? row : []) {
      const safe = safeMediaUrl(value);
      if (!safe) continue;
      try {
        const url = new URL(safe);
        const path = url.pathname.split("~tplv-")[0];
        if (path) return path;
      } catch { /* safeMediaUrl already validated the URL */ }
    }
    return asText(row?.[0]);
  }

  function urlList(value, depth = 0) {
    if (depth > 5 || value === null || value === undefined) return [];
    if (typeof value === "string") return safeMediaUrl(value) ? [value] : [];
    if (Array.isArray(value)) return unique(value.flatMap((item) => urlList(item, depth + 1)));
    if (typeof value !== "object") return [];
    const direct = [];
    for (const key of ["urlList", "url_list", "urls"]) if (Array.isArray(value[key])) direct.push(...value[key]);
    for (const key of ["url", "src", "downloadUrl", "download_url"]) if (typeof value[key] === "string") direct.push(value[key]);
    if (direct.length) return unique(direct.flatMap((item) => urlList(item, depth + 1)));
    return unique(Object.values(value).flatMap((item) => urlList(item, depth + 1)));
  }

  function unwrapItem(value) {
    if (!value || typeof value !== "object" || Array.isArray(value)) return value;
    return value.itemStruct || value.itemInfo?.itemStruct || value.item || value.aweme || value;
  }

  function workId(value) {
    const item = unwrapItem(value);
    return asText(pick(item, ["id", "itemId", "item_id", "awemeId", "aweme_id"]));
  }

  function looksLikeWork(value) {
    const item = unwrapItem(value);
    return /^\d{8,}$/.test(workId(item)) && Boolean(item?.video || item?.imagePost || item?.image_post || item?.stats || item?.author || item?.desc);
  }

  function findWorkItems(value, options = {}) {
    const output = [];
    const seenIds = new Set();
    const seenObjects = new WeakSet();
    const maxDepth = asNumber(options.maxDepth, 11);
    const maxItems = asNumber(options.maxItems, 500);
    function visit(node, depth) {
      if (!node || typeof node !== "object" || depth > maxDepth || output.length >= maxItems || seenObjects.has(node)) return;
      seenObjects.add(node);
      const candidate = unwrapItem(node);
      if (looksLikeWork(candidate)) {
        const id = workId(candidate);
        if (!seenIds.has(id)) { seenIds.add(id); output.push(candidate); }
      }
      for (const child of Array.isArray(node) ? node : Object.values(node)) visit(child, depth + 1);
    }
    visit(value, 0);
    return output;
  }

  function hydrationItems(value, itemId = "") {
    const text = asText(value);
    if (!text || text.length > 8 * 1024 * 1024) return [];
    try {
      const items = findWorkItems(JSON.parse(text), { maxItems: 500 });
      const targetId = asText(itemId);
      return targetId ? items.filter((item) => workId(item) === targetId) : items;
    } catch {
      return [];
    }
  }

  function isoTime(value) {
    const numeric = asNumber(value);
    if (!numeric) return "";
    try { return new Date(numeric > 10_000_000_000 ? numeric : numeric * 1000).toISOString(); } catch { return ""; }
  }

  function imageCandidates(item) {
    const post = item.imagePost || item.image_post || item.imagePostInfo || {};
    const images = Array.isArray(post.images) ? post.images : Array.isArray(item.images) ? item.images : [];
    return images.map((image) => unique([
      ...urlList(image.imageURL || image.imageUrl || image.image_url),
      ...urlList(image.displayImage || image.display_image),
      ...urlList(image)
    ])).filter((urls) => urls.length);
  }

  function videoVariants(video) {
    if (!video || typeof video !== "object") return [];
    const nodes = [
      ...(Array.isArray(video.bitrateInfo) ? video.bitrateInfo : []),
      ...(Array.isArray(video.bitRate) ? video.bitRate : []),
      video.playAddr, video.downloadAddr
    ].filter(Boolean);
    const rows = nodes.map((node) => {
      const address = node.playAddr || node.play_addr || node.downloadAddr || node.download_addr || node;
      const urls = urlList(address);
      if (!urls.length) return null;
      const width = asNumber(pick(node, ["width"], video.width));
      const height = asNumber(pick(node, ["height"], video.height));
      const bitRate = asNumber(pick(node, ["bitrate", "bitRate", "bit_rate"]));
      const dataSize = asNumber(pick(node, ["fileSize", "file_size", "dataSize", "data_size"]));
      const label = asText(pick(node, ["gearName", "gear_name", "quality"], width && height ? `${width}×${height}` : "原始清晰度"));
      return { key: `${width}x${height}:${bitRate}:${urls[0]}`, label, width, height, bitRate, dataSize, gearName: label, uri: "", urls };
    }).filter(Boolean);
    const byUrl = new Map();
    rows.forEach((row) => { if (!byUrl.has(row.urls[0])) byUrl.set(row.urls[0], row); });
    return Array.from(byUrl.values()).sort((a, b) => (b.width * b.height - a.width * a.height) || b.bitRate - a.bitRate);
  }

  function normalizeWork(value, context = {}) {
    const item = unwrapItem(value);
    if (!looksLikeWork(item)) return null;
    const awemeId = workId(item);
    const author = item.author || {};
    const authorStats = item.authorStats || item.author_stats || author.stats || author.statistics || {};
    const stats = item.stats || item.statistics || {};
    const images = imageCandidates(item);
    const type = images.length ? "图文" : "视频";
    const authorHandle = asText(pick(author, ["uniqueId", "unique_id", "handle"]));
    const authorSecUid = asText(pick(author, ["secUid", "sec_uid"]));
    const authorNumericId = asText(pick(author, ["id", "uid", "userId", "user_id"]));
    const capturedAt = asText(context.capturedAt) || new Date().toISOString();
    const sourceUrl = canonicalItemUrl({ itemId: awemeId, authorHandle, contentType: type });
    return {
      awemeId,
      platform: "tiktok",
      type,
      author: asText(pick(author, ["nickname", "uniqueId", "unique_id"])),
      authorHandle,
      authorId: authorSecUid || authorNumericId || authorHandle,
      authorSecUid,
      authorNumericId,
      authorProfileUrl: authorHandle ? `https://www.tiktok.com/@${encodeURIComponent(authorHandle)}` : "",
      authorSignature: asText(pick(author, ["signature", "bio", "description"])),
      authorFollowerCount: countOrNull(pick(authorStats, ["followerCount", "follower_count", "fans", "fansCount"])),
      authorFollowingCount: countOrNull(pick(authorStats, ["followingCount", "following_count"])),
      authorHeartCount: countOrNull(pick(authorStats, ["heartCount", "heart_count", "heart"])),
      authorVideoCount: countOrNull(pick(authorStats, ["videoCount", "video_count"])),
      authorVerified: booleanOrNull(pick(author, ["verified", "isVerified", "is_verified"])),
      authorSnapshotAt: authorHandle || authorSecUid || authorNumericId ? capturedAt : "",
      title: contentTitle(pick(item, ["desc", "title", "caption"])),
      createTime: isoTime(pick(item, ["createTime", "create_time"])),
      durationMs: asNumber(item.video?.duration) * 1000,
      diggCount: countOrNull(pick(stats, ["diggCount", "digg_count", "likeCount"])),
      shareCount: countOrNull(pick(stats, ["shareCount", "share_count"])),
      commentCount: countOrNull(pick(stats, ["commentCount", "comment_count"])),
      collectCount: countOrNull(pick(stats, ["collectCount", "collect_count"])),
      playCount: countOrNull(pick(stats, ["playCount", "play_count"])),
      recommendCount: countOrNull(pick(stats, ["playCount", "play_count"])),
      isPinned: Boolean(pick(item, ["isPinned", "is_pinned", "isTop", "is_top"], false)),
      sourceUrl,
      sourcePageUrl: asText(context.pageUrl),
      sourcePageType: asText(context.pageType),
      sourceKeyword: asText(context.keyword),
      sourceSearchTab: asText(context.searchTab),
      sourceRank: asNumber(context.rank),
      capturedAt,
      videoVariants: videoVariants(item.video),
      imageCandidates: images,
      imageCompleteness: images.length ? "network_full" : "",
      coverCandidates: unique([
        ...urlList(item.video?.cover), ...urlList(item.video?.originCover), ...urlList(item.video?.dynamicCover),
        ...(images[0] || [])
      ]),
      musicCandidates: unique([...urlList(item.music?.playUrl), ...urlList(item.music?.play_url)]),
      availability: "network"
    };
  }

  function normalizeDomWork(item, context = {}) {
    const awemeId = asText(item?.awemeId || item?.itemId);
    if (!/^\d{8,}$/.test(awemeId)) return null;
    const type = item.type === "图文" || item.contentType === "photo" ? "图文" : "视频";
    const authorHandle = asText(item.authorHandle);
    const author = asText(item.author);
    const capturedAt = asText(context.capturedAt) || new Date().toISOString();
    const domImages = type === "图文" && Array.isArray(item.imageCandidates)
      ? item.imageCandidates.map((row) => unique(urlList(row))).filter((row) => row.length)
      : [];
    return {
      awemeId, platform: "tiktok", type, author, authorHandle, authorId: "",
      authorSecUid: "", authorNumericId: "",
      authorProfileUrl: authorHandle ? `https://www.tiktok.com/@${encodeURIComponent(authorHandle)}` : "",
      authorSignature: "", authorFollowerCount: null, authorFollowingCount: null,
      authorHeartCount: null, authorVideoCount: null, authorVerified: null,
      authorSnapshotAt: author || authorHandle ? capturedAt : "",
      title: contentTitle(item.title), createTime: "", durationMs: 0,
      diggCount: countOrNull(item.diggCount), shareCount: countOrNull(item.shareCount),
      commentCount: countOrNull(item.commentCount), collectCount: countOrNull(item.collectCount),
      playCount: countOrNull(item.playCount), recommendCount: countOrNull(item.playCount),
      isPinned: Boolean(item.isPinned),
      sourceUrl: asText(item.sourceUrl) || canonicalItemUrl({ itemId: awemeId, authorHandle, contentType: type }),
      sourcePageUrl: asText(context.pageUrl), sourcePageType: asText(context.pageType),
      sourceKeyword: asText(context.keyword), sourceSearchTab: asText(context.searchTab),
      sourceRank: asNumber(item.rank || context.rank), capturedAt,
      videoVariants: [], imageCandidates: domImages,
      imageCompleteness: domImages.length ? asText(item.imageCompleteness) || "visible_preview_only" : "",
      coverCandidates: unique([safeMediaUrl(item.coverUrl)]),
      musicCandidates: [], availability: "visible_dom"
    };
  }

  function mergeWork(existing, incoming) {
    if (!existing) return incoming;
    if (!incoming) return existing;
    const mergeUrls = (left, right) => unique([...(left || []), ...(right || [])]);
    const variants = new Map();
    [...(existing.videoVariants || []), ...(incoming.videoVariants || [])].forEach((row) => {
      const key = row.urls?.[0] || row.key;
      if (key && !variants.has(key)) variants.set(key, row);
    });
    const imageMap = new Map();
    [...(existing.imageCandidates || []), ...(incoming.imageCandidates || [])].forEach((row) => {
      const key = imageCandidateKey(row);
      if (!key) return;
      imageMap.set(key, mergeUrls(imageMap.get(key), row));
    });
    const richer = (a, b) => contentTitle(b).length > contentTitle(a).length ? contentTitle(b) : contentTitle(a);
    const maxCount = (a, b) => {
      const values = [countOrNull(a), countOrNull(b)].filter((value) => value !== null);
      return values.length ? Math.max(...values) : null;
    };
    const latestKnown = (a, b) => {
      const incomingValue = countOrNull(b);
      return incomingValue !== null ? incomingValue : countOrNull(a);
    };
    const mergedImages = Array.from(imageMap.values());
    const imageCompleteness = [existing, incoming].some((row) => row.imageCompleteness === "network_full" && row.imageCandidates?.length)
      ? "network_full"
      : [existing, incoming].some((row) => row.imageCompleteness === "visible_dom_full" && row.imageCandidates?.length)
        ? "visible_dom_full"
        : mergedImages.length ? "visible_preview_only" : "";
    return {
      ...existing, ...incoming,
      author: richer(existing.author, incoming.author), authorHandle: incoming.authorHandle || existing.authorHandle,
      authorId: incoming.authorId || existing.authorId,
      authorSecUid: incoming.authorSecUid || existing.authorSecUid,
      authorNumericId: incoming.authorNumericId || existing.authorNumericId,
      authorProfileUrl: incoming.authorProfileUrl || existing.authorProfileUrl,
      authorSignature: asText(incoming.authorSignature).length >= asText(existing.authorSignature).length
        ? asText(incoming.authorSignature)
        : asText(existing.authorSignature),
      authorFollowerCount: latestKnown(existing.authorFollowerCount, incoming.authorFollowerCount),
      authorFollowingCount: latestKnown(existing.authorFollowingCount, incoming.authorFollowingCount),
      authorHeartCount: latestKnown(existing.authorHeartCount, incoming.authorHeartCount),
      authorVideoCount: latestKnown(existing.authorVideoCount, incoming.authorVideoCount),
      authorVerified: incoming.authorVerified === true || incoming.authorVerified === false
        ? incoming.authorVerified
        : existing.authorVerified === true || existing.authorVerified === false ? existing.authorVerified : null,
      authorSnapshotAt: incoming.authorSnapshotAt || existing.authorSnapshotAt || "",
      title: richer(existing.title, incoming.title),
      createTime: incoming.createTime || existing.createTime,
      durationMs: incoming.durationMs || existing.durationMs || 0,
      diggCount: maxCount(existing.diggCount, incoming.diggCount),
      shareCount: maxCount(existing.shareCount, incoming.shareCount),
      commentCount: maxCount(existing.commentCount, incoming.commentCount),
      collectCount: maxCount(existing.collectCount, incoming.collectCount),
      playCount: maxCount(existing.playCount, incoming.playCount),
      recommendCount: maxCount(existing.recommendCount, incoming.recommendCount),
      isPinned: Boolean(existing.isPinned || incoming.isPinned),
      sourceUrl: incoming.sourceUrl || existing.sourceUrl,
      videoVariants: Array.from(variants.values()), imageCandidates: mergedImages, imageCompleteness,
      coverCandidates: mergeUrls(existing.coverCandidates, incoming.coverCandidates),
      musicCandidates: mergeUrls(existing.musicCandidates, incoming.musicCandidates),
      availability: incoming.availability === "network" || existing.availability === "network" ? "network" : "visible_dom"
    };
  }

  function selectPinnedAndRecent(works, recentN) {
    const values = Array.from(new Map((works || []).filter((row) => row?.awemeId).map((row) => [row.awemeId, row])).values());
    const pinned = values.filter((row) => row.isPinned);
    const recent = values.filter((row) => !row.isPinned).slice(0, Math.max(0, asNumber(recentN)));
    return [...pinned.map((row) => ({ ...row, selectionReason: "置顶" })), ...recent.map((row) => ({ ...row, selectionReason: "最近" }))];
  }

  function reliableWorks(works) {
    const values = Array.from(new Map((works || []).filter((row) => row?.awemeId).map((row) => [row.awemeId, row])).values());
    return values.some((row) => row.availability === "network") ? values.filter((row) => row.availability === "network") : values;
  }

  return {
    asNumber, asText, authorHandleFromUrl, canonicalItemUrl, commentCompletion, commentMetricSnapshot, contentTitle, countOrNull, detailContentTitle, findWorkItems, itemIdFromUrl,
    hydrationItems, mergeWork, normalizeDomWork, normalizeWork, pageContext, reliableWorks, safeMediaUrl,
    selectPinnedAndRecent, urlList, videoVariants, visibleCommentTimeText
  };
});
