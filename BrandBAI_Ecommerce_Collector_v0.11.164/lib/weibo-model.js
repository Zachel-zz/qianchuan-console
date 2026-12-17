(function initWeiboModel(globalScope) {
  "use strict";

  const PAGE_HOSTS = new Set(["weibo.com", "www.weibo.com", "s.weibo.com"]);
  const MEDIA_SUFFIXES = [".sinaimg.cn", ".sinajs.cn", ".weibocdn.com", ".weibo.com", ".sina.com.cn"];
  const POST_ID_PATTERN = /^[A-Za-z0-9]{5,32}$/;
  const UID_PATTERN = /^\d{5,24}$/;

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).replace(/\s+/g, " ").trim();
  }

  function unique(values) {
    return Array.from(new Set((values || []).map(asText).filter(Boolean)));
  }

  function safePageUrl(value) {
    try {
      const url = new URL(asText(value), "https://weibo.com/");
      if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443")) return null;
      if (!PAGE_HOSTS.has(url.hostname.toLowerCase())) return null;
      return url;
    } catch (_error) {
      return null;
    }
  }

  function postPartsFromUrl(value) {
    const url = safePageUrl(value);
    if (!url) return { uid: "", postId: "" };
    const parts = url.pathname.split("/").filter(Boolean);
    if (UID_PATTERN.test(parts[0] || "") && POST_ID_PATTERN.test(parts[1] || "")) {
      return { uid: parts[0], postId: parts[1] };
    }
    if (parts[0] === "u" && UID_PATTERN.test(parts[1] || "") && POST_ID_PATTERN.test(parts[2] || "")) {
      return { uid: parts[1], postId: parts[2] };
    }
    if (["detail", "status"].includes(parts[0]) && POST_ID_PATTERN.test(parts[1] || "")) {
      return { uid: "", postId: parts[1] };
    }
    for (const key of ["mid", "id", "mblogid"]) {
      const candidate = asText(url.searchParams.get(key));
      if (POST_ID_PATTERN.test(candidate)) return { uid: "", postId: candidate };
    }
    return { uid: "", postId: "" };
  }

  function postIdFromUrl(value) {
    return postPartsFromUrl(value).postId;
  }

  function profileIdFromUrl(value) {
    const url = safePageUrl(value);
    if (!url) return "";
    const parts = url.pathname.split("/").filter(Boolean);
    if (parts[0] === "u" && UID_PATTERN.test(parts[1] || "")) return parts[1];
    if (UID_PATTERN.test(parts[0] || "") && !parts[1]) return parts[0];
    const queryId = asText(url.searchParams.get("uid") || url.searchParams.get("id"));
    return UID_PATTERN.test(queryId) ? queryId : "";
  }

  function pageScope(value) {
    const url = safePageUrl(value);
    if (!url) return "unsupported";
    if (postIdFromUrl(url.href)) return "post";
    if (profileIdFromUrl(url.href)) return "profile";
    const hostname = url.hostname.toLowerCase();
    if (hostname === "s.weibo.com") return "search";
    const pathname = url.pathname.replace(/\/+$/, "") || "/";
    if (pathname === "/" || /^\/(?:hot|mygroups|at\/weibo|fav|tv)(?:\/|$)/i.test(pathname)) return "feed";
    return "other";
  }

  function searchKeywordFromUrl(value) {
    const url = safePageUrl(value);
    if (!url || url.hostname.toLowerCase() !== "s.weibo.com") return "";
    return asText(url.searchParams.get("q") || url.searchParams.get("keyword"));
  }

  function canonicalPostUrl(value, fallbackUid = "") {
    const parts = POST_ID_PATTERN.test(asText(value))
      ? { uid: asText(fallbackUid), postId: asText(value) }
      : postPartsFromUrl(value);
    const uid = UID_PATTERN.test(asText(fallbackUid || parts.uid)) ? asText(fallbackUid || parts.uid) : "";
    return parts.postId ? (uid ? `https://weibo.com/${uid}/${parts.postId}` : `https://weibo.com/detail/${parts.postId}`) : "";
  }

  function canonicalProfileUrl(value) {
    const uid = UID_PATTERN.test(asText(value)) ? asText(value) : profileIdFromUrl(value);
    return uid ? `https://weibo.com/u/${uid}` : "";
  }

  function safeNavigationUrl(value, expectedPostId = "") {
    const url = safePageUrl(value);
    if (!url) return "";
    const { uid, postId } = postPartsFromUrl(url.href);
    if (!postId || (expectedPostId && postId !== asText(expectedPostId))) return "";
    return canonicalPostUrl(postId, uid);
  }

  function safeMediaUrl(value) {
    try {
      const url = new URL(asText(value));
      const host = url.hostname.toLowerCase();
      if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443")) return "";
      if (!MEDIA_SUFFIXES.some((suffix) => host === suffix.slice(1) || host.endsWith(suffix))) return "";
      return url.href;
    } catch (_error) {
      return "";
    }
  }

  function mediaDownloadCandidates(value, kind = "image") {
    const safe = safeMediaUrl(value);
    if (!safe || kind !== "image") return safe ? [safe] : [];
    try {
      const url = new URL(safe);
      const host = url.hostname.toLowerCase();
      if (!host.endsWith(".sinaimg.cn") && host !== "sinaimg.cn") return [safe];
      const preferred = new URL(url.href);
      preferred.pathname = preferred.pathname.replace(
        /^\/(?:orj\d+|mw\d+|thumb\d+|small|bmiddle|square|thumbnail)\//i,
        "/large/"
      );
      return unique([safeMediaUrl(preferred.href), safe]);
    } catch (_error) {
      return [safe];
    }
  }

  function publicUrl(value) {
    try {
      const url = new URL(asText(value));
      if (url.protocol !== "https:") return "";
      url.username = "";
      url.password = "";
      url.search = "";
      url.hash = "";
      return url.href;
    } catch (_error) {
      return "";
    }
  }

  function safeFilename(value, fallback = "微博", maxLength = 56) {
    const cleaned = asText(value)
      .normalize("NFKC")
      .replace(/[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/gi, "")
      .replace(/[<>:"/\\|?*]/g, "_")
      .replace(/[ ._]+$/g, "");
    return (cleaned || fallback).slice(0, maxLength).replace(/[ ._]+$/g, "") || fallback;
  }

  function normalizeVisibleCount(value) {
    const text = asText(value);
    return /^(?:转发|评论|赞|点赞|观看)$/.test(text) ? "0" : text;
  }

  function hashText(value) {
    let hash = 2166136261;
    for (const char of asText(value)) {
      hash ^= char.codePointAt(0);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(16).padStart(8, "0");
  }

  function authorAlias(value) {
    return `wb_user_${hashText(`brandbai-weibo:${asText(value)}`)}`;
  }

  function normalizeAsset(raw, kind, index) {
    const url = safeMediaUrl(raw?.url || raw?.src || raw);
    if (!url) return null;
    return {
      assetId: `weibo:${kind}:${String(index + 1).padStart(3, "0")}:${hashText(publicUrl(url))}`,
      kind,
      order: index + 1,
      url,
      publicUrl: publicUrl(url),
      width: Number(raw?.width || 0),
      height: Number(raw?.height || 0)
    };
  }

  function normalizePost(raw, fallbackUrl = "") {
    const fallback = postPartsFromUrl(raw?.canonicalUrl || raw?.canonical_url || fallbackUrl);
    const postId = asText(raw?.postId || raw?.post_id || fallback.postId);
    if (!POST_ID_PATTERN.test(postId)) return null;
    const authorUid = asText(raw?.authorUid || raw?.author_uid || fallback.uid);
    const images = (raw?.images || []).map((row, index) => normalizeAsset(row, "image", index)).filter(Boolean);
    const videos = (raw?.videos || []).map((row, index) => normalizeAsset(row, "video", index)).filter(Boolean);
    const cover = normalizeAsset(raw?.cover, "cover", 0);
    const body = asText(raw?.body);
    const declaredType = asText(raw?.postType || raw?.post_type);
    const hasBlobVideo = Boolean(raw?.hasBlobVideo || raw?.has_blob_video);
    const expectsVideo = hasBlobVideo || Boolean(raw?.videos?.length) || /视频|^video$/i.test(declaredType);
    const expectsImages = !expectsVideo && (Boolean(raw?.images?.length) || /图文|图集|图片|^photo$|^image$/i.test(declaredType));
    const postType = expectsVideo ? "视频" : expectsImages ? "图文" : "文字";
    const declaredCompletion = asText(raw?.completionState || raw?.completion_state);
    const completionState = hasBlobVideo && !videos.length ? "partial_blob_video_unavailable"
      : /partial/.test(declaredCompletion) ? declaredCompletion
        : (expectsVideo && !videos.length) || (expectsImages && !images.length) ? "partial_media_unavailable" : "complete_visible_post";
    return {
      postId,
      authorUid: UID_PATTERN.test(authorUid) ? authorUid : "",
      authorName: asText(raw?.authorName || raw?.author_name),
      authorAvatarUrl: safeMediaUrl(raw?.authorAvatarUrl || raw?.author_avatar_url),
      authorProfileUrl: canonicalProfileUrl(authorUid),
      authorVerificationText: asText(raw?.authorVerificationText || raw?.author_verification_text),
      body,
      title: asText(raw?.title) || body.slice(0, 40) || `微博 ${postId}`,
      contentTextObserved: raw?.contentTextObserved !== false && Boolean(asText(raw?.title) || body),
      topics: unique(raw?.topics),
      mentions: unique(raw?.mentions),
      publishedAtText: asText(raw?.publishedAtText || raw?.published_at_text),
      regionText: asText(raw?.regionText || raw?.region_text),
      sourceText: asText(raw?.sourceText || raw?.source_text),
      visibilityText: asText(raw?.visibilityText || raw?.visibility_text),
      metrics: {
        views: normalizeVisibleCount(raw?.metrics?.views),
        reposts: normalizeVisibleCount(raw?.metrics?.reposts),
        comments: normalizeVisibleCount(raw?.metrics?.comments),
        likes: normalizeVisibleCount(raw?.metrics?.likes)
      },
      originalPostId: asText(raw?.originalPostId || raw?.original_post_id),
      originalAuthorUid: asText(raw?.originalAuthorUid || raw?.original_author_uid),
      images,
      videos,
      cover,
      hasBlobVideo,
      postType,
      canonicalUrl: canonicalPostUrl(postId, authorUid),
      collectedAt: asText(raw?.collectedAt || raw?.collected_at) || new Date().toISOString(),
      completionState
    };
  }

  function normalizeListRecord(raw, index = 0) {
    const fallback = postPartsFromUrl(raw?.navigationUrl || raw?.navigation_url || raw?.canonicalUrl || raw?.canonical_url || "");
    const postId = asText(raw?.postId || raw?.post_id || fallback.postId);
    if (!POST_ID_PATTERN.test(postId)) return null;
    const authorUid = asText(raw?.authorUid || raw?.author_uid || fallback.uid);
    return {
      postId,
      authorUid: UID_PATTERN.test(authorUid) ? authorUid : "",
      authorName: asText(raw?.authorName || raw?.author_name),
      rank: Number(raw?.rank || index + 1),
      isPinned: Boolean(raw?.isPinned || raw?.is_pinned),
      selectionReason: asText(raw?.selectionReason || raw?.selection_reason),
      bodyPreview: asText(raw?.bodyPreview || raw?.body_preview).slice(0, 500),
      publishedAtText: asText(raw?.publishedAtText || raw?.published_at_text),
      postType: asText(raw?.postType || raw?.post_type) || "微博",
      coverUrl: safeMediaUrl(raw?.coverUrl || raw?.cover_url),
      navigationUrl: safeNavigationUrl(raw?.navigationUrl || raw?.navigation_url, postId),
      canonicalUrl: canonicalPostUrl(postId, authorUid),
      capturedAt: asText(raw?.capturedAt || raw?.captured_at) || new Date().toISOString()
    };
  }

  function normalizeProfile(raw = {}) {
    const uid = asText(raw?.uid || raw?.profileId || raw?.profile_id);
    const avatarCandidates = unique([
      raw?.avatarUrl || raw?.avatar_url,
      ...(Array.isArray(raw?.avatarCandidates) ? raw.avatarCandidates : []),
      ...(Array.isArray(raw?.avatar_candidates) ? raw.avatar_candidates : [])
    ].map(safeMediaUrl).filter(Boolean)).slice(0, 8);
    return {
      uid: UID_PATTERN.test(uid) ? uid : "",
      displayName: asText(raw?.displayName || raw?.display_name),
      avatarUrl: avatarCandidates[0] || "",
      avatarCandidates,
      verificationText: asText(raw?.verificationText || raw?.verification_text),
      description: asText(raw?.description),
      followingText: normalizeVisibleCount(raw?.followingText || raw?.following_text),
      followersText: normalizeVisibleCount(raw?.followersText || raw?.followers_text),
      postsText: normalizeVisibleCount(raw?.postsText || raw?.posts_text),
      canonicalUrl: canonicalProfileUrl(uid)
    };
  }

  function normalizeComments(rawRows, postId, retainDisplayName = false) {
    let currentRoot = "";
    const normalized = (rawRows || []).map((raw, index) => {
      const level = Number(raw?.level || 1) > 1 ? 2 : 1;
      const content = asText(raw?.content || raw?.text);
      if (!content) return null;
      const authorKey = asText(raw?.authorPlatformId || raw?.author_platform_id || raw?.authorName || raw?.author_name || `${index}`);
      const platformId = asText(raw?.commentId || raw?.comment_id || raw?.platformCommentId || raw?.platform_comment_id);
      const commentId = platformId || `derived:comment:${hashText(`${postId}|${level}|${authorKey}|${content}`)}`;
      if (level === 1) currentRoot = commentId;
      const rootCommentId = asText(raw?.rootCommentId || raw?.root_comment_id || raw?.rootPlatformId || raw?.root_platform_id) || currentRoot || commentId;
      return {
        commentId,
        commentIdType: platformId ? "platform" : "derived",
        postId: asText(postId),
        level,
        parentCommentId: level === 2 ? (asText(raw?.parentCommentId || raw?.parent_comment_id || raw?.parentPlatformId || raw?.parent_platform_id) || rootCommentId) : "",
        rootCommentId,
        authorId: authorAlias(authorKey),
        authorDisplay: retainDisplayName ? asText(raw?.authorName || raw?.author_name) : "",
        content,
        timeText: asText(raw?.timeText || raw?.time_text),
        regionText: asText(raw?.regionText || raw?.region_text),
        likeCountText: normalizeVisibleCount(raw?.likeCountText || raw?.like_count_text),
        declaredReplyCount: level === 1 ? Math.max(0, Number(raw?.declaredReplyCount || raw?.declared_reply_count || 0)) : 0,
        savedReplyCount: 0,
        collectedAt: new Date().toISOString()
      };
    }).filter(Boolean);
    const savedByRoot = new Map();
    normalized.filter((row) => row.level === 2).forEach((row) => savedByRoot.set(row.rootCommentId, (savedByRoot.get(row.rootCommentId) || 0) + 1));
    normalized.filter((row) => row.level === 1).forEach((row) => { row.savedReplyCount = savedByRoot.get(row.commentId) || 0; });
    return normalized;
  }

  function selectPinnedAndRecent(records, recentN) {
    const deduped = Array.from(new Map((records || []).map((row, index) => normalizeListRecord(row, index)).filter(Boolean).map((row) => [row.postId, row])).values());
    const pinned = deduped.filter((row) => row.isPinned).map((row) => ({ ...row, selectionReason: "置顶" }));
    const normal = deduped.filter((row) => !row.isPinned);
    const requested = Math.max(0, Number(recentN || 0));
    const recent = normal.slice(0, requested).map((row) => ({ ...row, selectionReason: "最近" }));
    return {
      records: [...pinned, ...recent],
      pinnedCount: pinned.length,
      recentRequested: requested,
      recentSelected: recent.length,
      completeness: normal.length >= requested ? "complete_visible_pinned_plus_recent_n" : "partial_selection_shortfall"
    };
  }

  function selectVisibleRange(records, count, scope = "feed") {
    if (scope === "profile") return selectPinnedAndRecent(records, count);
    const deduped = Array.from(new Map((records || [])
      .map((row, index) => normalizeListRecord(row, index))
      .filter(Boolean)
      .map((row) => [row.postId, row])).values());
    const requested = Math.max(0, Number(count || 0));
    const selectionReason = scope === "search" ? "搜索结果" : "当前列表";
    const selected = deduped.slice(0, requested).map((row) => ({ ...row, selectionReason }));
    return {
      records: selected,
      requested,
      selected: selected.length,
      completeness: deduped.length >= requested ? "complete_visible_range" : "partial_selection_shortfall"
    };
  }

  function completionLabel(value) {
    const labels = {
      complete_visible_post: "当前微博详情已完整识别",
      partial_blob_video_unavailable: "微博信息已识别，动态视频暂未能保存",
      complete_visible_comments_exhausted: "当前可见一级评论已加载到底",
      partial_user_paused: "用户已暂停，当前结果可以导出",
      partial_limit_sample: "已按设定数量保存",
      partial_login_required: "继续加载需要微博登录或确认",
      partial_selector_drift: "当前页面仍有内容未确认完整",
      partial_media_unavailable: "微博信息已识别，部分素材尚未取得",
      partial_current_loaded: "已保存当前已加载评论，尚未确认全部",
      partial_page_changed: "页面已切换，仅保存原微博评论",
      complete_currently_loaded_profile_records: "当前主页已加载微博均已识别",
      complete_currently_loaded_feed_records: "当前首页已加载微博均已识别",
      complete_currently_loaded_search_records: "当前搜索页已加载微博均已识别",
      complete_visible_pinned_plus_recent_n: "全部可见置顶与所选最近微博已识别",
      complete_visible_range: "当前页面所选范围已识别",
      partial_selection_shortfall: "当前主页加载的微博少于所选数量"
    };
    return labels[asText(value)] || (value ? "当前结果已保存，完整范围见数据边界" : "当前结果已保存");
  }

  const api = {
    asText, unique, safePageUrl, postPartsFromUrl, postIdFromUrl, profileIdFromUrl, pageScope, searchKeywordFromUrl,
    canonicalPostUrl, canonicalProfileUrl, safeNavigationUrl, safeMediaUrl, mediaDownloadCandidates, publicUrl,
    safeFilename, normalizeVisibleCount, authorAlias, normalizePost, normalizeListRecord,
    normalizeProfile, normalizeComments, selectPinnedAndRecent, selectVisibleRange, completionLabel
  };
  globalScope.BrandbaiWeiboModel = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
