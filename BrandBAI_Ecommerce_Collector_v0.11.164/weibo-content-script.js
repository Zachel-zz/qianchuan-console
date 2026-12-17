(() => {
  "use strict";

  const Model = globalThis.BrandbaiWeiboModel;
  const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
  const COLLECTOR_BUILD = chrome.runtime.getManifest().version;
  const LAUNCHER_ID = "brandbai-weibo-launcher";
  const LAUNCHER_POSITION_KEY = "brandbai_weibo_launcher_position_v1";
  const WEIBO_PAGE_IMAGE_MAX_BYTES = 16 * 1024 * 1024;
  const WEIBO_PAGE_IMAGE_PREVIEW_MAX_EDGE = 720;
  const WEIBO_PAGE_IMAGE_PREVIEW_MAX_BYTES = 768 * 1024;
  const WEIBO_PAGE_VIDEO_CHUNK_BYTES = 4 * 1024 * 1024;
  const WEIBO_PAGE_VIDEO_MAX_BYTES = 1024 * 1024 * 1024;
  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  let disclosureAccepted = false;
  let commentRun = null;
  let quickActionBusy = false;
  let lastUrl = location.href;

  async function refreshDisclosurePolicy() {
    const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
    const accepted = RuntimePolicy.isCurrentConsent(stored);
    if (!accepted && commentRun) commentRun.stopped = true;
    disclosureAccepted = accepted;
    return accepted;
  }

  async function requireCurrentDisclosureConsent() {
    if (await refreshDisclosurePolicy()) return true;
    await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" }).catch(() => {});
    return false;
  }

  function bytesToBase64(bytes) {
    let binary = "";
    for (let offset = 0; offset < bytes.length; offset += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
    }
    return btoa(binary);
  }

  function canvasToBlob(canvas, type, quality) {
    return new Promise((resolve, reject) => {
      canvas.toBlob((blob) => blob ? resolve(blob) : reject(new Error("微博缩略图压缩失败")), type, quality);
    });
  }

  async function decodeWeiboPreviewImage(blob) {
    if (typeof createImageBitmap === "function") {
      let bitmap;
      try {
        bitmap = await createImageBitmap(blob, { imageOrientation: "from-image" });
      } catch (_error) {
        bitmap = await createImageBitmap(blob);
      }
      return { source: bitmap, width: bitmap.width, height: bitmap.height, release: () => bitmap.close?.() };
    }
    const objectUrl = URL.createObjectURL(blob);
    const image = new Image();
    image.decoding = "async";
    image.src = objectUrl;
    try {
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = () => reject(new Error("微博缩略图无法解码"));
      });
      return {
        source: image,
        width: image.naturalWidth,
        height: image.naturalHeight,
        release: () => URL.revokeObjectURL(objectUrl)
      };
    } catch (error) {
      URL.revokeObjectURL(objectUrl);
      throw error;
    }
  }

  async function compressWeiboImagePreview(blob) {
    if (!(blob instanceof Blob) || !blob.size) throw new Error("微博缩略图返回了空文件");
    if (blob.size <= WEIBO_PAGE_IMAGE_PREVIEW_MAX_BYTES) return blob;
    const decoded = await decodeWeiboPreviewImage(blob);
    try {
      if (!decoded.width || !decoded.height) throw new Error("微博缩略图尺寸无效");
      let maxEdge = Math.min(WEIBO_PAGE_IMAGE_PREVIEW_MAX_EDGE, Math.max(decoded.width, decoded.height));
      for (let round = 0; round < 5; round += 1) {
        const scale = Math.min(1, maxEdge / Math.max(decoded.width, decoded.height));
        const width = Math.max(1, Math.round(decoded.width * scale));
        const height = Math.max(1, Math.round(decoded.height * scale));
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const context = canvas.getContext("2d", { alpha: false });
        if (!context) throw new Error("微博缩略图画布不可用");
        context.drawImage(decoded.source, 0, 0, width, height);
        for (const quality of [0.82, 0.7, 0.58, 0.46]) {
          const preview = await canvasToBlob(canvas, "image/webp", quality);
          if (preview.size && preview.size <= WEIBO_PAGE_IMAGE_PREVIEW_MAX_BYTES) return preview;
        }
        maxEdge = Math.max(180, Math.floor(maxEdge * 0.72));
      }
      throw new Error("微博缩略图压缩后仍超过安全上限");
    } finally {
      decoded.release();
    }
  }

  async function fetchWeiboPageAsset(message) {
    const avatarDebug = clean(message?.purpose) === "profile-avatar";
    const kind = clean(message?.kind);
    if (!new Set(["image", "video"]).has(kind)) throw new Error("微博页面素材类型无效");
    const url = Model.safeMediaUrl(message?.url);
    if (!url) throw new Error("微博素材地址不属于允许的媒体域名");
    const operation = kind === "image" ? clean(message?.operation || "full") : clean(message?.operation);
    if (kind === "image" && !new Set(["full", "preview"]).has(operation)) throw new Error("微博图片传输操作无效");
    if (kind === "video" && !new Set(["probe", "range"]).has(operation)) throw new Error("微博视频传输操作无效");
    const rangeStart = Math.max(0, Number(message?.rangeStart || 0));
    const rangeSize = Math.min(WEIBO_PAGE_VIDEO_CHUNK_BYTES, Math.max(1, Number(message?.rangeSize || WEIBO_PAGE_VIDEO_CHUNK_BYTES)));
    if (!Number.isSafeInteger(rangeStart) || !Number.isSafeInteger(rangeSize)) throw new Error("微博视频分段参数无效");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30_000);
    try {
      if (avatarDebug) console.info("[BrandBAI][微博主页头像] page-fetch-request", mediaDebugSummary(url));
      const headers = kind === "video" && operation === "range"
        ? { Range: `bytes=${rangeStart}-${rangeStart + rangeSize - 1}` }
        : undefined;
      // The profile avatar path deliberately preserves the request shape that
      // was verified on real Weibo profile pages in v0.11.44. Timeline media
      // keeps the newer credential-free preview/download path.
      const requestCache = avatarDebug ? "no-store" : kind === "image" ? "force-cache" : "no-store";
      const requestCredentials = avatarDebug ? "include" : "omit";
      const requestReferrer = avatarDebug ? `${location.origin}/` : location.href;
      const requestReferrerPolicy = avatarDebug ? "strict-origin" : "strict-origin-when-cross-origin";
      const response = await fetch(url, {
        method: "GET",
        headers,
        cache: requestCache,
        credentials: requestCredentials,
        redirect: "follow",
        referrer: requestReferrer,
        referrerPolicy: requestReferrerPolicy,
        signal: controller.signal
      });
      if (!response.ok) throw new Error(`微博素材返回 HTTP ${response.status}`);
      if (kind === "video" && operation === "range" && response.status !== 206) {
        throw new Error("微博视频源没有按请求返回分段内容");
      }
      const finalUrl = Model.safeMediaUrl(response.url || url);
      if (!finalUrl) throw new Error("微博素材跳转到了不允许的媒体域名");
      const contentType = clean(response.headers.get("content-type")).toLowerCase().split(";", 1)[0];
      if (!contentType.startsWith(`${kind}/`)) throw new Error(`微博${kind === "image" ? "图片" : "视频"}地址没有返回对应媒体内容`);
      const declaredSize = Number(response.headers.get("content-length") || 0);
      if (avatarDebug) console.info("[BrandBAI][微博主页头像] page-fetch-response", {
        ok: response.ok,
        status: response.status,
        contentType,
        declaredSize
      });
      if (kind === "image" && declaredSize > WEIBO_PAGE_IMAGE_MAX_BYTES) throw new Error("单张微博图片超过 16MB 安全上限");
      if (kind === "image" && operation === "preview") {
        const original = await response.blob();
        if (!original.size || original.size > WEIBO_PAGE_IMAGE_MAX_BYTES) throw new Error("微博缩略图为空或超过 16MB 安全上限");
        const preview = await compressWeiboImagePreview(original);
        const bytes = new Uint8Array(await preview.arrayBuffer());
        if (!bytes.length || bytes.length > WEIBO_PAGE_IMAGE_PREVIEW_MAX_BYTES) throw new Error("微博缩略图压缩结果无效");
        return {
          ok: true, operation, base64: bytesToBase64(bytes),
          contentType: clean(preview.type || contentType).toLowerCase(),
          declaredSize: original.size, previewSize: bytes.length, finalUrl,
          rangeStart: 0, rangeEnd: bytes.length - 1
        };
      }
      if (kind === "video" && operation === "probe") {
        if (!declaredSize || declaredSize > WEIBO_PAGE_VIDEO_MAX_BYTES) throw new Error("微博视频大小未知或超过 1GB 安全上限");
        const reader = response.body?.getReader();
        if (!reader) throw new Error("微博视频没有可读取的文件内容");
        const first = await reader.read();
        await reader.cancel();
        const prefix = first.value instanceof Uint8Array ? first.value : new Uint8Array(first.value || []);
        if (!prefix.length || prefix.length > WEIBO_PAGE_VIDEO_CHUNK_BYTES) throw new Error("微博视频探测结果无效");
        return { ok: true, operation, base64: bytesToBase64(prefix), contentType, declaredSize, finalUrl };
      }
      const bytes = new Uint8Array(await response.arrayBuffer());
      if (!bytes.length) throw new Error("微博素材返回了空文件");
      if (kind === "image" && bytes.length > WEIBO_PAGE_IMAGE_MAX_BYTES) throw new Error("单张微博图片超过 16MB 安全上限");
      if (kind === "video" && bytes.length > rangeSize) throw new Error("微博视频分段超过 4MB 安全上限");
      if (avatarDebug) console.info("[BrandBAI][微博主页头像] page-fetch-bytes", { bytes: bytes.length, contentType });
      return {
        ok: true, operation, base64: bytesToBase64(bytes), contentType,
        declaredSize: bytes.length, finalUrl,
        rangeStart: kind === "video" ? rangeStart : 0,
        rangeEnd: kind === "video" ? rangeStart + bytes.length - 1 : bytes.length - 1
      };
    } catch (error) {
      if (avatarDebug) console.warn("[BrandBAI][微博主页头像] page-fetch-error", {
        error: clean(error?.message || String(error)).slice(0, 160)
      });
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  function mediaDebugSummary(value) {
    const safe = Model.safeMediaUrl(value);
    if (!safe) return { hasUrl: false, host: "", path: "" };
    try {
      const parsed = new URL(safe);
      return { hasUrl: true, host: parsed.hostname, path: parsed.pathname };
    } catch (_error) {
      return { hasUrl: true, host: "invalid", path: "" };
    }
  }

  function pageScope() {
    return Model.pageScope(location.href);
  }

  function profileAvatarSource(node) {
    const direct = safeMediaCandidate(node?.currentSrc || node?.src
      || node?.getAttribute?.("data-src") || node?.getAttribute?.("data-original") || "");
    if (direct) return direct;
    let background = "";
    try { background = getComputedStyle(node).backgroundImage || ""; } catch (_error) {}
    const match = background.match(/url\(["']?([^"')]+)["']?\)/i);
    return safeMediaCandidate(match?.[1] || "");
  }

  function profileAvatarCandidates(root, uid, displayName) {
    const normalizedName = clean(displayName).toLowerCase();
    const scope = root || document.body || document;
    const nodes = new Set(scope.querySelectorAll([
      "img",
      '[class*="avatar" i]',
      '[class*="portrait" i]',
      '[class*="head" i]',
      '[class*="profile" i]',
      '[style*="background-image" i]'
    ].join(",")));
    // The current profile header is not always nested inside the semantic
    // <main> element. Seed candidates from exact profile links as well, then
    // evaluate the whole visible page without relying on a single DOM shell.
    for (const anchor of scope.querySelectorAll("a[href]")) {
      let pathname = "";
      try { pathname = new URL(anchor.href || anchor.getAttribute("href") || "", location.href).pathname.replace(/\/+$/, ""); } catch (_error) {}
      if (!uid || !(pathname === `/u/${uid}` || pathname === `/${uid}` || pathname.endsWith(`/u/${uid}`))) continue;
      nodes.add(anchor);
      for (const node of anchor.querySelectorAll('img,[class*="avatar" i],[class*="portrait" i],[style*="background-image" i]')) nodes.add(node);
      if (anchor.parentElement) {
        for (const node of anchor.parentElement.querySelectorAll('img,[class*="avatar" i],[class*="portrait" i],[style*="background-image" i]')) nodes.add(node);
      }
    }
    const candidates = [...nodes].map((node) => {
      const source = profileAvatarSource(node);
      if (!source) return null;
      const rect = node.getBoundingClientRect();
      // Profile avatars are often backed by a 400–1024px source even though
      // they render at about 80–180px. Score the rendered box first so a large
      // source file is not rejected as if it were a timeline content image.
      const width = node.clientWidth || Math.round(rect.width) || node.naturalWidth || 0;
      const height = node.clientHeight || Math.round(rect.height) || node.naturalHeight || 0;
      if (!width || !height || width < 36 || height < 36 || width > 360 || height > 360) return null;
      if (Math.abs(width - height) > Math.max(width, height) * 0.35) return null;
      const anchor = node.closest?.("a[href]");
      let pathname = "";
      try { pathname = new URL(anchor?.href || "", location.href).pathname.replace(/\/+$/, ""); } catch (_error) {}
      const uidLink = Boolean(uid) && (pathname === `/u/${uid}` || pathname === `/${uid}` || pathname.endsWith(`/u/${uid}`));
      const marker = clean([
        node.alt, node.title, node.className, node.id,
        node.parentElement?.className, anchor?.className, anchor?.getAttribute?.("aria-label")
      ].join(" ")).toLowerCase();
      const avatarMarker = /avatar|portrait|head|user|profile|face/.test(marker);
      const noiseMarker = /emoji|badge|vip|icon|logo|verify/.test(marker);
      const nameMatch = Boolean(normalizedName) && marker.includes(normalizedName);
      let nearbyName = false;
      let parent = node.parentElement;
      for (let step = 0; parent && step < 6; step += 1, parent = parent.parentElement) {
        const text = clean(parent.innerText || parent.textContent).toLowerCase();
        if (normalizedName && text.includes(normalizedName) && text.length <= 700) { nearbyName = true; break; }
        if (text.length > 1200) break;
      }
      const sourceLooksLikeAvatar = /avatar|portrait|\/square\/|\/50\/|\/80\/|\/180\//.test(source.toLowerCase());
      const toolbarNoise = Boolean(node.closest?.('header,[role="banner"],[class*="toolbar" i],[class*="nav" i]')) && !uidLink && !nearbyName;
      const renderedSize = Math.min(width, height);
      const topBonus = rect.top >= 0 ? Math.max(0, 40 - Math.floor(rect.top / 20)) : 0;
      const score = (uidLink ? 260 : 0) + (nearbyName ? 180 : 0) + (avatarMarker ? 100 : 0)
        + (nameMatch ? 80 : 0) + (sourceLooksLikeAvatar ? 60 : 0)
        + Math.min(100, renderedSize) + topBonus - (noiseMarker && !avatarMarker ? 140 : 0) - (toolbarNoise ? 220 : 0);
      return { node, source, score };
    }).filter(Boolean).sort((left, right) => right.score - left.score);
    return candidates;
  }

  function currentPage() {
    const scope = pageScope();
    const parts = Model.postPartsFromUrl(location.href);
    return {
      platform: "weibo",
      pageType: scope,
      contextType: scope,
      postId: scope === "post" ? parts.postId : "",
      profileId: scope === "profile" ? Model.profileIdFromUrl(location.href) : parts.uid,
      keyword: scope === "search" ? Model.searchKeywordFromUrl(location.href) : "",
      title: clean(document.title).replace(/\s*[-–—]\s*微博.*$/i, ""),
      url: location.href
    };
  }

  function matchingArticle(postId) {
    const articles = [...document.querySelectorAll("article")];
    return articles.find((node) => [...node.querySelectorAll("a[href]")].some((link) => {
      const href = link.href || link.getAttribute("href") || "";
      return postId && new RegExp(`/${postId}(?:[?#/]|$)`).test(href);
    })) || articles[0] || document.querySelector("main");
  }

  function safeMediaCandidate(value) {
    const source = String(value || "").trim()
      .replace(/^\/\//, "https://")
      .replace(/^http:\/\//i, "https://");
    return Model.safeMediaUrl(source);
  }

  function isAuxiliaryImage(image, source) {
    const marker = `${image?.className || ""} ${image?.getAttribute?.("alt") || ""} ${source || ""}`;
    return /avatar|avator|portrait|icon|emoji|face|head|vip|logo|timeline_card_small|data:image/i.test(marker)
      || Boolean(image?.closest?.([
        "header",
        '[class*="avatar"]', '[class*="Avatar"]',
        '[class*="avator"]', '[class*="Avator"]',
        '[class*="portrait"]', '[class*="Portrait"]',
        '[class*="user_vip"]', '[class*="user-card"]', '[class*="usercard"]',
        '[class*="icon"]', '[class*="Icon"]'
      ].join(",")));
  }

  function backgroundCover(root) {
    const selectors = [
      ".wbpv-poster",
      '[class*="_customPoster_"]',
      '[class*="videoPoster"]',
      '[class*="video-poster"]',
      '[class*="poster"]'
    ];
    for (const node of root?.querySelectorAll?.(selectors.join(",")) || []) {
      let background = node.style?.backgroundImage || "";
      try { background = getComputedStyle(node).backgroundImage || background; } catch (_error) {}
      for (const match of background.matchAll(/url\(["']?([^"')]+)["']?\)/gi)) {
        const safe = safeMediaCandidate(match[1]);
        if (safe) return safe;
      }
    }
    return "";
  }

  function firstPostCover(root) {
    for (const video of root?.querySelectorAll?.("video[poster]") || []) {
      const poster = safeMediaCandidate(video.poster || video.getAttribute("poster"));
      if (poster) return poster;
    }
    const posterBackground = backgroundCover(root);
    if (posterBackground) return posterBackground;
    const preferredSelectors = [
      'img[class*="_focusImg_"]',
      'img[class*="_customPoster_"]',
      ".media.media-piclist img",
      '[class*="media-pic"] img',
      '[class*="Feed_media"] img',
      '[node-type*="feed_list_media"] img',
      '[class*="feedVideo"] img',
      '[class*="video"] img',
      '[class*="picture"] img',
      'img.woo-picture-img',
      'img[loading="lazy"]'
    ];
    const candidates = [];
    const seen = new Set();
    for (const selector of preferredSelectors) {
      for (const image of root?.querySelectorAll?.(selector) || []) {
        if (seen.has(image)) continue;
        seen.add(image);
        candidates.push(image);
      }
    }
    for (const image of candidates) {
      const source = image.currentSrc || image.src || image.getAttribute("data-src") || image.getAttribute("data-original") || "";
      const safe = safeMediaCandidate(source);
      if (!safe || isAuxiliaryImage(image, source)) continue;
      let rect = { width: 0, height: 0 };
      try { rect = image.getBoundingClientRect?.() || rect; } catch (_error) {}
      const renderedWidth = image.clientWidth || Math.round(rect.width || 0);
      const renderedHeight = image.clientHeight || Math.round(rect.height || 0);
      const width = renderedWidth || image.naturalWidth || 0;
      const height = renderedHeight || image.naturalHeight || 0;
      const preferredClass = /_focusImg_|_customPoster_|woo-picture-img/i.test(String(image.className || ""));
      if (!preferredClass && renderedWidth && renderedHeight && Math.max(renderedWidth, renderedHeight) <= 112) continue;
      if (!preferredClass && ((width && width < 120) || (height && height < 90))) continue;
      return safe;
    }
    return "";
  }

  function collectPost() {
    const parts = Model.postPartsFromUrl(location.href);
    const postId = parts.postId;
    const article = matchingArticle(postId);
    if (!article || !postId) return null;
    const links = [...article.querySelectorAll("a[href]")];
    let uid = parts.uid;
    const authorLink = links.find((link) => {
      const href = link.href || link.getAttribute("href") || "";
      return uid && new RegExp(`(?:/u/|weibo\\.com/)${uid}(?:[/?#]|$)`).test(href) && clean(link.textContent);
    }) || links.find((link) => /\/u\/\d+/.test(link.getAttribute("href") || link.href || "") && clean(link.textContent))
      || links.find((link) => /weibo\.com\/\d+(?:[/?#]|$)/.test(link.href || "") && clean(link.textContent));
    const authorHref = authorLink?.href || authorLink?.getAttribute("href") || "";
    uid = uid || (authorHref.match(/(?:\/u\/|weibo\.com\/)(\d+)/) || [])[1] || "";
    const authorProfilePattern = uid ? new RegExp(`(?:/u/|weibo\\.com/)${uid}(?:[/?#]|$)`) : null;
    const authorAvatarLink = authorProfilePattern
      ? links.find((link) => authorProfilePattern.test(link.href || link.getAttribute("href") || "") && link.querySelector("img"))
      : null;
    const authorAvatarNode = authorAvatarLink?.querySelector("img")
      || [...article.querySelectorAll('header img, [class*="avatar"] img, [class*="Avatar"] img')]
        .find((image) => Model.safeMediaUrl(image.currentSrc || image.src || ""));
    const authorAvatarUrl = Model.safeMediaUrl(authorAvatarNode?.currentSrc || authorAvatarNode?.src || "");
    const authorVerificationText = [...(authorLink?.parentElement?.querySelectorAll?.("[title],[aria-label],img[alt]") || [])]
      .map((node) => clean(node.getAttribute("title") || node.getAttribute("aria-label") || node.getAttribute("alt")))
      .find((value) => /(?:个人认证|机构认证|微博认证|金V|黄V|蓝V|V\+|会员)/i.test(value)) || "";

    const preferred = [
      '.wbpro-feed-ogText [class*="wbtext"]', '[class*="detail_wbtext"]', '[class*="Feed_body"]', '[class*="wbtext"]',
      '[node-type="feed_list_content_full"]', '[node-type="feed_list_content"]'
    ];
    let body = "";
    for (const selector of preferred) {
      body = [...article.querySelectorAll(selector)].map((node) => clean(node.innerText || node.textContent)).find(Boolean) || "";
      if (body) break;
    }
    const articleLines = String(article.innerText || "").split(/\n+/).map(clean).filter(Boolean);
    if (!body) {
      const ignored = /^(?:公开|关注|转发|评论|赞|分享这条博文|播放视频|投诉|\d+(?:\.\d+)?[万亿wW+]?次观看)$/;
      body = articleLines.filter((line) => !ignored.test(line) && line !== clean(authorLink?.textContent))
        .filter((line) => !/^\d{2,4}[-年]\d{1,2}/.test(line) && !/^来自\s/.test(line) && !/^发布于\s/.test(line))
        .filter((line) => !/(?:字幕区域背景|字体边缘样式|关闭弹窗|结束对话窗口|播放速度)/.test(line))
        .sort((left, right) => right.length - left.length)[0] || "";
    }

    const topics = [];
    const mentions = [];
    for (const link of links) {
      const text = clean(link.textContent);
      const href = link.href || link.getAttribute("href") || "";
      if ((/^#.+#$/.test(text) || /s\.weibo\.com\/weibo\?q=/.test(href)) && text.startsWith("#")) topics.push(text);
      if ((/\/n\//.test(href) || text.startsWith("@")) && text.startsWith("@")) mentions.push(text);
    }
    const articleText = clean(article.innerText || article.textContent);
    const postLinks = links.filter((link) => postId && new RegExp(`/${postId}(?:[?#/]|$)`).test(link.href || ""));
    const timeLink = postLinks.find((link) => /(?:^|\s)_time_/.test(String(link.className || "")))
      || postLinks.find((link) => /\d{2,4}[-年]\d{1,2}|\d+分钟前|\d+小时前|昨天|刚刚/.test(clean(link.getAttribute("title") || link.textContent)))
      || postLinks[0];
    const metric = (label) => {
      const icon = article.querySelector(`[title="${label}"]`);
      const item = icon?.closest('[class*="_item_"][class*="_cursor_"]');
      const itemText = clean(item?.textContent);
      if (/^[0-9.万亿wW+]+$/.test(itemText)) return itemText;
      for (const node of [...article.querySelectorAll("button,span,div")].filter((target) => clean(target.textContent) === label)) {
        const parentText = clean(node.parentElement?.innerText || node.parentElement?.textContent);
        const match = parentText.match(new RegExp(`${label}\\s*([0-9.万亿wW+]+)`)) || parentText.match(new RegExp(`([0-9.万亿wW+]+)\\s*${label}`));
        if (match) return match[1];
      }
      return "";
    };

    const poster = firstPostCover(article);
    const posterKey = Model.publicUrl(poster);
    const images = [];
    const imageSeen = new Set();
    for (const image of article.querySelectorAll("img")) {
      const source = image.currentSrc || image.src || image.getAttribute("data-src") || image.getAttribute("data-original") || "";
      const width = image.naturalWidth || image.clientWidth || 0;
      const height = image.naturalHeight || image.clientHeight || 0;
      const safe = safeMediaCandidate(source);
      if (!safe || isAuxiliaryImage(image, source)) continue;
      if ((width && width < 180) || (height && height < 120)) continue;
      const key = Model.publicUrl(safe);
      if (!key || key === posterKey || imageSeen.has(key)) continue;
      imageSeen.add(key);
      images.push({ url: safe, width, height });
    }
    const videos = [];
    const videoSeen = new Set();
    let hasBlobVideo = false;
    for (const node of article.querySelectorAll("video,video source")) {
      const source = node.currentSrc || node.src || node.getAttribute("src") || "";
      if (source.startsWith("blob:")) hasBlobVideo = true;
      const safe = Model.safeMediaUrl(source);
      const key = Model.publicUrl(safe);
      if (!safe || !key || videoSeen.has(key)) continue;
      videoSeen.add(key);
      videos.push({ url: safe, width: node.videoWidth || node.clientWidth || 0, height: node.videoHeight || node.clientHeight || 0 });
    }
    const originalLink = links.find((link) => {
      const match = (link.href || "").match(/weibo\.com\/(\d+)\/([A-Za-z0-9]+)/);
      return match && match[2] !== postId;
    });
    const originalMatch = (originalLink?.href || "").match(/weibo\.com\/(\d+)\/([A-Za-z0-9]+)/);
    const sourceLine = articleLines.find((line) => /^来自\s+/.test(line)) || "";
    const regionLine = articleLines.find((line) => /^发布于\s+/.test(line)) || "";
    return Model.normalizePost({
      postId,
      authorUid: uid,
      authorName: clean(authorLink?.textContent),
      authorAvatarUrl,
      authorVerificationText,
      body,
      topics,
      mentions,
      publishedAtText: clean(timeLink?.getAttribute("title") || timeLink?.textContent),
      regionText: regionLine.replace(/^发布于\s*/, ""),
      sourceText: sourceLine.replace(/^来自\s*/, ""),
      visibilityText: articleLines.find((line) => /^(?:公开|仅自己可见|好友圈)$/.test(line)) || "",
      metrics: {
        views: (articleText.match(/([0-9.万亿wW+]+)\s*次观看/) || [])[1] || "",
        reposts: metric("转发"),
        comments: metric("评论"),
        likes: metric("赞")
      },
      originalPostId: originalMatch?.[2] || "",
      originalAuthorUid: originalMatch?.[1] || "",
      postType: article.querySelector("video") ? "视频" : images.length ? "图文" : "",
      images,
      videos,
      cover: poster ? { url: poster } : null,
      hasBlobVideo
    }, location.href);
  }

  function collectProfile() {
    const uid = Model.profileIdFromUrl(location.href);
    if (!uid) return { page: currentPage(), profile: {}, records: [], completeness: "partial_selector_drift" };
    const main = document.querySelector("main") || document.body;
    const titleName = clean(document.title).replace(/的微博.*$/, "").replace(/[-–—]\s*微博.*$/, "").replace(/^@/, "").replace(/\s*的个人主页$/, "");
    const heading = main.querySelector("h1") || main.querySelector("h2");
    const headingName = clean(heading?.textContent).replace(/^@/, "").replace(/\s*的个人主页$/, "");
    const displayName = titleName && !/^(?:微博|首页)$/.test(titleName) ? titleName : headingName;
    let headerRoot = heading?.parentElement || null;
    let bestHeaderRoot = headerRoot;
    for (let step = 0; headerRoot && step < 7; step += 1, headerRoot = headerRoot.parentElement) {
      const text = clean(headerRoot.innerText || headerRoot.textContent);
      if (text.length >= displayName.length && text.length <= 700) bestHeaderRoot = headerRoot;
      if (text.length > 700) break;
    }
    const headerLines = String(bestHeaderRoot?.innerText || "").split(/\n+/).map(clean).filter(Boolean);
    const profileAvatarNode = [...(bestHeaderRoot || main).querySelectorAll('img')].find((image) => {
      const source = Model.safeMediaUrl(image.currentSrc || image.src || "");
      const width = image.naturalWidth || image.clientWidth || 0;
      const height = image.naturalHeight || image.clientHeight || 0;
      return source && (!width || (width >= 40 && width <= 300)) && (!height || (height >= 40 && height <= 300))
        && (!width || !height || Math.abs(width - height) <= Math.max(width, height) * 0.35);
    });
    const profileAvatarUrl = Model.safeMediaUrl(profileAvatarNode?.currentSrc || profileAvatarNode?.src || "");
    console.info("[BrandBAI][微博主页头像] selected", {
      ...mediaDebugSummary(profileAvatarUrl),
      naturalWidth: Number(profileAvatarNode?.naturalWidth || 0),
      naturalHeight: Number(profileAvatarNode?.naturalHeight || 0),
      clientWidth: Number(profileAvatarNode?.clientWidth || 0),
      clientHeight: Number(profileAvatarNode?.clientHeight || 0),
      className: clean(profileAvatarNode?.className).slice(0, 80)
    });
    const stat = (label) => {
      const link = [...main.querySelectorAll("a")].find((node) => clean(node.textContent).endsWith(label));
      return clean(link?.textContent).replace(new RegExp(`\\s*${label}$`), "") || "";
    };
    const records = collectListRecords(main, { authorNameFallback: displayName, allowPinned: true });
    const verificationText = headerLines.find((line) => line !== displayName && line.length <= 100
      && /(?:个人认证|微博认证|官方微博|官方账号|工作室官方微博|品牌官方微博|演员|歌手|主持人|博主)/.test(line)
      && !/(?:转发|评论|点赞|发布|来自|超话|\d{1,2}:\d{2})/.test(line)) || "";
    const descriptionLine = headerLines.find((line) => /^(?:简介|简介：|简介:)/.test(line)) || "";
    return {
      page: currentPage(),
      profile: Model.normalizeProfile({
        uid,
        displayName,
        avatarUrl: profileAvatarUrl,
        verificationText,
        description: descriptionLine.replace(/^(?:简介|简介：|简介:)\s*/, ""),
        followingText: stat("关注"),
        followersText: stat("粉丝"),
        postsText: stat("微博")
      }),
      records,
      completeness: "complete_currently_loaded_profile_records",
      collectedAt: new Date().toISOString()
    };
  }

  function collectListRecords(root, options = {}) {
    const scope = root || document.querySelector("main") || document.body || document;
    const candidates = [...scope.querySelectorAll([
      "article",
      '[action-type="feed_list_item"]',
      ".card-wrap",
      '[class*="Feed_wrap"]'
    ].join(","))];
    const records = [];
    const seen = new Set();
    for (const card of candidates) {
      const links = [...card.querySelectorAll("a[href]")];
      let postLink = null;
      let parts = { uid: "", postId: "" };
      for (const link of links) {
        const current = Model.postPartsFromUrl(link.href || link.getAttribute("href") || "");
        if (!current.postId) continue;
        postLink = link;
        parts = current;
        break;
      }
      if (!postLink || !parts.postId || seen.has(parts.postId)) continue;
      seen.add(parts.postId);
      const text = clean(card.innerText || card.textContent);
      const bodyPreview = [...card.querySelectorAll([
        '[class*="wbtext"]',
        '[class*="Feed_body"]',
        '[node-type="feed_list_content_full"]',
        '[node-type="feed_list_content"]',
        "p.txt"
      ].join(","))]
        .map((node) => clean(node.innerText || node.textContent))
        .filter(Boolean)
        .sort((left, right) => right.length - left.length)[0] || text.slice(0, 500);
      const authorLink = links.find((link) => Model.profileIdFromUrl(link.href || link.getAttribute("href") || "") === parts.uid
        && clean(link.textContent));
      const timeLinks = links.filter((link) => Model.postIdFromUrl(link.href || link.getAttribute("href") || "") === parts.postId);
      const timeLink = timeLinks.find((link) => /\d{2,4}[-年]\d{1,2}|\d+分钟前|\d+小时前|昨天|刚刚/.test(clean(link.getAttribute("title") || link.textContent)))
        || timeLinks[0] || postLink;
      const coverUrl = firstPostCover(card);
      const hasVideo = Boolean(card.querySelector("video, [class*=feedVideo], [class*=video], [node-type*=video]"));
      const record = Model.normalizeListRecord({
        postId: parts.postId,
        authorUid: parts.uid,
        authorName: clean(authorLink?.textContent) || clean(options.authorNameFallback),
        rank: records.length + 1,
        isPinned: Boolean(options.allowPinned) && /(?:^|\s)置顶(?:\s|$)/.test(text),
        bodyPreview,
        publishedAtText: clean(timeLink?.getAttribute("title") || timeLink?.textContent),
        postType: hasVideo ? "视频" : coverUrl ? "图文" : "文字",
        coverUrl,
        navigationUrl: postLink.href || postLink.getAttribute("href") || Model.canonicalPostUrl(parts.postId, parts.uid)
      }, records.length);
      if (record) records.push(record);
    }
    return records;
  }

  function collectListPage(scope) {
    const main = document.querySelector("main") || document.body || document;
    const records = collectListRecords(main);
    return {
      page: currentPage(),
      profile: {},
      search: scope === "search" ? { keyword: Model.searchKeywordFromUrl(location.href) } : {},
      records,
      completeness: scope === "search"
        ? "complete_currently_loaded_search_records"
        : "complete_currently_loaded_feed_records",
      collectedAt: new Date().toISOString()
    };
  }

  function collectPage() {
    const scope = pageScope();
    if (scope === "post") {
      const post = collectPost();
      if (!post) return { ok: false, error: "当前微博详情尚未加载完成" };
      return { ok: true, page: currentPage(), post, records: [], completeness: post.completionState, collectedAt: new Date().toISOString() };
    }
    if (scope === "profile") return { ok: true, ...collectProfile() };
    if (scope === "feed" || scope === "search") return { ok: true, ...collectListPage(scope) };
    return { ok: false, error: "当前微博页面暂不属于可整理的详情、主页、首页信息流或搜索结果" };
  }

  function parseVisibleComments() {
    const main = document.querySelector("main") || document.body;
    const rows = [];
    const parseCard = (card, level, declaredReplyCount = 0) => {
      const textNode = card.querySelector(".text") || card.querySelector('[class*="text"]') || card;
      const authorLink = textNode.querySelector('a[href*="/u/"]') || card.querySelector('a[href*="/u/"]');
      if (!authorLink) return null;
      const href = authorLink.href || authorLink.getAttribute("href") || "";
      const uid = (href.match(/\/u\/(\d+)/) || [])[1] || "";
      const infoText = clean(card.querySelector(".info")?.innerText || card.querySelector(".info")?.textContent || card.innerText || card.textContent);
      const timeMatch = infoText.match(/(\d+分钟前|\d+小时前|昨天\s*\d{1,2}:\d{2}|\d{2,4}-\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2})?|\d{2,4}-\d{1,2}(?:\s+\d{1,2}:\d{2})?|\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2})?)/);
      const regionMatch = infoText.match(/来自\s+([^\s]+)/);
      const authorName = clean(authorLink.textContent);
      let content = clean(textNode.innerText || textNode.textContent);
      if (authorName && content.startsWith(authorName)) content = content.slice(authorName.length).replace(/^\s*:\s*/, "").trim();
      return {
        platformCommentId: card.getAttribute("data-comment-id") || card.getAttribute("commentid") || card.dataset?.id || "",
        parentPlatformId: card.getAttribute("data-parent-id") || card.dataset?.parentId || "",
        rootPlatformId: card.getAttribute("data-root-id") || card.dataset?.rootId || "",
        level,
        authorName,
        authorPlatformId: uid,
        content,
        timeText: timeMatch?.[1] || "",
        regionText: regionMatch?.[1] || "",
        likeCountText: clean(card.querySelector(".woo-like-count")?.textContent),
        declaredReplyCount: level === 1 ? Number(declaredReplyCount || 0) : 0
      };
    };
    for (const root of main.querySelectorAll(".item1")) {
      const rootCard = root.querySelector(":scope > .item1in");
      if (!rootCard) continue;
      const replyLabel = [...root.querySelectorAll(":scope > .list2 a")].map((node) => clean(node.textContent))
        .find((value) => /(?:共|展开)\s*\d+\s*条回复/.test(value)) || "";
      const rootRow = parseCard(rootCard, 1, Number((replyLabel.match(/(\d+)/) || [])[1] || 0));
      if (rootRow) rows.push(rootRow);
    }
    const text = clean(main.innerText || main.textContent);
    return {
      rows,
      declared: (text.match(/([0-9.万亿wW+]+)\s*条评论/) || text.match(/评论\s*([0-9.万亿wW+]+)/) || [])[1] || "",
      exhausted: /(?:已显示全部评论|没有更多评论|暂无更多评论|THE END)/i.test(text),
      loginLimited: /(?:请登录后查看更多精彩内容|登录后查看更多评论|登录后查看更多)/.test(text)
    };
  }

  function numericCount(value) {
    const text = clean(value).toLowerCase().replace(/\+/g, "");
    const number = Number.parseFloat(text);
    if (!Number.isFinite(number)) return 0;
    return Math.round(number * (text.includes("万") || text.includes("w") ? 10000 : text.includes("亿") ? 100000000 : 1));
  }

  async function collectComments(limit = 0, options = {}) {
    if (commentRun?.running) return { ok: false, error: "微博评论下载正在进行" };
    const post = collectPost();
    if (!post) return { ok: false, error: "请先打开一条微博详情" };
    if (options.expectedPostId && String(options.expectedPostId) !== String(post.postId)) {
      return { ok: false, error: "当前微博已变化，请在目标微博重新读取评论" };
    }
    const token = { running: true, stopped: false, doneReason: "" };
    commentRun = token;
    const seen = new Map();
    let exhausted = false;
    let loginLimited = false;
    let rounds = 0;
    let stableBottomRounds = 0;
    let previousCount = -1;
    let declared = "";
    try {
      while (!token.stopped && rounds < 120) {
        if (currentPage().postId !== post.postId) {
          token.stopped = true;
          token.doneReason = "page_changed";
          break;
        }
        const visible = parseVisibleComments();
        declared = visible.declared || declared;
        const rows = Model.normalizeComments(visible.rows, post.postId, false).filter((row) => row.level === 1);
        rows.forEach((row) => seen.set(row.commentId, row));
        loginLimited = visible.loginLimited;
        const declaredCount = numericCount(declared);
        exhausted = visible.exhausted || (declaredCount > 0 && seen.size >= declaredCount);
        chrome.runtime.sendMessage({ type: "WEIBO_COMMENT_PROGRESS", postId: post.postId, count: seen.size, rounds, declared }).catch(() => {});
        if (exhausted || loginLimited || (limit > 0 && seen.size >= limit)) break;
        const atBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 32;
        if (atBottom && seen.size === previousCount) stableBottomRounds += 1;
        else stableBottomRounds = 0;
        // No DOM growth is only a loading boundary, not evidence that all
        // source-visible comments were collected.
        if (stableBottomRounds >= 3) { token.doneReason = "no_new_loaded_comments"; break; }
        previousCount = seen.size;
        window.scrollBy({ top: Math.max(560, Math.floor(window.innerHeight * 0.82)), behavior: "auto" });
        rounds += 1;
        await sleep(620);
      }
      const comments = Array.from(seen.values()).slice(0, limit > 0 ? limit : undefined);
      const completeness = token.doneReason === "page_changed" ? "partial_page_changed"
        : token.stopped ? "partial_user_paused"
        : loginLimited ? "partial_login_required"
          : limit > 0 && comments.length >= limit ? "partial_limit_sample"
            : exhausted ? "complete_visible_comments_exhausted" : "partial_current_loaded";
      return { ok: true, post, comments, declared, completeness, rounds, doneReason: token.doneReason };
    } finally {
      token.running = false;
      if (commentRun === token) commentRun = null;
    }
  }

  async function autoLoadMore(rounds = 6) {
    const before = collectPage().records?.length || 0;
    for (let index = 0; index < Math.max(1, Math.min(12, Number(rounds || 6))); index += 1) {
      window.scrollBy({ top: Math.max(600, Math.floor(window.innerHeight * 0.9)), behavior: "auto" });
      await sleep(680);
    }
    const after = collectPage().records?.length || 0;
    return { ok: true, before, after, added: Math.max(0, after - before) };
  }

  function launcherLabels() {
    const scope = pageScope();
    if (scope === "post") return { main: "下载微博", quick: "下载一级评论" };
    if (scope === "profile") return { main: "批量下载", quick: "加载更多微博" };
    if (scope === "feed") return { main: "整理首页", quick: "加载更多微博" };
    if (scope === "search") return { main: "整理搜索结果", quick: "加载更多微博" };
    return null;
  }

  function ensureLauncherStyle() {
    if (document.getElementById("brandbai-weibo-launcher-style")) return;
    const style = document.createElement("style");
    style.id = "brandbai-weibo-launcher-style";
    style.textContent = `
      #${LAUNCHER_ID}{all:initial;box-sizing:border-box!important;position:fixed!important;z-index:2147483647!important;right:24px;top:112px;display:flex!important;align-items:center!important;gap:7px!important;font-family:"Microsoft YaHei","PingFang SC",sans-serif!important;filter:drop-shadow(0 8px 20px rgba(16,88,183,.28))!important;will-change:left,top!important;}
      #${LAUNCHER_ID}[data-dragging="1"]{filter:drop-shadow(0 10px 24px rgba(16,88,183,.34))!important;}
      #${LAUNCHER_ID} button{all:initial;box-sizing:border-box!important;height:42px!important;padding:0 13px 0 7px!important;display:inline-flex!important;align-items:center!important;gap:8px!important;border:1px solid #1677ff!important;border-radius:13px!important;background:#1677ff!important;color:#fff!important;font:700 13px/1 "Microsoft YaHei","PingFang SC",sans-serif!important;white-space:nowrap!important;cursor:pointer!important;box-shadow:0 8px 20px rgba(16,88,183,.22)!important;transition:transform .16s ease,filter .16s ease!important;}
      #${LAUNCHER_ID} button:hover{filter:brightness(1.1)!important;transform:translateY(-1px)!important;}
      #${LAUNCHER_ID} button:focus-visible{outline:3px solid rgba(84,185,255,.55)!important;outline-offset:3px!important;}
      #${LAUNCHER_ID} .brandbai-weibo-main{cursor:grab!important;touch-action:none!important;user-select:none!important;-webkit-user-select:none!important;}
      #${LAUNCHER_ID}[data-dragging="1"] .brandbai-weibo-main{cursor:grabbing!important;transform:none!important;filter:brightness(1.06)!important;}
      #${LAUNCHER_ID} img{width:28px!important;height:28px!important;display:block!important;flex:0 0 28px!important;border-radius:50%!important;object-fit:cover!important;}
      #${LAUNCHER_ID} .brandbai-weibo-free{font-size:10px!important;font-weight:500!important;color:#d7ecff!important;margin-left:1px!important;}
      #${LAUNCHER_ID} .brandbai-weibo-quick{height:38px!important;padding:0 12px!important;border-color:#bad8f7!important;background:#fff!important;color:#145da8!important;font-size:12px!important;box-shadow:0 6px 16px rgba(16,88,183,.18)!important;}
      #${LAUNCHER_ID} .brandbai-weibo-quick[data-state="working"]{border-color:#d79128!important;background:#fff7e8!important;color:#9a5b06!important;pointer-events:none!important;}
      #${LAUNCHER_ID} .brandbai-weibo-quick[data-state="success"]{border-color:#5ab99a!important;background:#ecfff8!important;color:#087f5b!important;}
      #${LAUNCHER_ID} .brandbai-weibo-quick[data-state="error"]{border-color:#e39aa3!important;background:#fff1f3!important;color:#a42b3a!important;}
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function restoreLauncherPosition(root) {
    if (root.dataset.positionRestored === "1") return;
    root.dataset.positionRestored = "1";
    chrome.storage.local.get(LAUNCHER_POSITION_KEY).then((result) => {
      const position = result?.[LAUNCHER_POSITION_KEY];
      if (!position || !Number.isFinite(position.left) || !Number.isFinite(position.top)) return;
      root.style.left = `${Math.max(8, Math.min(innerWidth - root.offsetWidth - 8, position.left))}px`;
      root.style.top = `${Math.max(8, Math.min(innerHeight - root.offsetHeight - 8, position.top))}px`;
      root.style.right = "auto";
    }).catch(() => {});
  }

  function resetQuickButton(button, delay = 0) {
    const apply = () => {
      const labels = launcherLabels();
      if (!labels || !button.isConnected) return;
      button.textContent = labels.quick;
      button.dataset.state = "idle";
      button.disabled = false;
    };
    if (delay) setTimeout(apply, delay);
    else apply();
  }

  async function runQuickAction(button) {
    if (quickActionBusy) return;
    if (!(await requireCurrentDisclosureConsent())) return;
    quickActionBusy = true;
    button.disabled = true;
    button.dataset.state = "working";
    try {
      if (pageScope() === "post") {
        button.textContent = "正在读取评论…";
        const collected = await collectComments(0);
        if (!collected?.ok) throw new Error(collected?.error || "微博评论读取失败");
        if (!collected.comments?.length) throw new Error("当前没有可导出的微博一级评论");
        button.textContent = "正在保存…";
        const exported = await chrome.runtime.sendMessage({
          type: "EXPORT_WEIBO_COMMENTS", scope: "post", page: currentPage(), post: collected.post,
          comments: collected.comments, completeness: collected.completeness
        });
        if (!exported?.ok) throw new Error(exported?.error || "微博评论导出失败");
        if (exported.downloadState === "interrupted") throw new Error(exported.downloadError || "评论文件下载中断");
        button.textContent = exported.downloadState === "complete"
          ? `已保存 ${exported.commentCount || collected.comments.length} 条`
          : `已开始下载 ${exported.commentCount || collected.comments.length} 条`;
      } else if (["profile", "feed", "search"].includes(pageScope())) {
        button.textContent = "正在低频加载…";
        const loaded = await autoLoadMore(6);
        button.textContent = loaded.added ? `新增 ${loaded.added} 条` : "当前没有新增";
        chrome.runtime.sendMessage({ type: "WEIBO_PAGE_CHANGED" }).catch(() => {});
      }
      button.dataset.state = "success";
      resetQuickButton(button, 3200);
    } catch (error) {
      button.textContent = clean(error?.message || error || "操作失败").slice(0, 18);
      button.dataset.state = "error";
      resetQuickButton(button, 5000);
    } finally {
      quickActionBusy = false;
      if (button.dataset.state === "working") resetQuickButton(button);
    }
  }

  function syncLauncher(root) {
    const labels = launcherLabels();
    if (!labels) {
      root.remove();
      return;
    }
    root.dataset.scope = pageScope();
    const main = root.querySelector(".brandbai-weibo-main");
    const label = root.querySelector(".brandbai-weibo-label");
    const quick = root.querySelector(".brandbai-weibo-quick");
    if (label) label.textContent = labels.main;
    if (main) {
      main.title = `按住可拖动位置；点击${labels.main}`;
      main.setAttribute("aria-label", `打开电商采集大师：${labels.main}`);
    }
    if (quick && quick.dataset.state !== "working") {
      quick.hidden = !disclosureAccepted;
      if (!["success", "error"].includes(quick.dataset.state)) resetQuickButton(quick);
      quick.setAttribute("aria-label", `BrandBAI：${labels.quick}`);
    }
  }

  function mountLauncher() {
    const labels = launcherLabels();
    const existing = document.getElementById(LAUNCHER_ID);
    if (!labels) {
      existing?.remove();
      return;
    }
    ensureLauncherStyle();
    if (existing) {
      syncLauncher(existing);
      return;
    }
    const root = document.createElement("div");
    root.id = LAUNCHER_ID;
    const main = document.createElement("button");
    main.type = "button";
    main.className = "brandbai-weibo-main";
    main.innerHTML = `<img src="${chrome.runtime.getURL("assets/brandbai-logo.png")}" alt="BrandBAI"><span class="brandbai-weibo-label"></span><span class="brandbai-weibo-free">免费</span>`;
    const quick = document.createElement("button");
    quick.type = "button";
    quick.className = "brandbai-weibo-quick";
    quick.dataset.state = "idle";
    root.append(main, quick);
    let drag = null;
    let suppressClick = false;
    main.addEventListener("pointerdown", (event) => {
      const rect = root.getBoundingClientRect();
      drag = { startX: event.clientX, startY: event.clientY, offsetX: event.clientX - rect.left, offsetY: event.clientY - rect.top, moved: false };
      root.dataset.dragging = "1";
      main.setPointerCapture(event.pointerId);
    });
    main.addEventListener("pointermove", (event) => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 5) return;
      drag.moved = true;
      root.style.left = `${Math.max(8, Math.min(innerWidth - root.offsetWidth - 8, event.clientX - drag.offsetX))}px`;
      root.style.top = `${Math.max(8, Math.min(innerHeight - root.offsetHeight - 8, event.clientY - drag.offsetY))}px`;
      root.style.right = "auto";
    });
    const finishDrag = () => {
      if (!drag) return;
      suppressClick = drag.moved;
      if (drag.moved) {
        const rect = root.getBoundingClientRect();
        chrome.storage.local.set({ [LAUNCHER_POSITION_KEY]: { left: rect.left, top: rect.top } }).catch(() => {});
      }
      drag = null;
      delete root.dataset.dragging;
    };
    main.addEventListener("pointerup", finishDrag);
    main.addEventListener("pointercancel", finishDrag);
    main.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      if (suppressClick) {
        suppressClick = false;
        return;
      }
      chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" }).catch(() => {});
    });
    quick.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      runQuickAction(quick).catch(() => {});
    });
    (document.body || document.documentElement).appendChild(root);
    restoreLauncherPosition(root);
    syncLauncher(root);
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    const run = async () => {
      switch (message?.type) {
        case "PING_WEIBO":
          return { ok: true, collectorBuild: COLLECTOR_BUILD, page: disclosureAccepted ? currentPage() : { platform: "weibo", pageType: pageScope(), url: location.href } };
        case "COLLECT_WEIBO_PAGE":
          if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
          return collectPage();
        case "COLLECT_WEIBO_COMMENTS":
          if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
          return collectComments(Number(message.limit || 0), { expectedPostId: message.expectedPostId });
        case "PAUSE_WEIBO_COMMENTS":
          if (commentRun) { commentRun.stopped = true; commentRun.doneReason = "user_paused"; }
          return { ok: true };
        case "AUTO_LOAD_MORE_WEIBO":
          if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
          return autoLoadMore(message.rounds);
        case "FETCH_WEIBO_PAGE_ASSET":
          if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
          return fetchWeiboPageAsset(message);
        case "REPORT_WEIBO_AVATAR_DEBUG": {
          const detail = message?.detail && typeof message.detail === "object" ? message.detail : {};
          const sanitized = {
            hasUrl: detail.hasUrl === true,
            host: clean(detail.host).slice(0, 120),
            path: clean(detail.path).slice(0, 240),
            ok: detail.ok === true,
            contentType: clean(detail.contentType).slice(0, 80),
            base64Chars: Math.max(0, Number(detail.base64Chars || 0)),
            bytes: Math.max(0, Number(detail.bytes || 0)),
            reason: clean(detail.reason).slice(0, 160)
          };
          console.info("[BrandBAI][微博主页头像]", clean(message.stage).slice(0, 64), sanitized);
          return { ok: true };
        }
        default:
          return null;
      }
    };
    run().then((response) => sendResponse(response)).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
    return true;
  });

  const urlWatcher = new MutationObserver(() => {
    if (location.href === lastUrl) return;
    lastUrl = location.href;
    if (commentRun) { commentRun.stopped = true; commentRun.doneReason = "page_changed"; }
    mountLauncher();
    chrome.runtime.sendMessage({ type: "WEIBO_PAGE_CHANGED" }).catch(() => {});
  });
  urlWatcher.observe(document.documentElement, { childList: true, subtree: true });

  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local" || !RuntimePolicy.consentStorageKeys().some((key) => Object.hasOwn(changes, key))) return;
    refreshDisclosurePolicy().then(mountLauncher).catch(() => {});
  });
  mountLauncher();
  setInterval(mountLauncher, 1500);
  refreshDisclosurePolicy().then(mountLauncher).catch(() => {});
})();
