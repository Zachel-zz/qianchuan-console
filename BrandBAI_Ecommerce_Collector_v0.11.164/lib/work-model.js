(function attachWorkModel(root, factory) {
  const commerceModel = typeof module === "object" && module.exports
    ? require("./commerce-model.js")
    : root.BrandbaiCommerceModel;
  const api = factory(commerceModel);
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiWorkModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildWorkModel(CommerceModel) {
  "use strict";

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).trim();
  }

  function commerceDisplayName(value) {
    const text = asText(value).replace(/\s+/g, " ").slice(0, 180);
    if (!text) return "";
    const cleaned = text.replace(/^(?:购物(?:车)?|小黄车|商品)(?:\s*[|｜:：·•-]+\s*|\s+)(?=\S)/, "").trim();
    return cleaned || text;
  }

  function asNumber(value, fallback = 0) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function compactCount(value, fallback = 0) {
    const normalized = asText(value).replace(/,/g, "").toLowerCase();
    const match = normalized.match(/^(\d+(?:\.\d+)?)(万|亿|w)?$/i);
    if (!match) return fallback;
    const multiplier = match[2] === "亿" ? 100_000_000
      : match[2] === "万" || match[2] === "w" ? 10_000 : 1;
    const parsed = Number(match[1]) * multiplier;
    return Number.isFinite(parsed) ? Math.round(parsed) : fallback;
  }

  function durationMsFromText(value) {
    const parts = asText(value).split(":");
    if (parts.length < 2 || parts.length > 3 || parts.some((part) => !/^\d{1,2}$/.test(part))) return 0;
    const seconds = parts.map(Number).reduce((total, part) => total * 60 + part, 0);
    return seconds * 1000;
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
    return Array.from(new Set(values.map(asText).filter((value) => /^https:\/\//i.test(value))));
  }

  function imageCandidateKey(row, platform = "") {
    const values = Array.isArray(row) ? row : [];
    if (asText(platform).toLowerCase() !== "tiktok") return asText(values[0]);
    for (const value of values) {
      try {
        const url = new URL(asText(value));
        const host = url.hostname.toLowerCase();
        if (!/(?:^|\.)tiktokcdn(?:-us)?\.com$|(?:^|\.)tiktokv(?:\.us)?$/.test(host)) continue;
        const path = url.pathname.split("~tplv-")[0];
        if (path) return path;
      } catch { /* keep the exact first URL as a safe fallback */ }
    }
    return asText(values[0]);
  }

  function urlList(value, depth = 0) {
    if (depth > 5 || value === null || value === undefined) return [];
    if (typeof value === "string") return /^https:\/\//i.test(value) ? [value] : [];
    if (Array.isArray(value)) return unique(value.flatMap((item) => urlList(item, depth + 1)));
    if (typeof value !== "object") return [];
    const direct = [];
    for (const key of ["url_list", "urlList", "urls"]) {
      if (Array.isArray(value[key])) direct.push(...value[key]);
    }
    for (const key of ["url", "uri_url", "download_url"]) {
      if (typeof value[key] === "string") direct.push(value[key]);
    }
    if (direct.length) return unique(direct.flatMap((item) => urlList(item, depth + 1)));
    return unique(Object.values(value).flatMap((item) => urlList(item, depth + 1)));
  }

  function workIdentityIds(item) {
    if (!item || typeof item !== "object") return [];
    return Array.from(new Set([
      item.aweme_id, item.awemeId, item.item_id, item.itemId, item.group_id, item.groupId,
      ...(Array.isArray(item.identityIds) ? item.identityIds : [])
    ].map(asText).filter((value) => /^\d{8,}$/.test(value))));
  }

  function workId(item) {
    return workIdentityIds(item)[0] || "";
  }

  function looksLikeWork(item) {
    if (!item || typeof item !== "object" || Array.isArray(item)) return false;
    if (!/^\d{8,}$/.test(workId(item))) return false;
    return Boolean(item.video || item.images || item.imageInfos || item.image_post_info || item.imagePostInfo
      || item.statistics || item.stats || item.author || item.authorInfo || item.desc || item.itemTitle);
  }

  function findWorkItems(value, options = {}) {
    const maxDepth = asNumber(options.maxDepth, 11);
    const maxItems = asNumber(options.maxItems, 500);
    const output = [];
    const seenObjects = new WeakSet();
    const seenIds = new Set();
    function visit(node, depth) {
      if (output.length >= maxItems || depth > maxDepth || !node || typeof node !== "object") return;
      if (seenObjects.has(node)) return;
      seenObjects.add(node);
      if (looksLikeWork(node)) {
        const id = workId(node);
        if (!seenIds.has(id)) {
          seenIds.add(id);
          output.push(node);
        }
      }
      if (Array.isArray(node)) {
        for (const item of node) visit(item, depth + 1);
      } else {
        for (const item of Object.values(node)) visit(item, depth + 1);
      }
    }
    visit(value, 0);
    return output;
  }

  function findSearchResultWorkItems(payload, options = {}) {
    const maxItems = Math.max(1, asNumber(options.maxItems, 500));
    const rows = Array.isArray(payload?.data) ? payload.data : [];
    const output = [];
    const seenIds = new Set();
    const add = (candidate) => {
      if (!looksLikeWork(candidate)) return;
      const id = workId(candidate);
      if (!id || seenIds.has(id)) return;
      seenIds.add(id);
      output.push(candidate);
    };
    for (const row of rows) {
      if (!row || typeof row !== "object") continue;
      const direct = row.aweme_info || row.awemeInfo;
      const mix = row.aweme_mix_info || row.awemeMixInfo;
      const mixItems = mix?.mix_items || mix?.mixItems;
      add(looksLikeWork(direct) ? direct : (Array.isArray(mixItems) ? mixItems[0] : null));
      if (output.length >= maxItems) break;
    }
    return output;
  }

  function variantFromNode(node, fallback = {}) {
    const address = node && (node.play_addr || node.playAddr || node.download_addr || node.downloadAddr || node);
    const urls = urlList(address);
    if (!urls.length) return null;
    const width = asNumber(pick(node, ["width", "video_width"], fallback.width || 0));
    const height = asNumber(pick(node, ["height", "video_height"], fallback.height || 0));
    const bitRate = asNumber(pick(node, ["bit_rate", "bitRate", "bitrate"], fallback.bitRate || 0));
    const dataSize = asNumber(pick(node, ["data_size", "dataSize", "file_size"], fallback.dataSize || 0));
    const gearName = asText(pick(node, ["gear_name", "gearName", "quality_type"], fallback.gearName || ""));
    const uri = asText(pick(address, ["uri", "video_id", "videoId"], pick(node, ["uri", "video_id", "videoId"], fallback.uri || "")));
    const source = asText(fallback.source || "adaptive");
    const sourcePriority = asNumber(fallback.sourcePriority, source === "adaptive" ? 2 : 0);
    return {
      key: `${width}x${height}:${bitRate}:${urls[0]}`,
      label: width && height ? `${width}×${height}` : gearName || "原始清晰度",
      width,
      height,
      bitRate,
      dataSize,
      gearName,
      uri,
      source,
      sourcePriority,
      urls
    };
  }

  function videoVariants(video) {
    if (!video || typeof video !== "object") return [];
    const variants = [];
    const fallback = {
      width: asNumber(video.width),
      height: asNumber(video.height),
      dataSize: asNumber(pick(video, ["data_size", "dataSize"])),
      bitRate: asNumber(pick(video, ["bit_rate", "bitRate"]))
    };
    const bitRates = Array.isArray(video.bit_rate)
      ? video.bit_rate
      : Array.isArray(video.bitRate)
        ? video.bitRate
        : Array.isArray(video.bitRateList)
          ? video.bitRateList
          : [];
    for (const node of bitRates) {
      const variant = variantFromNode(node, { ...fallback, source: "adaptive", sourcePriority: 2 });
      if (variant) variants.push(variant);
    }
    for (const [node, source, sourcePriority] of [
      [video.play_addr, "play", 0],
      [video.playAddr, "play", 0],
      [video.download_addr, "download", 1],
      [video.downloadAddr, "download", 1]
    ]) {
      const variant = variantFromNode(node, { ...fallback, source, sourcePriority });
      if (variant) variants.push(variant);
    }
    const byUrl = new Map();
    for (const variant of variants) {
      const key = variant.urls[0];
      const existing = byUrl.get(key);
      if (!existing
        || variant.sourcePriority < existing.sourcePriority
        || (variant.sourcePriority === existing.sourcePriority
          && (variant.bitRate > existing.bitRate || variant.dataSize > existing.dataSize))) byUrl.set(key, variant);
    }
    return Array.from(byUrl.values()).sort((left, right) =>
      (left.sourcePriority - right.sourcePriority)
      || (right.width * right.height - left.width * left.height)
      || (right.bitRate - left.bitRate)
      || (right.dataSize - left.dataSize)
    );
  }

  function preferredVideoVariants(variants, targetShortEdge = 1080) {
    const values = Array.isArray(variants) ? variants.filter(Boolean) : [];
    const target = Math.max(1, asNumber(targetShortEdge, 1080));
    const shortEdge = (variant) => {
      const width = asNumber(variant.width);
      const height = asNumber(variant.height);
      if (width && height) return Math.min(width, height);
      const dimensions = asText(variant.label).match(/(\d{3,4})\s*[×x]\s*(\d{3,4})/i);
      return dimensions ? Math.min(Number(dimensions[1]), Number(dimensions[2])) : 0;
    };
    const compactFirst = (left, right) => {
      const leftSize = asNumber(left.dataSize, Number.MAX_SAFE_INTEGER) || Number.MAX_SAFE_INTEGER;
      const rightSize = asNumber(right.dataSize, Number.MAX_SAFE_INTEGER) || Number.MAX_SAFE_INTEGER;
      return leftSize - rightSize || asNumber(left.bitRate) - asNumber(right.bitRate);
    };
    const orderForTarget = (group) => {
      const measurable = group.filter((variant) => shortEdge(variant) > 0);
      const underTarget = measurable.filter((variant) => shortEdge(variant) <= target);
      const selectedEdge = underTarget.length
        ? Math.max(...underTarget.map(shortEdge))
        : measurable.length
          ? Math.min(...measurable.map(shortEdge))
          : 0;
      const same = group.filter((variant) => shortEdge(variant) === selectedEdge).sort(compactFirst);
      const lower = group.filter((variant) => {
        const edge = shortEdge(variant);
        return edge > 0 && edge < selectedEdge;
      }).sort((left, right) => shortEdge(right) - shortEdge(left) || compactFirst(left, right));
      const higher = group.filter((variant) => shortEdge(variant) > selectedEdge)
        .sort((left, right) => shortEdge(left) - shortEdge(right) || compactFirst(left, right));
      const unknown = group.filter((variant) => !shortEdge(variant));
      return [...same, ...lower, ...higher, ...unknown];
    };
    const muxed = values.filter((variant) => asNumber(variant.sourcePriority, 0) < 2);
    const adaptive = values.filter((variant) => asNumber(variant.sourcePriority, 0) >= 2);
    return [...orderForTarget(muxed), ...orderForTarget(adaptive)];
  }

  function imageNodes(item) {
    const values = [];
    if (Array.isArray(item.images)) values.push(...item.images);
    if (Array.isArray(item.imageInfos)) values.push(...item.imageInfos);
    const post = item.image_post_info || item.imagePostInfo;
    if (Array.isArray(post?.images)) values.push(...post.images);
    return values;
  }

  function imageUrls(item) {
    return imageNodes(item).map((node) => unique([
      ...urlList(node.display_image || node.displayImage),
      ...urlList(node.download_url_list || node.downloadUrlList),
      ...urlList(node.origin_image || node.originImage),
      ...urlList(node)
    ])).filter((urls) => urls.length);
  }

  function coverUrls(item) {
    const video = item.video || {};
    return unique([
      ...urlList(video.origin_cover || video.originCover),
      ...urlList(video.originCoverUrlList),
      ...urlList(video.cover),
      ...urlList(video.coverUrlList),
      ...urlList(video.dynamic_cover || video.dynamicCover),
      ...urlList(item.cover),
      ...urlList(item.video_cover)
    ]);
  }

  function visualAssetKeys(value) {
    const raw = asText(value);
    if (!raw) return [];
    const keys = [];
    let path = raw.split(/[?#]/)[0];
    if (/^https?:\/\//i.test(raw)) {
      try {
        const parsed = new URL(raw);
        path = decodeURIComponent(parsed.pathname);
        keys.push(`url:${parsed.hostname.toLowerCase()}${path.toLowerCase()}`);
      } catch (_error) {
        path = raw.split(/[?#]/)[0];
      }
    } else {
      try { path = decodeURIComponent(path); } catch (_error) { /* keep raw path */ }
    }
    const leaf = asText(path.split("/").filter(Boolean).pop()).toLowerCase();
    const stableLeaf = leaf.split("~")[0].replace(/\.(?:avif|webp|png|jpe?g)$/i, "");
    if (stableLeaf.length >= 16) keys.push(`asset:${stableLeaf}`);
    return unique(keys);
  }

  function comparableVisualText(value) {
    return asText(value).replace(/\s+/g, "").replace(/[.。…·|｜#@]/g, "").toLowerCase();
  }

  function workVisualCandidates(work) {
    return [
      ...(work?.coverCandidates || []),
      ...((work?.imageCandidates || []).flatMap((row) => Array.isArray(row) ? row : [row]))
    ].flatMap(visualAssetKeys);
  }

  function matchSearchVisualWorks(works, visuals) {
    const candidates = (works || []).filter((work) => work?.awemeId && asText(work.sourcePageType) === "search");
    const used = new Set();
    const output = [];
    const visualRows = Array.isArray(visuals) ? visuals : [];
    for (let visualIndex = 0; visualIndex < visualRows.length; visualIndex += 1) {
      const visual = visualRows[visualIndex];
      const directId = asText(visual?.awemeId);
      const directWork = /^\d{8,}$/.test(directId)
        ? candidates.find((work) => !used.has(work.awemeId) && workIdentityIds(work).includes(directId))
        : null;
      if (directWork) {
        used.add(directWork.awemeId);
        const rank = visualIndex + 1;
        output.push({ ...directWork, visualGridRank: rank, sourceRank: rank });
        continue;
      }
      const visualKeys = new Set(visualAssetKeys(visual?.coverUrl));
      const visualText = comparableVisualText(visual?.text);
      const ranked = candidates.filter((work) => !used.has(work.awemeId)).map((work) => {
        const workKeys = workVisualCandidates(work);
        const shared = workKeys.filter((key) => visualKeys.has(key));
        const urlEvidence = shared.some((key) => key.startsWith("url:"))
          ? 1_000
          : shared.some((key) => key.startsWith("asset:")) ? 900 : 0;
        const title = comparableVisualText(work.title);
        const titleProbe = title.slice(0, Math.min(36, title.length));
        const shortProbe = title.slice(0, Math.min(12, title.length));
        const titleEvidence = titleProbe.length >= 6 && visualText.includes(titleProbe)
          ? 420
          : shortProbe.length >= 8 && visualText.includes(shortProbe) ? 320 : 0;
        const author = comparableVisualText(work.author);
        const authorEvidence = author.length >= 2 && visualText.includes(author) ? 30 : 0;
        return {
          work,
          score: urlEvidence + titleEvidence + authorEvidence,
          strong: urlEvidence >= 900 || titleEvidence >= 320
        };
      }).sort((left, right) => right.score - left.score);
      const winner = ranked[0];
      if (!winner?.strong) continue;
      used.add(winner.work.awemeId);
      // Preserve the actual card position, including gaps. Compressing matched
      // rows would make the second card look like the first whenever a leading
      // card had not received its work id yet.
      const rank = visualIndex + 1;
      output.push({ ...winner.work, visualGridRank: rank, sourceRank: rank });
    }
    return output;
  }

  function searchVisualCommitDecision(existingWorks, calibratedWorks, visualCount) {
    const existing = Array.isArray(existingWorks) ? existingWorks : [];
    const calibrated = Array.isArray(calibratedWorks) ? calibratedWorks : [];
    const visibleCount = Math.max(0, asNumber(visualCount, 0));
    const previousVisualCount = existing.filter((work) => (
      asText(work?.sourcePageType) === "search"
      && asNumber(work?.visualGridRank, 0) > 0
    )).length;
    const matchedCount = calibrated.length;
    const matchedRanks = new Set(calibrated
      .map((work) => asNumber(work?.visualGridRank, 0))
      .filter((rank) => rank > 0));
    const leadingRequired = Math.min(5, visibleCount);
    const leadingMatched = Array.from({ length: leadingRequired }, (_unused, index) => index + 1)
      .every((rank) => matchedRanks.has(rank));
    const coverageRequired = visibleCount > 0 ? Math.max(1, Math.ceil(visibleCount * 0.8)) : 1;
    // A manual refresh is a recalibration, not a destructive reset. Once a
    // complete visual snapshot exists, a smaller/weak pass may enrich metadata
    // but cannot replace membership or order. This makes the commit atomic and
    // prevents an interim "cards visible, ids pending" pass from turning N into 0.
    const requiredCount = Math.max(coverageRequired, previousVisualCount);
    const commit = visibleCount > 0 && leadingMatched && matchedCount >= requiredCount;
    return {
      commit,
      reason: commit
        ? "visual_snapshot_ready"
        : matchedCount <= 0
          ? "no_visual_matches"
          : !leadingMatched ? "incomplete_leading_visuals" : "incomplete_visual_snapshot",
      visibleCount,
      matchedCount,
      previousVisualCount,
      requiredCount,
      leadingRequired,
      leadingMatched
    };
  }

  function musicUrls(item) {
    const music = item.music || {};
    return unique([
      ...urlList(music.play_url || music.playUrl),
      ...urlList(music.download_url || music.downloadUrl),
      ...urlList(music.audio_url || music.audioUrl)
    ]);
  }

  function isoTime(value) {
    const numeric = asNumber(value);
    if (!numeric) return "";
    const milliseconds = numeric > 10_000_000_000 ? numeric : numeric * 1000;
    try { return new Date(milliseconds).toISOString(); } catch (_error) { return ""; }
  }

  function knownCount(value, positiveOnly = false) {
    if (value === null || value === undefined || value === "") return null;
    const number = Number(value);
    if (!Number.isFinite(number) || number < 0 || (positiveOnly && number <= 0)) return null;
    return Math.round(number);
  }

  function creatorFields(author, context, capturedAt) {
    const visible = context.creatorSnapshot && typeof context.creatorSnapshot === "object"
      ? context.creatorSnapshot
      : {};
    const secUid = asText(pick(author, ["sec_uid", "secUid"])) || asText(visible.stableId);
    const stableId = secUid || asText(pick(author, ["uid", "userId", "unique_id", "uniqueId"]));
    const visibleFollower = knownCount(visible.followerCount);
    const visibleTotalFavorited = knownCount(visible.totalFavorited);
    const networkFollower = knownCount(pick(author, ["follower_count", "followerCount"]), true);
    const networkTotalFavorited = knownCount(pick(author, ["total_favorited", "totalFavorited"]), true);
    const followerCount = visibleFollower ?? networkFollower;
    const totalFavorited = visibleTotalFavorited ?? networkTotalFavorited;
    const snapshotAt = asText(visible.capturedAt) || capturedAt;
    return {
      author: asText(visible.nickname) || asText(pick(author, ["nickname", "unique_id", "uniqueId", "short_id", "shortId"])),
      authorId: stableId,
      authorUniqueId: asText(pick(author, ["unique_id", "uniqueId", "short_id", "shortId"])),
      authorProfileUrl: asText(visible.profileUrl) || (secUid ? `https://www.douyin.com/user/${encodeURIComponent(secUid)}` : ""),
      authorSignature: asText(pick(author, ["signature", "bio", "description"])),
      authorFollowerCount: followerCount,
      authorFollowerSource: visibleFollower !== null ? "visible_detail" : networkFollower !== null ? "detail_response" : "",
      authorTotalFavorited: totalFavorited,
      authorTotalFavoritedSource: visibleTotalFavorited !== null ? "visible_detail" : networkTotalFavorited !== null ? "detail_response" : "",
      authorSnapshotAt: (followerCount !== null || totalFavorited !== null || stableId) ? snapshotAt : ""
    };
  }

  function normalizeWork(item, context = {}) {
    if (!looksLikeWork(item)) return null;
    const awemeId = workId(item);
    const images = imageUrls(item);
    const author = item.author && typeof item.author === "object"
      ? item.author
      : item.authorInfo && typeof item.authorInfo === "object"
        ? item.authorInfo
        : {};
    const statistics = item.statistics && typeof item.statistics === "object"
      ? item.statistics
      : item.stats && typeof item.stats === "object"
        ? item.stats
        : {};
    const type = images.length ? "图文" : "视频";
    const capturedAt = asText(context.capturedAt) || new Date().toISOString();
    const visibleCardHint = context.visibleCardHint === true;
    const creator = creatorFields(author, context, capturedAt);
    const title = asText(pick(item, ["desc", "title", "itemTitle", "caption"]))
      || asText(item.share_info?.share_title || item.shareInfo?.shareTitle);
    return {
      awemeId,
      identityIds: workIdentityIds(item),
      type,
      ...creator,
      title,
      createTime: isoTime(pick(item, ["create_time", "createTime"])),
      publishTimeText: "",
      durationMs: knownCount(pick(item.video || item, ["duration", "duration_ms", "durationMs"], null), true),
      diggCount: knownCount(pick(statistics, ["digg_count", "diggCount"], null)),
      shareCount: knownCount(pick(statistics, ["share_count", "shareCount"], null)),
      commentCount: knownCount(pick(statistics, ["comment_count", "commentCount"], null)),
      collectCount: knownCount(pick(statistics, ["collect_count", "collectCount"], null)),
      recommendCount: knownCount(pick(statistics, ["recommend_count", "recommendCount"], null)),
      isPinned: asText(context.pageType) === "creator"
        && Boolean(pick(item, ["is_top", "isTop", "is_pinned", "isPinned"], false)),
      sourceUrl: `https://www.douyin.com/${type === "图文" ? "note" : "video"}/${awemeId}`,
      sourcePageUrl: asText(context.pageUrl),
      sourcePageType: asText(context.pageType),
      sourceKeyword: asText(context.keyword),
      sourceSurfaceInstance: asText(context.surfaceInstance),
      sourceRank: asNumber(context.rank, 0),
      searchSourceRank: asNumber(context.searchSourceRank, 0),
      visualGridRank: asNumber(context.visualGridRank, 0),
      domSourceRank: 0,
      capturedAt,
      videoVariants: videoVariants(item.video),
      imageCandidates: images,
      coverCandidates: coverUrls(item),
      musicCandidates: musicUrls(item),
      // A visible-card hint is visual membership/order evidence, not a complete
      // network record. mergeWork therefore preserves richer network metadata
      // when this later hint arrives for the same work.
      availability: visibleCardHint ? "visible_dom" : "network"
    };
  }

  function normalizeDomWork(item, context = {}) {
    const awemeId = asText(item?.awemeId);
    if (!/^\d{8,}$/.test(awemeId)) return null;
    const type = item.type === "图文" ? "图文" : "视频";
    const capturedAt = asText(context.capturedAt) || new Date().toISOString();
    const creator = creatorFields({}, context, capturedAt);
    return {
      awemeId,
      identityIds: [awemeId],
      type,
      ...creator,
      author: asText(item.author) || creator.author,
      authorId: asText(item.authorId) || creator.authorId,
      authorUniqueId: asText(item.authorUniqueId) || creator.authorUniqueId,
      authorProfileUrl: asText(item.authorProfileUrl) || creator.authorProfileUrl,
      title: asText(item.title),
      createTime: "",
      publishTimeText: asText(item.publishTimeText),
      durationMs: knownCount(item.durationMs, true)
        ?? (asText(item.durationText) ? durationMsFromText(item.durationText) : null),
      diggCount: compactCount(item.diggCount, null),
      shareCount: compactCount(item.shareCount, null),
      commentCount: compactCount(item.commentCount, null),
      collectCount: compactCount(item.collectCount, null),
      recommendCount: compactCount(item.recommendCount, null),
      isPinned: asText(context.pageType) === "creator" && Boolean(item.isPinned),
      sourceUrl: asText(item.sourceUrl) || `https://www.douyin.com/${type === "图文" ? "note" : "video"}/${awemeId}`,
      sourcePageUrl: asText(context.pageUrl),
      sourcePageType: asText(context.pageType),
      sourceKeyword: asText(context.keyword),
      sourceSurfaceInstance: asText(item.surfaceInstance || context.surfaceInstance),
      sourceRank: asNumber(item.rank || context.rank, 0),
      searchSourceRank: 0,
      visualGridRank: 0,
      domSourceRank: asNumber(item.rank || context.rank, 0),
      capturedAt,
      videoVariants: videoVariants(item.videoUrl ? {
        width: asNumber(item.videoWidth, 0),
        height: asNumber(item.videoHeight, 0),
        duration: asNumber(item.durationMs, 0),
        play_addr: { url_list: [item.videoUrl] }
      } : null),
      imageCandidates: [],
      coverCandidates: unique([item.coverUrl]),
      musicCandidates: [],
      commerce: CommerceModel?.normalizeObservation(item.commerce, {
        observedAt: capturedAt,
        sourceWorkId: awemeId,
        sourceSurfaceInstance: asText(item.surfaceInstance || context.surfaceInstance)
      }),
      commerceAnchor: normalizeCommerceAnchor(item.commerceAnchor),
      availability: "visible_dom"
    };
  }

  function normalizeCommerceAnchor(value) {
    if (!value || typeof value !== "object") return null;
    const declared = asText(value.status);
    const displayName = commerceDisplayName(value.displayName || value.name);
    let url = "";
    try {
      const parsed = new URL(asText(value.url));
      if (["http:", "https:"].includes(parsed.protocol)) url = parsed.href;
    } catch (_error) {
      // Only retain a page-provided absolute HTTP(S) link.
    }
    const visible = Boolean(displayName || url || /^visible_/.test(declared));
    const status = visible
      ? (url ? "visible_direct_link" : "visible_name_only")
      : declared === "not_observed" ? "not_observed" : "";
    if (!status) return null;
    return {
      status,
      displayName,
      url,
      observedAt: asText(value.observedAt || value.observed_at),
      source: asText(value.source)
    };
  }

  function mergeWork(existing, incoming) {
    if (!existing) return incoming;
    if (!incoming) return existing;
    const existingSurfaceInstance = asText(existing.sourceSurfaceInstance);
    const incomingSurfaceInstance = asText(incoming.sourceSurfaceInstance);
    if (existingSurfaceInstance && incomingSurfaceInstance
        && existingSurfaceInstance !== incomingSurfaceInstance) {
      // A recycled Douyin modal can expose a new title/media/cart under the old
      // route before the store reset completes. Never merge fields across two
      // verified visual-surface generations, even when a stale route repeats.
      return incoming;
    }
    const richerText = (left, right) => asText(right).length > asText(left).length ? asText(right) : asText(left);
    const preferredMetadata = (field) => {
      const incomingNetworkValue = incoming.availability === "network" ? asText(incoming[field]) : "";
      if (incomingNetworkValue) return incomingNetworkValue;
      const existingNetworkValue = existing.availability === "network" ? asText(existing[field]) : "";
      return existingNetworkValue || richerText(existing[field], incoming[field]);
    };
    const mergeCandidates = (left, right) => unique([...(left || []), ...(right || [])]);
    const maxKnownCount = (left, right) => {
      const leftValue = knownCount(left);
      const rightValue = knownCount(right);
      if (leftValue === null) return rightValue;
      if (rightValue === null) return leftValue;
      return Math.max(leftValue, rightValue);
    };
    const selectCreatorMetric = (field, sourceField) => {
      const incomingValue = knownCount(incoming[field]);
      const existingValue = knownCount(existing[field]);
      if (incoming[sourceField] === "visible_detail" && incomingValue !== null) return { value: incomingValue, source: "visible_detail", at: incoming.authorSnapshotAt };
      if (existing[sourceField] === "visible_detail" && existingValue !== null) return { value: existingValue, source: "visible_detail", at: existing.authorSnapshotAt };
      if (incomingValue !== null) return { value: incomingValue, source: asText(incoming[sourceField]), at: incoming.authorSnapshotAt };
      if (existingValue !== null) return { value: existingValue, source: asText(existing[sourceField]), at: existing.authorSnapshotAt };
      return { value: null, source: "", at: "" };
    };
    const followerMetric = selectCreatorMetric("authorFollowerCount", "authorFollowerSource");
    const favoritedMetric = selectCreatorMetric("authorTotalFavorited", "authorTotalFavoritedSource");
    const variantMap = new Map();
    for (const variant of [...(existing.videoVariants || []), ...(incoming.videoVariants || [])]) {
      const key = variant.width && variant.height
        ? `${variant.width}x${variant.height}`
        : variant.gearName || variant.urls?.[0] || variant.key;
      if (!key) continue;
      const previous = variantMap.get(key);
      if (!previous) {
        variantMap.set(key, variant);
        continue;
      }
      const previousPriority = asNumber(previous.sourcePriority, 0);
      const variantPriority = asNumber(variant.sourcePriority, 0);
      const preferred = variantPriority < previousPriority
        || (variantPriority === previousPriority && ((variant.bitRate || 0) > (previous.bitRate || 0)
          || (variant.dataSize || 0) > (previous.dataSize || 0)))
        ? variant
        : previous;
      const secondary = preferred === variant ? previous : variant;
      const urls = mergeCandidates(preferred.urls, secondary.urls);
      variantMap.set(key, {
        ...preferred,
        uri: preferred.uri || previous.uri || variant.uri || "",
        sourcePriority: Math.min(previousPriority, variantPriority),
        urls
      });
    }
    const imageMap = new Map();
    const imagePlatform = incoming.platform || existing.platform;
    for (const row of [...(existing.imageCandidates || []), ...(incoming.imageCandidates || [])]) {
      const key = imageCandidateKey(row, imagePlatform);
      if (!key) continue;
      imageMap.set(key, mergeCandidates(imageMap.get(key), row));
    }
    const imageCandidates = Array.from(imageMap.values());
    const completeImageRows = [existing, incoming].filter((row) => row?.imageCandidates?.length);
    const imageCompleteness = completeImageRows.some((row) => row.imageCompleteness === "network_full")
      ? "network_full"
      : completeImageRows.some((row) => row.imageCompleteness === "visible_dom_full")
        ? "visible_dom_full"
        : asText(incoming.imageCompleteness || existing.imageCompleteness);
    const visualGridRank = asNumber(incoming.visualGridRank, 0)
      || asNumber(existing.visualGridRank, 0);
    const searchSourceRank = asNumber(incoming.searchSourceRank, 0)
      || asNumber(existing.searchSourceRank, 0);
    const domSourceRank = asNumber(incoming.domSourceRank, 0)
      || asNumber(existing.domSourceRank, 0)
      || (incoming.availability === "visible_dom" ? asNumber(incoming.sourceRank, 0) : 0)
      || (existing.availability === "visible_dom" ? asNumber(existing.sourceRank, 0) : 0);
    const commerce = CommerceModel?.mergeObservation(existing.commerce, incoming.commerce) || null;
    const commerceCandidates = [
      CommerceModel?.legacyAnchor(commerce),
      existing.commerceAnchor,
      incoming.commerceAnchor
    ]
      .map(normalizeCommerceAnchor)
      .filter(Boolean);
    const commerceAnchor = commerceCandidates.find((item) => item.status === "visible_direct_link")
      || commerceCandidates.find((item) => item.status === "visible_name_only")
      || commerceCandidates.at(-1)
      || null;
    const mergedPageType = asText(incoming.sourcePageType || existing.sourcePageType);
    // Search responses and DOM mount order provide metadata/fallbacks, but the
    // final order follows the current on-screen grid. React may recycle/mount
    // cards out of visual order, so DOM rank must not override visual position.
    const visualSourceRank = mergedPageType === "search"
      ? (visualGridRank || domSourceRank || searchSourceRank)
      : ["creator", "feed"].includes(mergedPageType)
        ? (domSourceRank || visualGridRank)
        : (visualGridRank || domSourceRank);
    return {
      ...existing,
      ...incoming,
      awemeId: existing.awemeId || incoming.awemeId,
      identityIds: workIdentityIds({ identityIds: [
        ...workIdentityIds(existing),
        ...workIdentityIds(incoming)
      ] }),
      author: preferredMetadata("author"),
      authorId: preferredMetadata("authorId"),
      authorUniqueId: preferredMetadata("authorUniqueId"),
      authorProfileUrl: preferredMetadata("authorProfileUrl"),
      authorSignature: preferredMetadata("authorSignature"),
      authorFollowerCount: followerMetric.value,
      authorFollowerSource: followerMetric.source,
      authorTotalFavorited: favoritedMetric.value,
      authorTotalFavoritedSource: favoritedMetric.source,
      authorSnapshotAt: followerMetric.at || favoritedMetric.at || incoming.authorSnapshotAt || existing.authorSnapshotAt || "",
      title: preferredMetadata("title"),
      createTime: incoming.createTime || existing.createTime,
      publishTimeText: incoming.publishTimeText || existing.publishTimeText || "",
      durationMs: knownCount(incoming.durationMs, true) ?? knownCount(existing.durationMs, true),
      diggCount: maxKnownCount(existing.diggCount, incoming.diggCount),
      shareCount: maxKnownCount(existing.shareCount, incoming.shareCount),
      commentCount: maxKnownCount(existing.commentCount, incoming.commentCount),
      collectCount: maxKnownCount(existing.collectCount, incoming.collectCount),
      recommendCount: maxKnownCount(existing.recommendCount, incoming.recommendCount),
      isPinned: asText(incoming.sourcePageType || existing.sourcePageType) === "creator"
        && Boolean(existing.isPinned || incoming.isPinned),
      sourceRank: visualSourceRank || existing.sourceRank || incoming.sourceRank || 0,
      searchSourceRank,
      visualGridRank,
      domSourceRank,
      videoVariants: Array.from(variantMap.values()).sort((a, b) =>
        (asNumber(a.sourcePriority, 0) - asNumber(b.sourcePriority, 0))
        || (b.width * b.height - a.width * a.height)
        || (b.bitRate - a.bitRate)
      ),
      imageCandidates,
      imageCompleteness,
      coverCandidates: incoming.availability === "network"
        ? mergeCandidates(incoming.coverCandidates, existing.coverCandidates)
        : mergeCandidates(existing.coverCandidates, incoming.coverCandidates),
      musicCandidates: mergeCandidates(existing.musicCandidates, incoming.musicCandidates),
      commerce,
      commerceAnchor,
      availability: incoming.availability === "network" || existing.availability === "network" ? "network" : "visible_dom"
    };
  }

  function workPackageReadiness(work, options = {}) {
    const missing = [];
    if (!work?.awemeId) return { ready: false, missing: ["work"], level: "missing" };
    if (options.requireNetwork !== false && asText(work.availability) !== "network") missing.push("network_metadata");
    if (!asText(work.author)) missing.push("author");
    if (!asText(work.createTime || work.publishTimeText)) missing.push("publish_time");
    if (work.type === "图文" && options.images !== false
        && (!work.imageCandidates?.length || work.imageCompleteness === "visible_preview_only")) missing.push("images");
    if (work.type !== "图文" && options.video !== false && !work.videoVariants?.length) missing.push("video");
    return {
      ready: missing.length === 0,
      missing,
      level: missing.length ? "partial" : "complete"
    };
  }

  function selectPinnedAndRecent(works, recentN) {
    const values = Array.from(new Map((works || []).map((work) => [work.awemeId, work])).values());
    const ordered = values.slice().sort((left, right) => {
      const leftTime = Date.parse(left.createTime || "") || 0;
      const rightTime = Date.parse(right.createTime || "") || 0;
      return rightTime - leftTime || (left.sourceRank || 999999) - (right.sourceRank || 999999);
    });
    const pinned = ordered.filter((work) => work.isPinned);
    const pinnedIds = new Set(pinned.map((work) => work.awemeId));
    const recent = ordered.filter((work) => !pinnedIds.has(work.awemeId)).slice(0, Math.max(0, asNumber(recentN, 0)));
    return [
      ...pinned.map((work) => ({ ...work, selectionReason: "置顶" })),
      ...recent.map((work) => ({ ...work, selectionReason: "最近" }))
    ];
  }

  function selectCurrentRange(works, count) {
    const values = Array.from(new Map((works || [])
      .filter((work) => work?.awemeId)
      .map((work, index) => [work.awemeId, { work, index }])).values());
    return values
      .sort((left, right) => {
        const leftRank = pagePositionRank(left.work);
        const rightRank = pagePositionRank(right.work);
        if (leftRank && rightRank && leftRank !== rightRank) return leftRank - rightRank;
        if (leftRank && !rightRank) return -1;
        if (!leftRank && rightRank) return 1;
        return left.index - right.index;
      })
      .slice(0, Math.max(0, asNumber(count, 0)))
      .map(({ work }) => ({ ...work, isPinned: false, selectionReason: "当前列表" }));
  }

  function pagePositionRank(work) {
    const pageType = asText(work?.sourcePageType);
    const domRank = asNumber(work?.domSourceRank, 0);
    const searchRank = asNumber(work?.searchSourceRank, 0);
    const visualRank = asNumber(work?.visualGridRank, 0);
    const sourceRank = asNumber(work?.sourceRank, 0);
    return pageType === "search"
      ? (visualRank || domRank || searchRank || sourceRank)
      : ["creator", "feed"].includes(pageType)
        ? (domRank || visualRank || sourceRank)
        : (visualRank || domRank || sourceRank);
  }

  function orderByPagePosition(works) {
    return (works || []).map((work, index) => ({ work, index }))
      .sort((left, right) => {
        const leftRank = pagePositionRank(left.work);
        const rightRank = pagePositionRank(right.work);
        if (leftRank && rightRank && leftRank !== rightRank) return leftRank - rightRank;
        if (leftRank && !rightRank) return -1;
        if (!leftRank && rightRank) return 1;
        return left.index - right.index;
      })
      .map(({ work }) => work);
  }

  function stabilizeSearchVisualRanks(existingWorks, incomingWorks, pageType, options = {}) {
    const incoming = Array.isArray(incomingWorks) ? incomingWorks : [];
    if (asText(pageType) !== "search") return incoming;
    if (options.reset === true) {
      return incoming.map((work) => {
        const rank = asNumber(work?.visualGridRank, 0);
        return rank > 0 ? { ...work, sourceRank: rank } : work;
      });
    }
    const existing = Array.isArray(existingWorks) ? existingWorks : [];
    const byIdentity = new Map();
    let nextRank = 1;
    for (const work of existing) {
      const rank = asNumber(work?.visualGridRank, 0);
      if (rank > 0) nextRank = Math.max(nextRank, rank + 1);
      for (const id of workIdentityIds(work)) {
        if (!byIdentity.has(id)) byIdentity.set(id, work);
      }
    }
    return incoming.map((work) => {
      if (asNumber(work?.visualGridRank, 0) <= 0) return work;
      const previous = workIdentityIds(work).map((id) => byIdentity.get(id)).find(Boolean);
      const previousRank = asNumber(previous?.visualGridRank, 0);
      const stableRank = previousRank || nextRank++;
      const stabilized = { ...work, visualGridRank: stableRank, sourceRank: stableRank };
      for (const id of workIdentityIds(stabilized)) byIdentity.set(id, stabilized);
      return stabilized;
    });
  }

  function clearSearchRenderedEvidence(works, pageType) {
    const values = Array.isArray(works) ? works : [];
    if (asText(pageType) !== "search") return values;
    return values.map((work) => {
      if (asText(work?.sourcePageType) !== "search") return work;
      const searchRank = asNumber(work?.searchSourceRank, 0);
      return {
        ...work,
        visualGridRank: 0,
        domSourceRank: 0,
        sourceRank: searchRank
      };
    });
  }

  function reliableWorks(works) {
    const values = Array.from(new Map((works || [])
      .filter((work) => work?.awemeId)
      .map((work) => [work.awemeId, work])).values());
    const searchWorks = values.filter((work) => asText(work.sourcePageType) === "search");
    const renderedSearchWorks = values.filter((work) => (
      asText(work.sourcePageType) === "search"
      && (asNumber(work.domSourceRank, 0) > 0
        || asNumber(work.visualGridRank, 0) > 0)
    ));
    // Search responses are only metadata candidates. Never expose their API
    // order while the page grid is still being calibrated: a later visual pass
    // would otherwise make the side panel jump from a wrong order to the right
    // one. Returning an empty staged list is deliberate and short-lived; the
    // visible-card bridge or DOM calibration commits the complete snapshot.
    if (searchWorks.length) return renderedSearchWorks;
    const renderedCreatorWorks = values.filter((work) => (
      asText(work.sourcePageType) === "creator"
      && (asNumber(work.domSourceRank, 0) > 0
        || asNumber(work.visualGridRank, 0) > 0)
    ));
    // A creator-page bridge payload may contain only the first visible card while
    // the DOM collector has already recognized the full grid. Treat bridge rows
    // as enrichment evidence and never let a singleton shrink that DOM list.
    if (renderedCreatorWorks.length) return renderedCreatorWorks;
    const renderedFeedWorks = values.filter((work) => (
      asText(work.sourcePageType) === "feed"
      && (asNumber(work.domSourceRank, 0) > 0
        || asNumber(work.visualGridRank, 0) > 0)
    ));
    if (renderedFeedWorks.length) return renderedFeedWorks;
    const visibleGridWorks = values.filter((work) => (
      asNumber(work.visualGridRank, 0) > 0
      && ["creator", "search", "feed"].includes(asText(work.sourcePageType))
    ));
    if (visibleGridWorks.length) return visibleGridWorks;
    const listPageDomWorks = values.filter((work) => (
      asNumber(work.domSourceRank, 0) > 0
      && ["creator", "search", "feed"].includes(asText(work.sourcePageType))
    ));
    if (listPageDomWorks.length) return listPageDomWorks;
    return values.some((work) => work.availability === "network")
      ? values.filter((work) => work.availability === "network")
      : values;
  }

  function filterSearchEnrichment(existingWorks, incomingWorks, pageType) {
    const incoming = Array.isArray(incomingWorks) ? incomingWorks : [];
    if (asText(pageType) !== "search") return incoming;
    const visibleIds = new Set((existingWorks || [])
      .filter((work) => asNumber(work?.domSourceRank, 0) > 0
        || asNumber(work?.searchSourceRank, 0) > 0
        || asNumber(work?.visualGridRank, 0) > 0)
      .flatMap((work) => workIdentityIds(work)));
    if (!visibleIds.size) return [];
    return incoming.filter((work) => workIdentityIds(work).some((id) => visibleIds.has(id)));
  }

  return {
    asNumber,
    asText,
    commerceDisplayName,
    compactCount,
    durationMsFromText,
    findWorkItems,
    findSearchResultWorkItems,
    filterSearchEnrichment,
    visualAssetKeys,
    matchSearchVisualWorks,
    searchVisualCommitDecision,
    mergeWork,
    normalizeCommerceObservation: CommerceModel?.normalizeObservation,
    normalizeCommerceAnchor,
    normalizeDomWork,
    normalizeWork,
    preferredVideoVariants,
    orderByPagePosition,
    stabilizeSearchVisualRanks,
    clearSearchRenderedEvidence,
    reliableWorks,
    selectCurrentRange,
    selectPinnedAndRecent,
    urlList,
    videoVariants,
    workIdentityIds,
    workPackageReadiness
  };
});
