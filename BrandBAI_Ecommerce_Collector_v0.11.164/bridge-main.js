(function installBrandbaiNetworkBridge() {
  "use strict";

  if (window.__BRANDBAI_DOUYIN_BRIDGE_INSTALLED__) return;
  window.__BRANDBAI_DOUYIN_BRIDGE_INSTALLED__ = true;

  const MESSAGE_TYPE = "BRANDBAI_DOUYIN_NETWORK_JSON";
  const DISCOVERY_REQUEST_TYPE = "BRANDBAI_DOUYIN_DISCOVER_MAIN_WORKS";
  const VISIBLE_DISCOVERY_REQUEST_TYPE = "BRANDBAI_DOUYIN_DISCOVER_VISIBLE_WORKS";
  const DISCOVERY_COMPLETE_TYPE = "BRANDBAI_DOUYIN_DISCOVER_MAIN_WORKS_COMPLETE";
  const DISCOVERY_CANCEL_TYPE = "BRANDBAI_DOUYIN_CANCEL_MAIN_WORKS";
  const VISIBLE_DISCOVERY_COMPLETE_TYPE = "BRANDBAI_DOUYIN_DISCOVER_VISIBLE_WORKS_COMPLETE";
  const PAGE_CONTEXT_MESSAGE = "BRANDBAI_DOUYIN_PAGE_CONTEXT";
  const PageModel = globalThis.BrandbaiDouyinPageModel;
  const DISABLE_EVENT_TYPE = "BRANDBAI_DOUYIN_DISABLE_BRIDGE";
  const TARGET_MARKERS = [
    "comment",
    "aweme/post",
    "aweme/detail",
    "aweme/listcollection",
    "search/item",
    "general/search",
    "/search/",
    "/brandbai/react-discovery",
    "/brandbai/visible-react-discovery"
  ];
  const MAX_CONTENT_LENGTH = 8 * 1024 * 1024;
  const MAX_REACT_ELEMENTS = 6000;
  const IDENTITY_HINT_MAX_DEPTH = 6;
  const IDENTITY_HINT_MAX_VISITS = 1_200;
  const IDENTITY_HINT_MAX_ENTRIES = 48;
  const IDENTITY_HINT_MAX_NODES = 36;
  const IDENTITY_HINT_MAX_FIBERS = 12;
  const IDENTITY_HINT_EMPTY_CACHE_MS = 1_500;
  const MAX_DETAIL_REQUESTS = 100;
  const DETAIL_REQUEST_GAP_MS = 120;
  const DETAIL_REQUEST_TIMEOUT_MS = 8_000;
  const DETAIL_BATCH_BUDGET_MS = 35_000;
  const activeDetailRequests = new Map();
  const activeRecoveries = new Map();
  let detailRequestQueue = Promise.resolve();
  const recentWorkPayloads = [];
  let active = true;
  const originalFetch = window.fetch;
  const OriginalResponse = window.Response;
  const originalResponseJson = typeof OriginalResponse === "function" ? OriginalResponse.prototype.json : null;
  const originalResponseText = typeof OriginalResponse === "function" ? OriginalResponse.prototype.text : null;
  const OriginalXhr = window.XMLHttpRequest;
  const originalXhrOpen = typeof OriginalXhr === "function" ? OriginalXhr.prototype.open : null;
  const originalXhrSend = typeof OriginalXhr === "function" ? OriginalXhr.prototype.send : null;
  let observedFetch = null;
  let observedResponseJson = null;
  let observedResponseText = null;
  let observedXhrOpen = null;
  let observedXhrSend = null;
  let visibleSearchRetryTimers = [];
  let lastVisibleDiscoveryStats = { mediaCount: 0, cardCount: 0, hintedCount: 0, discoveredCount: 0 };
  const identityHintsByCard = new WeakMap();
  const responseContext = new WeakMap();
  let activePageContext = {
    href: location.href,
    contextKey: "",
    generation: "",
    contextType: "",
    surface: "",
    shell: "",
    searchOrigin: "",
    creatorId: "",
    keyword: currentSearchKeyword(),
    resultType: currentSearchResultType(),
    searchMode: "",
    workId: "",
    surfaceInstance: ""
  };

  function pageContextSnapshot() {
    return { ...activePageContext, href: String(activePageContext.href || location.href) };
  }

  function samePageGeneration(left, right = activePageContext) {
    if (!left || !right) return false;
    if (left.contextKey && right.contextKey && left.generation && right.generation) {
      return left.contextKey === right.contextKey && left.generation === right.generation;
    }
    return String(left.href || "") === String(right.href || "")
      && String(left.keyword || "") === String(right.keyword || "")
      && String(left.resultType || "general") === String(right.resultType || "general");
  }

  function markObserved(wrapper, original) {
    try {
      Object.defineProperty(wrapper, "__brandbaiOriginal", { value: original, configurable: false, enumerable: false, writable: false });
    } catch (_error) {
      // Teardown still has its closure copy when function metadata is unavailable.
    }
    return wrapper;
  }

  function absoluteUrl(value) {
    try {
      return new URL(String(value || ""), location.href).href;
    } catch (_error) {
      return "";
    }
  }

  function shouldInspect(url) {
    if (!active) return false;
    const absolute = absoluteUrl(url);
    if (!absolute) return false;
    const parsed = new URL(absolute);
    return parsed.protocol === "https:" && parsed.hostname === "www.douyin.com"
      && TARGET_MARKERS.some((marker) => `${parsed.pathname}${parsed.search}`.toLowerCase().includes(marker));
  }

  function publish(url, payload, requestContext = pageContextSnapshot()) {
    if (!active || !shouldInspect(url) || !payload || typeof payload !== "object") return;
    const parsed = new URL(absoluteUrl(url));
    if (!`${parsed.pathname}${parsed.search}`.toLowerCase().includes("comment")
        && !parsed.pathname.startsWith("/brandbai/")) {
      recentWorkPayloads.push({ url, payload, requestContext: { ...requestContext }, capturedAt: new Date().toISOString() });
      if (recentWorkPayloads.length > 24) recentWorkPayloads.shift();
    }
    window.postMessage({
      type: MESSAGE_TYPE,
      url,
      payload,
      requestContext: { ...requestContext },
      capturedAt: new Date().toISOString()
    }, location.origin);
    const publishedSearchKeyword = searchKeywordFromPayloadUrl(url);
    if (publishedSearchKeyword && isCurrentSearchPayloadUrl(url, currentSearchKeyword())) {
      scheduleVisibleSearchDiscovery(publishedSearchKeyword);
    }
  }

  // React props may contain DOM nodes, cross-origin WindowProxy objects and
  // accessors. Inspect data properties only; never execute a page getter or
  // cross the browser's frame boundary while looking for public work data.
  function dataProperty(value, key) {
    try { return Object.getOwnPropertyDescriptor(value, key)?.value; }
    catch (_error) { return undefined; }
  }

  function dataKeys(value) {
    try { return Object.keys(value); }
    catch (_error) { return []; }
  }

  function reactPropertyNames(node) {
    try {
      return Object.getOwnPropertyNames(node)
        .filter((key) => /^__(?:reactProps|reactFiber|reactContainer)\$/.test(key));
    } catch (_error) { return []; }
  }

  function workIds(item) {
    if (!item || typeof item !== "object") return [];
    return Array.from(new Set([
      ...["aweme_id", "awemeId", "item_id", "itemId", "group_id", "groupId"].map((key) => dataProperty(item, key))
    ].filter((value) => typeof value === "string" || typeof value === "number")
      .map((value) => String(value || "").trim()).filter((value) => /^\d{8,}$/.test(value))));
  }

  function workId(item) {
    return workIds(item)[0] || "";
  }

  function looksLikeLiveWork(item) {
    if (!item || typeof item !== "object") return false;
    const flags = ["is_live", "isLive", "is_living", "isLiving", "live_status", "liveStatus"].map((key) => dataProperty(item, key));
    const explicitlyLive = flags.some((value) => value === true || value === 1 || value === "1"
      || /^(?:live|living)$/i.test(String(value || "").trim()));
    const hasLiveRoom = ["live_room", "liveRoom", "room_id", "roomId", "webcast_room_id", "webcastRoomId"]
      .some((key) => Boolean(dataProperty(item, key)));
    return explicitlyLive || hasLiveRoom;
  }

  function looksLikeWork(item) {
    return !looksLikeLiveWork(item)
      && /^\d{8,}$/.test(workId(item))
      && ["video", "images", "imageInfos", "image_post_info", "imagePostInfo", "statistics", "stats", "author", "authorInfo", "desc", "itemTitle"]
        .some((key) => Boolean(dataProperty(item, key)));
  }

  function findWorks(value, output, seenObjects, depth = 0) {
    if (!value || typeof value !== "object" || depth > 9 || output.size >= 300) return;
    if (seenObjects.has(value)) return;
    seenObjects.add(value);
    try {
      if (value === window || (typeof Node === "function" && value instanceof Node)
          || (typeof Window === "function" && value instanceof Window)) return;
    } catch (_error) { return; }
    if (looksLikeWork(value)) output.set(workId(value), value);
    const limit = Array.isArray(value) ? 80 : 120;
    let visited = 0;
    for (const key of dataKeys(value)) {
      if (/^(?:stateNode|return|child|sibling|alternate|_owner)$/.test(key)) continue;
      const item = dataProperty(value, key);
      if (!item || typeof item !== "object") continue;
      findWorks(item, output, seenObjects, depth + 1);
      if (++visited >= limit) break;
    }
  }

  function addIdentityHint(hints, value, score) {
    const id = String(value || "").trim();
    if (!/^\d{8,}$/.test(id)) return;
    hints.set(id, Math.max(Number(hints.get(id) || 0), Number(score || 0)));
  }

  function collectIdentityHints(value, hints, seenObjects, depth = 0, keyHint = "", budget = null) {
    const activeBudget = budget || { remaining: IDENTITY_HINT_MAX_VISITS };
    if (activeBudget.remaining <= 0 || depth > IDENTITY_HINT_MAX_DEPTH || value === null || value === undefined) return;
    activeBudget.remaining -= 1;
    const exactIdKey = /^(?:aweme|item|group)(?:_|-)?id(?:_str)?$/i.test(String(keyHint || ""));
    if (typeof value === "string" || typeof value === "number") {
      const text = String(value || "").trim();
      if (exactIdKey) {
        const keyScore = /^aweme/i.test(keyHint) ? 100 : /^group/i.test(keyHint) ? 90 : 80;
        addIdentityHint(hints, text, keyScore);
      }
      if (typeof value !== "string" || text.length > 8_192) return;
      for (const pattern of [
        /\/(?:video|note)\/(\d{8,})/gi,
        /[?&]modal_id=(\d{8,})/gi,
        /["'](?:aweme|item|group)(?:_|-)?id(?:_str)?["']\s*[:=]\s*["']?(\d{8,})/gi
      ]) {
        for (const match of text.matchAll(pattern)) addIdentityHint(hints, match[1], 120);
      }
      return;
    }
    if (typeof value !== "object") return;
    try {
      if (seenObjects.has(value)) return;
      seenObjects.add(value);
    } catch (_error) {
      return;
    }
    const entries = [];
    try {
      if (Array.isArray(value)) {
        const length = Math.min(IDENTITY_HINT_MAX_ENTRIES, Math.max(0, Number(value.length) || 0));
        for (let index = 0; index < length; index += 1) entries.push([String(index), value[index]]);
      } else {
        const keys = Object.keys(value).slice(0, IDENTITY_HINT_MAX_ENTRIES);
        for (const key of keys) {
          if (/^(?:stateNode|return|child|sibling|alternate|_owner)$/.test(key)) continue;
          const item = value[key];
          if (item === undefined || typeof item === "function") continue;
          entries.push([key, item]);
        }
      }
    } catch (_error) {
      return;
    }
    for (let index = 0; index < entries.length && activeBudget.remaining > 0; index += 1) {
      const entry = entries[index];
      if (!entry || typeof entry !== "object") continue;
      collectIdentityHints(entry[1], hints, seenObjects, depth + 1, entry[0], activeBudget);
    }
  }

  function identityCardSignature(card) {
    try {
      const text = String(card.textContent || card.innerText || "").replace(/\s+/g, " ").trim().slice(0, 180);
      const urls = Array.from(card.querySelectorAll?.("img,video") || []).slice(0, 3)
        .flatMap((media) => [media.currentSrc, media.src, media.poster, media.getAttribute?.("src"), media.getAttribute?.("poster")])
        .map((value) => String(value || "").trim())
        .filter(Boolean)
        .slice(0, 3);
      const attributes = Array.from(card.attributes || []).slice(0, 16)
        .filter((attribute) => /(?:aweme|item|group|href|route|schema)/i.test(attribute.name))
        .map((attribute) => `${attribute.name}:${String(attribute.value || "").slice(0, 120)}`);
      return [text, ...urls, ...attributes].join("|");
    } catch (_error) {
      return "";
    }
  }

  function reactIdentityHintsForCard(card) {
    const signature = identityCardSignature(card);
    const cached = identityHintsByCard.get(card);
    if (cached && cached.signature === signature
        && (cached.hints.length || Date.now() - cached.checkedAt < IDENTITY_HINT_EMPTY_CACHE_MS)) {
      return cached.hints.map((entry) => entry.slice());
    }
    const hints = new Map();
    const nodes = [card, ...Array.from(card.querySelectorAll("*")).slice(0, IDENTITY_HINT_MAX_NODES - 1)];
    const seenFibers = new WeakSet();
    const seenObjects = new WeakSet();
    const budget = { remaining: IDENTITY_HINT_MAX_VISITS };
    for (const node of nodes) {
      if (budget.remaining <= 0) break;
      try {
        for (const attribute of Array.from(node.attributes || []).slice(0, 24)) {
          if (/(?:aweme|item|group|href|route|schema|log|event|click)/i.test(attribute.name)) {
            collectIdentityHints(attribute.value, hints, seenObjects, 0, attribute.name, budget);
          }
        }
        for (const key of Object.getOwnPropertyNames(node)) {
          if (!/^__(?:reactProps|reactFiber|reactContainer)\$/.test(key)) continue;
          const root = node[key];
          collectIdentityHints(root, hints, seenObjects, 0, "", budget);
          let fiber = /^__reactFiber\$/.test(key) ? root : null;
          for (let steps = 0; fiber && steps < IDENTITY_HINT_MAX_FIBERS && budget.remaining > 0; steps += 1) {
            if (seenFibers.has(fiber)) break;
            seenFibers.add(fiber);
            collectIdentityHints(fiber.memoizedProps, hints, seenObjects, 0, "", budget);
            collectIdentityHints(fiber.pendingProps, hints, seenObjects, 0, "", budget);
            collectIdentityHints(fiber.memoizedState, hints, seenObjects, 0, "", budget);
            try {
              fiber = fiber.return;
            } catch (_error) {
              fiber = null;
            }
          }
        }
      } catch (_error) {
        // Page-owned React values can be proxies or custom array subclasses; one card must not abort discovery.
      }
    }
    const result = Array.from(hints.entries()).sort((left, right) => right[1] - left[1]);
    identityHintsByCard.set(card, { signature, hints: result, checkedAt: Date.now() });
    return result.map((entry) => entry.slice());
  }

  function visibleCardStub(card) {
    if (isDouyinLiveCard(card)) return null;
    const hints = reactIdentityHintsForCard(card);
    if (!hints.length) return null;
    const coverUrl = Array.from(card.querySelectorAll("img,video"))
      .flatMap((media) => media.tagName === "VIDEO"
        ? [media.poster, media.getAttribute?.("poster")]
        : [media.currentSrc, media.src, media.getAttribute?.("src")])
      .map((value) => String(value || "").trim())
      .find((value) => /^https:\/\//i.test(value)) || "";
    const rawText = String(card.innerText || card.textContent || "").replace(/\s+/g, " ").trim().slice(0, 300);
    // A recycled card can temporarily expose only its duration and like count.
    // Keep that text as identity/order evidence, never as a work title.
    const metricsOnly = /^(?:(?:\d{1,2}:)?\d{1,2}:\d{2})(?:\s+\d+(?:\.\d+)?(?:万|亿|[wW])?)?$/.test(rawText);
    const itemTitle = metricsOnly ? "" : rawText;
    return {
      awemeId: hints[0][0],
      itemTitle: itemTitle || "当前可见作品",
      cover: coverUrl ? { urlList: [coverUrl] } : undefined,
      __brandbaiVisibleCardHint: true
    };
  }

  function safeCloneWork(value) {
    const seen = new WeakSet();
    let visited = 0;
    function clone(item, depth = 0) {
      if (item === null || ["string", "number", "boolean"].includes(typeof item)) return item;
      if (!item || typeof item !== "object" || depth > 16 || ++visited > 20_000) return undefined;
      try {
        if (item === window || (typeof Node === "function" && item instanceof Node)
            || (typeof Window === "function" && item instanceof Window) || seen.has(item)) return undefined;
      } catch (_error) { return undefined; }
      seen.add(item);
      const result = Array.isArray(item) ? [] : {};
      for (const key of dataKeys(item).slice(0, 2000)) {
        if (["__proto__", "constructor", "prototype", "toJSON"].includes(key)) continue;
        const copied = clone(dataProperty(item, key), depth + 1);
        if (copied !== undefined) result[key] = copied;
      }
      seen.delete(item);
      return result;
    }
    return clone(value) || null;
  }

  function discoverReactWorks(requestedIds = []) {
    if (!active) return [];
    const requested = new Set((Array.isArray(requestedIds) ? requestedIds : [])
      .map((value) => String(value || "").trim())
      .filter((value) => /^\d{8,}$/.test(value)));
    const output = new Map();
    const scannedFibers = new WeakSet();
    const cards = Array.from(document.querySelectorAll(
      '.cs-scroller-item,[data-e2e*="post" i],[data-e2e*="feed" i],article,li'
    )).slice(0, 500);
    const directReactNodes = Array.from(document.querySelectorAll("*")).slice(0, MAX_REACT_ELEMENTS)
      .filter((node) => reactPropertyNames(node).length);
    const candidates = Array.from(new Set([
      ...cards,
      ...cards.flatMap((card) => Array.from(card.querySelectorAll("*")).slice(0, 18)),
      ...directReactNodes
    ]));
    for (const node of candidates) {
      let foundFiber = false;
      for (const key of reactPropertyNames(node)) {
        if (!/^__(?:reactProps|reactFiber|reactContainer)\$/.test(key)) continue;
        foundFiber = true;
        const root = dataProperty(node, key);
        findWorks(root, output, new WeakSet());
        let fiber = /^__reactFiber\$/.test(key) ? root : null;
        for (let steps = 0; fiber && typeof fiber === "object" && steps < 160; steps += 1, fiber = dataProperty(fiber, "return")) {
          if (scannedFibers.has(fiber)) break;
          scannedFibers.add(fiber);
          findWorks(dataProperty(fiber, "memoizedProps"), output, new WeakSet());
          findWorks(dataProperty(fiber, "pendingProps"), output, new WeakSet());
          findWorks(dataProperty(fiber, "memoizedState"), output, new WeakSet());
        }
      }
      if (foundFiber && output.size >= 300) break;
    }
    return Array.from(output.values())
      .filter((work) => !requested.size || workIds(work).some((id) => requested.has(id)))
      .map(safeCloneWork)
      .filter(Boolean);
  }

  function discoverActiveSurfaceWorks(requestedIds = []) {
    if (!active) return [];
    const requested = new Set((Array.isArray(requestedIds) ? requestedIds : [])
      .map((value) => String(value || "").trim())
      .filter((value) => /^\d{8,}$/.test(value)));
    if (!requested.size) return [];
    const output = new Map();
    const scannedFibers = new WeakSet();
    for (const requestedId of requested) {
      const escapedId = typeof globalThis.CSS?.escape === "function"
        ? globalThis.CSS.escape(requestedId) : requestedId;
      const info = document.querySelector?.(
        `[data-e2e="video-info"][data-e2e-aweme-id="${escapedId}"]`
      );
      const surface = document.querySelector?.(
        `[data-e2e="feed-active-video"][data-e2e-vid="${escapedId}"]`
      ) || info?.closest?.('[data-e2e="feed-active-video"],[data-e2e="feed-item"]');
      if (typeof Element !== "function" || !(surface instanceof Element) || !isRenderedCard(surface)) continue;
      // React keeps the complete current work object above the active player
      // surface, while a reused modal can keep several sibling slide objects.
      // Start at the exact-id surface and accept only objects carrying the
      // requested id (including aweme/group aliases).
      const nodes = [surface, info].filter(Boolean);
      for (const node of nodes) {
        for (const key of reactPropertyNames(node)) {
          if (!/^__(?:reactProps|reactFiber|reactContainer)\$/.test(key)) continue;
          const root = dataProperty(node, key);
          findWorks(root, output, new WeakSet());
          let fiber = /^__reactFiber\$/.test(key) ? root : null;
          for (let steps = 0; fiber && typeof fiber === "object" && steps < 180; steps += 1, fiber = dataProperty(fiber, "return")) {
            if (scannedFibers.has(fiber)) break;
            scannedFibers.add(fiber);
            findWorks(dataProperty(fiber, "memoizedProps"), output, new WeakSet());
            findWorks(dataProperty(fiber, "pendingProps"), output, new WeakSet());
            findWorks(dataProperty(fiber, "memoizedState"), output, new WeakSet());
          }
        }
      }
    }
    return Array.from(output.values())
      .filter((work) => workIds(work).some((id) => requested.has(id)))
      .map(safeCloneWork)
      .filter(Boolean);
  }

  function isRenderedCard(node) {
    if (!(node instanceof Element) || !node.isConnected) return false;
    const rect = node.getBoundingClientRect();
    if (rect.width < 120 || rect.height < 120 || rect.right <= 0 || rect.left >= window.innerWidth) return false;
    for (let current = node; current instanceof Element; current = current.parentElement) {
      const style = getComputedStyle(current);
      if (style.display === "none" || style.visibility === "hidden" || style.contentVisibility === "hidden"
          || Number(style.opacity) === 0) return false;
      if (current.hidden || current.inert || current.getAttribute?.("aria-hidden") === "true"
          || String(current.id || "").startsWith("brandbai-")) return false;
    }
    return true;
  }

  function isTopmostCard(node) {
    if (!isRenderedCard(node) || typeof document.elementsFromPoint !== "function") return false;
    const rect = node.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= window.innerHeight) return false;
    const points = [
      [rect.left + rect.width * .5, Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height * .45))],
      [rect.left + rect.width * .25, Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height * .65))]
    ];
    return points.some(([x, y]) => document.elementsFromPoint(x, y)
      .some((hit) => node === hit || node.contains(hit)));
  }

  function hasExactLiveBadge(card) {
    if (!(card instanceof Element)) return false;
    return Array.from(card.querySelectorAll("span,div,p,strong"))
      .some((node) => /^(?:直播中|正在直播|直播加载中)[…\.。!！]*$/
        .test(String(node.textContent || "").replace(/\s+/g, "").trim()));
  }

  function isDouyinLiveCard(card) {
    if (!(card instanceof Element)) return false;
    const hasLiveRoute = Array.from(card.querySelectorAll("a[href]"))
      .map((node) => String(node.href || node.getAttribute("href") || "").trim())
      .some((href) => (
        /^(?:https?:)?\/\/live\.douyin\.com(?:[/:?#]|$)/i.test(href)
        || /\/(?:live|webcast)(?:[/?#]|$)/i.test(href)
        || /[?&](?:room_id|roomId)=/i.test(href)
      ));
    return hasLiveRoute || hasExactLiveBadge(card);
  }

  function visualCardForImage(image) {
    if (!(image instanceof Element)) return null;
    const imageRect = image.getBoundingClientRect();
    if (imageRect.width < 140 || imageRect.height < 140) return null;
    const declared = image.closest('[data-aweme-id],.cs-scroller-item,[data-e2e*="post" i],[data-e2e*="feed" i],article');
    if (declared && isRenderedCard(declared)) return declared;
    let best = null;
    let bestScore = -1;
    let current = image.parentElement;
    for (let steps = 0; current && steps < 10; steps += 1, current = current.parentElement) {
      const rect = current.getBoundingClientRect();
      if (rect.width > Math.min(window.innerWidth * .58, imageRect.width * 3.1)
          || rect.height > Math.max(imageRect.height * 3.6, window.innerHeight * 1.8)) break;
      if (!isRenderedCard(current)) continue;
      const text = comparableText(current.innerText || current.textContent || "");
      const linkCount = current.querySelectorAll('a[href]').length;
      const widthRatio = rect.width / Math.max(1, imageRect.width);
      const heightRatio = rect.height / Math.max(1, imageRect.height);
      const score = (text.length >= 6 && text.length <= 1200 ? 80 : 0)
        + (linkCount > 0 ? 20 : 0)
        + (widthRatio <= 1.65 ? 12 : 0)
        + (heightRatio <= 2.25 ? 8 : 0)
        - steps * .01;
      if (score > bestScore) {
        best = current;
        bestScore = score;
      }
    }
    return best;
  }

  function overlapRatio(left, right) {
    const width = Math.max(0, Math.min(left.right, right.right) - Math.max(left.left, right.left));
    const height = Math.max(0, Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top));
    const intersection = width * height;
    const smaller = Math.min(left.width * left.height, right.width * right.height);
    return smaller > 0 ? intersection / smaller : 0;
  }

  function visibleLayoutCardCandidates() {
    const maxWidth = Math.min(620, window.innerWidth * .58);
    const maxHeight = Math.max(760, window.innerHeight * 1.35);
    const candidates = Array.from(document.querySelectorAll("*")).slice(0, MAX_REACT_ELEMENTS)
      .map((node) => ({
        node,
        rect: node.getBoundingClientRect(),
        text: comparableText(node.innerText || node.textContent || "")
      }))
      .filter(({ node, rect, text }) => (
        rect.width >= 180 && rect.width <= maxWidth
        && rect.height >= 240 && rect.height <= maxHeight
        && rect.right > 0 && rect.left < window.innerWidth
        && rect.bottom > 0 && rect.top < window.innerHeight
        && text.length >= 8 && text.length <= 1_200
        && isRenderedCard(node)
      ))
      .sort((left, right) => (right.rect.width * right.rect.height) - (left.rect.width * left.rect.height));
    const cards = [];
    const rects = [];
    for (const candidate of candidates) {
      if (rects.some((rect) => overlapRatio(rect, candidate.rect) >= .82)) continue;
      cards.push(candidate.node);
      rects.push(candidate.rect);
      if (cards.length >= 80) break;
    }
    return cards;
  }

  function localWorksForCard(card) {
    if (isDouyinLiveCard(card)) return [];
    const output = new Map();
    const nodes = [card, ...Array.from(card.querySelectorAll("*")).slice(0, 90)];
    const seenFibers = new WeakSet();
    for (const node of nodes) {
      for (const key of reactPropertyNames(node)) {
        if (!/^__(?:reactProps|reactFiber|reactContainer)\$/.test(key)) continue;
        const root = dataProperty(node, key);
        findWorks(root, output, new WeakSet(), 0);
        let fiber = /^__reactFiber\$/.test(key) ? root : null;
        for (let steps = 0; fiber && typeof fiber === "object" && steps < 24; steps += 1, fiber = dataProperty(fiber, "return")) {
          if (seenFibers.has(fiber)) break;
          seenFibers.add(fiber);
          findWorks(dataProperty(fiber, "memoizedProps"), output, new WeakSet(), 0);
          findWorks(dataProperty(fiber, "pendingProps"), output, new WeakSet(), 0);
          findWorks(dataProperty(fiber, "memoizedState"), output, new WeakSet(), 0);
          const stateNode = dataProperty(dataProperty(fiber, "return"), "stateNode");
          if (stateNode instanceof Element && stateNode !== card
              && !stateNode.contains(card) && !card.contains(stateNode)) break;
        }
      }
    }
    return Array.from(output.values());
  }

  function comparableText(value) {
    return String(value || "").replace(/\s+/g, "").replace(/[.。…·|｜#@]/g, "").toLowerCase();
  }

  function comparableUrl(value) {
    try {
      const url = new URL(String(value || ""), location.href);
      return `${url.hostname}${decodeURIComponent(url.pathname)}`.toLowerCase();
    } catch (_error) {
      return String(value || "").split(/[?#]/)[0].toLowerCase();
    }
  }

  function visualUrlKeys(value) {
    const raw = String(value || "").trim();
    if (!raw) return [];
    const keys = [];
    let path = raw.split(/[?#]/)[0];
    if (/^https?:\/\//i.test(raw)) {
      try {
        const parsed = new URL(raw, location.href);
        path = decodeURIComponent(parsed.pathname);
        keys.push(`url:${parsed.hostname.toLowerCase()}${path.toLowerCase()}`);
      } catch (_error) {
        path = raw.split(/[?#]/)[0];
      }
    } else {
      try { path = decodeURIComponent(path); } catch (_error) { /* keep the raw path */ }
    }
    const leaf = String(path.split("/").filter(Boolean).pop() || "").toLowerCase();
    const stableLeaf = leaf.split("~")[0].replace(/\.(?:avif|webp|png|jpe?g)$/i, "");
    if (stableLeaf.length >= 16) keys.push(`asset:${stableLeaf}`);
    return Array.from(new Set(keys));
  }

  function workVisualUrls(work) {
    const values = [];
    const visit = (value, depth = 0) => {
      if (depth > 5 || value == null) return;
      if (typeof value === "string") {
        values.push(...visualUrlKeys(value));
        return;
      }
      if (Array.isArray(value)) {
        value.slice(0, 12).forEach((item) => visit(item, depth + 1));
        return;
      }
      if (typeof value !== "object") return;
      for (const [key, item] of Object.entries(value)) {
        if (/^(?:url|url_list|uri|cover|origin_cover|dynamic_cover|download_addr|play_addr)$/i.test(key)) {
          visit(item, depth + 1);
        }
      }
    };
    visit(work?.video);
    visit(work?.images);
    visit(work?.imagePostInfo);
    visit(work?.image_post_info);
    visit(work?.cover);
    visit(work?.originCover);
    visit(work?.origin_cover);
    visit(work?.dynamicCover);
    visit(work?.dynamic_cover);
    return Array.from(new Set(values.filter((value) => value.length >= 12)));
  }

  function mediaVisualUrls(media) {
    const values = media?.tagName === "VIDEO"
      ? [media.poster, media.getAttribute?.("poster")]
      : [media?.currentSrc, media?.src, media?.getAttribute?.("src")];
    try {
      const background = String(getComputedStyle(media).backgroundImage || "");
      for (const match of background.matchAll(/url\(["']?([^"')]+)["']?\)/g)) values.push(match[1]);
    } catch (_error) {
      // The image or video URL is sufficient when computed style is unavailable.
    }
    return Array.from(new Set(values.flatMap(visualUrlKeys)));
  }

  function cardVisualUrls(card) {
    return Array.from(card.querySelectorAll("img,video"))
      .flatMap((media) => media.tagName === "VIDEO"
        ? [media.poster, media.getAttribute?.("poster")]
        : [media.currentSrc, media.src, media.getAttribute?.("src")])
      .flatMap(visualUrlKeys);
  }

  function urlEvidenceScore(cardUrls, workUrls) {
    for (const cardUrl of cardUrls) {
      for (const workUrl of workUrls) {
        if (cardUrl === workUrl) return cardUrl.startsWith("asset:") ? 680 : 720;
        const cardTail = cardUrl.split("/").pop();
        const workTail = workUrl.split("/").pop();
        if (cardTail && cardTail.length >= 12 && cardTail === workTail) return 620;
      }
    }
    return 0;
  }

  function currentSearchKeyword() {
    try {
      const pageUrl = new URL(location.href);
      const queryKeyword = pageUrl.searchParams.get("keyword") || pageUrl.searchParams.get("q");
      // Search can be opened above a creator route as
      // /user/<id>/search/<keyword>; do not require /search to be the root.
      const pathMatch = pageUrl.pathname.match(/(?:^|\/)search\/([^/?#]+)/);
      return String(queryKeyword || (pathMatch ? decodeURIComponent(pathMatch[1]) : ""))
        .normalize("NFKC").trim();
    } catch (_error) {
      return "";
    }
  }

  function currentSearchResultType() {
    try {
      const value = String(new URL(location.href).searchParams.get("type") || "general").toLowerCase();
      return ["video", "user", "live"].includes(value) ? value : "general";
    } catch (_error) {
      return "general";
    }
  }

  function searchKeywordFromPayloadUrl(value) {
    try {
      const payloadUrl = new URL(absoluteUrl(value));
      if (payloadUrl.protocol !== "https:" || payloadUrl.hostname !== "www.douyin.com") return "";
      if (!["/aweme/v1/web/general/search/stream/", "/aweme/v1/web/general/search/single/", "/aweme/v1/web/search/item/"].includes(payloadUrl.pathname)) return "";
      return String(payloadUrl.searchParams.get("keyword") || "").normalize("NFKC").trim();
    } catch (_error) {
      return "";
    }
  }

  function isCurrentSearchPayloadUrl(value, expectedKeyword = currentSearchKeyword()) {
    try {
      const payloadUrl = new URL(absoluteUrl(value));
      if (payloadUrl.protocol !== "https:" || payloadUrl.hostname !== "www.douyin.com") return false;
      if (!["/aweme/v1/web/general/search/stream/", "/aweme/v1/web/general/search/single/", "/aweme/v1/web/search/item/"].includes(payloadUrl.pathname)) return false;
      const pageKeyword = String(expectedKeyword || "").normalize("NFKC").trim();
      const payloadKeyword = String(payloadUrl.searchParams.get("keyword") || "").normalize("NFKC").trim();
      // Search candidates are scoped by an exact keyword. Treating a missing
      // or older keyword as current lets a late response from the lower page
      // overwrite the newest search layer.
      return Boolean(pageKeyword && payloadKeyword && pageKeyword === payloadKeyword);
    } catch (_error) {
      return false;
    }
  }

  function isInitialCurrentSearchPayloadUrl(value, expectedKeyword = currentSearchKeyword()) {
    if (!isCurrentSearchPayloadUrl(value, expectedKeyword)) return false;
    try {
      const payloadUrl = new URL(absoluteUrl(value));
      return payloadUrl.pathname === "/aweme/v1/web/general/search/stream/"
        || Number(payloadUrl.searchParams.get("offset") || 0) === 0;
    } catch (_error) {
      return false;
    }
  }

  function currentCreatorStableId() {
    try {
      const match = String(location.pathname || "").match(/^\/user\/([^/?#]+)/);
      return match ? decodeURIComponent(match[1]) : "";
    } catch (_error) {
      return "";
    }
  }

  function creatorStableIdFromPayloadUrl(value) {
    try {
      const payloadUrl = new URL(absoluteUrl(value));
      if (payloadUrl.protocol !== "https:" || payloadUrl.hostname !== "www.douyin.com") return "";
      if (!payloadUrl.pathname.includes("/aweme/post")) return "";
      return String(payloadUrl.searchParams.get("sec_user_id") || payloadUrl.searchParams.get("user_id") || "").trim();
    } catch (_error) {
      return "";
    }
  }

  function isCurrentCreatorPayloadUrl(value, expectedStableId = currentCreatorStableId()) {
    const pageStableId = String(expectedStableId || "").trim();
    if (!pageStableId) return false;
    return creatorStableIdFromPayloadUrl(value) === pageStableId;
  }

  function isInitialCurrentCreatorPayloadUrl(value, expectedStableId = currentCreatorStableId()) {
    if (!isCurrentCreatorPayloadUrl(value, expectedStableId)) return false;
    try {
      const payloadUrl = new URL(absoluteUrl(value));
      return Number(payloadUrl.searchParams.get("max_cursor") || payloadUrl.searchParams.get("cursor") || 0) === 0;
    } catch (_error) {
      return false;
    }
  }

  function mergeSearchPayloadFrames(frames) {
    const uniqueFrames = [];
    const seen = new Set();
    for (const payload of frames) {
      if (!payload || typeof payload !== "object" || uniqueFrames.length >= 32) continue;
      let signature = "";
      try {
        signature = JSON.stringify(payload);
      } catch (_error) {
        signature = "";
      }
      if (signature && seen.has(signature)) continue;
      if (signature) seen.add(signature);
      uniqueFrames.push(payload);
    }
    const dataFrames = uniqueFrames.filter((payload) => Array.isArray(payload?.data) && payload.data.length);
    if (!dataFrames.length) return uniqueFrames;
    return [{
      ...dataFrames[0],
      ...dataFrames[dataFrames.length - 1],
      data: dataFrames.flatMap((payload) => payload.data)
    }];
  }

  function embeddedJsonPayloads(raw) {
    const frames = [];
    const stack = [];
    let start = -1;
    let inString = false;
    let escaped = false;
    for (let index = 0; index < raw.length && frames.length < 32; index += 1) {
      const character = raw[index];
      if (start < 0) {
        if (character !== "{" && character !== "[") continue;
        start = index;
        stack.push(character);
        continue;
      }
      if (inString) {
        if (escaped) escaped = false;
        else if (character === "\\") escaped = true;
        else if (character === '"') inString = false;
        continue;
      }
      if (character === '"') {
        inString = true;
        continue;
      }
      if (character === "{" || character === "[") {
        stack.push(character);
        continue;
      }
      if (character !== "}" && character !== "]") continue;
      const opening = stack.pop();
      const matches = (opening === "{" && character === "}") || (opening === "[" && character === "]");
      if (!matches) {
        start = -1;
        stack.length = 0;
        continue;
      }
      if (stack.length) continue;
      try {
        const payload = JSON.parse(raw.slice(start, index + 1));
        if (payload && typeof payload === "object") frames.push(payload);
      } catch (_error) {
        // Skip acknowledgement text and incomplete stream segments.
      }
      start = -1;
      inString = false;
      escaped = false;
    }
    return frames;
  }

  function framedSearchPayloads(text) {
    const raw = String(text || "");
    if (!raw) return [];
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? [parsed] : [];
    } catch (_error) {
      // The current Douyin first-page search endpoint uses byte-sized hex frames.
    }
    const frames = embeddedJsonPayloads(raw);
    if (typeof TextEncoder !== "function" || typeof TextDecoder !== "function") {
      return mergeSearchPayloadFrames(frames);
    }
    const bytes = new TextEncoder().encode(raw);
    const decoder = new TextDecoder();
    let offset = 0;
    while (offset < bytes.length && frames.length < 32) {
      let lineEnd = offset;
      while (lineEnd + 1 < bytes.length && !(bytes[lineEnd] === 13 && bytes[lineEnd + 1] === 10)) lineEnd += 1;
      if (lineEnd + 1 >= bytes.length) break;
      const sizeText = decoder.decode(bytes.slice(offset, lineEnd)).trim();
      if (!/^[0-9a-f]+$/i.test(sizeText)) break;
      const size = Number.parseInt(sizeText, 16);
      offset = lineEnd + 2;
      if (!Number.isFinite(size) || size <= 0 || offset + size > bytes.length) break;
      try {
        const payload = JSON.parse(decoder.decode(bytes.slice(offset, offset + size)));
        if (payload && typeof payload === "object") frames.push(payload);
      } catch (_error) {
        // Ignore acknowledgement or incomplete frames without guessing content.
      }
      offset += size;
      if (bytes[offset] === 13 && bytes[offset + 1] === 10) offset += 2;
    }
    return mergeSearchPayloadFrames(frames);
  }

  async function responsePayloads(url, response) {
    const payloadUrl = new URL(absoluteUrl(url));
    if (payloadUrl.pathname === "/aweme/v1/web/general/search/stream/") {
      const text = typeof originalResponseText === "function"
        ? await originalResponseText.call(response)
        : await response.text();
      return framedSearchPayloads(text);
    }
    const payload = typeof originalResponseJson === "function"
      ? await originalResponseJson.call(response)
      : await response.json();
    return payload && typeof payload === "object" ? [payload] : [];
  }

  function orderedSearchWorksFromPayload(payload) {
    const output = new Map();
    for (const row of Array.isArray(payload?.data) ? payload.data : []) {
      const mixItems = row?.aweme_mix_info?.mix_items || row?.awemeMixInfo?.mixItems;
      const work = row?.aweme_info || row?.awemeInfo || (Array.isArray(mixItems) ? mixItems[0] : null);
      if (looksLikeWork(work) && !output.has(workId(work))) output.set(workId(work), work);
    }
    return Array.from(output.values());
  }

  function cachedSearchWorks(keyword = currentSearchKeyword(), requestContext = activePageContext) {
    const output = new Map();
    for (const item of recentWorkPayloads) {
      if (!isCurrentSearchPayloadUrl(item.url, keyword)) continue;
      if (!samePageGeneration(item.requestContext, requestContext)) continue;
      for (const work of orderedSearchWorksFromPayload(item.payload)) output.set(workId(work), work);
      const nested = new Map();
      findWorks(item.payload, nested, new WeakSet(), 0);
      for (const [id, work] of nested) if (!output.has(id)) output.set(id, work);
    }
    return Array.from(output.values());
  }

  function cachedCreatorWorks(stableId = currentCreatorStableId(), requestContext = activePageContext) {
    const output = new Map();
    for (const item of recentWorkPayloads) {
      if (!isCurrentCreatorPayloadUrl(item.url, stableId)) continue;
      if (!samePageGeneration(item.requestContext, requestContext)) continue;
      for (const work of Array.isArray(item.payload?.aweme_list) ? item.payload.aweme_list : []) {
        if (looksLikeWork(work) && !output.has(workId(work))) output.set(workId(work), work);
      }
      const nested = new Map();
      findWorks(item.payload, nested, new WeakSet(), 0);
      for (const [id, work] of nested) if (!output.has(id)) output.set(id, work);
    }
    return Array.from(output.values());
  }

  function publishVisibleSearchSnapshot(source = "retry", keyword = currentSearchKeyword()) {
    if (!active) return 0;
    if (activePageContext?.contextType !== "search" || !PageModel?.isBatchSearch(activePageContext)) return 0;
    const normalizedKeyword = String(keyword || "").normalize("NFKC").trim();
    if (!normalizedKeyword || currentSearchKeyword() !== normalizedKeyword) return 0;
    const discovered = discoverVisibleReactWorks({ allowSearchCache: true, keyword: normalizedKeyword });
    if (!discovered.length) return 0;
    const url = new URL("/brandbai/visible-react-discovery", location.origin);
    url.searchParams.set("source", source);
    url.searchParams.set("keyword", normalizedKeyword);
    if (Number(window.scrollY || 0) < 320) url.searchParams.set("reset_order", "1");
    publish(url.href, { aweme_list: discovered });
    return discovered.length;
  }

  function scheduleVisibleSearchDiscovery(keyword = currentSearchKeyword()) {
    if (typeof setTimeout !== "function") return;
    const normalizedKeyword = String(keyword || "").normalize("NFKC").trim();
    if (!normalizedKeyword) return;
    for (const timer of visibleSearchRetryTimers) clearTimeout(timer);
    visibleSearchRetryTimers = [250, 900, 1_800].map((delay) => setTimeout(() => {
      publishVisibleSearchSnapshot("search_response", normalizedKeyword);
    }, delay));
  }

  function chooseMediaWork(media, works) {
    const mediaUrls = mediaVisualUrls(media);
    if (!mediaUrls.length || !works.length) return null;
    const ranked = works.map((work, index) => ({
      work,
      score: urlEvidenceScore(mediaUrls, workVisualUrls(work)) - index * .001
    })).sort((left, right) => right.score - left.score);
    return ranked[0]?.score >= 619 ? ranked[0].work : null;
  }

  function isTopmostMediaSurface(media, card) {
    if (!isRenderedCard(media) || typeof document.elementsFromPoint !== "function") return false;
    const rect = media.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= window.innerHeight) return false;
    const points = [
      [rect.left + rect.width * .5, Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height * .45))],
      [rect.left + rect.width * .25, Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height * .65))]
    ];
    return points.some(([x, y]) => document.elementsFromPoint(x, y).some((hit) => (
      media === hit || media.contains(hit) || hit.contains?.(media)
      || card === hit || card?.contains(hit) || hit.contains?.(card)
    )));
  }

  function chooseCardWork(card, works) {
    if (!works.length) return null;
    const hrefIds = new Set(Array.from(card.querySelectorAll('[href*="/video/"],[href*="/note/"],[href*="modal_id="]'))
      .flatMap((node) => String(node.href || node.getAttribute("href") || "").match(/\d{8,}/g) || []));
    const cardText = comparableText(card.innerText || card.textContent || "");
    const cardUrls = cardVisualUrls(card);
    const ranked = works.map((work, index) => {
      const title = comparableText(work.desc || work.title || work.itemTitle || work.caption || "");
      const author = comparableText(work.author?.nickname || work.authorInfo?.nickname || "");
      const directId = workIds(work).some((id) => hrefIds.has(id));
      const titleProbe = title.slice(0, Math.min(36, title.length));
      const shortProbe = title.slice(0, Math.min(12, title.length));
      const titleEvidence = titleProbe.length >= 4 && cardText.includes(titleProbe)
        ? 360
        : (shortProbe.length >= 4 && cardText.includes(shortProbe) ? 240 : 0);
      const visualEvidence = urlEvidenceScore(cardUrls, workVisualUrls(work));
      const score = (directId ? 1000 : 0)
        + visualEvidence
        + titleEvidence
        + (author.length >= 2 && cardText.includes(author) ? 30 : 0)
        - index * .001;
      return { work, score, hasStrongEvidence: directId || visualEvidence >= 620 || titleEvidence >= 240 };
    }).sort((left, right) => right.score - left.score);
    const winner = ranked[0];
    return winner?.hasStrongEvidence ? winner.work : null;
  }

  function lowestCommonAncestor(nodes) {
    if (!nodes.length) return null;
    let candidate = nodes[0];
    while (candidate && !nodes.every((node) => candidate.contains(node))) candidate = candidate.parentElement;
    return candidate;
  }

  function discoverVisibleReactWorks(options = {}) {
    if (!active || typeof Element !== "function") return [];
    const media = Array.from(new Set([
      ...Array.from(document.images || []),
      ...Array.from(document.querySelectorAll('video,canvas,[role="img"]'))
    ]));
    const imageCards = media
      .map(visualCardForImage)
      .filter(Boolean);
    const mediaCards = Array.from(new Set(imageCards));
    const cachedWorks = options.allowSearchCache === true
      ? cachedSearchWorks(String(options.keyword || ""), options.requestContext || activePageContext)
      : options.allowCreatorCache === true
        ? cachedCreatorWorks(String(options.creatorStableId || ""), options.requestContext || activePageContext)
        : [];
    const cachedWorkByCard = new Map();
    const matchedMediaRows = media.map((surface) => {
      const rect = surface.getBoundingClientRect();
      if (rect.width < 140 || rect.height < 140 || !isRenderedCard(surface)) return null;
      const work = chooseMediaWork(surface, cachedWorks);
      if (!work) return null;
      const card = visualCardForImage(surface) || surface;
      cachedWorkByCard.set(card, work);
      return { surface, card, work };
    }).filter(Boolean);
    const topmostMatchedCards = Array.from(new Set(matchedMediaRows
      .filter(({ surface, card }) => isTopmostMediaSurface(surface, card))
      .map(({ card }) => card)));
    const topmostMediaCards = mediaCards.filter(isTopmostCard);
    const layoutCards = topmostMediaCards.length ? [] : visibleLayoutCardCandidates();
    const allCards = topmostMediaCards.length ? mediaCards : layoutCards;
    const topmostCards = topmostMatchedCards.length
      ? topmostMatchedCards
      : (topmostMediaCards.length ? topmostMediaCards : layoutCards.filter(isTopmostCard));
    const activeRoot = lowestCommonAncestor(topmostCards);
    const activeCards = (activeRoot && activeRoot !== document.body && activeRoot !== document.documentElement
      ? allCards.filter((card) => activeRoot.contains(card) && isRenderedCard(card))
      : topmostCards).filter((card) => !isDouyinLiveCard(card));
    let globalWorks = null;
    let hintedCount = 0;
    const rows = activeCards.map((card, domIndex) => {
      const cachedWork = cachedWorkByCard.get(card) || chooseCardWork(card, cachedWorks);
      const localWork = cachedWork ? null : chooseCardWork(card, localWorksForCard(card));
      const hintedWork = cachedWork || localWork ? null : visibleCardStub(card);
      if (hintedWork) hintedCount += 1;
      if (!cachedWork && !localWork && !hintedWork && !globalWorks) globalWorks = discoverReactWorks();
      return {
        card,
        rect: card.getBoundingClientRect(),
        domIndex,
        work: cachedWork || localWork || hintedWork || chooseCardWork(card, globalWorks || [])
      };
    }).filter((row) => row.work);
    rows.sort((left, right) => {
      const tolerance = Math.max(12, Math.min(left.rect.height, right.rect.height) * .16);
      const delta = left.rect.top - right.rect.top;
      if (Math.abs(delta) > tolerance) return delta;
      return left.rect.left - right.rect.left || left.domIndex - right.domIndex;
    });
    const seen = new Set();
    const discovered = rows.map(({ work }) => work).filter((work) => {
      const id = workId(work);
      if (!id || seen.has(id)) return false;
      seen.add(id);
      return true;
    }).map(safeCloneWork).filter(Boolean);
    lastVisibleDiscoveryStats = {
      mediaCount: media.length,
      cardCount: activeCards.length,
      hintedCount,
      discoveredCount: discovered.length,
      cachedSearchCount: cachedWorks.length,
      matchedMediaCount: matchedMediaRows.length
    };
    return discovered;
  }

  function sleep(milliseconds) {
    return new Promise((resolve) => setTimeout(resolve, milliseconds));
  }

  function detailRunError(run) {
    if (run.errorCode) return run.errorCode;
    if (!active || run.context.href !== location.href || !samePageGeneration(run.context)) return "stale_context";
    if (Date.now() >= run.deadline) return "hydration_timeout";
    return "";
  }

  function cancelDetailRun(run, code) {
    run.errorCode = code;
    run.cancel?.(code);
  }

  async function fetchDetailPayload(url, run, decode = null) {
    const controller = new AbortController();
    let timer;
    const cancelled = new Promise((_resolve, reject) => {
      run.cancel = (code) => { controller.abort(); reject(Object.assign(new Error(code), { code })); };
      timer = setTimeout(() => run.cancel?.("detail_timeout"),
        Math.max(1, Math.min(DETAIL_REQUEST_TIMEOUT_MS, run.deadline - Date.now())));
    });
    // The deadline covers headers AND the body; an unresponsive body must not
    // block the rest of the selected works. A late result has no side effects.
    const operation = (async () => {
      const response = await originalFetch.call(window, url, { credentials: "include", signal: controller.signal });
      if ([401, 403, 429].includes(response?.status)) throw Object.assign(new Error("access_restricted"), { code: "access_restricted" });
      if (!response?.ok) throw Object.assign(new Error("detail_http_error"), { code: "detail_http_error" });
      const length = Number(response?.headers?.get?.("content-length"));
      if (Number.isFinite(length) && length > MAX_CONTENT_LENGTH) throw Object.assign(new Error("detail_too_large"), { code: "detail_too_large" });
      if (/text\/html|application\/xhtml/i.test(String(response?.headers?.get?.("content-type") || ""))) {
        throw Object.assign(new Error("detail_invalid_response"), { code: "detail_invalid_response" });
      }
      // Bypass our Response observer for extension-owned requests. Publishing
      // must happen only AFTER identity/context validation, never in json().
      return decode ? decode(response)
        : typeof originalResponseJson === "function" ? originalResponseJson.call(response) : response.json();
    })();
    try { return await Promise.race([operation, cancelled]); }
    catch (error) {
      if (error?.name === "SyntaxError") throw Object.assign(new Error("detail_invalid_response"), { code: "detail_invalid_response" });
      throw error;
    }
    finally { clearTimeout(timer); run.cancel = null; controller.abort(); }
  }

  async function publishRequestedWorkDetails(requestedIds, discovered, run) {
    const errors = {};
    const resolved = new Set();
    const outcome = { detailCount: 0, detailErrors: errors, errorCode: "" };
    if (typeof originalFetch !== "function") return { ...outcome, errorCode: "bridge_unavailable" };
    const aliases = new Map();
    for (const work of discovered) {
      const primary = workId(work);
      for (const identity of workIds(work)) aliases.set(identity, primary);
    }
    const detailIds = Array.from(new Set((Array.isArray(requestedIds) ? requestedIds : [])
      .map((value) => String(value || "").trim())
      .filter((value) => /^\d{8,}$/.test(value))
      .map((value) => aliases.get(value) || value)))
      .slice(0, MAX_DETAIL_REQUESTS);
    let consecutiveTimeouts = 0;
    for (let index = 0; index < detailIds.length; index += 1) {
      const stopped = detailRunError(run);
      if (stopped) { outcome.errorCode = stopped; break; }
      const url = `${location.origin}/aweme/v1/web/aweme/detail/?aweme_id=${encodeURIComponent(detailIds[index])}`;
      try {
        const payload = await fetchDetailPayload(url, run);
        const stale = detailRunError(run);
        if (stale) { outcome.errorCode = stale; break; }
        const message = String(payload?.status_msg || payload?.message || "");
        if (/验证码|安全验证|访问频繁|操作频繁|captcha|verify/i.test(message)) {
          throw Object.assign(new Error("access_restricted"), { code: "access_restricted" });
        }
        if (!workPayloadMatchesRequestedIds(payload, new Set([detailIds[index]]))) {
          throw Object.assign(new Error("detail_identity_mismatch"), { code: "detail_identity_mismatch" });
        }
        publish(url, payload, run.context);
        resolved.add(detailIds[index]);
        outcome.detailCount += 1;
        consecutiveTimeouts = 0;
      } catch (error) {
        const code = error?.code || "detail_request_failed";
        for (const id of requestedIds) if ((aliases.get(id) || id) === detailIds[index]) errors[id] = code;
        consecutiveTimeouts = code === "detail_timeout" ? consecutiveTimeouts + 1 : 0;
        if (["access_restricted", "detail_invalid_response", "stale_context", "hydration_cancelled"].includes(code)) {
          outcome.errorCode = code;
          break;
        }
        if (consecutiveTimeouts >= 3) { outcome.errorCode = "hydration_timeout"; break; }
      }
      if (index + 1 < detailIds.length) await sleep(DETAIL_REQUEST_GAP_MS);
    }
    if (outcome.errorCode) {
      for (const id of requestedIds) if (!resolved.has(aliases.get(id) || id) && !errors[id]) errors[id] = outcome.errorCode;
    }
    return outcome;
  }

  function workPayloadMatchesRequestedIds(payload, requestedIds) {
    if (!requestedIds.size || !payload || typeof payload !== "object") return false;
    const found = new Map();
    findWorks(payload, found, new WeakSet(), 0);
    return Array.from(found.values()).some((work) => workIds(work).some((id) => requestedIds.has(id)));
  }

  async function replayWorkPayloads(requestedIds = [], requestId = "", requestContext = {}) {
    if (!active) return;
    requestContext = { ...activePageContext, ...requestContext };
    const requested = new Set((Array.isArray(requestedIds) ? requestedIds : [])
      .map((value) => String(value || "").trim())
      .filter((value) => /^\d{8,}$/.test(value)));
    const contextType = String(requestContext.contextType || "");
    const contextKey = String(requestContext.contextKey || "");
    const keyword = String(requestContext.keyword || "").normalize("NFKC").trim();
    const creatorStableId = contextType === "creator" ? currentCreatorStableId() : "";
    if (!requested.size && contextType === "creator") {
      const recovery = recoverCurrentCreatorPayloads(creatorStableId);
      if (recovery) await recovery;
    }
    const replayablePayloads = recentWorkPayloads.filter((item) => {
      if (requested.size) return workPayloadMatchesRequestedIds(item.payload, requested);
      if (!samePageGeneration(item.requestContext, requestContext)) return false;
      if (contextType === "search") return isCurrentSearchPayloadUrl(item.url, keyword);
      if (contextType === "creator") return isCurrentCreatorPayloadUrl(item.url, creatorStableId);
      // Feed discovery must come from cards visible in the current DOM. Creator
      // replay is limited to the stable ID in the current /user/ route, so an
      // older search or another creator cannot collapse or contaminate the list.
      return false;
    });
    for (const item of replayablePayloads) {
      window.postMessage({ type: MESSAGE_TYPE, ...item }, location.origin);
    }
    let discoveryError = "";
    let discovered = [];
    try {
      discovered = requested.size
      ? (() => {
        const activeSurfaceWorks = discoverActiveSurfaceWorks(Array.from(requested));
        const resolvedIds = new Set(activeSurfaceWorks.flatMap(workIds));
        const unresolvedIds = Array.from(requested).filter((id) => !resolvedIds.has(id));
        const otherWorks = unresolvedIds.length ? discoverReactWorks(unresolvedIds) : [];
        const merged = new Map();
        for (const work of [...activeSurfaceWorks, ...otherWorks]) {
          const id = workId(work);
          if (id && !merged.has(id)) merged.set(id, work);
        }
        return Array.from(merged.values());
      })()
      : ["creator", "search", "feed"].includes(contextType)
        ? discoverVisibleReactWorks({
          allowSearchCache: contextType === "search",
          allowCreatorCache: contextType === "creator",
          keyword,
          creatorStableId,
          requestContext
        })
        : [];
    } catch (_error) {
      // Discovery failure must not prevent the selected works' detail fallback.
      discoveryError = "work_discovery_failed";
    }
    if (discovered.length) {
      const url = new URL("/brandbai/react-discovery", location.origin);
      if (requestId) url.searchParams.set("request_id", String(requestId));
      if (contextKey) url.searchParams.set("context_key", contextKey);
      if (contextType) url.searchParams.set("context_type", contextType);
      if (keyword) url.searchParams.set("keyword", keyword);
      publish(url.href, { aweme_list: discovered }, requestContext);
    }
    let details = { detailCount: 0, detailErrors: {}, errorCode: "" };
    if (requested.size && requestContext.discoveryOnly !== true) {
      const runKey = requestId || `automatic-${Date.now()}-${Math.random()}`;
      const run = { context: { ...requestContext }, deadline: Infinity, errorCode: "", cancel: null };
      activeDetailRequests.set(runKey, run);
      const operation = detailRequestQueue.then(() => {
        run.deadline = Date.now() + DETAIL_BATCH_BUDGET_MS;
        return publishRequestedWorkDetails(Array.from(requested), discovered, run);
      });
      detailRequestQueue = operation.catch(() => {});
      try { details = await operation; }
      finally { activeDetailRequests.delete(runKey); }
    }
    window.postMessage({
      type: DISCOVERY_COMPLETE_TYPE,
      requestId: String(requestId || ""),
      contextKey,
      requestedCount: Array.isArray(requestedIds) ? requestedIds.length : 0,
      discoveredCount: discovered.length,
      detailCount: details.detailCount,
      detailErrors: details.detailErrors,
      errorCode: details.errorCode || discoveryError
    }, location.origin);
  }

  function recoverCurrentSearchPayloads(keyword = currentSearchKeyword()) {
    const normalizedKeyword = String(keyword || "").normalize("NFKC").trim();
    if (!normalizedKeyword) return null;
    if (cachedSearchWorks(normalizedKeyword).length
        || typeof originalFetch !== "function"
        || typeof globalThis.performance?.getEntriesByType !== "function") return null;
    const urls = Array.from(new Set(globalThis.performance.getEntriesByType("resource")
      .map((entry) => String(entry?.name || ""))
      .filter((url) => isInitialCurrentSearchPayloadUrl(url, normalizedKeyword))))
      .slice(-4)
      .reverse();
    if (!urls.length) return null;
    return recoverPagePayloads(urls, `search:${normalizedKeyword}`);
  }

  function recoverCurrentCreatorPayloads(stableId = currentCreatorStableId()) {
    const normalizedStableId = String(stableId || "").trim();
    if (!normalizedStableId) return null;
    if (recentWorkPayloads.some((item) => isInitialCurrentCreatorPayloadUrl(item.url, normalizedStableId))
        || typeof originalFetch !== "function"
        || typeof globalThis.performance?.getEntriesByType !== "function") return null;
    const urls = Array.from(new Set(globalThis.performance.getEntriesByType("resource")
      .map((entry) => String(entry?.name || ""))
      .filter((url) => isInitialCurrentCreatorPayloadUrl(url, normalizedStableId))))
      .slice(-4)
      .reverse();
    if (!urls.length) return null;
    return recoverPagePayloads(urls, `creator:${normalizedStableId}`);
  }

  function recoverPagePayloads(urls, scope) {
    const context = pageContextSnapshot();
    const key = `${context.href}|${context.generation}|${scope}`;
    if (activeRecoveries.has(key)) return activeRecoveries.get(key);
    const runKey = `recovery:${key}`;
    const run = { context, deadline: Date.now() + DETAIL_BATCH_BUDGET_MS, errorCode: "", cancel: null };
    activeDetailRequests.set(runKey, run);
    const operation = (async () => {
      let recovered = 0;
      for (const url of urls) {
        if (detailRunError(run)) break;
        try {
          const payloads = await fetchDetailPayload(url, run, (response) => responsePayloads(url, response));
          if (detailRunError(run)) break;
          for (const payload of payloads) publish(url, payload, context);
          if (payloads.length) recovered += 1;
        } catch (error) {
          // A restricted or stalled page must not cause repeated recovery traffic.
          if (["access_restricted", "detail_invalid_response", "detail_timeout", "stale_context", "hydration_cancelled"].includes(error?.code)) break;
        }
      }
      return recovered;
    })().finally(() => { activeDetailRequests.delete(runKey); activeRecoveries.delete(key); });
    activeRecoveries.set(key, operation);
    return operation;
  }

  async function replayVisibleWorkPayload(requestId = "", requestContext = {}) {
    if (!active) return;
    requestContext = { ...activePageContext, ...requestContext };
    const contextType = String(requestContext.contextType || "");
    const contextKey = String(requestContext.contextKey || "");
    const keyword = String(requestContext.keyword || "").normalize("NFKC").trim();
    const creatorStableId = contextType === "creator" ? currentCreatorStableId() : "";
    if (contextType === "search") {
      const recovery = recoverCurrentSearchPayloads(keyword);
      if (recovery) await recovery;
      for (const item of recentWorkPayloads) {
        if (samePageGeneration(item.requestContext, requestContext)
            && isCurrentSearchPayloadUrl(item.url, keyword)) {
          window.postMessage({ type: MESSAGE_TYPE, ...item }, location.origin);
        }
      }
    } else if (contextType === "creator") {
      const recovery = recoverCurrentCreatorPayloads(creatorStableId);
      if (recovery) await recovery;
      for (const item of recentWorkPayloads) {
        if (samePageGeneration(item.requestContext, requestContext)
            && isCurrentCreatorPayloadUrl(item.url, creatorStableId)) {
          window.postMessage({ type: MESSAGE_TYPE, ...item }, location.origin);
        }
      }
    }
    if (!active || requestContext.href !== location.href || !samePageGeneration(requestContext)) return;
    const discovered = discoverVisibleReactWorks({
      allowSearchCache: contextType === "search",
      allowCreatorCache: contextType === "creator",
      keyword,
      creatorStableId,
      requestContext
    });
    if (discovered.length) {
      const url = new URL("/brandbai/visible-react-discovery", location.origin);
      if (requestId) url.searchParams.set("request_id", requestId);
      if (contextKey) url.searchParams.set("context_key", contextKey);
      if (contextType) url.searchParams.set("context_type", contextType);
      if (keyword) url.searchParams.set("keyword", keyword);
      if (Number(window.scrollY || 0) < 320) url.searchParams.set("reset_order", "1");
      publish(url.href, { aweme_list: discovered }, requestContext);
    }
    window.postMessage({
      type: VISIBLE_DISCOVERY_COMPLETE_TYPE,
      requestId: String(requestId || ""),
      contextKey,
      ...lastVisibleDiscoveryStats
    }, location.origin);
  }

  async function inspectFetchResponse(url, response, requestContext) {
    if (!active || !response || !shouldInspect(url) || response.status !== 200) return;
    const length = Number(response.headers && response.headers.get("content-length"));
    if (Number.isFinite(length) && length > MAX_CONTENT_LENGTH) return;
    try {
      if (!active) return;
      const clone = response.clone();
      const payloads = await responsePayloads(url, clone);
      if (!active) return;
      for (const payload of payloads) publish(url, payload, requestContext);
    } catch (_error) {
      // The collector only observes JSON responses and never changes page behavior.
    }
  }

  if (typeof originalFetch === "function") {
    observedFetch = async function brandbaiObservedFetch(input, init) {
      const requestContext = pageContextSnapshot();
      const response = await originalFetch.apply(this, arguments);
      if (!active) return response;
      if (response && typeof response === "object") responseContext.set(response, requestContext);
      const url = absoluteUrl(
        typeof input === "string" || input instanceof URL
          ? input
          : input && input.url
      );
      void inspectFetchResponse(url, response, requestContext);
      return response;
    };
    markObserved(observedFetch, originalFetch);
    window.fetch = observedFetch;
  }

  if (typeof OriginalResponse === "function") {
    if (typeof originalResponseJson === "function") {
      observedResponseJson = async function brandbaiObservedJson() {
        const payload = await originalResponseJson.apply(this, arguments);
        if (active && shouldInspect(this.url)) publish(absoluteUrl(this.url), payload, responseContext.get(this) || pageContextSnapshot());
        return payload;
      };
      markObserved(observedResponseJson, originalResponseJson);
      OriginalResponse.prototype.json = observedResponseJson;
    }
    if (typeof originalResponseText === "function") {
      observedResponseText = async function brandbaiObservedText() {
        const text = await originalResponseText.apply(this, arguments);
        if (active && shouldInspect(this.url) && text && text.length <= MAX_CONTENT_LENGTH) {
          const requestContext = responseContext.get(this) || pageContextSnapshot();
          for (const payload of framedSearchPayloads(text)) publish(absoluteUrl(this.url), payload, requestContext);
        }
        return text;
      };
      markObserved(observedResponseText, originalResponseText);
      OriginalResponse.prototype.text = observedResponseText;
    }
  }

  if (typeof OriginalXhr === "function") {
    observedXhrOpen = function brandbaiObservedOpen(method, url) {
      if (active) {
        this.__brandbaiObservedUrl = absoluteUrl(url);
        this.__brandbaiRequestContext = pageContextSnapshot();
      }
      return originalXhrOpen.apply(this, arguments);
    };
    markObserved(observedXhrOpen, originalXhrOpen);
    OriginalXhr.prototype.open = observedXhrOpen;

    observedXhrSend = function brandbaiObservedSend() {
      if (active && !this.__brandbaiListenerInstalled) {
        this.__brandbaiListenerInstalled = true;
        this.addEventListener("load", function brandbaiObservedLoad() {
          if (!active) return;
          const url = this.__brandbaiObservedUrl || absoluteUrl(this.responseURL);
          if (!shouldInspect(url) || this.status !== 200) return;
          try {
            let payload = null;
            if (this.responseType === "json") {
              payload = this.response;
            } else if (!this.responseType || this.responseType === "text") {
              const text = String(this.responseText || "");
              if (!text || text.length > MAX_CONTENT_LENGTH) return;
              const payloads = framedSearchPayloads(text);
              for (const item of payloads) publish(url, item, this.__brandbaiRequestContext || pageContextSnapshot());
              return;
            }
            publish(url, payload, this.__brandbaiRequestContext || pageContextSnapshot());
          } catch (_error) {
            // Ignore non-JSON and inaccessible response bodies.
          }
        });
      }
      return originalXhrSend.apply(this, arguments);
    };
    markObserved(observedXhrSend, originalXhrSend);
    OriginalXhr.prototype.send = observedXhrSend;
  }

  function onBridgeMessage(event) {
    if (event.source !== window || event.origin !== location.origin) return;
    if (event.data?.type === DISCOVERY_CANCEL_TYPE) {
      const run = activeDetailRequests.get(String(event.data.requestId || ""));
      if (run) cancelDetailRun(run, "hydration_cancelled");
      return;
    }
    if (event.data?.type === PAGE_CONTEXT_MESSAGE) {
      activePageContext = {
        href: String(event.data.href || location.href),
        contextKey: String(event.data.contextKey || ""),
        generation: String(event.data.generation || ""),
        contextType: String(event.data.contextType || ""),
        surface: String(event.data.surface || ""),
        shell: String(event.data.shell || ""),
        searchOrigin: String(event.data.searchOrigin || ""),
        creatorId: String(event.data.creatorId || ""),
        keyword: String(event.data.keyword || "").normalize("NFKC").trim(),
        resultType: String(event.data.resultType || "general"),
        searchMode: String(event.data.searchMode || ""),
        workId: String(event.data.workId || ""),
        surfaceInstance: String(event.data.surfaceInstance || "")
      };
      for (const run of activeDetailRequests.values()) {
        if (detailRunError(run) === "stale_context") cancelDetailRun(run, "stale_context");
      }
      for (const timer of visibleSearchRetryTimers) clearTimeout(timer);
      visibleSearchRetryTimers = [];
      return;
    }
    if (event.data?.type === VISIBLE_DISCOVERY_REQUEST_TYPE && active) {
      replayVisibleWorkPayload(event.data.requestId, event.data).catch(() => {
        window.postMessage({
          type: VISIBLE_DISCOVERY_COMPLETE_TYPE,
          requestId: String(event.data.requestId || ""),
          contextKey: String(event.data.contextKey || ""),
          mediaCount: 0,
          cardCount: 0,
          hintedCount: 0,
          discoveredCount: 0
        }, location.origin);
      });
      return;
    }
    if (event.data?.type === DISCOVERY_REQUEST_TYPE && active) {
      replayWorkPayloads(event.data.awemeIds, event.data.requestId, event.data).catch(() => {
        window.postMessage({
          type: DISCOVERY_COMPLETE_TYPE,
          requestId: String(event.data.requestId || ""),
          contextKey: String(event.data.contextKey || ""),
          requestedCount: Array.isArray(event.data.awemeIds) ? event.data.awemeIds.length : 0,
          discoveredCount: 0,
          detailCount: 0,
          errorCode: "work_discovery_failed"
        }, location.origin);
      });
    }
  }
  window.addEventListener("message", onBridgeMessage);

  function disableBridge() {
    if (!active) return;
    active = false;
    for (const run of activeDetailRequests.values()) cancelDetailRun(run, "hydration_cancelled");
    for (const timer of visibleSearchRetryTimers) clearTimeout(timer);
    visibleSearchRetryTimers = [];
    recentWorkPayloads.length = 0;
    window.removeEventListener("message", onBridgeMessage);
    window.removeEventListener(DISABLE_EVENT_TYPE, disableBridge, true);
    if (observedFetch && window.fetch === observedFetch) window.fetch = originalFetch;
    if (observedResponseJson && OriginalResponse?.prototype.json === observedResponseJson) OriginalResponse.prototype.json = originalResponseJson;
    if (observedResponseText && OriginalResponse?.prototype.text === observedResponseText) OriginalResponse.prototype.text = originalResponseText;
    if (observedXhrOpen && OriginalXhr?.prototype.open === observedXhrOpen) OriginalXhr.prototype.open = originalXhrOpen;
    if (observedXhrSend && OriginalXhr?.prototype.send === observedXhrSend) OriginalXhr.prototype.send = originalXhrSend;
    window.__BRANDBAI_DOUYIN_BRIDGE_INSTALLED__ = false;
    delete window.__BRANDBAI_DOUYIN_BRIDGE_TEARDOWN__;
  }
  window.addEventListener(DISABLE_EVENT_TYPE, disableBridge, true);
  window.__BRANDBAI_DOUYIN_BRIDGE_TEARDOWN__ = disableBridge;
})();
