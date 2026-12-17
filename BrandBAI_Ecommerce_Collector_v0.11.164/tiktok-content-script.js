(function installBrandbaiTiktokCollector() {
  "use strict";

  if (window.__BRANDBAI_TIKTOK_CONTENT_INSTALLED__) return;
  window.__BRANDBAI_TIKTOK_CONTENT_INSTALLED__ = true;

  const TiktokModel = globalThis.BrandbaiTiktokModel;
  const TranslationModel = globalThis.BrandbaiTranslationModel;
  const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
  const NETWORK_MESSAGE = "BRANDBAI_TIKTOK_NETWORK_JSON";
  const REPLAY_WORKS = "BRANDBAI_TIKTOK_REPLAY_WORKS";
  const STYLE_ID = "brandbai-tiktok-style";
  const ACTION_ID = "brandbai-tiktok-action";
  const MENU_ID = "brandbai-tiktok-menu";
  const MAX_DETAIL_HTML_BYTES = 12 * 1024 * 1024;
  const WORK_DISCOVERY_MESSAGE_TIMEOUT_MS = 6_000;
  const WORK_LOAD_MORE_HARD_DEADLINE_MS = 14_000;
  let lastContextKey = "";
  let commentRunToken = 0;
  let translationRunToken = 0;
  let commentActive = false;
  let terminalSeen = false;
  let refreshTimer = 0;
  const translatorPromises = new Map();
  const trackedTranslationResources = new Set();
  const pendingTranslationCreates = new Set();
  const destroyedTranslationResources = new WeakSet();
  const hydrationCaptureKeys = new Set();
  let disclosureAccepted = false;
  let mainBridgeInstalled = false;
  let autoLoadingWorks = false;

  function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

  async function sendRuntimeMessageWithTimeout(message, timeoutMs = WORK_DISCOVERY_MESSAGE_TIMEOUT_MS) {
    let timeoutId = 0;
    try {
      return await Promise.race([
        chrome.runtime.sendMessage(message)
          .then((response) => ({ response, timedOut: false }))
          .catch((error) => ({ response: { ok: false, error: error?.message || String(error) }, timedOut: false })),
        new Promise((resolve) => {
          timeoutId = setTimeout(() => resolve({ response: null, timedOut: true }), Math.max(250, timeoutMs));
        })
      ]);
    } finally {
      if (timeoutId) clearTimeout(timeoutId);
    }
  }

  function destroyTranslationResource(resource) {
    trackedTranslationResources.delete(resource);
    if (!resource || (typeof resource !== "object" && typeof resource !== "function")) return;
    if (destroyedTranslationResources.has(resource)) return;
    destroyedTranslationResources.add(resource);
    try {
      const result = resource.destroy?.();
      Promise.resolve(result).catch(() => {});
    } catch {}
  }

  function destroyAllTranslationResources() {
    for (const resource of trackedTranslationResources) destroyTranslationResource(resource);
    trackedTranslationResources.clear();
    for (const pending of pendingTranslationCreates) {
      Promise.resolve(pending).then(destroyTranslationResource).catch(() => {});
    }
    pendingTranslationCreates.clear();
    translatorPromises.clear();
  }

  async function refreshDisclosurePolicy() {
    const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
    const accepted = RuntimePolicy.isCurrentConsent(stored);
    const changed = accepted !== disclosureAccepted;
    disclosureAccepted = accepted;
    if (!accepted && changed) {
      commentActive = false;
      commentRunToken += 1;
      translationRunToken += 1;
      destroyAllTranslationResources();
    }
    if (accepted && changed) {
      const installed = await chrome.runtime.sendMessage({ type: "INSTALL_MAIN_BRIDGE", platform: "tiktok" }).catch(() => null);
      mainBridgeInstalled = Boolean(installed?.ok);
      captureDomWorks().catch(() => {});
      window.postMessage({ type: REPLAY_WORKS }, location.origin);
    }
    return accepted;
  }

  async function requireCurrentDisclosureConsent() {
    if (await refreshDisclosurePolicy()) return true;
    await openPanel();
    showProgress(RuntimePolicy.CONSENT_REQUIRED_ERROR, 5200);
    return false;
  }

  async function assertTranslationConsent(token) {
    const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
    if (token !== translationRunToken || !RuntimePolicy.isCurrentConsent(stored)) {
      throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
    }
  }

  async function createTrackedTranslationResource(create, token) {
    await assertTranslationConsent(token);
    const pending = Promise.resolve().then(create);
    pendingTranslationCreates.add(pending);
    try {
      const resource = await pending;
      if (resource && (typeof resource === "object" || typeof resource === "function")) {
        trackedTranslationResources.add(resource);
      }
      try {
        await assertTranslationConsent(token);
        return resource;
      } catch (error) {
        destroyTranslationResource(resource);
        throw error;
      }
    } finally {
      pendingTranslationCreates.delete(pending);
    }
  }

  async function runTrackedTranslationOperation(resource, token, operation) {
    try {
      await assertTranslationConsent(token);
      const result = await operation();
      await assertTranslationConsent(token);
      return result;
    } catch (error) {
      try {
        await assertTranslationConsent(token);
      } catch (consentError) {
        destroyTranslationResource(resource);
        throw consentError;
      }
      throw error;
    }
  }

  function pageSnapshot() {
    const context = TiktokModel.pageContext(location.href);
    const profileAvatarNode = context.pageType === "creator"
      ? document.querySelector('[data-e2e="user-avatar"] img, img[data-e2e="user-avatar"], [class*="ImgAvatar"]')
      : null;
    const profileAvatarUrl = context.pageType === "creator"
      ? [
          document.querySelector('meta[property="og:image"]')?.content,
          profileAvatarNode?.currentSrc || profileAvatarNode?.src
        ].map((value) => String(value || "").trim())
          .find((value) => RuntimePolicy.isAllowedMediaUrl(value, "tiktok")) || ""
      : "";
    const profileDisplayName = context.pageType === "creator"
      ? TiktokModel.asText(document.querySelector('[data-e2e="user-title"], h1')?.textContent)
      : "";
    return {
      platform: "tiktok",
      url: location.href,
      title: TiktokModel.contentTitle(document.title),
      awemeId: context.itemId,
      itemId: context.itemId,
      pageType: context.pageType,
      contextType: context.pageType,
      contextUrl: context.contextUrl || location.href,
      keyword: context.keyword,
      searchTab: context.searchTab || "",
      authorHandle: context.authorHandle || "",
      profileAvatarUrl,
      profileDisplayName,
      capturing: commentActive
    };
  }

  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      #${ACTION_ID}{position:fixed;z-index:2147483000;top:88px;right:24px;display:flex;align-items:center;gap:8px;font-family:Arial,"Microsoft YaHei",sans-serif}
      #${ACTION_ID} button,.brandbai-tiktok-card-action button{border:1px solid rgba(56,189,248,.72);background:#071019;color:#fff;box-shadow:0 8px 24px rgba(0,0,0,.28);cursor:pointer}
      #${ACTION_ID}>button{height:42px;border-radius:22px;padding:0 16px 0 8px;display:flex;align-items:center;gap:8px;font-weight:700;font-size:14px}
      #${ACTION_ID} img,.brandbai-tiktok-card-action img{width:28px;height:28px;border-radius:50%}
      #${MENU_ID}{position:absolute;top:48px;right:0;width:260px;max-width:calc(100vw - 32px);padding:8px;border-radius:12px;background:#111827;border:1px solid rgba(255,255,255,.14);box-shadow:0 18px 50px rgba(0,0,0,.42);display:grid;gap:4px}
      #${MENU_ID}[hidden]{display:none}
      #${MENU_ID} button{height:38px;border:0;border-radius:8px;padding:0 12px;text-align:left;white-space:nowrap;background:transparent;box-shadow:none}
      #${MENU_ID} button:not(:disabled):hover{background:#1f6feb}
      #${MENU_ID} .local{color:#67e8f9}
      #${MENU_ID} .paid{color:#a6afbd;opacity:1;cursor:not-allowed;background:rgba(255,255,255,.025)}
      .brandbai-tiktok-card-action{position:absolute;z-index:50;left:10px;top:10px;display:none;align-items:center;gap:6px}
      *:hover>.brandbai-tiktok-card-action,.brandbai-tiktok-card-action:focus-within{display:flex}
      .brandbai-tiktok-card-action button{height:34px;border-radius:17px;padding:0 10px;display:flex;align-items:center;gap:6px;font-size:12px;font-weight:700}
      .brandbai-tiktok-card-action img{width:24px;height:24px}
      #brandbai-tiktok-comment-progress{position:fixed;z-index:2147482999;right:24px;top:142px;max-width:360px;padding:10px 12px;border-radius:10px;background:#111827;color:#fff;font:13px/1.45 Arial,"Microsoft YaHei",sans-serif;box-shadow:0 12px 32px rgba(0,0,0,.35);display:flex;align-items:center;gap:10px}
      #brandbai-tiktok-comment-progress>span{flex:1;min-width:0}
      #brandbai-tiktok-comment-progress>button{flex:none;border:1px solid rgba(103,232,249,.72);border-radius:8px;background:#0f2d3d;color:#a5f3fc;padding:6px 8px;cursor:pointer;font:12px Arial,"Microsoft YaHei",sans-serif}
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function workFromAnchor(anchor, rank) {
    const href = anchor.href || anchor.getAttribute("href") || "";
    const match = href.match(/\/@([^/?#]+)\/(video|photo)\/(\d{8,})/);
    if (!match) return null;
    const card = anchor.closest('[data-e2e*="search" i],[data-e2e*="user-post" i],[data-e2e*="feed" i],article,li') || anchor.parentElement || anchor;
    const image = card.querySelector("img") || anchor.querySelector("img");
    const visible = (card.innerText || image?.alt || anchor.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
    const title = image?.alt || visible;
    const playCountNode = anchor.querySelector('[data-e2e="video-views"],strong.video-count,[class*="StrongVideoCount"]')
      || card.querySelector('[data-e2e="video-views"],strong.video-count,[class*="StrongVideoCount"]');
    const playCountText = (playCountNode?.textContent || "").replace(/\s+/g, " ").trim();
    const playCount = /^\d+(?:\.\d+)?[KMB]?$/i.test(playCountText) ? playCountText : "";
    const coverUrl = image?.currentSrc || image?.src || "";
    return {
      awemeId: match[3], itemId: match[3], contentType: match[2], type: match[2] === "photo" ? "图文" : "视频",
      authorHandle: match[1], author: match[1], title: title.slice(0, 600),
      sourceUrl: `https://www.tiktok.com/@${match[1]}/${match[2]}/${match[3]}`,
      coverUrl,
      imageCandidates: match[2] === "photo" && coverUrl ? [[coverUrl]] : [],
      imageCompleteness: match[2] === "photo" && coverUrl ? "visible_preview_only" : "",
      isPinned: /(?:已置顶|Pinned)/i.test(visible),
      playCount, rank, card
    };
  }

  function detailGalleryImageCandidates(detailDocument = document) {
    if (!detailDocument?.querySelector) return [];
    const gallery = detailDocument.querySelector('section[aria-label="全屏观看"],section[data-e2e="feed-video"]');
    if (!gallery) return [];
    const bySource = new Map();
    for (const image of Array.from(gallery.querySelectorAll("img"))) {
      const sources = [
        image.currentSrc,
        image.src,
        image.getAttribute?.("src"),
        image.getAttribute?.("data-src")
      ];
      for (const value of sources) {
        const safe = TiktokModel.safeMediaUrl(value);
        if (!safe) continue;
        let key = safe;
        try {
          const parsed = new URL(safe);
          key = `${parsed.hostname}${parsed.pathname.split("~tplv-")[0]}`;
        } catch { /* safeMediaUrl already validated the URL */ }
        if (!bySource.has(key)) bySource.set(key, [safe]);
      }
    }
    return Array.from(bySource.values());
  }

  function visibleDomWorks() {
    const anchors = Array.from(document.querySelectorAll('a[href*="/video/"],a[href*="/photo/"]'));
    const seen = new Set();
    const works = [];
    anchors.forEach((anchor) => {
      const work = workFromAnchor(anchor, works.length + 1);
      if (!work || seen.has(work.awemeId)) return;
      seen.add(work.awemeId);
      works.push(work);
      mountCardAction(work.card, work);
    });
    const current = pageSnapshot();
    if (current.itemId && !seen.has(current.itemId)) {
      const active = document.querySelector('section[aria-label="全屏观看"],section[data-e2e="feed-video"],article');
      const title = TiktokModel.detailContentTitle(active);
      const isPhoto = /\/photo\//.test(location.pathname);
      const galleryImages = isPhoto ? detailGalleryImageCandidates(document) : [];
      const cover = galleryImages[0]?.[0] || active?.querySelector("img")?.currentSrc || active?.querySelector("img")?.src || "";
      works.unshift({
        awemeId: current.itemId, itemId: current.itemId,
        contentType: isPhoto ? "photo" : "video",
        type: isPhoto ? "图文" : "视频",
        authorHandle: current.authorHandle, author: current.authorHandle, title,
        sourceUrl: TiktokModel.canonicalItemUrl({ itemId: current.itemId, authorHandle: current.authorHandle, contentType: isPhoto ? "photo" : "video" }),
        coverUrl: cover,
        imageCandidates: isPhoto ? (galleryImages.length ? galleryImages : cover ? [[cover]] : []) : [],
        imageCompleteness: isPhoto && galleryImages.length ? "visible_dom_full" : isPhoto && cover ? "visible_preview_only" : "",
        isPinned: false, diggCount: "", rank: 1, card: active
      });
    }
    return works;
  }

  async function captureHydrationWorks(page) {
    if (!disclosureAccepted) return 0;
    const nodes = [
      document.getElementById("__UNIVERSAL_DATA_FOR_REHYDRATION__"),
      document.getElementById("SIGI_STATE"),
      document.getElementById("__NEXT_DATA__")
    ].filter(Boolean);
    let found = 0;
    for (const node of nodes) {
      const text = node.textContent || "";
      const key = `${page.contextUrl}|${node.id}|${text.length}`;
      if (hydrationCaptureKeys.has(key)) continue;
      const items = TiktokModel.hydrationItems(text, page.pageType === "work" ? page.itemId : "");
      if (!items.length) continue;
      const response = await chrome.runtime.sendMessage({
        type: "CAPTURE_WORK_PAYLOAD",
        url: page.url,
        payload: { items },
        page,
        capturedAt: new Date().toISOString()
      }).catch(() => null);
      if (response?.ok) {
        hydrationCaptureKeys.add(key);
        found += Number(response.found || 0);
      }
    }
    return found;
  }

  function workHasRequestedAssets(work, options = {}) {
    if (!work) return false;
    if (work.type === "图文" && options.images !== false
      && (!work.imageCandidates?.length || work.imageCompleteness === "visible_preview_only")) return false;
    if (work.type !== "图文" && options.video !== false && !work.videoVariants?.length) return false;
    if (options.cover && !work.coverCandidates?.length) return false;
    if (options.audio && work.type !== "图文" && !work.videoVariants?.length) return false;
    return true;
  }

  function tiktokWorkTarget(target) {
    const itemId = TiktokModel.asText(target?.awemeId || target?.itemId);
    const sourceUrl = TiktokModel.canonicalItemUrl({
      itemId,
      authorHandle: target?.authorHandle,
      contentType: target?.type
    });
    if (!sourceUrl || TiktokModel.itemIdFromUrl(sourceUrl) !== itemId) return null;
    const parsed = RuntimePolicy.parseHttpsUrl(sourceUrl);
    if (parsed.hostname !== "www.tiktok.com" || parsed.username || parsed.password) return null;
    return { itemId, sourceUrl: parsed.href };
  }

  function hydrationItemsFromDocument(detailDocument, itemId) {
    if (!detailDocument) return [];
    const nodes = [
      detailDocument.getElementById("__UNIVERSAL_DATA_FOR_REHYDRATION__"),
      detailDocument.getElementById("SIGI_STATE"),
      detailDocument.getElementById("__NEXT_DATA__")
    ].filter(Boolean);
    const items = [];
    for (const node of nodes) items.push(...TiktokModel.hydrationItems(node.textContent || "", itemId));
    return items;
  }

  async function saveTiktokHydration(target, url, items) {
    if (!items?.length) return 0;
    const page = { ...pageSnapshot(), sourceRank: Number(target?.sourceRank) || 0 };
    const saved = await chrome.runtime.sendMessage({
      type: "CAPTURE_WORK_PAYLOAD",
      url,
      payload: { items },
      page,
      capturedAt: new Date().toISOString()
    }).catch(() => null);
    return Number(saved?.found || 0);
  }

  async function saveTiktokDomGallery(target, url, galleryImages) {
    if (!galleryImages?.length) return 0;
    const page = { ...pageSnapshot(), sourceRank: Number(target?.sourceRank) || 0 };
    const saved = await chrome.runtime.sendMessage({
      type: "CAPTURE_DOM_WORKS",
      page,
      works: [{
        awemeId: target.awemeId || target.itemId,
        itemId: target.itemId || target.awemeId,
        contentType: "photo",
        type: "图文",
        authorHandle: target.authorHandle,
        author: target.author,
        title: target.title,
        sourceUrl: url,
        coverUrl: galleryImages[0]?.[0] || "",
        imageCandidates: galleryImages,
        imageCompleteness: "visible_dom_full",
        rank: Number(target?.sourceRank) || 0
      }]
    }).catch(() => null);
    return Number(saved?.found || 0);
  }

  async function requestedAssetsAvailable(itemId, options) {
    const listed = await chrome.runtime.sendMessage({ type: "LIST_WORKS" }).catch(() => null);
    return workHasRequestedAssets((listed?.works || []).find((work) => work.awemeId === itemId), options);
  }

  async function fetchTiktokDetailApiHydration(target) {
    const itemTarget = tiktokWorkTarget(target);
    if (!itemTarget || location.hostname !== "www.tiktok.com") return 0;
    const detailUrl = new URL("/api/item/detail/", location.origin);
    detailUrl.searchParams.set("itemId", itemTarget.itemId);
    const response = await fetch(detailUrl.href, {
      method: "GET",
      headers: { accept: "application/json" },
      credentials: "include",
      cache: "no-store",
      redirect: "follow"
    });
    if (!response.ok) return 0;
    const responseUrl = RuntimePolicy.parseHttpsUrl(response.url || detailUrl.href);
    if (responseUrl.hostname !== "www.tiktok.com" || responseUrl.pathname !== "/api/item/detail/") return 0;
    if (responseUrl.searchParams.get("itemId") !== itemTarget.itemId) return 0;
    const payload = await response.json().catch(() => null);
    const items = TiktokModel.findWorkItems(payload, { maxItems: 20 }).filter((item) =>
      TiktokModel.normalizeWork(item)?.awemeId === itemTarget.itemId
    );
    return saveTiktokHydration(target, responseUrl.href, items);
  }

  async function fetchTiktokWorkHydration(target) {
    const itemTarget = tiktokWorkTarget(target);
    if (!itemTarget) return 0;
    const parsed = RuntimePolicy.parseHttpsUrl(itemTarget.sourceUrl);
    const response = await fetch(parsed.href, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      redirect: "follow"
    });
    if (!response.ok) return 0;
    const responseUrl = RuntimePolicy.parseHttpsUrl(response.url || parsed.href);
    if (responseUrl.hostname !== "www.tiktok.com" || TiktokModel.itemIdFromUrl(responseUrl.href) !== itemTarget.itemId) return 0;
    const declaredLength = Number(response.headers.get("content-length"));
    if (Number.isFinite(declaredLength) && declaredLength > MAX_DETAIL_HTML_BYTES) return 0;
    const html = await response.text();
    if (!html || html.length > MAX_DETAIL_HTML_BYTES) return 0;
    const detailDocument = new DOMParser().parseFromString(html, "text/html");
    const items = hydrationItemsFromDocument(detailDocument, itemTarget.itemId);
    const hydrationFound = await saveTiktokHydration(target, responseUrl.href, items);
    const galleryFound = await saveTiktokDomGallery(target, responseUrl.href, detailGalleryImageCandidates(detailDocument));
    return Math.max(hydrationFound, galleryFound);
  }

  async function frameTiktokWorkHydration(target) {
    const itemTarget = tiktokWorkTarget(target);
    if (!itemTarget) return 0;
    return new Promise((resolve) => {
      const frame = document.createElement("iframe");
      let finished = false;
      const finish = (found = 0) => {
        if (finished) return;
        finished = true;
        clearTimeout(timeoutId);
        frame.remove();
        resolve(found);
      };
      const timeoutId = setTimeout(() => finish(0), 15000);
      frame.setAttribute("aria-hidden", "true");
      frame.style.cssText = "position:fixed;width:1280px;height:900px;left:-99999px;top:-99999px;opacity:0;pointer-events:none";
      frame.addEventListener("load", () => {
        setTimeout(async () => {
          try {
            const frameUrl = RuntimePolicy.parseHttpsUrl(frame.contentWindow?.location?.href || "");
            if (frameUrl.hostname !== "www.tiktok.com" || TiktokModel.itemIdFromUrl(frameUrl.href) !== itemTarget.itemId) return finish(0);
            const items = hydrationItemsFromDocument(frame.contentDocument, itemTarget.itemId);
            const hydrationFound = await saveTiktokHydration(target, frameUrl.href, items);
            let galleryImages = [];
            let stableRounds = 0;
            for (let round = 0; round < 24; round += 1) {
              const current = detailGalleryImageCandidates(frame.contentDocument);
              if (current.length > galleryImages.length) {
                galleryImages = current;
                stableRounds = 0;
              } else if (current.length && current.length === galleryImages.length) {
                stableRounds += 1;
              }
              if (galleryImages.length && stableRounds >= 3) break;
              await sleep(250);
            }
            const galleryFound = await saveTiktokDomGallery(target, frameUrl.href, galleryImages);
            finish(Math.max(hydrationFound, galleryFound));
          } catch {
            finish(0);
          }
        }, 1800);
      }, { once: true });
      frame.src = itemTarget.sourceUrl;
      (document.body || document.documentElement).appendChild(frame);
    });
  }

  async function hydrateTiktokWorksForDownload(targets = [], options = {}) {
    if (!(await requireCurrentDisclosureConsent())) return { ok: false, found: 0 };
    await captureDomWorks();
    window.postMessage({ type: REPLAY_WORKS }, location.origin);
    await sleep(300);
    const listed = await chrome.runtime.sendMessage({ type: "LIST_WORKS" }).catch(() => null);
    const currentById = new Map((listed?.works || []).map((work) => [work.awemeId, work]));
    let found = 0;
    for (const target of (targets || []).slice(0, 50)) {
      const itemId = TiktokModel.asText(target?.awemeId || target?.itemId);
      if (!itemId || workHasRequestedAssets(currentById.get(itemId), options)) continue;
      if (!(await refreshDisclosurePolicy())) break;
      let hydrated = await fetchTiktokDetailApiHydration(target).catch(() => 0);
      let complete = await requestedAssetsAvailable(itemId, options);
      if (!complete) {
        hydrated = Math.max(hydrated, await fetchTiktokWorkHydration(target).catch(() => 0));
        complete = await requestedAssetsAvailable(itemId, options);
      }
      if (!complete) hydrated = Math.max(hydrated, await frameTiktokWorkHydration(target).catch(() => 0));
      found += hydrated;
      await sleep(240);
    }
    return { ok: true, found };
  }

  async function captureDomWorks() {
    if (!disclosureAccepted) return [];
    const page = pageSnapshot();
    const works = visibleDomWorks();
    await captureHydrationWorks(page);
    await chrome.runtime.sendMessage({
      type: "CAPTURE_DOM_WORKS", page,
      works: works.map(({ card, ...work }) => work)
    }).catch(() => {});
    return works;
  }

  function tiktokWorkScrollTarget() {
    const root = document.scrollingElement;
    if (root && root.scrollHeight > root.clientHeight + 240) return root;
    return Array.from(document.querySelectorAll("main,section,div"))
      .filter((node) => !node.closest('[id^="brandbai-"]'))
      .filter((node) => {
        const style = getComputedStyle(node);
        return /(auto|scroll)/.test(style.overflowY)
          && node.clientHeight > window.innerHeight * .45
          && node.scrollHeight > node.clientHeight + 240;
      })
      .sort((left, right) => (right.scrollHeight - right.clientHeight) - (left.scrollHeight - left.clientHeight))[0] || null;
  }

  async function autoLoadMoreWorks(rounds = 6) {
    if (autoLoadingWorks) throw new Error("当前 TikTok 页面正在加载更多作品，请稍候");
    const snapshot = pageSnapshot();
    if (!["creator", "search", "feed"].includes(snapshot.pageType)) {
      throw new Error("请在 TikTok 首页、达人主页或搜索结果页使用加载更多");
    }
    const target = tiktokWorkScrollTarget();
    if (!target) throw new Error("当前页面没有可继续滚动的作品列表");

    const beforeResult = await sendRuntimeMessageWithTimeout({ type: "LIST_WORKS" }, 2_500);
    const beforeCount = beforeResult.response?.works?.length || 0;
    const initialTop = target.scrollTop;
    const discovered = new Map();
    const rememberVisibleWorks = () => {
      const visible = visibleDomWorks();
      for (const work of visible) discovered.set(work.awemeId, work);
      return visible.length;
    };
    rememberVisibleWorks();

    let previousCount = discovered.size;
    let noGrowthRounds = 0;
    let stopReason = "round_limit";
    const safeRounds = Math.min(12, Math.max(1, Number(rounds) || 6));
    const deadlineAt = Date.now() + WORK_LOAD_MORE_HARD_DEADLINE_MS;
    autoLoadingWorks = true;
    try {
      try {
        for (let index = 0; index < safeRounds; index += 1) {
          if (Date.now() >= deadlineAt) {
            stopReason = "deadline";
            break;
          }
          chrome.runtime.sendMessage({
            type: "WORK_LOAD_MORE_PROGRESS",
            platform: "tiktok",
            stage: "scroll",
            round: index + 1,
            rounds: safeRounds
          }).catch(() => {});
          const maxTop = Math.max(0, target.scrollHeight - target.clientHeight);
          const nextTop = Math.min(maxTop, target.scrollTop + Math.max(620, target.clientHeight * .82));
          target.scrollTo({ top: nextTop, behavior: "smooth" });
          await sleep(720);
          rememberVisibleWorks();
          await sleep(180);
          const currentCount = discovered.size;
          noGrowthRounds = currentCount > previousCount ? 0 : noGrowthRounds + 1;
          previousCount = currentCount;
          const atBottom = target.scrollTop >= target.scrollHeight - target.clientHeight - 8;
          if (atBottom) {
            stopReason = "bottom";
            break;
          }
          if (noGrowthRounds >= 3) {
            stopReason = "no_growth";
            break;
          }
        }
      } finally {
        target.scrollTo({ top: initialTop, behavior: "auto" });
        await sleep(220);
      }

      rememberVisibleWorks();
      chrome.runtime.sendMessage({
        type: "WORK_LOAD_MORE_PROGRESS",
        platform: "tiktok",
        stage: "saving",
        rounds: safeRounds
      }).catch(() => {});
      const captureResult = await sendRuntimeMessageWithTimeout({
        type: "CAPTURE_DOM_WORKS",
        page: snapshot,
        works: Array.from(discovered.values(), ({ card, ...work }) => work)
      });
      const afterResult = await sendRuntimeMessageWithTimeout({ type: "LIST_WORKS" }, 2_500);
      const total = afterResult.response?.works?.length || beforeCount;
      const timedOut = beforeResult.timedOut
        || captureResult.timedOut
        || captureResult.response?.ok === false
        || afterResult.timedOut;
      return {
        ok: true,
        before: beforeCount,
        total,
        added: Math.max(0, total - beforeCount),
        pageFound: discovered.size,
        stopReason,
        timedOut,
        error: captureResult.response?.error || ""
      };
    } finally {
      autoLoadingWorks = false;
    }
  }

  function itemPageState() {
    const page = pageSnapshot();
    if (page.pageType !== "work" || !page.itemId) return "unknown";
    const hasWorkSurface = Boolean(document.querySelector([
      'video', '[data-e2e="browse-video-desc"]', '[data-e2e="video-desc"]',
      'section[data-e2e="feed-video"]', 'section[aria-label="全屏观看"]',
      '[class*="DivVideoContainer"]', '[class*="DivPhotoModeContainer"]'
    ].join(",")));
    if (hasWorkSurface) return "available";
    const genericTitle = /^(TikTok(?:\s*-\s*Make Your Day)?|TikTok - Make Your Day)$/i.test((document.title || "").trim());
    const unavailableText = Array.from(document.querySelectorAll("h1,h2,[role=alert]")).some((node) =>
      /(?:video|post).*(?:unavailable|not available)|内容不存在|视频不可用|无法观看/i.test(node.textContent || "")
    );
    if (unavailableText) return "unavailable";
    if (document.readyState === "complete" && genericTitle) return "blank";
    return "unknown";
  }

  async function captureDomWorksWithRetry(expectedIds = [], attempts = 4) {
    const expected = new Set((expectedIds || []).filter(Boolean));
    let lastWorks = [];
    for (let attempt = 1; attempt <= Math.max(1, attempts); attempt += 1) {
      lastWorks = await captureDomWorks();
      window.postMessage({ type: REPLAY_WORKS }, location.origin);
      await sleep(attempt === 1 ? 350 : 650);
      const listed = await chrome.runtime.sendMessage({ type: "LIST_WORKS" }).catch(() => null);
      const recognized = new Set((listed?.works || []).map((row) => row.awemeId));
      if (!expected.size || Array.from(expected).every((id) => recognized.has(id))) return lastWorks;
    }
    return lastWorks;
  }

  function syncContext() {
    if (!disclosureAccepted) return;
    const page = pageSnapshot();
    const key = `${page.contextType}|${page.contextUrl}`;
    if (key !== lastContextKey) {
      lastContextKey = key;
      chrome.runtime.sendMessage({ type: "SYNC_PAGE_CONTEXT", page }).catch(() => {});
    }
  }

  async function openPanel() {
    const response = await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" });
    if (!response?.ok) throw new Error(response?.error || "BrandBAI 侧边栏打开失败");
    return response;
  }

  async function download(ids, options, mode) {
    const pageState = itemPageState();
    if (["blank", "unavailable"].includes(pageState)) {
      throw new Error(pageState === "blank" ? "当前链接只返回 TikTok 空白页，未把未知内容当作可下载作品" : "当前作品页面已明确不可用");
    }
    await captureDomWorksWithRetry(ids);
    const response = await chrome.runtime.sendMessage({
      type: "DOWNLOAD_WORKS", tabId: undefined, pageType: pageSnapshot().contextType,
      awemeIds: ids, options, mode
    });
    if (!response?.ok) throw new Error(response?.error || "下载任务创建失败");
    if (!response.packaging && !Number(response.filesQueued || 0)) {
      throw new Error("当前详情页没有返回可下载文件；请刷新页面后重试，若仍失败请记录为页面兼容问题");
    }
    const issueCount = Number(response.failures?.length || 0) + Number(response.unavailable?.length || 0);
    const message = response.packaging
      ? "正在创建 ZIP，可在侧栏查看进度。"
      : issueCount
        ? `任务 ${response.jobId || ""}：已获取 ${response.completedFiles || 0} 个文件，另有 ${issueCount} 项失败或不可用。保存目录：${response.folder || "Chrome 默认下载目录"}`
        : response.completionStatus === "pending"
          ? `任务 ${response.jobId || ""}：已启动 ${response.filesQueued || 0} 个文件下载，${response.pendingFiles || 0} 个仍在下载。保存目录：${response.folder || "Chrome 默认下载目录"}`
          : `任务 ${response.jobId || ""}：已确认完成 ${response.completedFiles || response.filesQueued || 0} 个文件。保存目录：${response.folder || "Chrome 默认下载目录"}`;
    showProgress(message, issueCount ? 10000 : 7000, response.firstDownloadId ? {
      label: "显示文件", onClick: () => chrome.runtime.sendMessage({ type: "SHOW_DOWNLOAD", downloadId: response.firstDownloadId })
    } : null);
    if (response.packaging) await openPanel().catch(() => {});
  }

  async function exportData(ids) {
    await captureDomWorksWithRetry(ids);
    const response = await chrome.runtime.sendMessage({ type: "EXPORT_WORKS", awemeIds: ids });
    if (!response?.ok) throw new Error(response?.error || "作品数据导出失败");
    const stateText = response.downloadState === "complete" ? "已确认保存完成" : "已交给 Chrome 下载";
    showProgress(`${stateText}：${response.filename}`, 7000, response.downloadId ? {
      label: "显示文件", onClick: () => chrome.runtime.sendMessage({ type: "SHOW_DOWNLOAD", downloadId: response.downloadId })
    } : null);
  }

  function translationDownloadProgress(prefix) {
    return (monitor) => monitor.addEventListener("downloadprogress", (event) => {
      const percent = Math.max(0, Math.min(100, Math.round(Number(event.loaded || 0) * 100)));
      showProgress(`${prefix}：${percent}%`);
    });
  }

  function likelyLocalSource(texts) {
    for (const value of texts || []) {
      const text = TranslationModel.asText(value);
      if (TranslationModel.isNonLinguistic(text)) continue;
      if (/\p{Script=Han}/u.test(text)) return "zh";
      if (/[A-Za-z]{3,}/.test(text)) return "en";
    }
    return "";
  }

  async function prepareTranslationRuntime(hintTexts = [], token) {
    await assertTranslationConsent(token);
    const Detector = globalThis.LanguageDetector;
    const LocalTranslator = globalThis.Translator;
    if (!TranslationModel || typeof Detector?.create !== "function" || typeof LocalTranslator?.create !== "function") {
      throw new Error("当前 Chrome 未提供本机翻译能力；原文下载仍可正常使用。请升级桌面版 Chrome 后重试");
    }
    showProgress("正在准备 Chrome 本机语言模型……");
    const detectorPromise = createTrackedTranslationResource(() => Detector.create({
      monitor: translationDownloadProgress("正在下载本机语言识别模型")
    }), token).catch((error) => ({ __brandbaiTranslationError: error }));
    const likelySource = likelyLocalSource(hintTexts);
    const pairs = likelySource === "en" ? [["en", "zh"]] : likelySource === "zh" ? [["zh", "en"]] : [];
    for (const [sourceLanguage, targetLanguage] of pairs) {
      const key = `${sourceLanguage}>${targetLanguage}`;
      if (!translatorPromises.has(key)) {
        translatorPromises.set(key, createTrackedTranslationResource(() => LocalTranslator.create({
          sourceLanguage,
          targetLanguage,
          monitor: translationDownloadProgress(`正在下载 ${sourceLanguage}→${targetLanguage} 本机翻译模型`)
        }), token).catch((error) => ({ __brandbaiTranslationError: error })));
      }
    }
    return { detectorPromise, LocalTranslator };
  }

  async function translatorFor(runtime, sourceLanguage, targetLanguage, token) {
    await assertTranslationConsent(token);
    const key = `${sourceLanguage}>${targetLanguage}`;
    if (!translatorPromises.has(key)) {
      translatorPromises.set(key, createTrackedTranslationResource(() => runtime.LocalTranslator.create({
        sourceLanguage,
        targetLanguage,
        monitor: translationDownloadProgress(`正在下载 ${sourceLanguage}→${targetLanguage} 本机翻译模型`)
      }), token).catch((error) => ({ __brandbaiTranslationError: error })));
    }
    const pending = translatorPromises.get(key);
    let translator = null;
    try {
      translator = await pending;
      await assertTranslationConsent(token);
      if (translator?.__brandbaiTranslationError) throw translator.__brandbaiTranslationError;
      return translator;
    } catch (error) {
      destroyTranslationResource(translator);
      if (translatorPromises.get(key) === pending) translatorPromises.delete(key);
      throw error;
    }
  }

  async function translateProtectedText(runtime, text, sourceLanguage, targetLanguage, token) {
    await assertTranslationConsent(token);
    const translator = await translatorFor(runtime, sourceLanguage, targetLanguage, token);
    const output = [];
    for (const part of TranslationModel.splitProtectedText(text)) {
      await assertTranslationConsent(token);
      if (!part.translate || TranslationModel.isNonLinguistic(part.text)) output.push(part.text);
      else {
        const translated = await runTrackedTranslationOperation(
          translator,
          token,
          () => translator.translate(part.text)
        );
        output.push(translated);
      }
    }
    return output.join("").trim();
  }

  async function translateEvidenceText(runtime, detector, sourceText, token) {
    await assertTranslationConsent(token);
    const text = TranslationModel.asText(sourceText);
    const generatedAt = new Date().toISOString();
    if (TranslationModel.isNonLinguistic(text)) {
      return TranslationModel.emptyRecord(text, {
        translationStatus: "skipped_nonlinguistic",
        translationGeneratedAt: generatedAt
      });
    }
    const detections = await runTrackedTranslationOperation(detector, token, () => detector.detect(text));
    const best = Array.isArray(detections) ? detections[0] : null;
    const sourceLanguage = TranslationModel.normalizeLanguage(best?.detectedLanguage);
    const confidence = Number(best?.confidence);
    const record = TranslationModel.emptyRecord(text, {
      detectedLanguage: sourceLanguage,
      languageConfidence: Number.isFinite(confidence) ? confidence : null,
      translationZh: sourceLanguage === "zh" ? text : "",
      translationEn: sourceLanguage === "en" ? text : "",
      translationGeneratedAt: generatedAt
    });
    const targets = TranslationModel.translationTargets(sourceLanguage);
    if (!targets.length) return { ...record, translationStatus: "language_undetermined" };
    let succeeded = 0;
    for (const targetLanguage of targets) {
      try {
        const translated = await translateProtectedText(runtime, text, sourceLanguage, targetLanguage, token);
        if (targetLanguage === "zh") record.translationZh = translated;
        if (targetLanguage === "en") record.translationEn = translated;
        succeeded += 1;
      } catch (error) {
        record.translationError = error?.message || String(error);
      }
    }
    record.translationStatus = succeeded === targets.length
      ? (Number.isFinite(confidence) && confidence < 0.55 ? "translated_local_low_confidence" : "translated_local")
      : succeeded ? "partial_translation" : "translation_failed";
    return record;
  }

  async function loadTranslationCache() {
    const stored = await chrome.storage.local.get(TranslationModel.CACHE_KEY);
    return stored[TranslationModel.CACHE_KEY] || {};
  }

  async function saveTranslationCache(cache, token) {
    await assertTranslationConsent(token);
    const entries = Object.entries(cache);
    if (entries.length > 1200) {
      entries.sort((left, right) => String(right[1]?.translationGeneratedAt || "").localeCompare(String(left[1]?.translationGeneratedAt || "")));
      cache = Object.fromEntries(entries.slice(0, 1200));
    }
    await assertTranslationConsent(token);
    const response = await chrome.runtime.sendMessage({ type: "SAVE_TRANSLATION_CACHE_LOCAL", cache });
    if (!response?.ok) throw new Error(response?.error || RuntimePolicy.CONSENT_REQUIRED_ERROR);
    await assertTranslationConsent(token);
  }

  async function translateRecords(runtime, rows, textOf, label, token) {
    await assertTranslationConsent(token);
    const detector = await runtime.detectorPromise;
    await assertTranslationConsent(token);
    if (detector?.__brandbaiTranslationError) throw detector.__brandbaiTranslationError;
    const cache = await loadTranslationCache();
    let generated = 0;
    for (let index = 0; index < rows.length; index += 1) {
      await assertTranslationConsent(token);
      const text = TranslationModel.asText(textOf(rows[index]));
      if (!text) continue;
      const key = TranslationModel.recordCacheKey(text);
      if (!TranslationModel.isUsableRecord(cache[key], text)) {
        cache[key] = await translateEvidenceText(runtime, detector, text, token);
        await assertTranslationConsent(token);
        generated += 1;
      }
      showProgress(`本机翻译${label}：${index + 1}/${rows.length}`);
    }
    await saveTranslationCache(cache, token);
    return generated;
  }

  async function translateWorksAndExport(ids, runtime, token) {
    await assertTranslationConsent(token);
    await captureDomWorks();
    await assertTranslationConsent(token);
    window.postMessage({ type: REPLAY_WORKS }, location.origin);
    await sleep(350);
    await assertTranslationConsent(token);
    const listed = await chrome.runtime.sendMessage({ type: "LIST_WORKS" });
    await assertTranslationConsent(token);
    if (!listed?.ok) throw new Error(listed?.error || "未能读取作品文案");
    const selected = (listed.works || []).filter((work) => ids.includes(work.awemeId));
    if (!selected.length) throw new Error("当前没有可生成双语版本的作品文案");
    await translateRecords(runtime, selected, (work) => work.title, "作品文案", token);
    await assertTranslationConsent(token);
    const response = await chrome.runtime.sendMessage({ type: "EXPORT_WORKS", awemeIds: ids, translationMode: "bilingual" });
    await assertTranslationConsent(token);
    if (!response?.ok) throw new Error(response?.error || "中英双语作品数据导出失败");
    showProgress(`已导出 ${selected.length} 条中英双语作品文案；原文已保留。`, 5200);
  }

  async function translateCommentsAndExport(runtime, token) {
    await assertTranslationConsent(token);
    const page = pageSnapshot();
    const active = await chrome.runtime.sendMessage({ type: "GET_ACTIVE_TASK", awemeId: page.itemId });
    await assertTranslationConsent(token);
    if (!active?.task?.id) throw new Error("请先完成一次“下载一级评论”，再生成中英双语评论文件");
    const listed = await chrome.runtime.sendMessage({ type: "LIST_COMMENTS", taskId: active.task.id });
    await assertTranslationConsent(token);
    if (!listed?.ok || !listed.comments?.length) throw new Error("当前评论任务还没有可翻译的一级评论");
    await translateRecords(runtime, listed.comments, (comment) => comment.text, "一级评论", token);
    await assertTranslationConsent(token);
    const response = await chrome.runtime.sendMessage({ type: "EXPORT_TASK", taskId: active.task.id, translationMode: "bilingual" });
    await assertTranslationConsent(token);
    if (!response?.ok) throw new Error(response?.error || "中英双语评论导出失败");
    showProgress(`已导出 ${listed.comments.length} 条中英双语一级评论；原文已保留。`, 6200);
  }

  function showProgress(text, timeout = 0, action = null) {
    let node = document.getElementById("brandbai-tiktok-comment-progress");
    if (!node) {
      node = document.createElement("div");
      node.id = "brandbai-tiktok-comment-progress";
      document.documentElement.appendChild(node);
    }
    const noticeId = `${Date.now()}-${Math.random()}`;
    node.dataset.noticeId = noticeId;
    node.replaceChildren();
    const label = document.createElement("span");
    label.textContent = text;
    node.appendChild(label);
    if (action?.label && typeof action.onClick === "function") {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = action.label;
      button.addEventListener("click", (event) => {
        if (!event.isTrusted) return;
        Promise.resolve(action.onClick()).catch(() => {});
      });
      node.appendChild(button);
    }
    if (timeout) setTimeout(() => { if (node.dataset.noticeId === noticeId) node.remove(); }, timeout);
  }

  async function actionWorkIds(work) {
    const directId = TiktokModel.asText(work?.awemeId || work?.itemId);
    if (directId) return [directId];
    const currentItemId = pageSnapshot().itemId;
    if (currentItemId) return [currentItemId];
    const visibleIds = (await captureDomWorks()).map((row) => TiktokModel.asText(row.awemeId)).filter(Boolean);
    if (visibleIds.length) return Array.from(new Set(visibleIds));
    window.postMessage({ type: REPLAY_WORKS }, location.origin);
    await sleep(250);
    const listed = await chrome.runtime.sendMessage({ type: "LIST_WORKS" }).catch(() => null);
    return Array.from(new Set((listed?.works || []).map((row) => TiktokModel.asText(row.awemeId)).filter(Boolean)));
  }

  async function runAction(kind, work) {
    if (kind === "panel") return openPanel();
    if (!(await requireCurrentDisclosureConsent())) return;
    const translationKind = kind === "translate_caption" || kind === "translate_comments";
    let translationRuntime = null;
    let translationToken = null;
    if (translationKind) {
      translationToken = ++translationRunToken;
      await assertTranslationConsent(translationToken);
      const hints = kind === "translate_comments"
        ? commentItems().map((comment) => comment.text)
        : visibleDomWorks().map((row) => row.title);
      translationRuntime = await prepareTranslationRuntime(hints, translationToken);
    }
    const ids = await actionWorkIds(work);
    if (!ids.length) throw new Error("当前页面未识别到作品");
    if (kind === "bundle") return download(ids, { video: true, images: true, cover: true, audio: true, caption: false }, ids.length > 1 ? "batch" : "single_bundle");
    if (kind === "media") return download(ids, { video: true, images: true }, ids.length > 1 ? "batch" : "single");
    if (kind === "cover") return download(ids, { video: false, images: false, cover: true }, ids.length > 1 ? "batch" : "single");
    if (kind === "audio") return download(ids, { video: false, images: false, audio: true }, ids.length > 1 ? "batch" : "single");
    if (kind === "caption") return download(ids, { video: false, images: false, caption: true }, ids.length > 1 ? "batch" : "single");
    if (kind === "data") return exportData(ids);
    if (kind === "comments") return startComments();
    if (kind === "translate_caption") return translateWorksAndExport(ids, translationRuntime, translationToken);
    if (kind === "translate_comments") return translateCommentsAndExport(translationRuntime, translationToken);
  }

  function mountCardAction(card, work) {
    if (!card || !work?.awemeId || card.closest(`#${ACTION_ID}`)) return;
    const existing = card.querySelector(`:scope>.brandbai-tiktok-card-action[data-item-id="${work.awemeId}"]`);
    if (existing) return;
    if (getComputedStyle(card).position === "static") card.style.position = "relative";
    const root = document.createElement("div");
    root.className = "brandbai-tiktok-card-action";
    root.dataset.itemId = work.awemeId;
    const button = document.createElement("button");
    button.type = "button";
    button.innerHTML = `<img src="${chrome.runtime.getURL("assets/brandbai-logo.png")}" alt=""><span>下载</span>`;
    button.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      event.preventDefault(); event.stopPropagation(); event.stopImmediatePropagation();
      runAction("bundle", work).catch((error) => showProgress(error.message, 5000));
    }, true);
    root.appendChild(button);
    card.appendChild(root);
  }

  function mountPageAction() {
    ensureStyle();
    const page = pageSnapshot();
    const actionKey = `${page.pageType}|${/\/photo\//.test(location.pathname) ? "photo" : "video"}|${page.contextUrl || location.href}`;
    let root = document.getElementById(ACTION_ID);
    if (root?.dataset.actionKey === actionKey) return;
    if (!root) {
      root = document.createElement("div");
      root.id = ACTION_ID;
      document.documentElement.appendChild(root);
    }
    root.dataset.actionKey = actionKey;
    root.replaceChildren();
    const main = document.createElement("button");
    main.type = "button";
    const actionLabel = page.pageType === "work" ? "BrandBAI 下载" : "BrandBAI 批量下载";
    main.setAttribute("aria-label", `打开电商采集大师：${actionLabel}`);
    main.title = `打开电商采集大师：${actionLabel}`;
    main.innerHTML = `<img src="${chrome.runtime.getURL("assets/brandbai-logo.png")}" alt="BrandBAI"><span>${actionLabel}</span>`;
    root.appendChild(main);
    const menu = document.createElement("div");
    menu.id = MENU_ID;
    menu.hidden = true;
    const rows = page.pageType === "work" ? [
      ["bundle", "下载作品包"], ["media", /\/photo\//.test(location.pathname) ? "下载全部图片" : "下载视频"],
      ["cover", "下载封面"], ["audio", "下载作品音频"], ["caption", "保存发布文案"],
      ["data", "导出作品数据"], ["comments", "下载一级评论"],
      ["translate_caption", "中英双语文案（免费·本机）"], ["translate_comments", "中英双语评论（免费·本机）"],
      ["paid", "AI 语音转文案与翻译（即将上线）"]
    ] : [["panel", "选择作品与下载范围"], ["data", "导出当前可见数据"],
      ["translate_caption", "中英双语可见文案（免费·本机）"], ["bundle", "下载当前可见作品 ZIP"]];
    rows.forEach(([kind, label]) => {
      const button = document.createElement("button");
      button.type = "button"; button.textContent = label;
      if (kind === "paid") { button.className = "paid"; button.disabled = true; }
      else if (kind.startsWith("translate_")) button.className = "local";
      if (kind !== "paid") button.addEventListener("click", (event) => {
        if (!event.isTrusted) return;
        menu.hidden = true;
        runAction(kind).catch((error) => showProgress(error.message, 5000));
      });
      menu.appendChild(button);
    });
    root.appendChild(menu);
    main.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      event.preventDefault();
      event.stopPropagation();
      if (root.dataset.panelOpenedActionKey !== actionKey) {
        root.dataset.panelOpenedActionKey = actionKey;
        menu.hidden = true;
        openPanel().catch((error) => {
          delete root.dataset.panelOpenedActionKey;
          menu.hidden = false;
          showProgress(error?.message || "侧边栏打开失败", 5000);
        });
        return;
      }
      menu.hidden = !menu.hidden;
    });
    if (!root.__brandbaiOutsideClickBound) {
      root.__brandbaiOutsideClickBound = true;
      document.addEventListener("click", (event) => {
        const currentRoot = document.getElementById(ACTION_ID);
        const currentMenu = document.getElementById(MENU_ID);
        if (currentRoot && currentMenu && !currentRoot.contains(event.target)) currentMenu.hidden = true;
      }, true);
    }
  }

  const COMMENT_ROOT_SELECTOR = '[data-e2e="comment-item"],[class*="DivCommentItemWrapper"]';

  function visibleCommentRoots() {
    const roots = Array.from(document.querySelectorAll(COMMENT_ROOT_SELECTOR));
    return roots.filter((node, index) => {
      if (!node || roots.some((other, otherIndex) => otherIndex !== index && other.contains(node))) return false;
      const rect = node.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    });
  }

  function commentLines(node) {
    return (node?.innerText || node?.textContent || "").split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
  }

  function commentItems() {
    return visibleCommentRoots().map((node) => {
      const textNode = node.querySelector('[data-e2e="comment-level-1"],[data-e2e="comment-text"]');
      const lines = commentLines(node);
      const nickname = (node.querySelector('a[href^="/@"],[data-e2e="comment-username-1"],[data-e2e*="comment-username"]')?.textContent || lines[0] || "").trim();
      const replyIndex = lines.findIndex((value) => /^(回复|reply)$/i.test(value));
      const createTime = TiktokModel.visibleCommentTimeText(lines);
      const timeIndex = createTime ? lines.indexOf(createTime, 1) : -1;
      const contentEnd = timeIndex > 0 ? timeIndex : replyIndex > 1 ? replyIndex : lines.length;
      const fallbackText = lines.slice(1, contentEnd).filter((value) => !/^(?:·\s*)?(?:创作者|creator)$/i.test(value)).join(" ");
      const text = (textNode?.textContent || fallbackText).replace(/\s+/g, " ").trim();
      const userUrl = node.querySelector('a[href^="/@"]')?.href || "";
      const likeCandidates = replyIndex >= 0 ? lines.slice(replyIndex + 1) : lines;
      const like = likeCandidates.find((value) => /^\d+(?:\.\d+)?[KMB]?$/.test(value || "")) || "0";
      const replyScope = node.closest('[class*="DivCommentObjectWrapper"]') || node.parentElement || node;
      const replyMatch = (replyScope.innerText || "").match(/(?:查看|view)\s*(\d+(?:\.\d+)?[KMB]?)\s*(?:条)?\s*(?:回复|repl(?:y|ies))/i);
      const id = node.getAttribute("data-comment-id") || node.id || "";
      const normalizedText = text.normalize("NFKC").replace(/\s+/g, " ").trim().toLowerCase();
      const normalizedNickname = nickname.normalize("NFKC").replace(/\s+/g, " ").trim().toLowerCase();
      if (!normalizedText || normalizedText === normalizedNickname || /^(添加评论|add comment)\b/i.test(normalizedText)) return null;
      return {
        commentId: id, text, nickname, userUrl, createTime,
        likeCount: TiktokModel.asNumber(like),
        replyCount: replyMatch ? TiktokModel.asNumber(replyMatch[1]) : 0
      };
    }).filter(Boolean);
  }

  function commentScrollTarget() {
    const anchor = document.querySelector(`${COMMENT_ROOT_SELECTOR},[data-e2e="comment-level-1"]`);
    let node = anchor?.parentElement || null;
    while (node && node !== document.body && node !== document.documentElement) {
      const style = getComputedStyle(node);
      if (/(auto|scroll)/.test(style.overflowY) && node.scrollHeight > node.clientHeight + 40) return node;
      node = node.parentElement;
    }
    return document.querySelector('[class*="DivCommentMain"],[class*="CommentListContainer"]') || document.scrollingElement;
  }

  function exactDeclaredCommentCount() {
    const viewportHeight = window.innerHeight || document.documentElement.clientHeight || 0;
    const icons = Array.from(document.querySelectorAll('[data-e2e="comment-icon"],button[aria-label*="评论"],button[aria-label*="comment" i],[class*="DivCommentMain"]')).filter((node) => {
      const rect = node.getBoundingClientRect();
      return rect.height > 0 && rect.width > 0 && rect.top < viewportHeight && rect.bottom > 0;
    });
    for (const icon of icons) {
      const label = (icon.getAttribute("aria-label") || icon.textContent || "").replace(/,/g, "");
      const match = label.match(/(\d+(?:\.\d+)?[KMB]?)\s*(?:条评论|comments?)(?:\s|$)/i);
      if (match) return TiktokModel.asNumber(match[1]);
    }
    return null;
  }

  function exactPanelCommentCount() {
    const panel = document.querySelector('[class*="DivCommentMain"],[class*="CommentListContainer"],[class*="DivCommentListContainer"]');
    if (!panel) return null;
    const direct = panel.querySelector('[class*="DivCommentCountContainer"]');
    const directMatch = (direct?.textContent || "").replace(/,/g, "").trim().match(/^(\d+(?:\.\d+)?[KMB]?)\s*(?:条评论|comments?)$/i);
    if (directMatch) return TiktokModel.asNumber(directMatch[1]);
    for (const node of Array.from(panel.querySelectorAll("span,p,div"))) {
      const match = (node.textContent || "").replace(/,/g, "").trim().match(/^(\d+(?:\.\d+)?[KMB]?)\s*(?:条评论|comments?)$/i);
      if (match) return TiktokModel.asNumber(match[1]);
    }
    return null;
  }

  function unexpandedReplyCount() {
    let count = 0;
    const seen = new Set();
    const preferred = Array.from(document.querySelectorAll('[class*="DivViewRepliesContainer"],[class*="DivViewMoreRepliesOptionsContainer"]'));
    const nodes = preferred.length ? preferred : Array.from(document.querySelectorAll("button,span,p,div"));
    for (const node of nodes) {
      const label = (node.textContent || "").replace(/,/g, "").trim();
      const match = label.match(/^(?:查看|view)\s*(\d+(?:\.\d+)?[KMB]?)\s*(?:条)?\s*(?:回复|repl(?:y|ies))$/i);
      const root = node.closest('[class*="DivCommentObjectWrapper"]');
      const key = `${root?.innerText?.slice(0, 120) || label}|${match?.[1] || ""}`;
      if (!match || seen.has(key)) continue;
      seen.add(key);
      count += TiktokModel.asNumber(match[1]);
    }
    return count;
  }

  function currentCommentMetrics(extra = {}) {
    return TiktokModel.commentMetricSnapshot({
      pageCommentCount: exactDeclaredCommentCount(),
      panelCommentCount: exactPanelCommentCount(),
      loadedFirstLevelCount: commentItems().length,
      unexpandedReplyCount: unexpandedReplyCount(),
      surfaceAvailable: Boolean(visibleCommentRoots().length || document.querySelector('[class*="DivCommentMain"],[class*="CommentListContainer"]')),
      pageState: itemPageState(),
      ...extra
    });
  }

  async function saveCommentMetrics(extra = {}) {
    const metrics = currentCommentMetrics(extra);
    await chrome.runtime.sendMessage({ type: "UPDATE_COMMENT_TASK_METRICS", metrics }).catch(() => {});
    return metrics;
  }

  async function ensureCommentsVisible() {
    if (visibleCommentRoots().length || document.querySelector('[class*="DivCommentMain"],[class*="CommentListContainer"]')) return true;
    const buttons = Array.from(document.querySelectorAll('[data-e2e="comment-icon"],button[aria-label*="评论"],button[aria-label*="comment" i]'));
    const button = buttons.find((candidate) => {
      const rect = candidate.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && rect.top < (window.innerHeight || 0) && rect.bottom > 0;
    }) || buttons[0];
    if (button) { button.click(); await sleep(1600); }
    return Boolean(visibleCommentRoots().length || document.querySelector('[class*="DivCommentMain"],[class*="CommentListContainer"]'));
  }

  async function startComments() {
    const page = pageSnapshot();
    if (!page.itemId) throw new Error("请先打开单条 TikTok 视频或图文");
    if (commentActive) throw new Error("评论下载已经在进行");
    const initialPageState = itemPageState();
    const initialPageCount = exactDeclaredCommentCount();
    const taskResponse = await chrome.runtime.sendMessage({
      type: "START_TASK", sourceUrl: location.href, sourceTitle: page.title,
      sourceAuthor: page.authorHandle, autoExport: false,
      pageCommentCount: initialPageCount, pageState: initialPageState
    });
    if (!taskResponse?.ok) throw new Error(taskResponse?.error || "评论任务创建失败");
    commentActive = true; terminalSeen = false; commentRunToken += 1;
    const token = commentRunToken;
    const surfaceVisible = await ensureCommentsVisible();
    let firstMetrics = await saveCommentMetrics({ surfaceAvailable: surfaceVisible, pageState: itemPageState() });
    if (!surfaceVisible) {
      const pageState = itemPageState();
      if (firstMetrics.pageCommentCount === 0 && pageState === "available") {
        firstMetrics = await saveCommentMetrics({ panelCommentCount: 0, surfaceAvailable: true, reachedVisibleEnd: true });
      }
      const reason = pageState === "blank" ? "page_blank"
        : pageState === "unavailable" ? "page_unavailable"
          : firstMetrics.pageCommentCount === 0 && pageState === "available" ? "source_empty" : "comment_surface_unavailable";
      commentActive = false;
      await chrome.runtime.sendMessage({ type: "FINISH_TASK", reason }).catch(() => {});
      if (reason === "source_empty") {
        showProgress("当前作品页面明确显示 0 条评论，无需导出。", 6000);
        return;
      }
      throw new Error(pageState === "blank" ? "当前链接返回 TikTok 空白页，已记录为页面不可用而不是 0 条评论"
        : pageState === "unavailable" ? "当前作品已明确不可用"
          : "评论区已经尝试打开，但当前页面没有返回可识别的评论面板；任务已记录为失败");
    }
    let idle = 0; let previousCount = 0;
    showProgress("正在读取一级评论，请保持当前页面打开……");
    for (let round = 0; round < 260 && commentActive && token === commentRunToken; round += 1) {
      const rows = commentItems();
      await chrome.runtime.sendMessage({ type: "CAPTURE_DOM", comments: rows }).catch(() => {});
      if (terminalSeen) break;
      const target = commentScrollTarget();
      const before = target?.scrollTop || window.scrollY;
      if (target === document.scrollingElement) window.scrollBy({ top: Math.max(420, window.innerHeight * .72), behavior: "smooth" });
      else if (target) target.scrollTop = Math.min(target.scrollHeight, target.scrollTop + Math.max(360, target.clientHeight * .76));
      await sleep(720);
      const after = target?.scrollTop || window.scrollY;
      const count = commentItems().length;
      idle = count <= previousCount && after === before ? idle + 1 : 0;
      previousCount = count;
      const metrics = await saveCommentMetrics({ scrollRounds: round + 1, idleRounds: idle });
      const panelLabel = metrics.panelCommentCount === null ? "未知" : metrics.panelCommentCount;
      showProgress(`正在读取一级评论：已加载 ${metrics.loadedFirstLevelCount} 条；面板 ${panelLabel}；未展开回复 ${metrics.unexpandedReplyCount}`);
      if (idle >= 8) break;
    }
    const rows = commentItems();
    await chrome.runtime.sendMessage({ type: "CAPTURE_DOM", comments: rows }).catch(() => {});
    const lastMetrics = currentCommentMetrics({ idleRounds: idle });
    const visibleCoverage = lastMetrics.loadedFirstLevelCount + lastMetrics.unexpandedReplyCount;
    const reachedVisibleEnd = idle >= 8 && lastMetrics.panelCommentCount !== null && visibleCoverage >= lastMetrics.panelCommentCount;
    await saveCommentMetrics({ idleRounds: idle, reachedVisibleEnd });
    commentActive = false;
    let listed = await chrome.runtime.sendMessage({ type: "LIST_COMMENTS", taskId: taskResponse.task.id });
    const savedCount = Number(listed?.comments?.length || 0);
    await saveCommentMetrics({ loadedFirstLevelCount: savedCount, idleRounds: idle, reachedVisibleEnd });
    const completion = TiktokModel.commentCompletion({ ...lastMetrics, loadedFirstLevelCount: savedCount, reachedVisibleEnd }, { terminalKnown: terminalSeen, hasMore: terminalSeen ? false : null });
    let finish = await chrome.runtime.sendMessage({ type: "FINISH_TASK", reason: completion.reason });
    if (!savedCount) {
      finish = await chrome.runtime.sendMessage({ type: "FINISH_TASK", reason: "no_comments_captured" }).catch(() => finish);
      throw new Error("评论区已打开，但没有保存到可导出的一级评论；本次任务已明确记录为失败");
    }
    const exported = await chrome.runtime.sendMessage({ type: "EXPORT_TASK", taskId: taskResponse.task.id });
    if (!exported?.ok) throw new Error(exported?.error || "一级评论导出失败");
    const complete = ["complete_source_visible", "complete_visible_panel_exhausted"].includes(finish?.task?.completeness);
    const finalMetrics = finish?.task || lastMetrics;
    const message = complete
      ? `已导出 ${exported.commentCount || savedCount} 条一级评论；面板 ${finalMetrics.panelCommentCount ?? "未知"}；未展开回复 ${finalMetrics.unexpandedReplyCount || 0}。当前可见面板已到底，不代表平台绝对全量。`
      : `已导出当前进度 ${exported.commentCount || savedCount} 条；页面没有返回明确终止信号，文件已标记为部分完成。`;
    showProgress(message, 10000, exported.downloadId ? {
      label: "显示文件", onClick: () => chrome.runtime.sendMessage({ type: "SHOW_DOWNLOAD", downloadId: exported.downloadId })
    } : null);
  }

  window.addEventListener("message", async (event) => {
    if (event.source !== window || event.origin !== location.origin) return;
    const data = event.data;
    if (!data || data.type !== NETWORK_MESSAGE || typeof data.url !== "string" || !data.payload) return;
    if (!disclosureAccepted || !RuntimePolicy.isPageUrlForPlatform(data.url, "tiktok")) return;
    try {
      const parsed = RuntimePolicy.parseHttpsUrl(data.url);
      const target = `${parsed.pathname}${parsed.search}`.toLowerCase();
      if (target.includes("comment")) {
        if (!commentActive || target.includes("reply")) return;
        const response = await chrome.runtime.sendMessage({ type: "CAPTURE_PAYLOAD", url: data.url.slice(0, 4096), payload: data.payload });
        if (response?.task?.terminalKnown && response.task.hasMore === false) terminalSeen = true;
      } else {
        await chrome.runtime.sendMessage({
          type: "CAPTURE_WORK_PAYLOAD", url: data.url.slice(0, 4096), payload: data.payload,
          page: pageSnapshot(), capturedAt: data.capturedAt || new Date().toISOString()
        });
      }
    } catch { /* the service worker can restart; the next response retries */ }
  });

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") return false;
    if (message.type === "PING_PAGE" || message.type === "DISCOVER_WORKS") {
      syncContext(); captureDomWorks().then((works) => sendResponse({ ok: true, page: pageSnapshot(), found: works.length }));
      return true;
    }
    if (message.type === "AUTO_LOAD_MORE_WORKS") {
      (async () => {
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        return autoLoadMoreWorks(message.rounds);
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, error: error.message }));
      return true;
    }
    if (message.type === "HYDRATE_TIKTOK_WORKS_FOR_DOWNLOAD") {
      hydrateTiktokWorksForDownload(message.works, message.options)
        .then(sendResponse)
        .catch((error) => sendResponse({ ok: false, error: error.message }));
      return true;
    }
    if (message.type === "START_COMMENTS") {
      (async () => {
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        await startComments();
        return { ok: true };
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, error: error.message }));
      return true;
    }
    if (message.type === "STOP_COMMENTS") { commentActive = false; commentRunToken += 1; sendResponse({ ok: true }); return false; }
    return false;
  });

  function refresh() {
    syncContext(); mountPageAction(); captureDomWorks().catch(() => {});
  }

  ensureStyle();
  refreshDisclosurePolicy().catch(() => {});
  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local" || !RuntimePolicy.consentStorageKeys().some((key) => Object.hasOwn(changes, key))) return;
    refreshDisclosurePolicy().catch(() => {});
  });
  refresh();
  const observer = new MutationObserver(() => {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refresh, 500);
  });
  observer.observe(document.documentElement, { childList: true, subtree: true });
  setInterval(refresh, 3500);
})();
