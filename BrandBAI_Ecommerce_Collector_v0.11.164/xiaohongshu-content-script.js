(() => {
  "use strict";

  const Model = globalThis.XiaohongshuModel;
  const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
  const LAUNCHER_POSITION_KEY = "brandbai_xhs_launcher_position_v1";
  let commentRun = null;
  let lastUrl = location.href;
  let cardActionRefreshTimer = null;
  let cardActionHideTimer = null;
  const cardActionBusy = new Set();
  let disclosureAccepted = false;
  let searchFilterContextKey = "";
  let searchFilterMemory = Model.normalizeSearchFilterDimensions({});
  let searchFilterEvidence = "default_comprehensive";

  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function resetSearchFilterMemory() {
    searchFilterContextKey = "";
    searchFilterMemory = Model.normalizeSearchFilterDimensions({});
    searchFilterEvidence = "default_comprehensive";
  }

  function captureSearchFilterDimensions() {
    const keyword = currentPage().keyword;
    const contextKey = `${location.pathname}|${keyword}`;
    if (contextKey !== searchFilterContextKey) {
      searchFilterContextKey = contextKey;
      searchFilterMemory = Model.normalizeSearchFilterDimensions({});
      searchFilterEvidence = "default_comprehensive";
    }
    const dimensionByLabel = new Map(Model.SEARCH_FILTER_DIMENSIONS.map((row) => [row.label, row]));
    let panelIdentified = false;
    for (const group of document.querySelectorAll(".filters")) {
      const label = clean(group.querySelector(":scope > span")?.textContent);
      const dimension = dimensionByLabel.get(label);
      if (!dimension) continue;
      const active = clean(group.querySelector(":scope > .tag-container > .tags.active:not([aria-hidden='true'])")?.textContent);
      if (!dimension.options.includes(active)) continue;
      searchFilterMemory[dimension.key] = active;
      panelIdentified = true;
    }
    if (panelIdentified) searchFilterEvidence = "filter_panel_identified";
    return {
      filterDimensions: Model.normalizeSearchFilterDimensions({ filterDimensions: searchFilterMemory }),
      filterState: searchFilterEvidence
    };
  }

  function rememberSearchFilterClick(target) {
    const tag = target?.closest?.(".filters .tags");
    const group = tag?.closest?.(".filters");
    if (!tag || !group) return false;
    const label = clean(group.querySelector(":scope > span")?.textContent);
    const dimension = Model.SEARCH_FILTER_DIMENSIONS.find((row) => row.label === label);
    const value = clean(tag.textContent);
    if (!dimension?.options.includes(value)) return false;
    captureSearchFilterDimensions();
    searchFilterMemory[dimension.key] = value;
    searchFilterEvidence = "filter_click_remembered";
    return true;
  }

  function notifySearchFilterChanged(refreshFromPage = true) {
    if (pageScope() !== "search") return;
    const filterCapture = refreshFromPage
      ? captureSearchFilterDimensions()
      : {
          filterDimensions: Model.normalizeSearchFilterDimensions({ filterDimensions: searchFilterMemory }),
          filterState: searchFilterEvidence
        };
    chrome.runtime.sendMessage({
      type: "XHS_SEARCH_FILTER_CHANGED",
      search: {
        keyword: currentPage().keyword,
        tab: clean(document.querySelector(".channel-content.active, .channel.active")?.textContent) || "笔记",
        filterDimensions: filterCapture.filterDimensions,
        filters: Model.searchFilterTags(filterCapture.filterDimensions),
        filterState: filterCapture.filterState
      }
    }).catch(() => {});
  }

  async function refreshDisclosurePolicy() {
    const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
    const accepted = RuntimePolicy.isCurrentConsent(stored);
    const changed = accepted !== disclosureAccepted;
    disclosureAccepted = accepted;
    if (!accepted && changed) {
      if (commentRun) commentRun.stopped = true;
      document.querySelectorAll(".brandbai-xhs-card-action").forEach((node) => node.remove());
    }
    return accepted;
  }

  async function requireCurrentDisclosureConsent() {
    if (await refreshDisclosurePolicy()) return true;
    await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" }).catch(() => {});
    return false;
  }

  function pageScope() {
    const path = location.pathname;
    if (/\/user\/profile\/[^/?#]+/i.test(path)) return "profile";
    if (/\/(?:explore|search_result)\/[^/?#]+/i.test(path) || /\/discovery\/item\/[^/?#]+/i.test(path)) return "note";
    if (/^\/search_result\/?$/i.test(path)) return "search";
    if (document.querySelector(".note-container")) return "note";
    if (document.querySelector("section.note-item")) return "search";
    return "other";
  }

  function currentPage() {
    const scope = pageScope();
    const rawKeyword = scope === "search"
      ? document.querySelector('input[placeholder*="搜索"]')?.value || new URL(location.href).searchParams.get("keyword")
      : "";
    return {
      platform: "xiaohongshu",
      pageType: scope,
      contextType: scope,
      noteId: scope === "note" ? Model.noteIdFromUrl(location.href) : "",
      profileId: scope === "profile" ? Model.profileIdFromUrl(location.href) : "",
      keyword: scope === "search" ? Model.decodeTextComponent(rawKeyword) : "",
      title: clean(document.title).replace(/\s*[-_—]\s*小红书.*$/i, ""),
      url: location.href
    };
  }

  function collectNote() {
    const root = document.querySelector(".note-container");
    if (!root) return null;
    const content = root.querySelector(".note-content") || root;
    const authorRoot = root.querySelector(".author-container") || root.querySelector(".author") || root;
    const authorLink = authorRoot.querySelector('a[href*="/user/profile/"]');
    const authorMatch = (authorLink?.getAttribute("href") || "").match(/\/user\/profile\/([^/?#]+)/);
    const body = clean(content.querySelector(".desc")?.innerText || content.querySelector(".desc")?.textContent);
    const dateText = clean(content.querySelector(".date")?.innerText || content.querySelector(".date")?.textContent);
    const dateLocation = Model.splitDateRegionText(dateText);
    const topics = [...body.matchAll(/#([^#\s]+)/g)].map((match) => `#${match[1]}`);
    const mentions = [...body.matchAll(/@([^@#\s]+)/g)].map((match) => `@${match[1]}`);
    const mediaRoot = root.querySelector(".media-container") || root;
    const images = [];
    const imageSeen = new Set();
    for (const image of mediaRoot.querySelectorAll("img")) {
      const source = image.currentSrc || image.src || "";
      const safe = Model.safeMediaUrl(source);
      if (!safe || /avatar|picasso-static/i.test(source)) continue;
      const key = safe.split("?")[0];
      if (imageSeen.has(key)) continue;
      imageSeen.add(key);
      images.push({ url: safe, width: image.naturalWidth || image.clientWidth || 0, height: image.naturalHeight || image.clientHeight || 0 });
    }
    const videos = [];
    const videoSeen = new Set();
    let hasBlobVideo = false;
    const previewCandidates = [];
    const addPreviewCandidate = (value) => {
      const source = String(value || "").trim().replace(/^\/\//, "https://").replace(/^http:\/\//i, "https://");
      const safe = Model.safeMediaUrl(source);
      if (safe && !/avatar|picasso-static/i.test(source)) previewCandidates.push(safe);
    };
    for (const video of mediaRoot.querySelectorAll("video,video source")) {
      const source = video.currentSrc || video.src || video.getAttribute("src") || "";
      if (source.startsWith("blob:")) hasBlobVideo = true;
      const poster = video.poster || video.parentElement?.querySelector?.("video")?.poster || "";
      addPreviewCandidate(poster);
      const safe = Model.safeMediaUrl(source);
      if (!safe) continue;
      const key = safe.split("?")[0];
      if (videoSeen.has(key)) continue;
      videoSeen.add(key);
      videos.push({
        url: safe,
        candidates: [safe],
        width: video.videoWidth || video.clientWidth || 0,
        height: video.videoHeight || video.clientHeight || 0
      });
    }
    for (const node of mediaRoot.querySelectorAll('xg-poster, .xgplayer-poster, [class*="poster"], [style*="background-image"]')) {
      const background = String(getComputedStyle(node).backgroundImage || node.style?.backgroundImage || "");
      for (const match of background.matchAll(/url\(["']?([^"')]+)["']?\)/gi)) addPreviewCandidate(match[1]);
    }
    for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        const payload = JSON.parse(script.textContent || "{}");
        const values = Array.isArray(payload?.thumbnailUrl) ? payload.thumbnailUrl : [payload?.thumbnailUrl, payload?.image];
        values.flat().filter(Boolean).forEach(addPreviewCandidate);
      } catch (_error) {
        // Ignore unrelated or malformed structured-data blocks.
      }
    }
    if (hasBlobVideo) {
      const player = mediaRoot.querySelector("video");
      const recoveredCandidates = [];
      let scriptText = [...document.scripts].map((script) => script.textContent || "").join("\n");
      scriptText = scriptText
        .replace(/\\u002F/gi, "/")
        .replace(/\\\//g, "/")
        .replace(/\\u0026/gi, "&")
        .replace(/\\u003D/gi, "=")
        .replace(/\\u003F/gi, "?")
        .replace(/&amp;/gi, "&");
      const scriptVideoCandidates = scriptText.match(/https?:\/\/[^"'\s<>]+/g) || [];
      for (const source of scriptVideoCandidates) {
        let parsed;
        try {
          parsed = new URL(source);
        } catch {
          continue;
        }
        const host = parsed.hostname.toLowerCase();
        if (!(host === "xhscdn.com" || host.endsWith(".xhscdn.com"))) continue;
        if (!/\.mp4$/i.test(parsed.pathname)) continue;
        parsed.protocol = "https:";
        const safe = Model.safeMediaUrl(parsed.href);
        if (!safe) continue;
        const key = parsed.pathname;
        if (videoSeen.has(key)) continue;
        videoSeen.add(key);
        recoveredCandidates.push(safe);
      }
      if (recoveredCandidates.length) {
        const logicalVideo = videos[0];
        if (logicalVideo) {
          logicalVideo.candidates = Model.unique([logicalVideo.url, ...(logicalVideo.candidates || []), ...recoveredCandidates]);
        } else {
          videos.push({
            url: recoveredCandidates[0],
            candidates: recoveredCandidates,
            width: player?.videoWidth || player?.clientWidth || 0,
            height: player?.videoHeight || player?.clientHeight || 0
          });
        }
      }
    }
    for (const meta of document.querySelectorAll('meta[name="twitter:image"],meta[property="og:image"]')) {
      addPreviewCandidate(meta.content);
    }
    const counts = [...root.querySelectorAll(".engage-bar-container .buttons .count")].map((node) => clean(node.textContent));
    const commentsText = clean(root.querySelector(".comments-container")?.innerText);
    const declared = commentsText.match(/共\s*([0-9.万wW+]+)\s*条评论/)?.[1] || "";
    return Model.normalizeNote({
      noteId: Model.noteIdFromUrl(location.href),
      title: clean(content.querySelector(".title")?.textContent), body,
      authorName: clean(authorRoot.querySelector(".username")?.textContent || authorLink?.textContent),
      authorPlatformId: authorMatch?.[1] || "",
      publishedAtText: dateLocation.publishedAtText,
      regionText: dateLocation.regionText,
      topics, mentions,
      metrics: { likes: counts[0] || "", collects: counts[1] || "", comments: counts[2] || declared, shares: counts[3] || "" },
      images, videos, hasBlobVideo,
      noteType: mediaRoot.querySelector("video") ? "视频" : images.length ? "图文" : "",
      previewUrl: images[0]?.url || previewCandidates[0] || ""
    }, location.href);
  }

  function collectProfile() {
    const records = [];
    const seen = new Set();
    const profileId = Model.profileIdFromUrl(location.href);
    const profileName = clean(document.querySelector(".user-name")?.textContent);
    const profileRoot = document.querySelector(".user-page, .user-info, [class*='user-info']") || document;
    const profileAvatarNode = profileRoot.querySelector(".avatar img, img.avatar, [class*='avatar'] img")
      || document.querySelector('meta[property="og:image"]');
    const profileAvatarUrl = Model.safeMediaUrl(profileAvatarNode?.currentSrc || profileAvatarNode?.src || profileAvatarNode?.content || "");
    const cards = [...document.querySelectorAll("section.note-item")]
      .sort((left, right) => Number(left.dataset.index || 0) - Number(right.dataset.index || 0));
    for (const root of cards) {
      const anchors = [...root.querySelectorAll("a[href]")];
      const anchor = anchors.find((item) => Model.noteIdFromUrl(item.getAttribute("href") || ""));
      if (!anchor) continue;
      const href = anchor.getAttribute("href") || "";
      const noteId = Model.noteIdFromUrl(href);
      if (!noteId || seen.has(noteId)) continue;
      seen.add(noteId);
      const detailLink = anchors.find((item) => {
        const value = item.getAttribute("href") || "";
        return value.includes(`/${noteId}`) && value.includes("xsec_");
      });
      const cardText = clean(root.innerText || root.textContent);
      const cover = root.querySelector("img[data-xhs-img], img");
      const playMarker = root.querySelector('.play-icon, use[href="#play-s"], use[xlink\\:href="#play-s"], [class*="play"]');
      const record = Model.normalizeListRecord({
        noteId, rank: records.length + 1,
        isPinned: Boolean(root.querySelector(".top-wrapper")) || /^置顶(?:\s|$)/.test(cardText),
        title: clean(root.querySelector(".title")?.innerText || root.querySelector(".title")?.textContent),
        authorName: clean(root.querySelector(".author .name")?.textContent || root.querySelector(".name")?.textContent) || profileName,
        authorProfileId: profileId,
        authorProfileUrl: Model.canonicalProfileUrl(profileId),
        publishedAtText: clean(root.querySelector(".time, .date, [class*='publish-time']")?.textContent),
        likeCountText: Model.normalizeVisibleCount(root.querySelector(".like-wrapper .count, .footer .count, .count")?.textContent),
        noteType: playMarker ? "视频" : "图文",
        coverUrl: cover?.currentSrc || cover?.src || "",
        navigationUrl: detailLink?.href || anchor.href
      }, records.length);
      if (record) {
        records.push(record);
      }
    }
    const redId = clean(document.querySelector(".user-redId")?.textContent).replace(/^小红书号：?\s*/, "");
    const metrics = {};
    for (const node of document.querySelectorAll(".info-part .shows")) {
      const label = clean(node.textContent);
      const value = clean(node.parentElement?.querySelector(".count, .num, .data")?.textContent);
      if (label && value) metrics[label] = value;
    }
    return {
      page: currentPage(),
      profile: {
        profileId,
        displayName: profileName,
        xiaohongshuId: redId,
        regionText: clean(document.querySelector(".user-IP")?.textContent).replace(/^IP属地：?\s*/, ""),
        description: clean(document.querySelector(".user-desc")?.innerText || document.querySelector(".user-desc")?.textContent),
        avatarUrl: profileAvatarUrl,
        metrics
      },
      records: records.filter(Boolean),
      completeness: "complete_currently_loaded_profile_records",
      collectedAt: new Date().toISOString()
    };
  }

  function collectSearch() {
    const records = [];
    const seen = new Set();
    const filterCapture = captureSearchFilterDimensions();
    const cards = [...document.querySelectorAll("section.note-item")]
      .sort((left, right) => Number(left.dataset.index || 0) - Number(right.dataset.index || 0));
    for (const card of cards) {
      const anchors = [...card.querySelectorAll('a[href*="/search_result/"], a[href*="/explore/"]')];
      const anchor = anchors.find((item) => {
        const value = item.getAttribute("href") || "";
        return Model.noteIdFromUrl(value) && /[?&]xsec_token=/i.test(value);
      }) || anchors.find((item) => Model.noteIdFromUrl(item.getAttribute("href") || ""));
      const href = anchor?.getAttribute("href") || "";
      const noteId = Model.noteIdFromUrl(href);
      if (!noteId || seen.has(noteId)) continue;
      seen.add(noteId);
      const authorLink = card.querySelector('a[href*="/user/profile/"]');
      const authorProfileId = Model.profileIdFromUrl(authorLink?.href || authorLink?.getAttribute("href") || "");
      const cover = [...card.querySelectorAll("img")].find((image) => Model.safeMediaUrl(image.currentSrc || image.src));
      const record = Model.normalizeListRecord({
        noteId, rank: records.length + 1,
        title: clean(card.querySelector(".title")?.innerText || card.querySelector(".title")?.textContent),
        authorName: clean(card.querySelector(".name")?.textContent || authorLink?.textContent),
        authorProfileId,
        authorProfileUrl: Model.canonicalProfileUrl(authorProfileId),
        publishedAtText: clean(card.querySelector(".time")?.textContent),
        likeCountText: Model.normalizeVisibleCount(card.querySelector(".count")?.textContent),
        noteType: card.querySelector('.play-icon, use[href="#play-s"], use[xlink\\:href="#play-s"]') ? "视频" : "图文",
        coverUrl: cover?.currentSrc || cover?.src || "",
        navigationUrl: anchor?.href || ""
      }, records.length);
      if (record) {
        records.push(record);
      }
    }
    return {
      page: currentPage(), records: records.filter(Boolean),
      search: {
        keyword: currentPage().keyword,
        tab: clean(document.querySelector(".channel-content.active, .channel.active")?.textContent) || "笔记",
        filterDimensions: filterCapture.filterDimensions,
        filters: Model.searchFilterTags(filterCapture.filterDimensions),
        filterState: filterCapture.filterState
      },
      completeness: "complete_currently_loaded_search_records",
      collectedAt: new Date().toISOString()
    };
  }

  async function collectSearchReady() {
    let collected = collectSearch();
    for (let attempt = 0; attempt < 4 && !collected.records.length; attempt += 1) {
      await sleep(150);
      collected = collectSearch();
    }
    return collected;
  }

  function xhsListContext(scope) {
    return {
      page: currentPage(),
      profile: scope === "profile" ? {
        profileId: Model.profileIdFromUrl(location.href),
        displayName: clean(document.querySelector(".user-name")?.textContent)
      } : {},
      search: scope === "search" ? { keyword: currentPage().keyword } : {}
    };
  }

  async function runXhsCardAction(record, kind, root) {
    if (!record?.noteId || cardActionBusy.has(record.noteId)) return;
    cardActionBusy.add(record.noteId);
    root.dataset.busy = "true";
    delete root.dataset.error;
    delete root.dataset.success;
    try {
      if (kind === "detail") {
        if (!record.navigationUrl) throw new Error("当前卡片没有可打开的详情链接");
        location.assign(record.navigationUrl);
        return;
      }
      await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" });
      if (!(await requireCurrentDisclosureConsent())) {
        root.dataset.error = RuntimePolicy.CONSENT_REQUIRED_ERROR;
        setTimeout(() => { delete root.dataset.error; }, 3200);
        return;
      }
      const scope = pageScope() === "profile" ? "profile" : "search";
      const context = xhsListContext(scope);
      const message = kind === "data"
        ? { type: "EXPORT_XHS_DATA", scope, ...context, records: [record], completeness: "complete_currently_loaded_record" }
        : {
          type: "DOWNLOAD_XHS_PACKAGE", scope, ...context, records: [record], comments: [],
          completeness: "complete_currently_loaded_record",
          options: { includeData: true, includeAssets: true, includeComments: false, fullDetails: false },
          notes: [], detailFailures: []
        };
      const response = await chrome.runtime.sendMessage(message);
      if (!response?.ok) throw new Error(response?.error || "当前笔记卡片下载失败");
      root.dataset.success = kind === "data" ? "数据已保存" : "资料包已开始整理";
      setTimeout(() => { delete root.dataset.success; }, 3200);
    } catch (error) {
      root.dataset.error = clean(error?.message || error || "下载失败");
      setTimeout(() => { delete root.dataset.error; }, 2600);
    } finally {
      cardActionBusy.delete(record.noteId);
      delete root.dataset.busy;
    }
  }

  function findXhsCardMediaHost(card, record) {
    const noteAnchors = [...card.querySelectorAll("a[href]")].filter((anchor) => {
      const href = anchor.getAttribute("href") || "";
      return Model.noteIdFromUrl(href) === record.noteId;
    });
    return noteAnchors.find((anchor) => anchor.matches(".cover") || anchor.querySelector("img, video"))
      || card.querySelector(".cover")
      || noteAnchors[0]
      || card;
  }

  function clearXhsCardAction() {
    clearTimeout(cardActionHideTimer);
    cardActionHideTimer = null;
    document.getElementById("brandbai-xhs-card-action-overlay")?.remove();
  }

  function scheduleXhsCardActionHide(delay = 120) {
    clearTimeout(cardActionHideTimer);
    cardActionHideTimer = setTimeout(() => {
      cardActionHideTimer = null;
      const overlay = document.getElementById("brandbai-xhs-card-action-overlay");
      if (overlay?.matches(":hover")) return;
      overlay?.remove();
    }, Math.max(0, Number(delay || 0)));
  }

  function positionXhsCardAction(root, mediaHost) {
    const rect = mediaHost.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= 0 || rect.left >= innerWidth) {
      root.remove();
      return;
    }
    root.style.visibility = "hidden";
    const width = root.offsetWidth || 218;
    const height = root.offsetHeight || 36;
    root.style.left = Math.max(8, Math.min(innerWidth - width - 8, rect.right - width - 10)) + "px";
    root.style.top = Math.max(8, Math.min(innerHeight - height - 8, rect.bottom - height - 10)) + "px";
    root.style.visibility = "visible";
  }

  function mountXhsCardAction(card, record) {
    if (!card || card.nodeType !== 1 || !record?.noteId || card.closest('[id^="brandbai-"]')) return;
    const existing = document.getElementById("brandbai-xhs-card-action-overlay");
    const mediaHost = findXhsCardMediaHost(card, record);
    if (!mediaHost || mediaHost.nodeType !== 1) return;
    if (existing?.dataset.noteId === record.noteId) {
      clearTimeout(cardActionHideTimer);
      positionXhsCardAction(existing, mediaHost);
      return;
    }
    existing?.remove();
    const root = document.createElement("div");
    root.id = "brandbai-xhs-card-action-overlay";
    root.className = "brandbai-xhs-card-action";
    root.dataset.noteId = record.noteId;
    root.innerHTML = `<button type="button" data-kind="package"><img src="${chrome.runtime.getURL("assets/brandbai-logo.png")}" alt=""><span>卡片资料</span></button><button type="button" data-kind="data">数据</button><button type="button" data-kind="detail">完整资料</button>`;
    root.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      const button = event.target.closest("button[data-kind]");
      if (!button) return;
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
      runXhsCardAction(record, button.dataset.kind, root);
    }, true);
    root.addEventListener("pointerdown", (event) => event.stopPropagation(), true);
    root.addEventListener("pointerenter", () => clearTimeout(cardActionHideTimer));
    root.addEventListener("pointerleave", () => scheduleXhsCardActionHide(80));
    (document.body || document.documentElement).appendChild(root);
    positionXhsCardAction(root, mediaHost);
  }

  function parseVisibleComments() {
    const root = document.querySelector(".note-container");
    const container = root?.querySelector(".comments-container");
    if (!container) return { rows: [], exhausted: false, declared: "", present: false };
    const text = clean(container.innerText);
    const declared = text.match(/共\s*([0-9.万wW+]+)\s*条评论/)?.[1] || "";
    const rows = [];
    for (const parent of container.querySelectorAll(".parent-comment")) {
      const card = parent.querySelector(".comment-item");
      if (!card) continue;
      const nameLink = card.querySelector('a.name[href*="/user/profile/"]');
      const authorId = (nameLink?.getAttribute("href") || "").match(/\/user\/profile\/([^/?#]+)/)?.[1] || "";
      const content = clean(card.querySelector(".content .note-text")?.innerText || card.querySelector(".content .note-text")?.textContent);
      const dateRoot = card.querySelector(".date");
      const region = clean(dateRoot?.querySelector(".location")?.textContent);
      let time = clean(dateRoot?.innerText || dateRoot?.textContent);
      if (region && time.endsWith(region)) time = clean(time.slice(0, -region.length));
      rows.push({
        level: 1, authorName: clean(nameLink?.textContent), authorPlatformId: authorId, content,
        timeText: time, regionText: region,
        likeCountText: Model.normalizeVisibleCount(card.querySelector(".interactions .like .count")?.textContent),
        declaredReplyCount: Number((clean(parent.innerText).match(/(?:展开|共)\s*(\d+)\s*条回复/) || [])[1] || 0),
        savedReplyCount: 0
      });
    }
    return { rows, exhausted: /THE END|没有更多评论|已经到底|到底了/i.test(text), declared, present: true };
  }

  async function collectComments(limit = 0, options = {}) {
    if (commentRun?.running) return { ok: false, error: "评论下载正在进行" };
    const note = collectNote();
    if (!note) return { ok: false, error: "请先打开一篇小红书笔记详情" };
    if (options.expectedNoteId && clean(options.expectedNoteId) !== note.noteId) {
      return { ok: false, error: "当前笔记已变化，请在目标笔记重新读取评论" };
    }
    if ((options.seedComments || []).some((row) => row.noteId && clean(row.noteId) !== note.noteId)) {
      return { ok: false, error: "已保存评论与当前笔记不一致，本次读取已停止" };
    }
    const taskId = clean(options.taskId);
    const normalizedLimit = [100, 500].includes(Number(limit)) ? Number(limit) : 0;
    const token = { running: true, stopped: false, pauseReason: "" };
    commentRun = token;
    const seen = new Map();
    Model.normalizeComments(options.seedComments || [], note.noteId, false).forEach((row) => seen.set(row.commentId, row));
    const rounds = 0;
    let storageBlocked = false;
    try {
      // One user action reads one already-loaded DOM snapshot. Never drive the
      // platform to load comments, expand replies or simulate browsing here.
      const visible = parseVisibleComments();
      const declared = visible.declared;
      const normalized = Model.normalizeComments(visible.rows, note.noteId, false);
      normalized.forEach((row) => seen.set(row.commentId, row));
      const rows = Array.from(seen.values()).slice(0, normalizedLimit > 0 ? normalizedLimit : undefined);
      if (taskId) {
          try {
            const captured = await chrome.runtime.sendMessage({
              type: "CAPTURE_XHS_COMMENTS",
              taskId,
              noteId: note.noteId,
              comments: rows,
              count: rows.length,
              rounds,
              declared
            });
            if (!captured?.ok) throw new Error(captured?.error || "评论进度保存失败");
            if (captured.task?.completeness === "partial_storage_limit") {
              storageBlocked = true;
              token.stopped = true;
              token.pauseReason = "storage_limit";
            }
          } catch (error) {
            storageBlocked = /本地安全上限/i.test(error?.message || "");
            token.stopped = true;
            token.pauseReason = storageBlocked ? "storage_limit" : "progress_save_failed";
          }
      }
      if (collectNote()?.noteId !== note.noteId && !token.pauseReason) {
        token.stopped = true;
        token.pauseReason = "page_changed";
      }
      const completeness = storageBlocked
        ? "partial_storage_limit"
        : token.pauseReason === "progress_save_failed"
          ? "partial_progress_save_failed"
        : token.pauseReason === "page_changed"
          ? "partial_page_changed"
        : token.stopped
          ? "partial_user_paused"
          : normalizedLimit > 0 && seen.size > normalizedLimit
            ? "partial_limit_sample"
            : visible.exhausted
              ? "complete_visible_panel_exhausted"
              : visible.present ? "partial_current_loaded" : "partial_selector_drift";
      const result = {
        ok: true, note, comments: rows, declared,
        completeness,
        rounds,
        doneReason: token.pauseReason || "current_loaded_snapshot",
        collectionMode: "passive_current_loaded"
      };
      if (taskId) {
        const finished = await chrome.runtime.sendMessage({
          type: "FINISH_XHS_COMMENT_TASK",
          taskId,
          noteId: note.noteId,
          comments: storageBlocked ? [] : rows,
          declared,
          completeness,
          rounds,
          doneReason: result.doneReason
        }).catch((error) => ({ ok: false, error: error?.message || "评论任务保存失败" }));
        if (!finished?.ok) {
          result.completeness = "partial_progress_save_failed";
          result.doneReason = "progress_save_failed";
          result.persistenceError = finished?.error || "评论任务保存失败，请重新读取";
        }
      }
      return result;
    } finally {
      token.running = false;
      if (commentRun === token) commentRun = null;
    }
  }

  async function refreshLoadedRecords() {
    const scope = pageScope();
    if (!["profile", "search"].includes(scope)) return { ok: false, error: "请先打开小红书主页或搜索结果页" };
    const after = (scope === "profile" ? collectProfile() : collectSearch()).records.length;
    return { ok: true, before: after, after, added: 0, collectionMode: "passive_current_loaded", manualLoadRequired: true };
  }

  function launcherLabel() {
    return pageScope() === "note" ? "下载笔记" : "批量下载";
  }

  function syncLauncherLabel(button) {
    const label = launcherLabel();
    const labelNode = button.querySelector(".brandbai-xhs-launcher-label");
    if (labelNode && labelNode.textContent !== label) labelNode.textContent = label;
    button.title = `按住可拖动位置；点击${label}`;
    button.setAttribute("aria-label", `打开电商采集大师：${label}`);
  }

  function ensureLauncherStyle() {
    if (document.getElementById("brandbai-xhs-launcher-style")) return;
    const style = document.createElement("style");
    style.id = "brandbai-xhs-launcher-style";
    style.textContent = `
      #brandbai-xhs-launcher{all:initial;box-sizing:border-box!important;position:fixed!important;z-index:2147483647!important;right:160px;top:96px;height:42px!important;padding:0 13px 0 7px!important;display:inline-flex!important;align-items:center!important;gap:8px!important;border:1px solid #1677ff!important;border-radius:13px!important;background:#1677ff!important;color:#fff!important;font:700 13px/1 "Microsoft YaHei","PingFang SC",sans-serif!important;white-space:nowrap!important;cursor:grab!important;touch-action:none!important;user-select:none!important;-webkit-user-select:none!important;box-shadow:0 8px 20px rgba(16,88,183,.28)!important;transition:transform .16s ease,filter .16s ease!important;}
      #brandbai-xhs-launcher:hover{filter:brightness(1.1)!important;transform:translateY(-1px)!important;}
      #brandbai-xhs-launcher[data-dragging="1"]{cursor:grabbing!important;filter:brightness(1.06)!important;transform:none!important;}
      #brandbai-xhs-launcher:focus-visible{outline:3px solid rgba(84,185,255,.5)!important;outline-offset:3px!important;}
      #brandbai-xhs-launcher img{width:28px!important;height:28px!important;display:block!important;flex:0 0 28px!important;border-radius:50%!important;object-fit:cover!important;}
      #brandbai-xhs-launcher .brandbai-xhs-launcher-note{font-size:10px!important;font-weight:500!important;color:#d7ecff!important;margin-left:1px!important;}
      .brandbai-xhs-card-action{all:initial;box-sizing:border-box!important;position:fixed!important;z-index:2147483000!important;max-width:calc(100vw - 16px)!important;display:flex!important;align-items:center!important;justify-content:flex-end!important;gap:5px!important;opacity:1!important;transform:none!important;pointer-events:auto!important;font-family:"Microsoft YaHei","PingFang SC",sans-serif!important;}
      .brandbai-xhs-card-action button{all:initial;box-sizing:border-box!important;min-height:34px!important;padding:0 9px!important;display:inline-flex!important;align-items:center!important;gap:5px!important;border:1px solid rgba(255,255,255,.5)!important;border-radius:999px!important;background:#1677ff!important;color:#fff!important;font:700 11px/1 "Microsoft YaHei","PingFang SC",sans-serif!important;white-space:nowrap!important;cursor:pointer!important;box-shadow:0 7px 18px rgba(0,0,0,.24)!important;}
      .brandbai-xhs-card-action button[data-kind="data"]{background:#fff!important;color:#145da8!important;border-color:#bad8f7!important;}
      .brandbai-xhs-card-action button[data-kind="detail"]{background:#111827!important;color:#fff!important;border-color:rgba(255,255,255,.38)!important;}
      .brandbai-xhs-card-action button:hover{filter:brightness(1.08)!important;transform:translateY(-1px)!important;}
      .brandbai-xhs-card-action button:focus-visible{outline:3px solid rgba(84,185,255,.58)!important;outline-offset:2px!important;}
      .brandbai-xhs-card-action img{width:22px!important;height:22px!important;display:block!important;border-radius:50%!important;object-fit:cover!important;}
      .brandbai-xhs-card-action[data-busy="true"]{opacity:.72!important;pointer-events:none!important;}
      .brandbai-xhs-card-action[data-error]::after{content:attr(data-error);position:absolute;right:0;bottom:42px;max-width:240px;padding:8px 10px;border-radius:9px;background:#9f2734;color:#fff;font:700 11px/1.45 "Microsoft YaHei","PingFang SC",sans-serif;white-space:normal;box-shadow:0 8px 20px rgba(0,0,0,.24);}
      .brandbai-xhs-card-action[data-success]::after{content:attr(data-success);position:absolute;right:0;bottom:42px;max-width:240px;padding:8px 10px;border-radius:9px;background:#087f5b;color:#fff;font:700 11px/1.45 "Microsoft YaHei","PingFang SC",sans-serif;white-space:normal;box-shadow:0 8px 20px rgba(0,0,0,.24);}
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function restoreLauncherPosition(button) {
    chrome.storage.local.get(LAUNCHER_POSITION_KEY).then((result) => {
      const position = result?.[LAUNCHER_POSITION_KEY];
      if (!position || !Number.isFinite(position.left) || !Number.isFinite(position.top)) return;
      button.style.left = `${Math.max(8, Math.min(innerWidth - button.offsetWidth - 8, position.left))}px`;
      button.style.top = `${Math.max(8, Math.min(innerHeight - button.offsetHeight - 8, position.top))}px`;
      button.style.right = "auto";
    }).catch(() => {});
  }

  function mountLauncher() {
    ensureLauncherStyle();
    const existing = document.getElementById("brandbai-xhs-launcher");
    if (existing) {
      syncLauncherLabel(existing);
      return;
    }
    const button = document.createElement("button");
    button.id = "brandbai-xhs-launcher";
    button.type = "button";
    button.innerHTML = `<img src="${chrome.runtime.getURL("assets/brandbai-logo.png")}" alt="BrandBAI"><span class="brandbai-xhs-launcher-label"></span><span class="brandbai-xhs-launcher-note">免费</span>`;
    syncLauncherLabel(button);
    let drag = null;
    let suppressClick = false;
    button.addEventListener("pointerdown", (event) => {
      const rect = button.getBoundingClientRect();
      drag = { startX: event.clientX, startY: event.clientY, offsetX: event.clientX - rect.left, offsetY: event.clientY - rect.top, moved: false };
      button.dataset.dragging = "1";
      button.setPointerCapture(event.pointerId);
    });
    button.addEventListener("pointermove", (event) => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 5) return;
      drag.moved = true;
      button.style.left = `${Math.max(8, Math.min(innerWidth - button.offsetWidth - 8, event.clientX - drag.offsetX))}px`;
      button.style.top = `${Math.max(8, Math.min(innerHeight - button.offsetHeight - 8, event.clientY - drag.offsetY))}px`;
      button.style.right = "auto";
    });
    const finishDrag = () => {
      if (!drag) return;
      suppressClick = drag.moved;
      if (drag.moved) {
        const rect = button.getBoundingClientRect();
        chrome.storage.local.set({ [LAUNCHER_POSITION_KEY]: { left: rect.left, top: rect.top } }).catch(() => {});
      }
      drag = null;
      delete button.dataset.dragging;
    };
    button.addEventListener("pointerup", finishDrag);
    button.addEventListener("pointercancel", finishDrag);
    button.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      if (suppressClick) {
        suppressClick = false;
        return;
      }
      chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" }).catch(() => {});
    });
    (document.body || document.documentElement).appendChild(button);
    restoreLauncherPosition(button);
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    const run = async () => {
      if (message?.type === "PING_XHS") {
        return {
          ok: true,
          page: disclosureAccepted
            ? currentPage()
            : { platform: "xiaohongshu", pageType: pageScope(), url: location.href }
        };
      }
      if (!(await requireCurrentDisclosureConsent())) {
        return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
      }
      switch (message?.type) {
        case "COLLECT_XHS_PAGE": {
          const scope = pageScope();
          if (scope === "note") return { ok: true, page: currentPage(), note: collectNote() };
          if (scope === "profile") return { ok: true, ...collectProfile() };
          if (scope === "search") return { ok: true, ...(await collectSearchReady()) };
          return {
            ok: false,
            terminal: /\/404(?:\/|$)/i.test(location.pathname),
            url: location.href,
            error: /\/404(?:\/|$)/i.test(location.pathname)
              ? "小红书返回了页面不可访问，请回到搜索结果重新识别"
              : "请打开小红书笔记、达人主页或搜索结果页"
          };
        }
        case "COLLECT_XHS_COMMENTS": return collectComments(Number(message.limit || 0), {
          taskId: message.taskId,
          expectedNoteId: message.expectedNoteId,
          seedComments: message.seedComments
        });
        case "PAUSE_XHS_COMMENTS":
          if (commentRun) {
            commentRun.stopped = true;
            commentRun.pauseReason = "user_paused";
          }
          return { ok: true };
        // Keep the old message name for an already-open sidebar after update.
        case "AUTO_LOAD_MORE_XHS": return refreshLoadedRecords();
        default: return null;
      }
    };
    run().then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
    return true;
  });

  function prepareVisibleCardActions(card = null) {
    if (!disclosureAccepted || !card?.isConnected) return;
    const scope = pageScope();
    if (scope !== "profile" && scope !== "search") return;
    const noteId = [...card.querySelectorAll("a[href]")]
      .map((anchor) => Model.noteIdFromUrl(anchor.getAttribute("href") || ""))
      .find(Boolean);
    if (!noteId) return;
    const records = scope === "profile" ? collectProfile().records : collectSearch().records;
    const record = records.find((row) => row.noteId === noteId);
    if (record) mountXhsCardAction(card, record);
  }

  mountLauncher();
  refreshDisclosurePolicy().catch(() => {});
  document.addEventListener("pointerover", (event) => {
    if (!disclosureAccepted) return;
    const card = event.target?.closest?.("section.note-item");
    if (!card || event.target?.closest?.("#brandbai-xhs-card-action-overlay")) return;
    clearTimeout(cardActionRefreshTimer);
    cardActionRefreshTimer = setTimeout(() => {
      prepareVisibleCardActions(card);
    }, 80);
  }, { passive: true });
  document.addEventListener("pointerout", (event) => {
    const card = event.target?.closest?.("section.note-item");
    if (!card) return;
    if (event.relatedTarget?.closest?.("section.note-item, #brandbai-xhs-card-action-overlay")) return;
    scheduleXhsCardActionHide();
  }, { passive: true });
  window.addEventListener("scroll", clearXhsCardAction, { capture: true, passive: true });
  window.addEventListener("resize", clearXhsCardAction, { passive: true });
  document.addEventListener("click", (event) => {
    if (pageScope() !== "search" || !event.target?.closest?.("div.filter, .filters .tags")) return;
    if (rememberSearchFilterClick(event.target)) notifySearchFilterChanged(false);
    for (const delay of [0, 120, 500]) setTimeout(() => notifySearchFilterChanged(), delay);
  }, true);
  setInterval(() => {
    mountLauncher();
    if (location.href !== lastUrl) {
      if (commentRun?.running) {
        commentRun.stopped = true;
        commentRun.pauseReason = "page_changed";
      }
      lastUrl = location.href;
      if (pageScope() === "search") {
        captureSearchFilterDimensions();
        notifySearchFilterChanged(false);
      } else {
        resetSearchFilterMemory();
      }
      chrome.runtime.sendMessage({ type: "XHS_PAGE_CHANGED" }).catch(() => {});
    }
  }, 1500);
  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local" || !RuntimePolicy.consentStorageKeys().some((key) => Object.hasOwn(changes, key))) return;
    refreshDisclosurePolicy().catch(() => {});
  });
})();
