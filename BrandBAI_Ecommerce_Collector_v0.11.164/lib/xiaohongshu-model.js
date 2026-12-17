(function initXiaohongshuModel(globalScope) {
  "use strict";

  const PAGE_HOSTS = new Set(["www.xiaohongshu.com"]);
  const MEDIA_SUFFIXES = [".xhscdn.com"];
  const PROJECT_STORAGE_WARNING_BYTES = 6 * 1024 * 1024;
  const PROJECT_STORAGE_BLOCK_BYTES = 8 * 1024 * 1024;
  const SEARCH_FILTER_DIMENSIONS = Object.freeze([
    { key: "sortBy", label: "排序依据", shortLabel: "排序", defaultValue: "综合", options: ["综合", "最新", "最多点赞", "最多评论", "最多收藏"] },
    { key: "noteType", label: "笔记类型", shortLabel: "类型", defaultValue: "不限", options: ["不限", "视频", "图文"] },
    { key: "publishTime", label: "发布时间", shortLabel: "时间", defaultValue: "不限", options: ["不限", "一天内", "一周内", "半年内"] },
    { key: "searchScope", label: "搜索范围", shortLabel: "范围", defaultValue: "不限", options: ["不限", "已看过", "未看过", "已关注"] },
    { key: "locationDistance", label: "位置距离", shortLabel: "距离", defaultValue: "不限", options: ["不限", "同城", "附近"] }
  ]);

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).replace(/\s+/g, " ").trim();
  }

  function splitDateRegionText(value) {
    const text = asText(value);
    if (!text) return { publishedAtText: "", regionText: "" };
    const explicit = text.match(/^(.*?)\s*IP属地[:：]?\s*([^\s]+)\s*$/u);
    if (explicit) {
      return {
        publishedAtText: asText(explicit[1]),
        regionText: asText(explicit[2])
      };
    }
    const parts = text.split(" ").filter(Boolean);
    if (parts.length < 2) return { publishedAtText: text, regionText: "" };
    const regionText = parts.at(-1);
    const publishedAtText = parts.slice(0, -1).join(" ");
    const publishedLooksLikeDate = /(?:编辑于|刚刚|昨天|前天|\d+\s*(?:分钟|小时|天)前|\d{1,4}[-/.年]\d{1,2}|\d{1,2}:\d{2})/u.test(publishedAtText);
    const regionLooksLikeText = /[\p{L}]/u.test(regionText) && !/[\d:./-]/u.test(regionText);
    return publishedLooksLikeDate && regionLooksLikeText
      ? { publishedAtText, regionText }
      : { publishedAtText: text, regionText: "" };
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

  function unique(values) {
    return Array.from(new Set((values || []).map(asText).filter(Boolean)));
  }

  function normalizeSearchFilterDimensions(raw = {}) {
    const source = Array.isArray(raw)
      ? {}
      : (raw?.filterDimensions || raw?.filter_dimensions || raw || {});
    const legacy = unique(Array.isArray(raw) ? raw : raw?.filters);
    const values = {};
    for (const dimension of SEARCH_FILTER_DIMENSIONS) {
      const aliases = {
        sortBy: ["sort", "sort_by"],
        noteType: ["note_type", "type"],
        publishTime: ["publish_time", "time"],
        searchScope: ["search_scope", "scope"],
        locationDistance: ["location_distance", "location"]
      }[dimension.key] || [];
      let value = asText(source?.[dimension.key]);
      if (!value) value = aliases.map((key) => asText(source?.[key])).find(Boolean) || "";
      if (!value) {
        const qualified = legacy.find((item) => {
          const [label] = item.split(/[：:]/, 1);
          return label === dimension.label || label === dimension.shortLabel;
        });
        value = asText(qualified?.replace(/^[^：:]+[：:]/, ""));
      }
      if (!value) {
        value = legacy.find((item) => item !== "不限" && dimension.options.includes(item)) || "";
      }
      values[dimension.key] = dimension.options.includes(value) ? value : dimension.defaultValue;
    }
    return values;
  }

  function searchFilterTags(raw = {}) {
    const values = normalizeSearchFilterDimensions(raw);
    return SEARCH_FILTER_DIMENSIONS.map((dimension) => `${dimension.label}：${values[dimension.key]}`);
  }

  function searchFilterSummary(raw = {}) {
    const values = normalizeSearchFilterDimensions(raw);
    return SEARCH_FILTER_DIMENSIONS.map((dimension) => `${dimension.shortLabel}：${values[dimension.key]}`).join(" · ");
  }

  function noteIdFromUrl(value) {
    try {
      const url = new URL(asText(value), "https://www.xiaohongshu.com/");
      if (!PAGE_HOSTS.has(url.hostname.toLowerCase())) return "";
      if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443")) return "";
      const parts = url.pathname.split("/").filter(Boolean);
      for (const marker of ["explore", "search_result"]) {
        const index = parts.indexOf(marker);
        if (index >= 0 && parts[index + 1]) return parts[index + 1];
      }
      const discovery = parts.indexOf("discovery");
      if (discovery >= 0 && parts[discovery + 1] === "item" && parts[discovery + 2]) return parts[discovery + 2];
      const profile = parts.indexOf("profile");
      if (profile >= 0 && parts[profile + 2]) return parts[profile + 2];
      return asText(url.searchParams.get("note_id") || url.searchParams.get("id"));
    } catch {
      return "";
    }
  }

  function profileIdFromUrl(value) {
    try {
      const url = new URL(asText(value), "https://www.xiaohongshu.com/");
      if (!PAGE_HOSTS.has(url.hostname.toLowerCase())) return "";
      const match = url.pathname.match(/\/user\/profile\/([^/?#]+)/);
      return asText(match?.[1]);
    } catch {
      return "";
    }
  }

  function canonicalNoteUrl(value) {
    const id = /^[a-zA-Z0-9_-]+$/.test(asText(value)) ? asText(value) : noteIdFromUrl(value);
    return id ? `https://www.xiaohongshu.com/explore/${id}` : "";
  }

  function safeNavigationUrl(value, expectedNoteId = "") {
    try {
      const url = new URL(asText(value), "https://www.xiaohongshu.com/");
      if (!PAGE_HOSTS.has(url.hostname.toLowerCase())) return "";
      const noteId = noteIdFromUrl(url.href);
      if (!noteId || (expectedNoteId && noteId !== asText(expectedNoteId))) return "";
      if (!/^\/(?:explore|search_result)\//i.test(url.pathname) && !/^\/discovery\/item\//i.test(url.pathname)) return "";
      url.hash = "";
      return url.href;
    } catch {
      return "";
    }
  }

  function canonicalProfileUrl(value) {
    const id = /^[a-zA-Z0-9_-]+$/.test(asText(value)) ? asText(value) : profileIdFromUrl(value);
    return id ? `https://www.xiaohongshu.com/user/profile/${id}` : "";
  }

  function safeMediaUrl(value) {
    try {
      const url = new URL(asText(value));
      const host = url.hostname.toLowerCase();
      if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443")) return "";
      if (host !== "www.xiaohongshu.com" && !MEDIA_SUFFIXES.some((suffix) => host === suffix.slice(1) || host.endsWith(suffix))) return "";
      return url.href;
    } catch {
      return "";
    }
  }

  function safeFilename(value, fallback = "小红书笔记", maxLength = 56) {
    const cleaned = decodeTextComponent(value).replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").replace(/[ ._]+$/g, "");
    return (cleaned || fallback).slice(0, maxLength).replace(/[ ._]+$/g, "") || fallback;
  }

  function normalizeVisibleCount(value) {
    const text = asText(value);
    return /^(?:赞|点赞|收藏|评论|分享)$/.test(text) ? "0" : text;
  }

  function completionLabel(value) {
    const code = asText(value);
    const labels = {
      complete_visible_note: "当前笔记已完整识别",
      partial_blob_video_unavailable: "笔记信息已识别，动态视频暂未能保存",
      partial_media_unavailable: "笔记信息已识别，部分素材尚未取得",
      partial_current_loaded: "已保存当前已加载评论，手动加载后可继续读取",
      partial_progress_save_failed: "本次进度未能保存，可重新读取",
      partial_page_changed: "页面已切换，仅保留原笔记评论",
      complete_visible_panel_exhausted: "当前可见一级评论已加载到底",
      partial_user_paused: "用户已暂停，可继续下载",
      partial_limit_sample: "已按设定数量保存",
      partial_storage_limit: "已保存当前结果，本地任务空间已达安全上限",
      partial_selector_drift: "当前页面仍有内容未确认完整",
      complete_currently_loaded_profile_records: "当前主页已加载笔记均已识别",
      complete_currently_loaded_search_records: "当前搜索页已加载笔记均已识别",
      complete_currently_loaded_records: "当前页面已加载笔记均已识别",
      complete_visible_pinned_plus_recent_n: "全部可见置顶与所选最近笔记已识别",
      partial_selection_shortfall: "当前页面加载的笔记少于所选数量"
    };
    return labels[code] || (code ? "当前结果已保存，完整范围见数据边界" : "当前结果已保存");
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
    return `用户_${hashText(`brandbai-xhs:${asText(value)}`)}`;
  }

  function normalizeAsset(raw, kind, index) {
    const candidateInputs = kind === "video"
      ? [raw?.url || raw?.src || (typeof raw === "string" ? raw : ""), ...(raw?.candidates || raw?.candidateUrls || [])]
      : [raw?.url || raw?.src || raw];
    const candidates = unique(candidateInputs.map(safeMediaUrl));
    const url = candidates[0];
    if (!url) return null;
    return {
      assetId: `xhs:${kind}:${String(index + 1).padStart(3, "0")}:${hashText(url)}`,
      kind,
      order: index + 1,
      url,
      candidates,
      width: Number(raw?.width || 0),
      height: Number(raw?.height || 0)
    };
  }

  function normalizeNote(raw, fallbackUrl = "") {
    const noteId = asText(raw?.noteId || raw?.note_id || noteIdFromUrl(raw?.url || fallbackUrl));
    if (!noteId) return null;
    const images = (raw?.images || []).map((row, index) => normalizeAsset(row, "image", index)).filter(Boolean);
    const videos = (raw?.videos || []).map((row, index) => normalizeAsset(row, "video", index)).filter(Boolean);
    const body = asText(raw?.body || raw?.desc);
    const authorPlatformId = asText(raw?.authorPlatformId || raw?.author_platform_id);
    const declaredType = asText(raw?.noteType || raw?.note_type);
    const hasBlobVideo = Boolean(raw?.hasBlobVideo || raw?.has_blob_video);
    const expectsVideo = hasBlobVideo || Boolean(raw?.videos?.length) || /视频|动态照片|^video$/i.test(declaredType);
    const expectsImages = !expectsVideo && (Boolean(raw?.images?.length) || /图文|图集|图片|^photo$|^image$/i.test(declaredType));
    const noteType = expectsVideo ? (images.length ? "动态照片/视频" : "视频") : expectsImages ? "图文" : "文字";
    const declaredCompletion = asText(raw?.completionState || raw?.completion_state);
    const completionState = hasBlobVideo && !videos.length ? "partial_blob_video_unavailable"
      : /partial/.test(declaredCompletion) ? declaredCompletion
        : (expectsVideo && !videos.length) || (expectsImages && !images.length) ? "partial_media_unavailable" : "complete_visible_note";
    return {
      noteId,
      title: asText(raw?.title) || body.slice(0, 36) || `小红书笔记 ${noteId}`,
      body,
      contentTextObserved: raw?.contentTextObserved !== false && Boolean(asText(raw?.title) || body),
      authorName: asText(raw?.authorName || raw?.author_name),
      authorPlatformId,
      authorProfileUrl: canonicalProfileUrl(raw?.authorProfileUrl || raw?.author_profile_url || authorPlatformId),
      publishedAtText: asText(raw?.publishedAtText || raw?.published_at_text),
      regionText: asText(raw?.regionText || raw?.region_text),
      topics: unique(raw?.topics),
      mentions: unique(raw?.mentions),
      metrics: {
        likes: asText(raw?.metrics?.likes),
        collects: asText(raw?.metrics?.collects),
        comments: asText(raw?.metrics?.comments),
        shares: asText(raw?.metrics?.shares)
      },
      images,
      videos,
      previewUrl: safeMediaUrl(raw?.previewUrl || raw?.preview_url || raw?.coverUrl || raw?.cover_url),
      hasBlobVideo,
      noteType,
      canonicalUrl: canonicalNoteUrl(noteId),
      collectedAt: asText(raw?.collectedAt) || new Date().toISOString(),
      completionState
    };
  }

  function normalizeListRecord(raw, index = 0) {
    const noteId = asText(raw?.noteId || raw?.note_id || noteIdFromUrl(raw?.url || raw?.navigation_url));
    if (!noteId) return null;
    return {
      noteId,
      rank: Number(raw?.rank || index + 1),
      isPinned: Boolean(raw?.isPinned || raw?.is_pinned),
      title: asText(raw?.title) || `笔记 ${noteId}`,
      authorName: asText(raw?.authorName || raw?.author_name || raw?.author),
      authorProfileId: asText(raw?.authorProfileId || raw?.author_profile_id),
      authorProfileUrl: canonicalProfileUrl(raw?.authorProfileId || raw?.author_profile_id || raw?.authorProfileUrl || raw?.author_profile_url),
      publishedAtText: asText(raw?.publishedAtText || raw?.published_at_text),
      likeCountText: normalizeVisibleCount(raw?.likeCountText || raw?.like_count_text),
      noteType: asText(raw?.noteType || raw?.note_type) || "笔记",
      coverUrl: safeMediaUrl(raw?.coverUrl || raw?.cover_url),
      navigationUrl: safeNavigationUrl(raw?.navigationUrl || raw?.navigation_url, noteId),
      canonicalUrl: canonicalNoteUrl(noteId),
      selectionReason: asText(raw?.selectionReason || raw?.selection_reason),
      capturedAt: asText(raw?.capturedAt || raw?.captured_at)
    };
  }

  function projectId() {
    return `xhs-project-${Date.now()}-${hashText(`${Date.now()}|${Math.random()}`)}`;
  }

  function serializedUtf8Bytes(value) {
    const text = JSON.stringify(value ?? {});
    if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(text).length;
    return unescape(encodeURIComponent(text)).length;
  }

  function businessProjectStorageUsage(value) {
    const bytes = serializedUtf8Bytes(value);
    return {
      bytes,
      mebibytes: Math.round((bytes / 1024 / 1024) * 100) / 100,
      warning: bytes >= PROJECT_STORAGE_WARNING_BYTES,
      blocked: bytes >= PROJECT_STORAGE_BLOCK_BYTES,
      warningBytes: PROJECT_STORAGE_WARNING_BYTES,
      blockBytes: PROJECT_STORAGE_BLOCK_BYTES
    };
  }

  function normalizeProjectSource(raw) {
    const scope = asText(raw?.scope) || "search";
    const filterDimensions = scope === "profile" ? {} : normalizeSearchFilterDimensions(raw);
    return {
      snapshotId: asText(raw?.snapshotId || raw?.snapshot_id),
      scope,
      keyword: asText(raw?.keyword),
      sourceLabel: asText(raw?.sourceLabel || raw?.source_label),
      pageTitle: asText(raw?.pageTitle || raw?.page_title),
      profileId: asText(raw?.profileId || raw?.profile_id),
      profileName: asText(raw?.profileName || raw?.profile_name),
      tab: asText(raw?.tab),
      filterDimensions,
      filters: scope === "profile" ? [] : searchFilterTags(filterDimensions),
      rank: Number(raw?.rank || 0),
      pageUrl: asText(raw?.pageUrl || raw?.page_url),
      capturedAt: asText(raw?.capturedAt || raw?.captured_at)
    };
  }

  function projectSourceLabel(value = {}) {
    const scope = asText(value?.scope) || "search";
    if (scope === "profile") {
      const profileName = asText(value?.profileName || value?.profile_name || value?.pageTitle || value?.page_title);
      return `达人主页：${profileName || "名称未识别"}`;
    }
    const keyword = asText(value?.keyword);
    return `关键词：${keyword || "未识别"}`;
  }

  function automaticProjectName(snapshots = []) {
    const normalized = (snapshots || []).map((row) => ({
      ...row,
      scope: asText(row?.scope) || "search",
      keyword: asText(row?.keyword),
      profileId: asText(row?.profileId || row?.profile_id),
      profileName: asText(row?.profileName || row?.profile_name)
    }));
    const keywords = unique(normalized.filter((row) => row.scope !== "profile").map((row) => row.keyword));
    const profiles = new Map();
    for (const row of normalized.filter((item) => item.scope === "profile")) {
      const key = row.profileId || row.profileName;
      if (key) profiles.set(key, row.profileName || row.profileId);
    }
    const profileCount = profiles.size;
    if (!keywords.length && profileCount === 1) return `${Array.from(profiles.values())[0]}达人研究`;
    if (!keywords.length && profileCount > 1) return `${profileCount}位达人研究`;
    const keywordPart = keywords.length === 1 ? keywords[0] : `${keywords[0]}等${keywords.length}个关键词`;
    return profileCount ? `${keywordPart}＋${profileCount}位达人` : keywordPart;
  }

  function normalizeBusinessProject(raw = {}) {
    const now = new Date().toISOString();
    const notes = (raw?.notes || []).map((row, index) => {
      const normalized = normalizeListRecord(row, index);
      if (!normalized) return null;
      const sources = (row?.sources || []).map(normalizeProjectSource).filter((source) => source.snapshotId || source.pageUrl || source.keyword);
      return {
        ...normalized,
        sourceKeywords: unique([...(row?.sourceKeywords || []), ...sources.map((source) => source.keyword)]),
        sourceTabs: unique([...(row?.sourceTabs || []), ...sources.map((source) => source.tab)]),
        sourceFilterTags: unique([...(row?.sourceFilterTags || row?.source_filter_tags || []), ...sources.flatMap((source) => source.filters)]),
        sources,
        firstCapturedAt: asText(row?.firstCapturedAt || row?.first_captured_at || normalized.capturedAt || sources[0]?.capturedAt),
        lastCapturedAt: asText(row?.lastCapturedAt || row?.last_captured_at || normalized.capturedAt || sources.at(-1)?.capturedAt)
      };
    }).filter(Boolean);
    const creators = (raw?.creators || []).map((row) => ({
      creatorKey: asText(row?.creatorKey || row?.creator_key),
      authorName: asText(row?.authorName || row?.author_name),
      authorProfileId: asText(row?.authorProfileId || row?.author_profile_id),
      authorProfileUrl: canonicalProfileUrl(row?.authorProfileId || row?.author_profile_id || row?.authorProfileUrl || row?.author_profile_url),
      sourceKeywords: unique(row?.sourceKeywords),
      noteIds: unique(row?.noteIds),
      firstCapturedAt: asText(row?.firstCapturedAt || row?.first_captured_at),
      lastCapturedAt: asText(row?.lastCapturedAt || row?.last_captured_at)
    })).filter((row) => row.creatorKey || row.authorName || row.authorProfileId);
    const snapshots = (raw?.snapshots || []).map((row) => {
      const scope = asText(row?.scope) || "search";
      const filterDimensions = scope === "profile" ? {} : normalizeSearchFilterDimensions(row);
      const normalized = {
        snapshotId: asText(row?.snapshotId || row?.snapshot_id),
        scope,
        keyword: asText(row?.keyword),
        tab: asText(row?.tab),
        filterDimensions,
        filters: scope === "profile" ? [] : searchFilterTags(filterDimensions),
        pageTitle: asText(row?.pageTitle || row?.page_title),
        pageUrl: asText(row?.pageUrl || row?.page_url),
        profileId: asText(row?.profileId || row?.profile_id),
        profileName: asText(row?.profileName || row?.profile_name),
        sourceLabel: asText(row?.sourceLabel || row?.source_label),
        capturedAt: asText(row?.capturedAt || row?.captured_at),
        loadedCount: Number(row?.loadedCount || row?.loaded_count || 0),
        selectedCount: Number(row?.selectedCount || row?.selected_count || 0)
      };
      normalized.sourceLabel ||= projectSourceLabel(normalized);
      return normalized;
    }).filter((row) => row.snapshotId || row.pageUrl || row.keyword || row.profileId);
    const rawName = asText(raw?.name);
    const generatedName = automaticProjectName(snapshots);
    const legacyDefaultName = !rawName || ["小红书经营项目", "跨关键词采集", "跨关键词研究"].includes(rawName);
    const nameCustomized = Boolean(raw?.nameCustomized ?? raw?.name_customized ?? (!legacyDefaultName && rawName !== generatedName));
    return {
      version: 2,
      projectId: asText(raw?.projectId || raw?.project_id) || projectId(),
      name: nameCustomized ? rawName : generatedName || "多关键词研究",
      nameCustomized,
      createdAt: asText(raw?.createdAt || raw?.created_at) || now,
      updatedAt: asText(raw?.updatedAt || raw?.updated_at) || now,
      snapshots,
      notes,
      creators
    };
  }

  function mergeBusinessProject(rawProject, intake = {}) {
    const project = normalizeBusinessProject(rawProject || {});
    const capturedAt = asText(intake.capturedAt) || new Date().toISOString();
    const scope = asText(intake.scope || intake.page?.pageType) || "search";
    const keyword = asText(intake.search?.keyword);
    const tab = asText(intake.search?.tab);
    const filterDimensions = scope === "profile" ? {} : normalizeSearchFilterDimensions(intake.search || {});
    const filters = scope === "profile" ? [] : searchFilterTags(filterDimensions);
    const pageUrl = asText(intake.page?.url);
    const profileId = asText(intake.profile?.profileId);
    const profileName = asText(intake.profile?.displayName);
    const pageTitle = asText(intake.page?.title);
    const snapshotId = `snapshot:${hashText(`${scope}|${keyword}|${tab}|${pageUrl}|${capturedAt}`)}`;
    const incoming = (intake.records || []).map((row, index) => normalizeListRecord(row, index)).filter(Boolean);
    const snapshot = {
      snapshotId, scope, keyword, tab, filterDimensions, filters,
      pageTitle, pageUrl, profileId, profileName, capturedAt,
      loadedCount: Number(intake.loadedCount || intake.records?.length || 0), selectedCount: incoming.length
    };
    snapshot.sourceLabel = projectSourceLabel(snapshot);
    project.snapshots.push(snapshot);
    const noteMap = new Map(project.notes.map((row) => [row.noteId, row]));
    for (const row of incoming) {
      const profileId = row.authorProfileId || (scope === "profile" ? asText(intake.profile?.profileId) : "");
      const profileUrl = canonicalProfileUrl(profileId || row.authorProfileUrl);
      const source = { snapshotId, scope, keyword, tab, filterDimensions, filters, rank: row.rank, pageUrl, pageTitle, profileId, profileName, sourceLabel: snapshot.sourceLabel, capturedAt };
      const previous = noteMap.get(row.noteId);
      const merged = {
        ...(previous || {}), ...row,
        title: row.title !== `笔记 ${row.noteId}` ? row.title : (previous?.title || row.title),
        authorName: row.authorName || previous?.authorName || asText(intake.profile?.displayName),
        authorProfileId: profileId || previous?.authorProfileId || "",
        authorProfileUrl: profileUrl || previous?.authorProfileUrl || "",
        publishedAtText: row.publishedAtText || previous?.publishedAtText || "",
        likeCountText: row.likeCountText || previous?.likeCountText || "",
        noteType: row.noteType !== "笔记" ? row.noteType : (previous?.noteType || row.noteType),
        coverUrl: row.coverUrl || previous?.coverUrl || "",
        navigationUrl: row.navigationUrl || previous?.navigationUrl || "",
        sourceKeywords: unique([...(previous?.sourceKeywords || []), keyword]),
        sourceTabs: unique([...(previous?.sourceTabs || []), tab]),
        sourceFilterTags: unique([...(previous?.sourceFilterTags || []), ...filters]),
        sources: [...(previous?.sources || []), source],
        firstCapturedAt: previous?.firstCapturedAt || capturedAt,
        lastCapturedAt: capturedAt,
        capturedAt
      };
      noteMap.set(row.noteId, merged);
    }
    project.notes = Array.from(noteMap.values());
    const creatorMap = new Map(project.creators.map((row) => [row.creatorKey, row]));
    for (const note of incoming.map((row) => noteMap.get(row.noteId)).filter(Boolean)) {
      if (!note.authorName && !note.authorProfileId) continue;
      const creatorKey = note.authorProfileId ? `profile:${note.authorProfileId}` : `name:${hashText(note.authorName)}`;
      const previous = creatorMap.get(creatorKey);
      creatorMap.set(creatorKey, {
        creatorKey,
        authorName: note.authorName || previous?.authorName || "",
        authorProfileId: note.authorProfileId || previous?.authorProfileId || "",
        authorProfileUrl: note.authorProfileUrl || previous?.authorProfileUrl || "",
        sourceKeywords: unique([...(previous?.sourceKeywords || []), ...note.sourceKeywords]),
        noteIds: unique([...(previous?.noteIds || []), note.noteId]),
        firstCapturedAt: previous?.firstCapturedAt || capturedAt,
        lastCapturedAt: capturedAt
      });
    }
    project.creators = Array.from(creatorMap.values());
    if (!project.nameCustomized) project.name = automaticProjectName(project.snapshots) || "多关键词研究";
    project.updatedAt = capturedAt;
    return project;
  }

  function customizeBusinessProjectName(rawProject, value) {
    const project = normalizeBusinessProject(rawProject || {});
    const name = asText(value);
    project.nameCustomized = Boolean(name);
    project.name = name || automaticProjectName(project.snapshots) || "多关键词研究";
    project.updatedAt = new Date().toISOString();
    return project;
  }

  function selectPinnedAndRecent(records, recentN) {
    const deduped = Array.from(new Map((records || []).map((row, index) => normalizeListRecord(row, index)).filter(Boolean).map((row) => [row.noteId, row])).values());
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

  function normalizeComments(rawRows, noteId, retainDisplayName = false) {
    let currentRoot = "";
    return (rawRows || []).map((raw, index) => {
      const level = Number(raw?.level || 1) > 1 ? 2 : 1;
      const content = asText(raw?.content || raw?.text);
      if (!content) return null;
      const normalizedAuthor = asText(raw?.author);
      const authorKey = asText(raw?.authorPlatformId || raw?.author_platform_id || raw?.authorName || raw?.author_name || normalizedAuthor || `${index}`);
      const commentId = asText(raw?.commentId || raw?.comment_id) || `derived:comment:${hashText(`${noteId}|${level}|${authorKey}|${content}`)}`;
      if (level === 1) currentRoot = commentId;
      return {
        commentId,
        noteId,
        level,
        parentCommentId: level === 2 ? currentRoot : "",
        rootCommentId: currentRoot || commentId,
        author: retainDisplayName
          ? asText(raw?.authorName || raw?.author_name || normalizedAuthor)
          : /^用户_[0-9a-f]{8}$/i.test(normalizedAuthor) ? normalizedAuthor : authorAlias(authorKey),
        content,
        timeText: asText(raw?.timeText || raw?.time_text),
        regionText: asText(raw?.regionText || raw?.region_text),
        likeCountText: normalizeVisibleCount(raw?.likeCountText || raw?.like_count_text),
        declaredReplyCount: Number(raw?.declaredReplyCount || raw?.declared_reply_count || 0),
        savedReplyCount: Number(raw?.savedReplyCount || raw?.saved_reply_count || 0),
        collectedAt: new Date().toISOString()
      };
    }).filter(Boolean);
  }

  const api = {
    asText, unique, noteIdFromUrl, profileIdFromUrl, canonicalNoteUrl, canonicalProfileUrl, safeNavigationUrl,
    safeMediaUrl, safeFilename, decodeTextComponent, splitDateRegionText, normalizeVisibleCount, completionLabel, authorAlias, normalizeNote, normalizeListRecord,
    selectPinnedAndRecent, normalizeComments, normalizeBusinessProject, mergeBusinessProject, customizeBusinessProjectName,
    automaticProjectName, projectSourceLabel, businessProjectStorageUsage,
    normalizeSearchFilterDimensions, searchFilterTags, searchFilterSummary, SEARCH_FILTER_DIMENSIONS,
    PROJECT_STORAGE_WARNING_BYTES, PROJECT_STORAGE_BLOCK_BYTES
  };
  globalScope.XiaohongshuModel = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
