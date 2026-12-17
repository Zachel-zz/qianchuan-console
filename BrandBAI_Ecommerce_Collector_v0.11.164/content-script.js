(function installBrandbaiContentCollector() {
  "use strict";

  // This value belongs to the content-script build itself. Do not replace it
  // with chrome.runtime.getManifest().version: an already open Douyin tab can
  // keep the previous isolated-world script after the extension is reloaded,
  // while getManifest() already reports the new background version.
  const CONTENT_SCRIPT_BUILD = "0.11.164";

  if (window.__BRANDBAI_DOUYIN_CONTENT_INSTALLED__) return;
  window.__BRANDBAI_DOUYIN_CONTENT_INSTALLED__ = true;

  const NETWORK_MESSAGE = "BRANDBAI_DOUYIN_NETWORK_JSON";
  const MAIN_WORK_DISCOVERY_REQUEST = "BRANDBAI_DOUYIN_DISCOVER_MAIN_WORKS";
  const VISIBLE_WORK_DISCOVERY_REQUEST = "BRANDBAI_DOUYIN_DISCOVER_VISIBLE_WORKS";
  const MAIN_WORK_DISCOVERY_COMPLETE = "BRANDBAI_DOUYIN_DISCOVER_MAIN_WORKS_COMPLETE";
  const MAIN_WORK_DISCOVERY_CANCEL = "BRANDBAI_DOUYIN_CANCEL_MAIN_WORKS";
  const VISIBLE_WORK_DISCOVERY_COMPLETE = "BRANDBAI_DOUYIN_DISCOVER_VISIBLE_WORKS_COMPLETE";
  const PAGE_CONTEXT_MESSAGE = "BRANDBAI_DOUYIN_PAGE_CONTEXT";
  const pendingMainWorkDiscoveries = new Map();
  const pendingVisibleWorkDiscoveries = new Map();
  const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
  const RecognitionState = globalThis.BrandbaiRecognitionState;
  const CommerceModel = globalThis.BrandbaiCommerceModel;
  const CommerceSelection = globalThis.BrandbaiCommerceSelection;
  const PageModel = globalThis.BrandbaiDouyinPageModel;
  const WORK_DOCUMENT_STARTED_AT = Number.isFinite(performance.timeOrigin)
    ? Math.round(performance.timeOrigin)
    : Date.now();
  const WORK_DOCUMENT_TOKEN = crypto.randomUUID
    ? crypto.randomUUID()
    : `${WORK_DOCUMENT_STARTED_AT}-${Math.random().toString(36).slice(2)}`;
  let disclosureAccepted = false;
  let mainBridgeInstalled = false;
  let captureActive = false;
  let terminalSeen = false;
  let runToken = 0;
  let activeCommentRun = null;
  const retiredCommentTaskIds = new Set();
  let inlineTask = null;
  let inlineError = "";
  let buttonRefreshTimer = 0;
  let lastInlineButtonRefreshAt = 0;
  let workDiscoveryTimer = 0;
  let workDiscoveryInFlight = null;
  let workDiscoveryDeferred = false;
  let lastScheduledWorkDiscoveryAt = 0;
  let lastVisibleWorkDiscoveryAt = 0;
  let autoLoadingWorks = false;
  let lastContextKey = "";
  let lastPageStateSignature = "";
  let lastObservedLocationHref = location.href;
  let pageStateCheckTimer = 0;
  let lastPageStateCheckAt = 0;
  let visibleWorkOverlayCache = null;
  let visibleWorkOverlayCacheAt = 0;
  let visibleWorkOverlayCacheKey = "";
  let visibleSearchSurfaceCache = { at: 0, keyword: "", value: false };
  let visibleSearchEntityCache = { at: 0, key: "", value: null };
  let visibleDiscoveryStats = null;
  let activeBatchStatus = "";
  let workScopeResetPromise = null;
  let workScopeResetPromiseKey = "";
  let lastResetWorkContextKey = "";
  let activeWorkContextKey = "";
  let activeWorkGenerationSignal = "";
  let workContextEpoch = 0;
  let workContextActivatedAt = 0;
  let activeRecognitionTransaction = null;
  let drawerHydration = null;
  let drawerDocument = null;
  let drawerWorks = [];
  const drawerSelectedIds = new Set();
  const drawerBusyButtons = new Set();
  let drawerLastDownloadId = null;
  let drawerBatchJobId = null;
  let drawerBatchJob = null;
  let domCaptureInFlight = null;
  let domCapturePending = [];
  let domCaptureKnownKeys = new Set();
  const automaticCreatorCoverHydrationIds = new Set();
  const PAGE_ACTION_POSITION_KEY = "brandbai_page_action_position_v1";
  const WORK_DISCOVERY_MESSAGE_TIMEOUT_MS = 6_000;
  const INLINE_BUTTON_MIN_INTERVAL_MS = 2_500;
  const WORK_DISCOVERY_MIN_INTERVAL_MS = 3_000;
  const PAGE_STATE_CHECK_MIN_INTERVAL_MS = 2_500;
  const SPA_ROUTE_WATCH_INTERVAL_MS = 600;
  const VISIBLE_WORK_OVERLAY_CACHE_MS = 750;
  const AUTOMATIC_CREATOR_COVER_HYDRATION_LIMIT = 4;
  const BATCH_PAGE_SCAN_BLOCKING_STATUSES = new Set([
    "starting", "collecting", "running", "pausing", "exporting", "saving"
  ]);
  let pageActionPosition = null;
  let pageActionPositionLoaded = false;
  let pageActionPositionLoading = null;
  let pageActionDrag = null;
  let suppressPageActionClick = false;
  const cardActionBusy = new Set();
  const DRAWER_COMPLETENESS_LABELS = {
    collecting: "下载中",
    complete_source_visible: "当前页面已加载到底",
    partial_browser_visibility: "当前结果尚未完整",
    partial_user_stopped: "当前结果尚未完整",
    partial_user_paused: "当前结果尚未完整",
    partial_interrupted: "当前结果尚未完整"
  };

  function sleep(milliseconds) {
    return new Promise((resolve) => setTimeout(resolve, milliseconds));
  }

  function assertExpectedCollectorBuild(expectedBuild = "") {
    const expected = String(expectedBuild || "").trim();
    if (expected && expected !== CONTENT_SCRIPT_BUILD) {
      throw new Error(`插件已更新到 v${expected}，当前抖音页面仍运行 v${CONTENT_SCRIPT_BUILD} 采集脚本；请刷新当前页面后重试`);
    }
  }

  function contextKeyForSnapshot(snapshot) {
    return PageModel.contextKey({
      surface: snapshot?.surface,
      shell: snapshot?.shell,
      searchOrigin: snapshot?.searchOrigin,
      creatorId: snapshot?.creatorId,
      keyword: snapshot?.keyword,
      resultType: snapshot?.resultType,
      searchMode: snapshot?.searchMode,
      workId: snapshot?.awemeId,
      surfaceInstance: snapshot?.surfaceInstance
    });
  }

  function announceBridgeContext(token) {
    if (!token) return;
    window.postMessage({
      type: PAGE_CONTEXT_MESSAGE,
      href: location.href,
      contextKey: token.contextKey,
      generation: token.generation,
      documentToken: WORK_DOCUMENT_TOKEN,
      contextType: token.snapshot?.contextType || "",
      surface: token.snapshot?.surface || "",
      shell: token.snapshot?.shell || "",
      searchOrigin: token.snapshot?.searchOrigin || "",
      creatorId: token.snapshot?.creatorId || "",
      keyword: token.snapshot?.keyword || "",
      resultType: token.snapshot?.resultType || "general",
      searchMode: token.snapshot?.searchMode || "",
      workId: token.snapshot?.awemeId || "",
      surfaceInstance: token.snapshot?.surfaceInstance || ""
    }, location.origin);
  }

  function activateWorkContext(snapshot = pageSnapshot()) {
    const contextKey = contextKeyForSnapshot(snapshot);
    const generationSignal = `${contextKey}|${String(snapshot?.navigationId || "")}`;
    let changed = false;
    if (contextKey !== activeWorkContextKey || generationSignal !== activeWorkGenerationSignal) {
      activeWorkContextKey = contextKey;
      activeWorkGenerationSignal = generationSignal;
      workContextEpoch += 1;
      changed = true;
      workContextActivatedAt = Date.now();
      lastResetWorkContextKey = "";
      workScopeResetPromise = null;
      workScopeResetPromiseKey = "";
      automaticCreatorCoverHydrationIds.clear();
    }
    const token = {
      contextKey,
      epoch: workContextEpoch,
      generation: `${WORK_DOCUMENT_TOKEN}:${workContextEpoch}`,
      snapshot
    };
    if (changed) announceBridgeContext(token);
    return token;
  }

  function workContextIsCurrent(token) {
    if (!token || token.epoch !== workContextEpoch || token.contextKey !== activeWorkContextKey) return false;
    const snapshot = pageSnapshot();
    const contextKey = contextKeyForSnapshot(snapshot);
    return contextKey === token.contextKey
      && `${contextKey}|${String(snapshot.navigationId || "")}` === activeWorkGenerationSignal;
  }

  function recognitionLeaseInput(token, snapshot = pageSnapshot()) {
    const contextKey = contextKeyForSnapshot(snapshot);
    return {
      sourceId: String(snapshot?.awemeId || ""),
      sourceSurfaceInstance: String(snapshot?.surfaceInstance || (snapshot?.awemeId ? `work:${snapshot.awemeId}` : "")),
      contextKey,
      generation: token?.generation || ""
    };
  }

  function pauseRecognitionPlayback(transaction) {
    if (!transaction?.active) return;
    const snapshot = pageSnapshot();
    const surface = snapshot.isOverlayWork ? currentWorkSurface(snapshot.awemeId) : null;
    const root = surface?.root || document;
    const videos = Array.from(root.querySelectorAll?.("video") || []).filter(isVisible);
    for (const video of videos) {
      if (!transaction.videos.has(video)) {
        transaction.videos.add(video);
        transaction.videoCount += 1;
        video.addEventListener("play", transaction.playGuard, true);
      }
      if (!video.paused) {
        transaction.pausedCount += 1;
        video.pause();
      }
    }
  }

  function recognitionTransactionStatus(transaction) {
    if (!transaction?.active || !workContextIsCurrent(transaction.token)) {
      return { current: false, status: "stale", reason: "作品或页面上下文已经变化" };
    }
    return RecognitionState?.surfaceLeaseStatus(transaction.lease, recognitionLeaseInput(transaction.token))
      || { current: true, status: "reading", reason: "" };
  }

  function assertRecognitionTransaction(transaction) {
    const status = recognitionTransactionStatus(transaction);
    if (!status.current) throw new Error(`${status.reason || "当前作品已经切换"}，请在目标作品上重新读取商品资料`);
    pauseRecognitionPlayback(transaction);
  }

  function beginRecognitionTransaction(token, subject = "product") {
    if (activeRecognitionTransaction?.active) throw new Error("当前页面已有识别任务正在运行，请稍后再试");
    const leaseInput = recognitionLeaseInput(token, token.snapshot);
    const transaction = {
      active: true,
      subject,
      token,
      lease: RecognitionState?.createSurfaceLease({ subject, ...leaseInput }) || leaseInput,
      videos: new Set(),
      videoCount: 0,
      pausedCount: 0,
      playGuard: null
    };
    transaction.playGuard = () => {
      if (transaction.active) pauseRecognitionPlayback(transaction);
    };
    activeRecognitionTransaction = transaction;
    clearTimeout(workDiscoveryTimer);
    workDiscoveryTimer = 0;
    workDiscoveryDeferred = true;
    assertRecognitionTransaction(transaction);
    return transaction;
  }

  function finishRecognitionTransaction(transaction) {
    if (!transaction) return;
    transaction.active = false;
    for (const video of transaction.videos || []) video.removeEventListener("play", transaction.playGuard, true);
    transaction.videos?.clear();
    if (activeRecognitionTransaction === transaction) activeRecognitionTransaction = null;
    if (workDiscoveryDeferred && !autoLoadingWorks && !workDiscoveryInFlight) {
      workDiscoveryDeferred = false;
      scheduleWorkDiscovery();
    }
  }

  // Product reviews have their own DOM lease and task lifecycle. Never reuse
  // work-comment buffers or a cached commerce observation as an open panel.
  let commerceReviewCollector = null;
  let commercePreparationPending = false;
  let commerceInlineState = null;
  let commerceInlineTask = null;
  let commerceInlineRead = null;
  let commerceInlineHydrationKey = "";
  let commerceInlineRevision = 0;
  let commerceInlinePending = null;
  let commerceInlineError = "";
  function getCommerceReviewCollector() {
    if (!commerceReviewCollector) {
      const factory = globalThis.BrandbaiDouyinCommerceReviewCollector?.createCollector;
      if (!factory) throw new Error("商品评价模块尚未加载，请刷新当前抖音页面");
      commerceReviewCollector = factory({
        document, window, documentToken: WORK_DOCUMENT_TOKEN,
        isVisible, isRendered,
        inspectProductPanel: () => getCommerceDomInspector().inspect(commercePanelSearchRoot()),
        readProductHeader: (panel) => getCommerceDomInspector().header(panel),
        readProductMainImage: (panel) => getCommerceDomInspector().mainImage(panel),
        getWorkContext() {
          const token = activateWorkContext();
          const sourceWorkId = String(token.snapshot?.awemeId || "");
          return {
            documentToken: WORK_DOCUMENT_TOKEN, contextKey: token.contextKey,
            generation: token.generation, sourceWorkId,
            sourceSurfaceInstance: String(token.snapshot?.surfaceInstance || (sourceWorkId ? `work:${sourceWorkId}` : ""))
          };
        },
        beginTransaction: () => beginRecognitionTransaction(activateWorkContext(), "product_reviews"),
        assertTransaction: assertRecognitionTransaction,
        finishTransaction: finishRecognitionTransaction,
        hasActiveTransaction: () => Boolean(activeRecognitionTransaction?.active || commercePreparationPending || captureActive),
        sendMessage: (message) => chrome.runtime.sendMessage(message),
        sleep
      });
    }
    return commerceReviewCollector;
  }

  function currentCommerceSurfaceMode() {
    try { return getCommerceReviewCollector().getMode(); }
    catch (_error) { return "work"; }
  }

  async function prepareForCommerceCapture() {
    if (commercePreparationPending || activeRecognitionTransaction?.active) throw new Error("当前页面已有读取任务，请先暂停或等待完成");
    commercePreparationPending = true;
    try {
      const run = activeCommentRun;
      if (!run) return;
      // Revoke further work-comment reads/scrolls first, then wait for its
      // accepted persistence/finish. Do not read the newly opened product as
      // work comments, and never clear the stored work-comment task.
      captureActive = false;
      if (domCaptureInFlight) await domCaptureInFlight;
      if (run.completion) await run.completion;
      if (!currentCommentRun(run)) return;
      const finished = run.finishPromise ? await run.finishPromise : await finishCommentCollection(run, "page_changed");
      if (finished?.ignored || finished?.ok === false || finished?.task?.id !== run.taskId) {
        throw new Error(finished?.error || "原作品评论进度尚未确认保存，请稍后重试");
      }
      if (currentCommentRun(run)) {
        runToken += 1;
        activeCommentRun = null;
        terminalSeen = false;
        domCapturePending = [];
        domCaptureKnownKeys = new Set();
        domCaptureInFlight = null;
      }
    } finally { commercePreparationPending = false; }
  }

  function networkContextMatches(requestContext, token) {
    if (!requestContext || !token) return true;
    const requestKey = String(requestContext.contextKey || "");
    const requestGeneration = String(requestContext.generation || "");
    if (requestKey && requestGeneration) {
      return requestKey === token.contextKey && requestGeneration === token.generation;
    }
    const requestHref = String(requestContext.href || "");
    return !requestHref || requestHref === location.href;
  }

  function requestMissingCreatorCovers(works, token = activateWorkContext()) {
    if (!mainBridgeInstalled || !workContextIsCurrent(token)
        || token.snapshot.contextType !== "creator" || token.snapshot.isOverlayWork) return 0;
    const remaining = Math.max(0,
      AUTOMATIC_CREATOR_COVER_HYDRATION_LIMIT - automaticCreatorCoverHydrationIds.size);
    if (!remaining) return 0;
    const awemeIds = (Array.isArray(works) ? works : [])
      .filter((work) => /^\d{8,}$/.test(String(work?.awemeId || ""))
        && !String(work?.coverUrl || "").trim()
        && !automaticCreatorCoverHydrationIds.has(String(work.awemeId)))
      .slice(0, remaining)
      .map((work) => String(work.awemeId));
    if (!awemeIds.length) return 0;
    awemeIds.forEach((awemeId) => automaticCreatorCoverHydrationIds.add(awemeId));
    // Douyin may not mount the first pinned card's image until hover. Ask the
    // existing first-party work-detail bridge for only the few visible cards
    // that lack a cover; do not synthesize mouse movement across the grid.
    window.postMessage({
      type: MAIN_WORK_DISCOVERY_REQUEST,
      awemeIds,
      contextKey: token.contextKey,
      generation: token.generation,
      contextType: token.snapshot.contextType,
      keyword: token.snapshot.keyword || "",
      reason: "missing_creator_cover"
    }, location.origin);
    return awemeIds.length;
  }

  async function requestVisibleWorkDiscovery(token = activateWorkContext()) {
    if (!workContextIsCurrent(token)) return { staleContext: true };
    const requestId = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
    const completion = new Promise((resolve) => pendingVisibleWorkDiscoveries.set(requestId, resolve));
    window.postMessage({
      type: VISIBLE_WORK_DISCOVERY_REQUEST,
      requestId,
      contextKey: token.contextKey,
      generation: token.generation,
      contextType: token.snapshot.contextType,
      keyword: token.snapshot.keyword || ""
    }, location.origin);
    const result = await Promise.race([
      completion,
      sleep(2_500).then(() => ({ requestId, timedOut: true }))
    ]);
    pendingVisibleWorkDiscoveries.delete(requestId);
    return workContextIsCurrent(token) ? result : { requestId, staleContext: true };
  }

  function batchPageScanningSuspended() {
    return BATCH_PAGE_SCAN_BLOCKING_STATUSES.has(activeBatchStatus);
  }

  function setBatchPageScanningStatus(job) {
    const wasSuspended = batchPageScanningSuspended();
    activeBatchStatus = String(job?.status || "");
    const isSuspended = batchPageScanningSuspended();
    if (isSuspended) {
      clearTimeout(buttonRefreshTimer);
      buttonRefreshTimer = 0;
      clearTimeout(workDiscoveryTimer);
      workDiscoveryTimer = 0;
      clearTimeout(pageStateCheckTimer);
      pageStateCheckTimer = 0;
      workDiscoveryDeferred = false;
      return;
    }
    if (wasSuspended) {
      scheduleInlineButton();
      scheduleWorkDiscovery();
      schedulePageStateCheck();
    }
  }

  async function sendRuntimeMessageWithTimeout(message, timeoutMs = WORK_DISCOVERY_MESSAGE_TIMEOUT_MS) {
    let timeoutId = 0;
    const messageResult = chrome.runtime.sendMessage(message)
      .then((response) => ({ timedOut: false, response }))
      .catch((error) => ({ timedOut: false, error }));
    const timeoutResult = new Promise((resolve) => {
      timeoutId = setTimeout(() => resolve({ timedOut: true, response: null }), Math.max(250, timeoutMs));
    });
    const result = await Promise.race([messageResult, timeoutResult]);
    clearTimeout(timeoutId);
    if (result.error) throw result.error;
    return result;
  }

  function requireRuntimeMessageResponse(result, timeoutMessage = "后台处理超时，请稍后重试") {
    if (result?.timedOut) throw new Error(timeoutMessage);
    const response = result?.response;
    if (!response) throw new Error("后台未返回处理结果，请稍后重试");
    if (response.ok === false) throw new Error(response.error || "后台处理失败，请稍后重试");
    return response;
  }

  async function refreshDisclosurePolicy() {
    const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
    const accepted = RuntimePolicy.isCurrentConsent(stored);
    const changed = accepted !== disclosureAccepted;
    disclosureAccepted = accepted;
    if (!accepted && changed) {
      captureActive = false;
      runToken += 1;
      removeCommerceReviewInline();
    }
    if (accepted && changed) {
      const installed = await chrome.runtime.sendMessage({ type: "INSTALL_MAIN_BRIDGE", platform: "douyin" }).catch(() => null);
      mainBridgeInstalled = Boolean(installed?.ok);
      if (mainBridgeInstalled) announceBridgeContext(activateWorkContext());
      await discoverVisibleWorks({ reset: true, reason: "page_loaded" });
      const token = activateWorkContext();
      window.postMessage({
        type: MAIN_WORK_DISCOVERY_REQUEST,
        contextKey: token.contextKey,
        generation: token.generation,
        contextType: token.snapshot.contextType,
        keyword: token.snapshot.keyword || ""
      }, location.origin);
    }
    if (changed) scheduleInlineButton();
    return accepted;
  }

  async function requireCurrentDisclosureConsent() {
    if (await refreshDisclosurePolicy()) return true;
    await openSidePanel();
    drawerStatus(RuntimePolicy.CONSENT_REQUIRED_ERROR, "warning");
    return false;
  }

  function awemeIdFromUrl(value) {
    try {
      const parsed = new URL(value || location.href, location.href);
      const modal = parsed.searchParams.get("modal_id");
      if (/^\d{8,}$/.test(modal || "")) return modal;
      const match = parsed.href.match(/\/(?:video|note)\/(\d{8,})/);
      return match ? match[1] : "";
    } catch (_error) {
      return "";
    }
  }

  function awemeIdFromElement(root) {
    if (!(root instanceof Element)) return "";
    if (root.closest('[id^="brandbai-"],.brandbai-card-action')) return "";
    // Search uses an inner semantic card, while the stable work id lives on
    // its outer waterfall_item_<id> host. Read both directions so the visual
    // snapshot and DOM discovery share the same native identity.
    const waterfallHost = root.closest('[id^="waterfall_item_"]');
    const nativeNodes = [waterfallHost, root, ...root.querySelectorAll("[data-aweme-id],[data-group-id],[data-item-id],[id]")]
      .filter(Boolean)
      .filter((node) => !node.closest('[id^="brandbai-"],.brandbai-card-action'));
    const direct = nativeNodes
      .map((node) => node.getAttribute("data-aweme-id") || node.getAttribute("data-group-id") || node.getAttribute("data-item-id"))
      .find((value) => /^\d{8,}$/.test(String(value || "")));
    if (direct) return String(direct);
    const elementId = nativeNodes
      .map((node) => PageModel.workIdFromDomEvidence({ elementId: node.id }))
      .find(Boolean);
    if (elementId) return elementId;
    const link = root.matches?.('[href*="/video/"],[href*="/note/"],[href*="modal_id="]')
      ? root
      : root.querySelector('[href*="/video/"],[href*="/note/"],[href*="modal_id="]');
    if (link?.closest('[id^="brandbai-"],.brandbai-card-action')) return "";
    return PageModel.workIdFromDomEvidence({ href: link?.href || link?.getAttribute?.("href") || "" });
  }

  function visibleWorkOverlay(fallbackWorkId = "") {
    const now = Date.now();
    const fallbackId = /^\d{8,}$/.test(String(fallbackWorkId || "")) ? String(fallbackWorkId) : "";
    const cacheKey = `${location.pathname}|${fallbackId}`;
    if (visibleWorkOverlayCacheKey === cacheKey
        && now - visibleWorkOverlayCacheAt < VISIBLE_WORK_OVERLAY_CACHE_MS
        && (!fallbackId || visibleWorkOverlayCache?.awemeId === fallbackId)
        && (!visibleWorkOverlayCache?.root || visibleWorkOverlayCache.root.isConnected)) {
      return visibleWorkOverlayCache;
    }
    const candidates = Array.from(document.querySelectorAll([
      '[role="dialog"]',
      '[aria-modal="true"]',
      '[data-e2e*="detail" i]',
      '[data-e2e*="modal" i]'
    ].join(","))).filter((node) => {
      if (!(node instanceof Element) || node.closest('[id^="brandbai-"]')) return false;
      const role = String(node.getAttribute("role") || "").toLowerCase();
      const ariaModal = String(node.getAttribute("aria-modal") || "").toLowerCase() === "true";
      const e2e = String(node.getAttribute("data-e2e") || "").toLowerCase();
      const strongModalSemantic = role === "dialog" || ariaModal || e2e.includes("modal");
      const modalSemantic = strongModalSemantic
        || (Boolean(fallbackWorkId) && e2e.includes("detail") && e2e !== "user-detail");
      if (!modalSemantic || e2e === "user-detail"
          || node.querySelector('[data-e2e="user-post-list"]')
          || (!strongModalSemantic
            && node.querySelectorAll('a[href*="/video/"],a[href*="/note/"]').length > 1)) return false;
      if (node.closest('[hidden],[inert],[aria-hidden="true"]')) return false;
      const rect = node.getBoundingClientRect();
      const style = getComputedStyle(node);
      if (!(rect.width > 280 && rect.height > 180
        && rect.bottom > 0 && rect.top < window.innerHeight
        && rect.right > 0 && rect.left < window.innerWidth
        && style.display !== "none" && style.visibility !== "hidden"
        && Number.parseFloat(style.opacity || "1") > .05
        && Boolean(node.querySelector("video,img")))) return false;
      const visibleLeft = Math.max(0, rect.left);
      const visibleRight = Math.min(window.innerWidth, rect.right);
      const visibleTop = Math.max(0, rect.top);
      const visibleBottom = Math.min(window.innerHeight, rect.bottom);
      const topNode = document.elementFromPoint(
        Math.max(0, Math.min(window.innerWidth - 1, (visibleLeft + visibleRight) / 2)),
        Math.max(0, Math.min(window.innerHeight - 1, (visibleTop + visibleBottom) / 2))
      );
      return Boolean(topNode && (topNode === node || node.contains(topNode)));
    }).map((root) => {
      const explicitAwemeId = awemeIdFromElement(root);
      return {
        root,
        explicitAwemeId,
        awemeId: explicitAwemeId || fallbackId,
        identitySource: explicitAwemeId ? "visible_dom" : "route_fallback",
        area: root.getBoundingClientRect().width * root.getBoundingClientRect().height,
        zIndex: Number.parseInt(getComputedStyle(root).zIndex, 10) || 0
      };
    }).filter((item) => item.awemeId)
      .sort((left, right) => right.zIndex - left.zIndex || right.area - left.area);
    visibleWorkOverlayCache = candidates[0] || null;
    visibleWorkOverlayCacheAt = now;
    visibleWorkOverlayCacheKey = cacheKey;
    return visibleWorkOverlayCache;
  }

  function currentWorkSurface(fallbackWorkId = "") {
    const workId = /^\d{8,}$/.test(String(fallbackWorkId || "")) ? String(fallbackWorkId) : "";
    if (!workId) return null;
    const escapedId = typeof CSS?.escape === "function" ? CSS.escape(workId) : workId;
    const candidates = [];
    const seen = new Set();
    const add = (node, priority) => {
      if (!(node instanceof Element) || seen.has(node) || !isRendered(node)) return;
      const declaredId = String(node.getAttribute("data-e2e-vid") || "");
      const matchingInfo = node.matches?.(`[data-e2e="video-info"][data-e2e-aweme-id="${escapedId}"]`)
        ? node
        : node.querySelector?.(`[data-e2e="video-info"][data-e2e-aweme-id="${escapedId}"]`);
      if (declaredId && declaredId !== workId) return;
      if (declaredId !== workId && !matchingInfo) return;
      seen.add(node);
      candidates.push({ node, priority });
    };
    Array.from(document.querySelectorAll(
      `[data-e2e="feed-active-video"][data-e2e-vid="${escapedId}"]`
    )).forEach((node) => add(node, 300));
    Array.from(document.querySelectorAll(
      `[data-e2e="video-info"][data-e2e-aweme-id="${escapedId}"]`
    )).forEach((info) => {
      add(info.closest('[data-e2e="feed-active-video"]'), 250);
      add(info.closest('[data-e2e="feed-item"]'), 200);
      add(info.closest("article"), 150);
    });
    // Fail closed on recycled modals. A broad dialog is usable only when it
    // owns exactly one rendered work identity and that identity is the route
    // work. This prevents a previous/next slide from becoming current work.
    if (!candidates.length) {
      const overlay = visibleWorkOverlay(workId)?.root;
      const identities = overlay instanceof Element
        ? Array.from(overlay.querySelectorAll('[data-e2e="video-info"][data-e2e-aweme-id]'))
          .filter(isRendered)
          .map((node) => String(node.getAttribute("data-e2e-aweme-id") || ""))
          .filter((value) => /^\d{8,}$/.test(value))
        : [];
      if (new Set(identities).size === 1 && identities[0] === workId) add(overlay, 50);
    }
    candidates.sort((left, right) => right.priority - left.priority
      || right.node.getBoundingClientRect().width * right.node.getBoundingClientRect().height
        - left.node.getBoundingClientRect().width * left.node.getBoundingClientRect().height);
    const root = candidates[0]?.node || null;
    return root ? {
      root,
      awemeId: workId,
      identitySource: "active_player_surface",
      surfaceInstance: `work:${workId}`
    } : null;
  }

  function visibleGlobalSearchKeyword() {
    const candidates = Array.from(document.querySelectorAll([
      'input[type="search"]',
      'input[placeholder*="搜索"]',
      '[role="searchbox"]'
    ].join(","))).filter((node) => {
      if (!(node instanceof Element) || !isRendered(node) || node.closest('[id^="brandbai-"]')) return false;
      const rect = node.getBoundingClientRect();
      const placeholder = String(node.getAttribute("placeholder") || "");
      return rect.top < 180 && rect.width >= 220 && !/(?:Ta|TA|他|她)的作品/i.test(placeholder);
    }).sort((left, right) => {
      const leftRect = left.getBoundingClientRect();
      const rightRect = right.getBoundingClientRect();
      return leftRect.top - rightRect.top || leftRect.left - rightRect.left;
    });
    return String(candidates[0]?.value || candidates[0]?.textContent || "").normalize("NFKC").trim();
  }

  function visibleSearchResultsSurface(keyword = visibleGlobalSearchKeyword()) {
    if (!keyword) return false;
    if (visibleSearchSurfaceCache.keyword === keyword && Date.now() - visibleSearchSurfaceCache.at < 500) {
      return visibleSearchSurfaceCache.value;
    }
    const expectedTabs = new Set(["综合", "视频", "用户", "直播", "照片"]);
    const visibleTabs = new Set();
    for (const node of document.querySelectorAll('a,button,[role="tab"],span,div')) {
      if (!(node instanceof Element) || !isRendered(node) || node.closest('[id^="brandbai-"]')) continue;
      const text = String(node.textContent || "").replace(/\s+/g, "").trim();
      if (!expectedTabs.has(text)) continue;
      const rect = node.getBoundingClientRect();
      if (rect.top >= 0 && rect.top < 260) visibleTabs.add(text);
      if (visibleTabs.size >= 3) {
        visibleSearchSurfaceCache = { at: Date.now(), keyword, value: true };
        return true;
      }
    }
    visibleSearchSurfaceCache = { at: Date.now(), keyword, value: false };
    return false;
  }

  function visibleSearchCreatorEntity(resultType = "general", keyword = "") {
    if (PageModel.normalizeResultType(resultType) !== "general") return null;
    const cacheKey = `${String(keyword || "").normalize("NFKC").trim()}|${Math.round(window.innerWidth || 0)}`;
    if (visibleSearchEntityCache.key === cacheKey && Date.now() - visibleSearchEntityCache.at < 500) {
      return visibleSearchEntityCache.value;
    }
    let value = null;
    for (const card of document.querySelectorAll(".search-result-card")) {
      if (!(card instanceof Element) || !isCurrentWorkCard(card)) continue;
      const rect = card.getBoundingClientRect();
      const profile = card.querySelector('a[href*="/user/"]');
      const text = String(card.innerText || card.textContent || "").replace(/\s+/g, " ").trim();
      const classification = PageModel.classifySearchCard({
        width: rect.width,
        height: rect.height,
        viewportWidth: window.innerWidth,
        text,
        rendered: true,
        resultType,
        hasCreatorRoute: Boolean(profile),
        hasCreatorMetrics: /(?:粉丝|获赞|抖音号)/.test(text),
        mediaCount: card.querySelectorAll("img,video,[role=img]").length
      });
      if (classification.zone !== "creator-entity" || !profile) continue;
      let profileUrl;
      try { profileUrl = new URL(profile.href || profile.getAttribute("href"), location.origin); }
      catch (_error) { continue; }
      let creatorId = profileUrl.pathname.match(/^\/user\/([^/?#]+)/)?.[1] || "";
      try { creatorId = decodeURIComponent(creatorId); } catch (_error) { /* keep route value */ }
      if (!creatorId) continue;
      profileUrl.search = "";
      profileUrl.hash = "";
      const nickname = String(profile.textContent || "").replace(/\s+/g, " ").trim()
        || text.split(" ").find((part) => part && !/(?:粉丝|获赞|抖音号)/.test(part))
        || "当前达人";
      value = { nickname, creatorId, profileUrl: profileUrl.href };
      break;
    }
    visibleSearchEntityCache = { at: Date.now(), key: cacheKey, value };
    return value;
  }

  function visibleWorkAuthor(root) {
    if (!(root instanceof Element) && !(root instanceof Document)) return {};
    const renderedProfile = Array.from(root.querySelectorAll('a[data-e2e="video-avatar"][href*="/user/"],a[href*="/user/"]'))
      .find((node) => isRendered(node) && !node.closest('[id^="brandbai-"]'));
    let authorProfileUrl = "";
    let authorId = "";
    let author = "";
    if (renderedProfile) {
      try {
        const parsed = new URL(renderedProfile.href || renderedProfile.getAttribute("href"), location.origin);
        if (parsed.hostname === location.hostname && /^\/user\/[^/?#]+/.test(parsed.pathname)) {
          authorId = decodeURIComponent(parsed.pathname.match(/^\/user\/([^/?#]+)/)?.[1] || "");
          parsed.search = "";
          parsed.hash = "";
          authorProfileUrl = parsed.href;
        }
      } catch (_error) { /* keep only validated public profile routes */ }
      author = String(root.querySelector('[data-e2e="feed-video-nickname"]')?.textContent
        || renderedProfile.innerText || renderedProfile.textContent
        || renderedProfile.getAttribute("aria-label") || renderedProfile.getAttribute("title")
        || renderedProfile.querySelector("img")?.alt || "")
        .replace(/^@/, "")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 80);
    }
    const visibleText = String(root.innerText || root.textContent || "").replace(/\s+/g, " ").trim();
    const byline = visibleText.match(/(?:^|\s)@([^\s·#]{1,80})(?:\s*[·•]\s*)?/);
    if (!author && byline) author = String(byline[1] || "").trim();
    const publishTimeText = String(visibleText.match(/(?:^|\s)(刚刚|\d+\s*(?:秒|分钟|小时|天)前|昨天|前天|\d{1,2}月\d{1,2}日|\d{4}[年./-]\d{1,2}[月./-]\d{1,2}日?)(?:\s|$)/)?.[1] || "").replace(/\s+/g, "");
    return { author, authorId, authorProfileUrl, publishTimeText };
  }

  function visibleWorkImage(root) {
    if (!(root instanceof Element) && !(root instanceof Document)) return "";
    return Array.from(root.querySelectorAll("img"))
      .filter((image) => {
        if (!isRendered(image) || image.closest('[id^="brandbai-"],a[href*="/user/"],[class*="avatar" i],[class*="author" i]')) return false;
        const rect = image.getBoundingClientRect();
        const source = String(image.currentSrc || image.src || "").trim();
        return Math.min(rect.width, rect.height) >= 160
          && RuntimePolicy.isAllowedMediaUrl(source, "douyin");
      })
      .map((image) => ({
        url: String(image.currentSrc || image.src || "").trim(),
        area: image.getBoundingClientRect().width * image.getBoundingClientRect().height
      }))
      .sort((left, right) => right.area - left.area)[0]?.url
      || "";
  }

  function currentOverlayDomWork(snapshot) {
    if (!snapshot?.isOverlayWork || !snapshot.awemeId) return null;
    // A Douyin modal route can change before its recycled visual container has
    // finished replacing the previous work. Bind identity to modal_id, then
    // wait for one short render window before attaching visible DOM metadata
    // to that identity. The main-world detail request can start immediately.
    if (Date.now() - workContextActivatedAt < 450) {
      scheduleWorkDiscovery();
      return null;
    }
    // The modal container often exposes neither a work link nor a native work
    // id. pageSnapshot() can still identify it from the current modal_id, but
    // ensureFreshWorkScope() is asynchronous and may outlive the short overlay
    // cache. Forward the frozen snapshot id so the second DOM read does not
    // turn a recognized single work into an empty list after the reset.
    const surface = currentWorkSurface(snapshot.awemeId);
    const root = surface?.root;
    // A recycled modal can retain previous and next slides. Only the rendered
    // player surface whose structural id equals modal_id owns current metadata.
    if (!(root instanceof Element)) return null;
    const video = Array.from(root.querySelectorAll("video")).find(isRendered) || null;
    const image = visibleWorkImage(root);
    const creator = visibleWorkAuthor(root);
    const description = root.querySelector('[data-e2e="video-desc"],[data-e2e="video-info"] [data-e2e*="desc" i],[class*="desc" i],[class*="caption" i]');
    const title = String(description?.innerText || description?.textContent || "")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 300);
    const visibleMetric = (selector) => parseVisibleCreatorMetric(
      root.querySelector(selector)?.innerText || root.querySelector(selector)?.textContent || ""
    );
    const videoUrl = video && RuntimePolicy.isAllowedMediaUrl(video.currentSrc || video.src || "", "douyin")
      ? (video.currentSrc || video.src) : "";
    const poster = video && RuntimePolicy.isAllowedMediaUrl(video.poster || "", "douyin") ? video.poster : "";
    const commerceAnchor = visibleCommerceAnchor(root, "overlay_dom");
    return {
      awemeId: snapshot.awemeId,
      type: video ? "视频" : "图文",
      ...creator,
      title,
      sourceUrl: `https://www.douyin.com/${video ? "video" : "note"}/${snapshot.awemeId}`,
      videoUrl,
      videoWidth: Number(video?.videoWidth || 0),
      videoHeight: Number(video?.videoHeight || 0),
      durationMs: Number.isFinite(Number(video?.duration)) && Number(video.duration) > 0
        ? Math.round(Number(video.duration) * 1000) : null,
      coverUrl: poster || image,
      diggCount: visibleMetric('[data-e2e="video-player-digg"]'),
      commentCount: visibleMetric('[data-e2e="feed-comment-icon"]'),
      collectCount: visibleMetric('[data-e2e="video-player-collect"]'),
      shareCount: visibleMetric('[data-e2e="video-player-share"]'),
      commerce: commerceObservationFromAnchor(commerceAnchor, snapshot.awemeId, surface.surfaceInstance),
      commerceAnchor,
      surfaceInstance: surface.surfaceInstance,
      rank: 0
    };
  }

  function currentDirectDomWork(snapshot) {
    if (!snapshot?.awemeId || snapshot.isOverlayWork) return null;
    const isImagePost = location.pathname.includes("/note/");
    const video = Array.from(document.querySelectorAll("video")).find(isRendered) || null;
    const image = document.querySelector('meta[property="og:image"]')?.content || "";
    const root = video?.closest('main,article,[role="main"],section')
      || document.querySelector('main,[role="main"],article')
      || document.body;
    const creator = visibleWorkAuthor(root);
    const title = String(document.querySelector('meta[property="og:description"]')?.content || document.title || "")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 300);
    const commerceAnchor = visibleCommerceAnchor(root, "direct_dom");
    return {
      awemeId: snapshot.awemeId,
      type: isImagePost ? "图文" : "视频",
      ...creator,
      title,
      sourceUrl: `https://www.douyin.com/${isImagePost ? "note" : "video"}/${snapshot.awemeId}`,
      videoUrl: video && RuntimePolicy.isAllowedMediaUrl(video.currentSrc || video.src || "", "douyin")
        ? (video.currentSrc || video.src) : "",
      videoWidth: Number(video?.videoWidth || 0),
      videoHeight: Number(video?.videoHeight || 0),
      durationMs: Number.isFinite(Number(video?.duration)) && Number(video.duration) > 0
        ? Math.round(Number(video.duration) * 1000) : null,
      coverUrl: video
        ? (RuntimePolicy.isAllowedMediaUrl(video.poster || "", "douyin") ? video.poster : "")
        : image,
      commerce: commerceObservationFromAnchor(commerceAnchor, snapshot.awemeId, `work:${snapshot.awemeId}`),
      commerceAnchor,
      rank: 0
    };
  }

  function visibleCommerceAnchor(root, source) {
    const observedAt = new Date().toISOString();
    const empty = {
      status: "not_observed",
      displayName: "",
      url: "",
      observedAt,
      source
    };
    if (!(root instanceof Element) && !(root instanceof Document)) return empty;
    const selector = [
      '[class~="xgplayer-shop-anchor"]', '[class*="shop-anchor" i]',
      '[data-e2e*="goods" i]', '[data-e2e*="product" i]', '[data-e2e*="commerce" i]', '[data-e2e*="shop" i]',
      '[class*="goods" i]', '[class*="product" i]', '[class*="commerce" i]', '[class*="shopping" i]',
      '[aria-label*="小黄车"]', '[aria-label*="商品"]', '[title*="小黄车"]', '[title*="商品"]',
      'a[href*="haohuo" i]', 'a[href*="jinritemai" i]', 'a[href*="product" i]', 'a[href*="goods" i]'
    ].join(",");
    const candidates = [];
    const seen = new Set();
    const addCandidate = (node, scopeRank) => {
      if (!(node instanceof Element) || seen.has(node)) return;
      seen.add(node);
      candidates.push({ node, scopeRank });
    };
    // The caller owns the capture surface. Never leave that surface to search
    // a recycled sibling slide or another card elsewhere in the document.
    const scopes = root === document ? [document] : [root];
    scopes.forEach((scope, scopeRank) => {
      Array.from(scope.querySelectorAll(selector)).forEach((node) => addCandidate(node, scopeRank));
    });
    const matches = [];
    for (const { node, scopeRank } of candidates) {
      if (!isRendered(node) || node.closest('[id^="brandbai-"]')) continue;
      const rect = node.getBoundingClientRect();
      if (rect.bottom <= 0 || rect.right <= 0 || rect.top >= innerHeight || rect.left >= innerWidth) continue;
      const pointX = Math.min(innerWidth - 1, Math.max(0, rect.left + Math.min(rect.width / 2, 24)));
      const pointY = Math.min(innerHeight - 1, Math.max(0, rect.top + Math.min(rect.height / 2, 18)));
      const topNode = document.elementFromPoint(pointX, pointY);
      if (topNode && !node.contains(topNode) && !topNode.contains(node)) continue;
      const textLines = String(node.innerText || node.textContent || "")
        .split(/\r?\n/)
        .map((value) => value.replace(/\s+/g, " ").trim())
        .filter(Boolean);
      const text = (textLines.find((value) => /^(?:购物|商品|小黄车)(?:\s*[|｜:：·•-]|\s)/.test(value))
        || textLines[0] || "").slice(0, 180);
      const hints = [node.getAttribute("data-e2e"), node.getAttribute("class"), node.getAttribute("aria-label"), node.getAttribute("title")]
        .filter(Boolean).join(" ");
      const structuredHints = hints.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase();
      const link = node.matches("a[href]") ? node : node.closest("a[href]") || node.querySelector("a[href]");
      const rawHref = String(link?.getAttribute("href") || "").trim();
      const hasCommerceText = /小黄车|购物车|商品|去购买|立即购买|同款|购买|(?:^|\s)购物(?:$|\s|[|｜:：·•-])/.test(`${text} ${hints}`);
      const hasCommerceStructure = /(?:^|[\s_-])(?:goods?|product|commerce|shop|shopping|cart|ecom)(?:$|[\s_-])/.test(structuredHints);
      const hasCommerceLink = /haohuo|jinritemai|(?:^|[\/?#&=_-])(?:goods?|product|commerce|shopping|cart|ecom)(?:$|[\/?#&=_-])/i.test(rawHref);
      if (!hasCommerceText && !hasCommerceStructure && !hasCommerceLink) continue;
      let url = "";
      if (rawHref) {
        try {
          const parsed = new URL(rawHref, location.origin);
          if (["http:", "https:"].includes(parsed.protocol)
              && parsed.pathname !== "/"
              && parsed.href !== location.href
              && !/^\/(?:video|note|user|search|discover|channel|live)(?:\/|$)/.test(parsed.pathname)) {
            url = parsed.href;
          }
        } catch (_error) {
          // A visible label without a page-provided HTTP(S) link is still retained.
        }
      }
      if (!text && !url) continue;
      matches.push({
        score: (hasCommerceText ? 100 : 0) + (hasCommerceLink ? 20 : 0) + (hasCommerceStructure ? 10 : 0) - scopeRank,
        value: {
          status: url ? "visible_direct_link" : "visible_name_only",
          // The page layer only observes public, visible text. Normalization
          // belongs to the background data layer; importing that responsibility
          // here would cross the runtime boundary and abort DOM work capture
          // exactly when a commerce control is present.
          displayName: text || "页面可见小黄车",
          url,
          observedAt,
          source
        }
      });
    }
    matches.sort((left, right) => right.score - left.score);
    return matches[0]?.value || empty;
  }

  function commerceObservationFromAnchor(anchor, workId, surfaceInstance) {
    const observedAt = String(anchor?.observedAt || new Date().toISOString());
    if (!anchor || anchor.status === "not_observed") {
      return {
        status: "not_observed",
        observedAt,
        source: String(anchor?.source || ""),
        sourceWorkId: String(workId || ""),
        sourceSurfaceInstance: String(surfaceInstance || ""),
        products: [],
        completeness: "not_observed"
      };
    }
    return {
      status: "anchor_observed",
      observedAt,
      source: String(anchor.source || ""),
      sourceWorkId: String(workId || ""),
      sourceSurfaceInstance: String(surfaceInstance || ""),
      products: [{
        title: String(anchor.displayName || "").slice(0, 300),
        shortTitle: String(anchor.displayName || "").slice(0, 180),
        detailUrl: String(anchor.url || ""),
        observationStatus: anchor.url ? "card_with_link" : "anchor_only",
        completeness: "partial_anchor_only",
        observedAt,
        source: String(anchor.source || ""),
        sourceWorkId: String(workId || ""),
        sourceSurfaceInstance: String(surfaceInstance || "")
      }],
      completeness: "partial_anchor_only"
    };
  }

  function currentCommerceTrigger(snapshot) {
    if (!snapshot?.awemeId) return null;
    const surface = snapshot.isOverlayWork
      ? currentWorkSurface(snapshot.awemeId)
      : { root: document.querySelector('main,[role="main"],article') || document.body };
    const root = surface?.root;
    if (!(root instanceof Element)) return null;
    return Array.from(root.querySelectorAll([
      '.xgplayer-shop-anchor',
      '[data-e2e*="goods" i]', '[data-e2e*="product" i]', '[data-e2e*="commerce" i]',
      '[aria-label*="小黄车"]', '[aria-label*="商品"]'
    ].join(",")))
      .filter((node) => isVisible(node) && !node.closest('[id^="brandbai-"]'))
      .sort((left, right) => {
        const leftRect = left.getBoundingClientRect();
        const rightRect = right.getBoundingClientRect();
        return Math.abs((leftRect.top + leftRect.bottom) / 2 - window.innerHeight / 2)
          - Math.abs((rightRect.top + rightRect.bottom) / 2 - window.innerHeight / 2);
      })[0] || null;
  }

  function commerceTriggerDisplayName(trigger) {
    return String(trigger?.innerText || trigger?.textContent || "")
      .split(/\r?\n/)
      .map((value) => value.replace(/\s+/g, " ").trim())
      .filter(Boolean)
      .find((value) => /^(?:购物|商品|小黄车)(?:\s*[|｜:：·•-]\s*|\s+)/.test(value))
      ?.replace(/^(?:购物|商品|小黄车)\s*[|｜:：·•-]?\s*/, "")
      .trim()
      .slice(0, 180) || "页面可见商品";
  }

  function commercePanelSearchRoot() {
    // Douyin mounts the product-detail and purchase panels in a document-level
    // React portal. They are siblings of the active video surface, not its
    // descendants. Current-work binding is therefore enforced by the frozen
    // route/recognition transaction and the trigger taken from the active work,
    // while panel discovery must remain document-wide.
    return document;
  }

  let commerceDomInspector = null;
  function getCommerceDomInspector() {
    if (!commerceDomInspector) commerceDomInspector = globalThis.BrandbaiDouyinCommerceDom.createInspector({ document, window, isVisible, isRendered });
    return commerceDomInspector;
  }

  function commercePanelCandidate(snapshot = pageSnapshot()) {
    return getCommerceDomInspector().inspect(commercePanelSearchRoot(snapshot)).panel;
  }

  function commercePanelSignature(panel) {
    if (!panel) return "";
    const text = String(panel.innerText || panel.textContent || "")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 1_500);
    const media = Array.from(panel.querySelectorAll('img[src*="ecombdimg.com"],img[src*="detailpage.byteimg.com"]'))
      .slice(0, 8)
      .map((image) => String(image.currentSrc || image.src || "").split("~tplv-")[0])
      .join("|");
    // Stabilize public selection as well as the detail pane. A purchase
    // sibling may still be changing even when the title has stopped moving.
    const selection = JSON.stringify(visibleCommerceSkuGroups(panel, commercePanelLines(panel)));
    return `${text}|${media}|${selection}`;
  }

  async function waitForCommercePanel(token, options = {}) {
    const timeoutMs = Math.max(1_000, Number(options.timeoutMs || 8_000));
    const deadline = Date.now() + timeoutMs;
    const clickedAt = Number(options.clickedAt || Date.now());
    const previousSignature = String(options.previousSignature || "");
    let lastSignature = "";
    let stableReads = 0;
    while (Date.now() < deadline) {
      if (options.transaction) assertRecognitionTransaction(options.transaction);
      else if (!workContextIsCurrent(token)) throw new Error("当前作品已经切换，请在新作品上重新读取商品资料");
      const panel = commercePanelCandidate(token?.snapshot);
      const signature = commercePanelSignature(panel);
      if (panel && signature && Date.now() - clickedAt >= 240) {
        stableReads = signature === lastSignature ? stableReads + 1 : 1;
        lastSignature = signature;
        const changedAfterClick = !previousSignature || signature !== previousSignature;
        if (stableReads >= 3 && (changedAfterClick || Date.now() - clickedAt >= 720)) return panel;
      } else {
        lastSignature = "";
        stableReads = 0;
      }
      await sleep(160);
    }
    return null;
  }

  async function acquireCurrentCommercePanel(token, trigger, transaction) {
    if (getCommerceDomInspector().inspect().status === "ambiguous") {
      throw new Error("当前存在多个商品面板，无法确认商品归属；请只保留目标商品后重试");
    }
    if (getCommerceDomInspector().inspect().status === "incomplete") {
      return waitForCommercePanel(token, { previousSignature: "", clickedAt: Date.now(), transaction });
    }
    const existingPanel = commercePanelCandidate(token?.snapshot);
    if (existingPanel) {
      return waitForCommercePanel(token, {
        previousSignature: "",
        clickedAt: Date.now() - 720,
        transaction
      });
    }
    trigger.click();
    return waitForCommercePanel(token, {
      previousSignature: "",
      clickedAt: Date.now(),
      transaction
    });
  }

  function commercePanelLines(panel) {
    return String(panel?.innerText || panel?.textContent || "")
      .split(/\r?\n/)
      .map((value) => value.replace(/\s+/g, " ").trim())
      .filter(Boolean)
      .slice(0, 2_000);
  }

  function commercePanelLeafTexts(panel) {
    return Array.from(panel.querySelectorAll("h1,h2,h3,h4,p,div,span"))
      .filter((node) => isRendered(node) && !Array.from(node.children).some((child) => {
        const childText = String(child.innerText || child.textContent || "").replace(/\s+/g, " ").trim();
        return childText.length > 3;
      }))
      .map((node) => ({
        node,
        text: String(node.innerText || node.textContent || "").replace(/\s+/g, " ").trim(),
        rect: node.getBoundingClientRect(),
        tagName: node.tagName,
        fontSize: Number.parseFloat(getComputedStyle(node).fontSize) || 0,
        fontWeight: Number.parseInt(getComputedStyle(node).fontWeight, 10) || 0
      }))
      .filter((row) => row.text)
      .slice(0, 2_000);
  }


  function visibleCommerceParameters(lines) {
    const start = lines.findIndex((value) => value === "产品参数");
    if (start < 0) return [];
    const endOffset = lines.slice(start + 1).findIndex((value) => /^(?:价格说明|商品详情|商品评价|消费提示|协议|已选择|尺寸规格|口味分类|购买数量|订单留言|收货地址|支付|优惠明细)/.test(value));
    const end = endOffset < 0 ? Math.min(lines.length, start + 81) : start + 1 + endOffset;
    const values = lines.slice(start + 1, end).filter((value) => value.length <= 300);
    const rows = [];
    for (let index = 0; index + 1 < values.length; index += 2) {
      const name = values[index];
      const value = values[index + 1];
      if (!name || !value || /(?:查看|说明|协议)/.test(name)) continue;
      rows.push({ name, value, scope: "page_visible" });
    }
    return rows.slice(0, 120);
  }

  function commerceSkuDomState(panel, optionValue, optionNode = null) {
    const text = String(optionValue || "").replace(/\s+/g, " ").trim();
    const rows = commercePanelLeafTexts(panel).filter((candidate) => candidate.text === text);
    if (optionNode && panel.contains(optionNode) && !rows.some((row) => row.node === optionNode)) rows.push({ node: optionNode });
    let selected = false;
    let disabled = /(?:缺货|售罄|不可选)/.test(text);
    const visualSignals = [];
    for (const row of rows) {
      let node = row.node || null;
      for (let depth = 0; node && node !== panel && depth < 5; depth += 1, node = node.parentElement) {
        const wholeText = String(node.innerText || node.textContent || "").replace(/\s+/g, " ").trim();
        // Selection belongs to this option, never its active parent group.
        if (wholeText !== text) break;
        const ariaSelected = String(node.getAttribute?.("aria-selected") || node.getAttribute?.("aria-checked") || "").toLowerCase();
        const state = String(node.getAttribute?.("data-state") || node.getAttribute?.("data-status") || "").toLowerCase();
        const classes = String(node.className || "").toLowerCase();
        selected = selected || ariaSelected === "true" || /(?:^|[-_\s])(selected|checked|active|current)(?:$|[-_\s])/.test(`${state} ${classes}`);
        disabled = disabled || node.matches?.(":disabled,[aria-disabled='true']")
          || /(?:^|[-_\s])(disabled|soldout|sold-out|unavailable)(?:$|[-_\s])/.test(`${state} ${classes}`);
        if (wholeText === text) {
          const style = getComputedStyle(node);
          visualSignals.push({
            color: style.color,
            borderColor: style.borderColor,
            borderWidth: style.borderWidth,
            borderTopWidth: style.borderTopWidth,
            borderRightWidth: style.borderRightWidth,
            borderBottomWidth: style.borderBottomWidth,
            borderLeftWidth: style.borderLeftWidth,
            borderStyle: style.borderStyle,
            outlineColor: style.outlineColor,
            outlineWidth: style.outlineWidth,
            outlineStyle: style.outlineStyle,
            fontWeight: style.fontWeight
          });
        }
        if (wholeText && wholeText !== text && wholeText.length > text.length + 12) break;
      }
    }
    return { selected, disabled, visualSignals };
  }

  function explicitSelectedCommerceSku(lines, options) {
    let selectedText = "";
    const selectedIndex = lines.findIndex((value) => /^已选择/.test(value));
    if (selectedIndex >= 0) {
      selectedText = lines[selectedIndex].replace(/^已选择\s*[:：]?\s*/, "").trim();
      if (!selectedText) selectedText = String(lines[selectedIndex + 1] || "").trim();
    }
    if (!selectedText) return "";
    return options
      .map((option) => option.value)
      .filter(Boolean)
      .sort((left, right) => right.length - left.length)
      .find((value) => selectedText === value || selectedText.includes(value)) || "";
  }


  function visibleCommerceSkuGroups(panel, lines) {
    const inspector = getCommerceDomInspector();
    const purchase = inspector.purchaseScope(panel);
    const selectionLines = purchase ? commercePanelLines(purchase) : lines;
    return inspector.skuGroups(panel).map((group) => {
      const options = group.options.filter(({ value }) => !CommerceModel?.isSkuSummaryText(value))
        .map(({ value, node }) => ({ value, ...commerceSkuDomState(group.scope, value, node) }));
      const explicitSelected = explicitSelectedCommerceSku(selectionLines, options);
      const selectedValue = options.filter((option) => option.selected && !option.disabled).length > 1 ? ""
        : CommerceSelection?.resolveSelectedValue(options, { explicitValue: explicitSelected }) || "";
      return { name: group.name, selectedValue, options: options.map(({ visualSignals: _signals, ...option }) => ({
        ...option, selected: Boolean(selectedValue && option.value === selectedValue)
      })) };
    }).filter((group) => group.options.length);
  }

  function visibleCommerceImages(panel, observedAt) {
    const images = [];
    const seen = new Set();
    const reviewRegion = getCommerceDomInspector().reviewRegion(panel);
    for (const image of panel.querySelectorAll("img")) {
      if (!isRendered(image) || reviewRegion?.contains(image) || image.closest('.FDag2E0P,.PEzhiR4O,[data-role="product-reviews"],[hidden],[aria-hidden="true"]')) continue;
      const url = String(image.currentSrc || image.src || "").trim();
      let parsed;
      try { parsed = new URL(url); } catch (_error) { continue; }
      if (!globalThis.BrandbaiDouyinCommerceDom.mediaKey(parsed.href)) continue;
      if (Math.min(Number(image.naturalWidth || 0), Number(image.naturalHeight || 0)) < 300) continue;
      if (/\/(?:girdle|second_page|priority|common|shop_)/i.test(parsed.pathname)) continue;
      const key = `${parsed.hostname}${parsed.pathname.split("~tplv-")[0]}`;
      if (seen.has(key)) continue;
      seen.add(key);
      images.push({
        url: parsed.href,
        key,
        width: Number(image.naturalWidth || 0),
        height: Number(image.naturalHeight || 0),
        order: images.length + 1,
        kind: "product_image",
        observedAt
      });
    }
    return images.slice(0, 200);
  }

  function extractVisibleCommerceDetail(panel, context) {
    const lines = commercePanelLines(panel);
    const observedAt = new Date().toISOString();
    const shortTitle = String(context.shortTitle || "").replace(/^(?:购物|商品|小黄车)\s*[|｜:：·•-]?\s*/, "").trim();
    const header = getCommerceDomInspector().header(panel);
    const title = header.title;
    if (!title) throw new Error("商品面板已打开，但商品标题归属尚未确认；已停止读取，未保存不确定的商品资料");
    const priceTexts = header.priceTexts.slice(0, 20);
    const shopName = header.shopName;
    const salesTexts = lines.filter((value) => /^(?:已售|销量)/.test(value) && value.length <= 100).slice(0, 20);
    const deliveryTexts = lines.filter((value) => /(?:送达|发货|包邮)/.test(value) && value.length <= 240).slice(0, 20);
    const serviceTexts = lines.filter((value) => /^(?:运费险|\d+天无理由退货|商家资质|保障说明)/.test(value) && value.length <= 240).slice(0, 40);
    const reviewCountText = lines.find((value) => /^商品评价\s*[（(]?\d+/.test(value)) || "";
    const images = visibleCommerceImages(panel, observedAt);
    return {
      status: "detail_observed",
      collectorBuild: CONTENT_SCRIPT_BUILD,
      observedAt,
      source: "user_opened_product_panel",
      sourceWorkId: context.workId,
      sourceSurfaceInstance: context.surfaceInstance,
      completeness: "partial_product_identity",
      warnings: ["当前抖音商品面板未公开提供可保存的商品链接或已明确命名的商品ID，相关字段保持为空。"],
      products: [{
        title,
        shortTitle,
        detailUrl: "",
        shopName,
        priceTexts,
        salesTexts,
        serviceTexts,
        deliveryTexts,
        reviewCountText,
        skuGroups: visibleCommerceSkuGroups(panel, lines),
        skuObservationStatus: "current_snapshot",
        parameters: visibleCommerceParameters(getCommerceDomInspector().parameterLines(panel)),
        images,
        observationStatus: "detail_observed",
        completeness: "partial_product_identity",
        observedAt,
        source: "user_opened_product_panel",
        sourceWorkId: context.workId,
        sourceSurfaceInstance: context.surfaceInstance
      }]
    };
  }

  async function collectCurrentCommerceProducts(message = {}) {
    assertExpectedCollectorBuild(message.expectedCollectorBuild);
    if (!(await requireCurrentDisclosureConsent())) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
    await prepareForCommerceCapture();
    const token = activateWorkContext();
    const snapshot = token.snapshot;
    if (!snapshot.awemeId) throw new Error("请先打开一条抖音作品，再读取商品资料");
    const trigger = currentCommerceTrigger(snapshot);
    if (!trigger) throw new Error("当前作品画面内没有找到公开可见的商品入口");
    const transaction = beginRecognitionTransaction(token, "product");
    try {
      const anchor = {
        status: "visible_name_only",
        displayName: commerceTriggerDisplayName(trigger),
        url: "",
        observedAt: new Date().toISOString(),
        source: "user_opened_product_panel"
      };
      const panel = await acquireCurrentCommercePanel(token, trigger, transaction);
      if (!panel) throw new Error(globalThis.BrandbaiDouyinCommerceDom.panelReadFailure(getCommerceDomInspector().inspect().status));
      assertRecognitionTransaction(transaction);
      const commerce = extractVisibleCommerceDetail(panel, {
        workId: snapshot.awemeId,
        surfaceInstance: snapshot.surfaceInstance || `work:${snapshot.awemeId}`,
        shortTitle: anchor.displayName
      });
      const currentWork = (snapshot.isOverlayWork ? currentOverlayDomWork(snapshot) : currentDirectDomWork(snapshot)) || {
        awemeId: snapshot.awemeId,
        type: "视频",
        sourceUrl: `https://www.douyin.com/video/${snapshot.awemeId}`,
        sourceSurfaceInstance: snapshot.surfaceInstance || `work:${snapshot.awemeId}`,
        rank: 0
      };
      currentWork.commerce = commerce;
      currentWork.commerceAnchor = {
        status: "visible_name_only",
        displayName: commerce.products[0]?.shortTitle || commerce.products[0]?.title || anchor.displayName,
        url: "",
        observedAt: commerce.observedAt,
        source: commerce.source
      };
      assertRecognitionTransaction(transaction);
      const saveResult = await sendRuntimeMessageWithTimeout({
        type: "CAPTURE_DOM_WORKS",
        collectorBuild: CONTENT_SCRIPT_BUILD,
        page: snapshot,
        contextKey: token.contextKey,
        generation: token.generation,
        works: [currentWork]
      });
      const saved = requireRuntimeMessageResponse(saveResult, "商品资料保存超时，请稍后重试");
      assertRecognitionTransaction(transaction);
      if (!saved?.ok || saved?.ignored) throw new Error(saved?.error || "商品资料未能绑定到当前作品，请重新识别后再试");
      const product = commerce.products[0] || null;
      return {
        ok: true,
        workId: snapshot.awemeId,
        productCount: commerce.products.length,
        commerce,
        collectorBuild: CONTENT_SCRIPT_BUILD,
        recognitionState: RecognitionState?.douyinProduct(product || {}) || null,
        playbackPaused: transaction.videoCount > 0,
        found: saved.found || 1
      };
    } finally {
      // 商品面板仍打开时保持作品暂停，避免连续播放切到下一作品。
      // 用户关闭面板后可按抖音原生播放键继续，不由扩展擅自恢复。
      finishRecognitionTransaction(transaction);
    }
  }

  function parseVisibleCreatorMetric(value) {
    const text = String(value || "").replace(/[\s,，]/g, "").trim();
    const match = text.match(/^(\d+(?:\.\d+)?)(万|亿|[wW])?$/);
    if (!match) return null;
    const multiplier = match[2] === "亿" ? 100_000_000 : /^(万|[wW])$/.test(match[2] || "") ? 10_000 : 1;
    const number = Number(match[1]) * multiplier;
    return Number.isFinite(number) && number >= 0 ? Math.round(number) : null;
  }

  function singleWorkCreatorSnapshot(isDirectWorkRoute) {
    if (!isDirectWorkRoute) return null;
    const candidates = Array.from(document.querySelectorAll('a[href*="/user/"]'));
    for (const anchor of candidates) {
      if (!(anchor instanceof HTMLAnchorElement) || !isRendered(anchor) || anchor.closest('[id^="brandbai-"]')) continue;
      let profileUrl;
      try {
        profileUrl = new URL(anchor.href, location.origin);
      } catch (_error) {
        continue;
      }
      if (profileUrl.hostname !== "www.douyin.com" || !/^\/user\/[^/?#]+/.test(profileUrl.pathname)) continue;
      let metricText = "";
      let current = anchor.parentElement;
      for (let depth = 0; current && depth < 7; depth += 1, current = current.parentElement) {
        const text = String(current.innerText || current.textContent || "").replace(/\s+/g, " ").trim();
        if (text.length <= 360 && text.includes("粉丝") && text.includes("获赞")) {
          metricText = text;
          break;
        }
      }
      if (!metricText) continue;
      const followerText = metricText.match(/粉丝\s*[:：]?\s*([\d,.，]+(?:\.\d+)?(?:万|亿|[wW])?)/)?.[1] || "";
      const totalFavoritedText = metricText.match(/获赞\s*[:：]?\s*([\d,.，]+(?:\.\d+)?(?:万|亿|[wW])?)/)?.[1] || "";
      const followerCount = parseVisibleCreatorMetric(followerText);
      const totalFavorited = parseVisibleCreatorMetric(totalFavoritedText);
      if (followerCount === null && totalFavorited === null) continue;
      profileUrl.search = "";
      profileUrl.hash = "";
      const stableId = (() => {
        try { return decodeURIComponent(profileUrl.pathname.split("/").filter(Boolean)[1] || ""); }
        catch (_error) { return profileUrl.pathname.split("/").filter(Boolean)[1] || ""; }
      })();
      return {
        nickname: String(anchor.innerText || anchor.textContent || "").replace(/\s+/g, " ").trim(),
        stableId,
        profileUrl: profileUrl.href,
        followerCount,
        totalFavorited,
        capturedAt: new Date().toISOString()
      };
    }
    return null;
  }

  function pageSnapshot() {
    const url = location.href;
    const parsed = new URL(url);
    const visibleKeyword = visibleGlobalSearchKeyword();
    const hasVisibleSearchSurface = visibleSearchResultsSurface(visibleKeyword);
    const directRouteAwemeId = parsed.pathname.match(/^\/(?:video|note)\/(\d{8,})/)?.[1] || "";
    const modalRouteAwemeId = /^\d{8,}$/.test(parsed.searchParams.get("modal_id") || "")
      ? parsed.searchParams.get("modal_id") : "";
    // Explicit /video/, /note/ and modal_id routes are the control-plane
    // identity of the clicked work. A visible dialog may confirm that a work
    // surface exists or enrich it, but whole-page DOM/React evidence must never
    // replace an explicit route id: search cards, comments and related works can
    // all remain mounted beside the active player.
    const overlay = directRouteAwemeId ? null : visibleWorkOverlay(modalRouteAwemeId);
    const routeWorkId = directRouteAwemeId || modalRouteAwemeId;
    const overlayWorkId = modalRouteAwemeId || overlay?.explicitAwemeId || overlay?.awemeId || "";
    const overlayMatchesRoute = Boolean(overlayWorkId && (!routeWorkId
      || overlayWorkId === routeWorkId));
    const route = PageModel.parseLocation(url, {
      keyword: visibleKeyword,
      hasSearchSurface: hasVisibleSearchSurface,
      overlayWorkId,
      workSurfaceVisible: Boolean(directRouteAwemeId) || overlayMatchesRoute
    });
    const awemeId = route.workId;
    const keyword = route.keyword;
    const contextType = route.surface === "work-detail" ? "work"
      : route.surface === "search-results" ? "search"
        : route.surface === "creator-grid" ? "creator"
          : route.surface === "feed" ? "feed" : "unsupported";
    const isOverlayWork = route.isOverlayWork;
    const creatorSnapshot = singleWorkCreatorSnapshot(contextType === "work" && Boolean(directRouteAwemeId) && !isOverlayWork);
    const searchCreatorEntity = contextType === "search"
      ? visibleSearchCreatorEntity(route.resultType, keyword)
      : null;
    const searchMode = PageModel.searchMode(route.resultType, Boolean(searchCreatorEntity));
    const contextUrl = `${parsed.origin}${parsed.pathname}`;
    const creatorHeader = contextType === "creator"
      ? document.querySelector('[data-e2e="user-info"], [data-e2e="user-detail"], main h1')?.closest("section,main,div")
      : null;
    const avatarNode = contextType === "creator"
      ? document.querySelector('[data-e2e="user-avatar"] img, img[data-e2e="user-avatar"], [class*="user-info"] [class*="avatar"] img, [class*="user-detail"] [class*="avatar"] img')
        || creatorHeader?.querySelector("img")
      : null;
    const profileAvatarUrl = contextType === "creator"
      ? [avatarNode?.currentSrc || avatarNode?.src, document.querySelector('meta[property="og:image"]')?.content]
        .map((value) => String(value || "").trim())
        .find((value) => RuntimePolicy.isAllowedMediaUrl(value, "douyin")) || ""
      : "";
    const profileDisplayName = contextType === "creator"
      ? String(document.querySelector('[data-e2e="user-title"], [data-e2e="user-detail"] h1, [data-e2e="user-info"] h1, main h1, h1')?.textContent
        || String(document.title || "").replace(/的抖音.*$/, ""))
        .replace(/\s+/g, " ").trim()
      : "";
    return {
      url,
      title: document.title || "",
      documentToken: WORK_DOCUMENT_TOKEN,
      documentStartedAt: WORK_DOCUMENT_STARTED_AT,
      awemeId,
      pageType: awemeId ? "work" : contextType,
      contextType,
      contextUrl,
      isOverlayWork,
      workIdentitySource: route.workIdentitySource,
      workSurfaceVisible: route.workSurfaceVisible,
      routeAwemeId: routeWorkId,
      surfaceGeneration: 0,
      surfaceInstance: "",
      shell: route.shell,
      surface: route.surface,
      searchOrigin: route.searchOrigin,
      creatorId: route.creatorId,
      resultType: route.resultType,
      searchMode,
      searchCreatorEntity,
      navigationId: String(parsed.searchParams.get("aid") || ""),
      keyword,
      profileAvatarUrl,
      profileDisplayName,
      creatorSnapshot,
      recognitionDebug: visibleDiscoveryStats ? { ...visibleDiscoveryStats } : null,
      capturing: captureActive
    };
  }

  function isVisible(node) {
    if (!(node instanceof Element)) return false;
    const rect = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    return rect.bottom > 0 && rect.top < window.innerHeight
      && rect.right > 0 && rect.left < window.innerWidth
      && rect.width > 10 && rect.height > 8
      && style.display !== "none" && style.visibility !== "hidden";
  }

  function isRendered(node) {
    if (!(node instanceof Element) || !node.isConnected) return false;
    const rect = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    return rect.width > 10 && rect.height > 8
      && style.display !== "none" && style.visibility !== "hidden";
  }

  function isCurrentWorkCard(node) {
    if (!isRendered(node)) return false;
    const rect = node.getBoundingClientRect();
    if (rect.right <= 0 || rect.left >= window.innerWidth) return false;
    if (node.closest('[hidden],[inert],[aria-hidden="true"],[id^="brandbai-"]')) return false;
    let current = node;
    while (current && current !== document.documentElement) {
      const style = getComputedStyle(current);
      if (style.display === "none" || style.visibility === "hidden"
          || style.contentVisibility === "hidden" || Number(style.opacity) === 0) return false;
      current = current.parentElement;
    }
    return true;
  }

  function hasExactLiveBadge(card) {
    if (!(card instanceof Element)) return false;
    return Array.from(card.querySelectorAll("span,div,p,strong"))
      .some((node) => /^(?:直播中|正在直播|直播加载中)[…\.。!！]*$/
        .test(String(node.textContent || "").replace(/\s+/g, "").trim()));
  }

  function isDouyinLiveCard(card, primaryHref = "") {
    if (!(card instanceof Element)) return false;
    const hrefs = [primaryHref, ...Array.from(card.querySelectorAll("a[href]"))
      .map((node) => node.href || node.getAttribute("href") || "")]
      .map((value) => String(value || "").trim())
      .filter(Boolean);
    const hasLiveRoute = hrefs.some((href) => (
      /^(?:https?:)?\/\/live\.douyin\.com(?:[/:?#]|$)/i.test(href)
      || /\/(?:live|webcast)(?:[/?#]|$)/i.test(href)
      || /[?&](?:room_id|roomId)=/i.test(href)
    ));
    return hasLiveRoute || hasExactLiveBadge(card);
  }

  function removeDouyinCardAction(card) {
    if (!(card instanceof Element)) return;
    card.querySelectorAll(".brandbai-card-action").forEach((node) => node.remove());
    delete card.dataset.brandbaiCardHost;
  }

  function loadedCoverFrom(root) {
    if (!(root instanceof Element)) return "";
    const candidates = Array.from(root.querySelectorAll("img,video[poster]"))
      .filter((surface) => !surface.closest('[id^="brandbai-"],.brandbai-card-action'))
      .map((surface) => {
      const rect = surface.getBoundingClientRect();
      const style = getComputedStyle(surface);
      const kind = surface.tagName === "VIDEO" ? "video" : "image";
      const url = String(kind === "video"
        ? (surface.poster || surface.getAttribute("poster"))
        : (surface.currentSrc || surface.src || surface.getAttribute("src")) || "").trim();
      return {
        url,
        kind,
        naturalWidth: kind === "video" ? 1 : Number(surface.naturalWidth || 0),
        area: rect.width * rect.height,
        opacity: Number.parseFloat(style.opacity || "1"),
        rendered: rect.width > 8 && rect.height > 8 && style.display !== "none" && style.visibility !== "hidden",
        allowed: RuntimePolicy.isAllowedMediaUrl(url, "douyin")
      };
      });
    return PageModel.chooseLoadedCover(candidates)?.url || "";
  }

  function visibleWorkLines(card) {
    if (!(card instanceof Element)) return [];
    return String(card.innerText || card.textContent || "")
      .split(/\n+/)
      .map((value) => value.replace(/\s+/g, " ").trim())
      .filter(Boolean);
  }

  function visibleWorkTitleFromCard(card, metadata = null) {
    if (!(card instanceof Element)) return "";
    const ignored = /^(?:\d{1,2}:\d{2}(?::\d{2})?|\d+(?:\.\d+)?(?:万|亿|[wW])?|图文|视频|置顶|已置顶|下载|数据|·?\s*\d{1,4}年?\d{0,2}月?\d{0,2}日?)$/;
    const cardMetadata = metadata || PageModel.visibleCardMetadata(visibleWorkLines(card));
    const lines = visibleWorkLines(card)
      .filter((value) => value && value.length <= 500
        && !ignored.test(value)
        && !/^@/.test(value)
        && value !== cardMetadata.publishTimeText
        && value.replace(/^[·•]\s*/, "") !== cardMetadata.publishTimeText
        && value !== cardMetadata.durationText
        && value !== cardMetadata.diggCountText
        && !/^[·•]\s*(?:刚刚|昨天|前天|\d+(?:分钟|小时|天|周|个月|月|年)前|\d+月\d+日|\d{4}年\d+月\d+日)$/.test(value));
    return (lines.sort((left, right) => right.length - left.length)[0] || "").slice(0, 300);
  }

  function extractVisibleDomWorks() {
    const snapshot = pageSnapshot();
    // Search membership is committed atomically by CAPTURE_SEARCH_VISUALS, but
    // current cards can still provide stable IDs and metadata candidates. New
    // Douyin masonry cards expose that ID on waterfall_item_<awemeId> even when
    // no /video/ link exists yet.
    if (snapshot.contextType === "unsupported") {
      return { snapshot, works: [] };
    }
    const anchors = Array.from(document.querySelectorAll(snapshot.contextType === "search"
      ? '[id^="waterfall_item_"],.search-result-card,[href*="/video/"],[href*="/note/"],[data-aweme-id]'
      : '[href*="/video/"],[href*="/note/"],[href*="modal_id="],[data-aweme-id],[id^="waterfall_item_"]'))
      .filter((anchor) => !anchor.closest('[id^="brandbai-"],.brandbai-card-action'));
    const candidates = PageModel.sortGeometry(anchors.map((anchor, domIndex) => {
      const waterfallHost = anchor.matches?.('[id^="waterfall_item_"]')
        ? anchor
        : anchor.closest?.('[id^="waterfall_item_"]');
      const awemeHost = anchor.closest("[data-aweme-id]") || anchor.querySelector?.("[data-aweme-id]");
      const card = waterfallHost
        || anchor.closest('.search-result-card,[data-aweme-id],li,[data-e2e*="post" i],[data-e2e*="feed" i],article')
        || awemeHost
        || anchor;
      return { anchor, awemeHost, card, rect: card.getBoundingClientRect(), domIndex };
    }).filter(({ card }) => isCurrentWorkCard(card)));
    const seen = new Set();
    const works = [];
    for (const { anchor, awemeHost, card } of candidates) {
      const link = anchor.matches('[href*="/video/"],[href*="/note/"],[href*="modal_id="]')
        ? anchor
        : anchor.querySelector('[href*="/video/"],[href*="/note/"],[href*="modal_id="]');
      const href = link?.href || link?.getAttribute("href") || "";
      if (isDouyinLiveCard(card, href)) {
        removeDouyinCardAction(card);
        continue;
      }
      const directMatch = href.match(/\/(video|note)\/(\d{8,})/);
      const awemeId = directMatch?.[2]
        || awemeHost?.getAttribute("data-aweme-id")
        || awemeIdFromElement(card)
        || PageModel.workIdFromDomEvidence({ href });
      if (!awemeId || seen.has(awemeId)) continue;
      const image = card.querySelector("img") || anchor.querySelector("img");
      const text = (card.innerText || anchor.innerText || image?.alt || "").replace(/\s+/g, " ").trim();
      if (snapshot.contextType === "search") {
        const rect = card.getBoundingClientRect();
        const classification = PageModel.classifySearchCard({
          width: rect.width,
          height: rect.height,
          viewportWidth: window.innerWidth,
          text,
          rendered: true,
          resultType: snapshot.resultType,
          mediaCount: card.querySelectorAll("img,video[poster],[role=img]").length,
          hasCreatorRoute: Boolean(card.querySelector('a[href*="/user/"]')),
          hasCreatorOnlyRoute: snapshot.resultType === "user",
          hasCreatorMetrics: /(?:粉丝|获赞|抖音号)/.test(text),
          hasLiveRoute: isDouyinLiveCard(card, href),
          hasLiveBadge: hasExactLiveBadge(card),
          hasWorkRoute: Boolean(directMatch),
          hasWorkId: true,
          hasDuration: /(?:^|\s)\d{1,2}:\d{2}(?::\d{2})?(?:\s|$)/.test(text),
          isImagePost: /图文/.test(text),
          isRelatedSearch: /相关搜索/.test(text)
        });
        if (!classification.batchEligible) continue;
      }
      const pinned = snapshot.contextType === "creator" && /(?:置顶|已置顶)/.test(text);
      const visibleLines = visibleWorkLines(card);
      const visibleMetadata = PageModel.visibleCardMetadata(
        visibleLines,
        snapshot.contextType === "creator" ? snapshot.profileDisplayName : ""
      );
      const diggText = Array.from(card.querySelectorAll("span,div"))
        .map((node) => (node.innerText || "").trim())
        .find((value) => /^(?:\d+(?:\.\d+)?[万wW]?)$/.test(value)) || "";
      const work = {
        awemeId,
        type: directMatch?.[1] === "note" || /图文/.test(text) ? "图文" : "视频",
        title: visibleWorkTitleFromCard(card, visibleMetadata)
          || String(image?.alt || "").replace(/^.*?[：:]\s*/, "").slice(0, 300),
        author: visibleMetadata.author,
        authorProfileUrl: snapshot.contextType === "creator" ? snapshot.contextUrl : "",
        publishTimeText: visibleMetadata.publishTimeText,
        durationText: visibleMetadata.durationText,
        sourceUrl: directMatch
          ? new URL(href, location.href).href
          : `https://www.douyin.com/video/${awemeId}`,
        coverUrl: loadedCoverFrom(card),
        isPinned: pinned,
        diggCount: visibleMetadata.diggCountText || diggText,
        rank: works.length + 1
      };
      works.push(work);
      mountDouyinCardAction(card, work);
      seen.add(awemeId);
    }
    return { snapshot, works };
  }

  function declaredCreatorWorkCount() {
    if (!location.pathname.includes("/user/")) return 0;
    for (const node of document.querySelectorAll('[role="tab"],[role="heading"],h1,h2,h3,button,a,span')) {
      if (!(node instanceof Element) || !isRendered(node) || node.closest('[id^="brandbai-"]')) continue;
      const text = String(node.textContent || "").replace(/\s+/g, " ").trim();
      if (!text || text.length > 32) continue;
      const match = text.match(/^作品\s*(\d{1,9})$/);
      if (match) return Number(match[1]) || 0;
    }
    return 0;
  }

  function workDiscoverySignature(discovery) {
    return [
      contextKeyForSnapshot(discovery?.snapshot),
      String(discovery?.snapshot?.profileDisplayName || "").normalize("NFKC").trim(),
      ...(discovery?.works || []).map((work) => work.awemeId)
    ].join("|");
  }

  async function settleVisibleWorkSurface(token, initialDiscovery) {
    const contextType = token.snapshot.contextType;
    if (!["creator", "search"].includes(contextType)) {
      return { ...initialDiscovery, settled: true };
    }
    // Douyin keeps the previous search grid mounted briefly while its SPA is
    // changing keywords. Give search results a longer quiet window so those
    // old cards are never saved under the new keyword context.
    const minimumAge = contextType === "creator" ? 900 : 1_200;
    const remaining = minimumAge - (Date.now() - workContextActivatedAt);
    if (remaining > 0) await sleep(remaining);
    if (!workContextIsCurrent(token)) return { ...initialDiscovery, staleContext: true, settled: false };

    let latest = extractVisibleDomWorks();
    let previousSignature = "";
    let stableRounds = 0;
    const maxRounds = contextType === "creator" ? 10 : 8;
    for (let round = 0; round < maxRounds; round += 1) {
      if (!workContextIsCurrent(token) || contextKeyForSnapshot(latest.snapshot) !== token.contextKey) {
        return { ...latest, staleContext: true, settled: false };
      }
      const signature = workDiscoverySignature(latest);
      stableRounds = signature && signature === previousSignature ? stableRounds + 1 : 0;
      previousSignature = signature;
      const declaredCount = contextType === "creator" ? declaredCreatorWorkCount() : 0;
      const creatorIdentityReady = contextType !== "creator" || Boolean(latest.snapshot.profileDisplayName);
      const creatorGridReady = contextType !== "creator"
        || declaredCount <= 1
        || latest.works.length > 1;
      const hasResults = latest.works.length > 0;
      const requiredStableRounds = contextType === "search" ? 2 : 1;
      if (stableRounds >= requiredStableRounds && creatorIdentityReady && creatorGridReady && hasResults) {
        return { ...latest, settled: true, declaredCount };
      }
      if (round < maxRounds - 1) {
        await sleep(300);
        latest = extractVisibleDomWorks();
      }
    }
    const declaredCount = contextType === "creator" ? declaredCreatorWorkCount() : 0;
    const creatorNeedsBridge = contextType === "creator"
      && Boolean(latest.snapshot.profileDisplayName)
      && declaredCount > 0
      && latest.works.length <= 1;
    if (creatorNeedsBridge) {
      // A refreshed creator page can initially expose only its first React
      // card to the DOM. Do not persist that partial card as the full creator
      // page; hand it to the main-world visible discovery bridge instead.
      return {
        ...latest,
        settled: true,
        declaredCount,
        deferDomCapture: true,
        forceVisibleBridge: true
      };
    }
    const searchNeedsBridge = contextType === "search"
      && latest.works.length === 0;
    if (searchNeedsBridge) {
      // Search cards can be fully rendered before Douyin exposes a stable
      // aweme id in the DOM. Treat that ID-less but stable search surface as a
      // bridge hand-off, not as an empty result. The main-world bridge only
      // replays first-party responses for the current keyword and publishes a
      // visual-order payload, so nothing is guessed from an older search.
      return {
        ...latest,
        settled: true,
        declaredCount,
        deferDomCapture: true,
        forceVisibleBridge: true
      };
    }
    return { ...latest, settled: false, declaredCount };
  }

  function searchVisualCardForMedia(media) {
    if (!(media instanceof Element) || media.closest('[id^="brandbai-"]')) return null;
    const mediaRect = media.getBoundingClientRect();
    if (mediaRect.width < 160 || mediaRect.height < 180) return null;
    const declared = media.closest('[data-aweme-id],.cs-scroller-item,[data-e2e*="post" i],[data-e2e*="feed" i],article,li');
    if (declared && isCurrentWorkCard(declared)) return declared;
    let best = null;
    let bestScore = -1;
    for (let current = media.parentElement, steps = 0; current && steps < 9; current = current.parentElement, steps += 1) {
      const rect = current.getBoundingClientRect();
      if (rect.width > Math.min(window.innerWidth * .62, mediaRect.width * 2.2)
          || rect.height > Math.max(mediaRect.height * 3, window.innerHeight * 1.7)) break;
      if (!isCurrentWorkCard(current)) continue;
      const text = String(current.innerText || current.textContent || "").replace(/\s+/g, " ").trim();
      const widthRatio = rect.width / Math.max(1, mediaRect.width);
      const heightRatio = rect.height / Math.max(1, mediaRect.height);
      const score = (text.length >= 6 && text.length <= 1_200 ? 80 : 0)
        + (widthRatio <= 1.5 ? 16 : 0)
        + (heightRatio <= 2.4 ? 12 : 0)
        - steps * .01;
      if (score > bestScore) {
        best = current;
        bestScore = score;
      }
    }
    return best;
  }

  function extractSearchVisuals(snapshot = pageSnapshot()) {
    if (snapshot.contextType !== "search" || snapshot.isOverlayWork
        || !PageModel.isBatchSearch(snapshot)) return [];
    const media = Array.from(new Set([
      ...Array.from(document.images || []),
      ...Array.from(document.querySelectorAll("video[poster]"))
    ]));
    // Current Douyin search cards expose a stable semantic container even when
    // their lazy cover has not loaded yet. Include those containers directly so
    // a missing image cannot make the second card look like the first one.
    const explicitCards = Array.from(document.querySelectorAll(".search-result-card"));
    // Prefer the semantic current-tab cards. The fallback is only for a page
    // variant that exposes no search-result-card at all; mixing both sources
    // can pull hidden cards from the previous tab back into the list.
    const cards = explicitCards.length
      ? explicitCards
      : Array.from(new Set(media.map(searchVisualCardForMedia).filter(Boolean)));
    const records = [];
    for (let domIndex = 0; domIndex < cards.length; domIndex += 1) {
      const card = cards[domIndex];
      if (!isCurrentWorkCard(card)) continue;
      const rect = card.getBoundingClientRect();
      const hrefs = Array.from(card.querySelectorAll("a[href]"))
        .map((node) => String(node.href || node.getAttribute("href") || ""));
      const text = String(card.innerText || card.textContent || "").replace(/\s+/g, " ").trim().slice(0, 1_200);
      const surfaces = Array.from(card.querySelectorAll("img,video[poster]"))
        .filter((surface) => !surface.closest('[id^="brandbai-"],.brandbai-card-action'))
        .map((surface) => {
          const style = getComputedStyle(surface);
          const coverUrl = String(surface.tagName === "VIDEO"
            ? (surface.poster || surface.getAttribute("poster"))
            : (surface.currentSrc || surface.src || surface.getAttribute("src")) || "").trim();
          const surfaceRect = surface.getBoundingClientRect();
          return {
            url: coverUrl,
            kind: surface.tagName === "VIDEO" ? "video" : "image",
            naturalWidth: surface.tagName === "VIDEO" ? 1 : Number(surface.naturalWidth || 0),
            area: surfaceRect.width * surfaceRect.height,
            opacity: Number.parseFloat(style.opacity || "1"),
            rendered: surfaceRect.width > 8 && surfaceRect.height > 8
              && style.display !== "none" && style.visibility !== "hidden",
            allowed: RuntimePolicy.isAllowedMediaUrl(coverUrl, "douyin")
          };
        })
        .filter((surface) => surface.allowed);
      const classification = PageModel.classifySearchCard({
        width: rect.width,
        height: rect.height,
        viewportWidth: window.innerWidth,
        text,
        rendered: true,
        resultType: snapshot.resultType,
        mediaCount: surfaces.length,
        hasCreatorRoute: hrefs.some((href) => /\/user\//.test(href)),
        hasCreatorOnlyRoute: snapshot.resultType === "user",
        hasCreatorMetrics: /(?:粉丝|获赞|抖音号)/.test(text),
        hasLiveRoute: hrefs.some((href) => /(?:live\.douyin\.com|\/(?:live|webcast)(?:[/?#]|$))/.test(href)),
        hasLiveBadge: hasExactLiveBadge(card),
        hasWorkRoute: hrefs.some((href) => /\/(?:video|note)\/\d{8,}/.test(href)),
        hasWorkId: Boolean(awemeIdFromElement(card)),
        hasDuration: /(?:^|\s)\d{1,2}:\d{2}(?::\d{2})?(?:\s|$)/.test(text),
        isImagePost: /图文/.test(text),
        isRelatedSearch: /相关搜索/.test(text) && surfaces.length === 0
      });
      if (!classification.batchEligible) continue;
      const cover = PageModel.chooseLoadedCover(surfaces);
      if (!cover && !text) continue;
      records.push({
        awemeId: awemeIdFromElement(card),
        coverUrl: cover?.url || "",
        text,
        top: rect.top,
        left: rect.left,
        height: rect.height,
        domIndex
      });
    }
    return PageModel.sortGeometry(records);
  }

  async function captureSearchVisuals(snapshot = pageSnapshot(), token = activateWorkContext(snapshot), options = {}) {
    if (snapshot.contextType !== "search" || snapshot.isOverlayWork || !disclosureAccepted || !workContextIsCurrent(token)) return null;
    const visuals = extractSearchVisuals(snapshot);
    const responseResult = await sendRuntimeMessageWithTimeout({
      type: "CAPTURE_SEARCH_VISUALS",
      page: snapshot,
      contextKey: token.contextKey,
      generation: token.generation,
      visuals,
      resetOrder: options.resetOrder === true || Number(window.scrollY || 0) < 320
    }).catch(() => null);
    const response = responseResult?.timedOut ? null : responseResult?.response || null;
    if (!workContextIsCurrent(token)) return { staleContext: true };
    visibleDiscoveryStats = {
      ...(visibleDiscoveryStats || {}),
      mediaCount: visuals.length,
      cardCount: visuals.length,
      domVisualCount: visuals.length,
      domMatchedCount: Number(response?.found || 0),
      discoveredCount: Math.max(Number(visibleDiscoveryStats?.discoveredCount || 0), Number(response?.found || 0)),
      savedCount: Math.max(Number(visibleDiscoveryStats?.savedCount || 0), Number(response?.found || 0))
    };
    await chrome.runtime.sendMessage({ type: "SYNC_PAGE_CONTEXT", page: snapshot, contextKey: token.contextKey, generation: token.generation }).catch(() => null);
    return response;
  }

  function mountDouyinCardAction(card, work) {
    if (!card || card.nodeType !== 1 || !work?.awemeId || card.closest('[id^="brandbai-"]')) return;
    card.dataset.brandbaiCardHost = "1";
    const existing = card.querySelector(":scope > .brandbai-card-action");
    if (existing?.dataset.awemeId === work.awemeId) return;
    existing?.remove();
    if (getComputedStyle(card).position === "static") card.style.position = "relative";
    const root = document.createElement("div");
    root.className = "brandbai-card-action";
    root.dataset.awemeId = work.awemeId;
    root.innerHTML = `<button type="button" data-kind="bundle" aria-label="下载当前作品完整资料"><img src="${chrome.runtime.getURL("assets/brandbai-logo.png")}" alt=""><span>下载</span></button><button type="button" data-kind="data" aria-label="导出当前作品数据">数据</button>`;
    const run = async (kind) => {
      if (cardActionBusy.has(work.awemeId)) return;
      cardActionBusy.add(work.awemeId);
      root.dataset.busy = "true";
      try {
        await openSidePanel();
        if (!(await requireCurrentDisclosureConsent())) return;
        if (kind === "data") await drawerExport([work.awemeId]);
        else await drawerDownload([work.awemeId], { video: true, images: true, cover: true, audio: true, caption: false }, "single_bundle");
      } catch (error) {
        drawerStatus(drawerErrorText(error), "error");
      } finally {
        cardActionBusy.delete(work.awemeId);
        delete root.dataset.busy;
      }
    };
    root.addEventListener("click", (event) => {
      if (!event.isTrusted) return;
      const button = event.target.closest("button[data-kind]");
      if (!button) return;
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
      run(button.dataset.kind);
    }, true);
    root.addEventListener("pointerdown", (event) => {
      event.stopPropagation();
    }, true);
    card.appendChild(root);
  }

  function syncPageContext(snapshot = pageSnapshot(), token = activateWorkContext(snapshot)) {
    if (!disclosureAccepted || !workContextIsCurrent(token)) return;
    const scopeKey = `${token.contextKey}@${token.generation}`;
    if (scopeKey === lastContextKey) return;
    lastContextKey = scopeKey;
    chrome.runtime.sendMessage({
      type: "SYNC_PAGE_CONTEXT",
      page: snapshot,
      contextKey: token.contextKey,
      generation: token.generation
    }).catch(() => {});
  }

  async function ensureFreshWorkScope(reason = "page_loaded", force = false, token = activateWorkContext()) {
    if (!workContextIsCurrent(token)) return { staleContext: true };
    const manualReset = force && reason === "manual_refresh";
    // A SPA transition may be observed both as a route change and as a page-state
    // change. Treat those automatic signals as one reset for the same context so
    // a later signal cannot erase an already discovered creator/search list.
    if (!manualReset && lastResetWorkContextKey === token.contextKey) {
      return { ok: true, contextKey: token.contextKey, reused: true };
    }
    if (workScopeResetPromise && workScopeResetPromiseKey === token.contextKey) return workScopeResetPromise;
    const snapshot = token.snapshot;
    const pending = chrome.runtime.sendMessage({
      type: "RESET_WORKS_FOR_TAB",
      page: snapshot,
      contextKey: token.contextKey,
      generation: token.generation,
      reason
    }).then((response) => {
      if (!response?.ok) throw new Error(response?.error || "刷新当前作品列表失败");
      if (!workContextIsCurrent(token)) return { ...response, staleContext: true };
      lastResetWorkContextKey = token.contextKey;
      lastContextKey = `${token.contextKey}@${token.generation}`;
      // Only a real context/document reset may empty the drawer. Search manual
      // refresh preserves the last good snapshot until visual recalibration
      // succeeds, so an early unmatched DOM pass cannot overwrite it with 0.
      if (response?.hardReset === true) {
        drawerWorks = [];
        drawerSelectedIds.clear();
        if (drawerDocument) renderDrawerWorks();
      }
      return response;
    });
    workScopeResetPromise = pending;
    workScopeResetPromiseKey = token.contextKey;
    try {
      return await pending;
    } finally {
      if (workScopeResetPromise === pending) {
        workScopeResetPromise = null;
        workScopeResetPromiseKey = "";
      }
    }
  }

  async function discoverVisibleWorks(options = {}) {
    if (!disclosureAccepted) return;
    if (batchPageScanningSuspended() && options.force !== true) return;
    const token = activateWorkContext();
    try {
      await ensureFreshWorkScope(options.reason || "page_loaded", options.reset === true, token);
    } catch (error) {
      if (options.reset === true) throw error;
      return;
    }
    if (!workContextIsCurrent(token)) return;
    syncPageContext(token.snapshot, token);
    const currentSnapshot = token.snapshot;
    if (currentSnapshot.awemeId) {
      const currentDomWork = currentOverlayDomWork(currentSnapshot) || currentDirectDomWork(currentSnapshot);
      if (currentDomWork) {
        await sendRuntimeMessageWithTimeout({
          type: "CAPTURE_DOM_WORKS",
          page: currentSnapshot,
          contextKey: token.contextKey,
          works: [currentDomWork]
        }).catch(() => null);
      }
      const now = Date.now();
      if (options.reset === true || now - lastVisibleWorkDiscoveryAt >= 1_000) {
        lastVisibleWorkDiscoveryAt = now;
        // Single-work discovery is keyed only by the explicit route identity.
        // Broad visible React discovery belongs to catalog surfaces and cannot
        // vote on which work the user clicked.
        window.postMessage({
          type: MAIN_WORK_DISCOVERY_REQUEST,
          awemeIds: [currentSnapshot.awemeId],
          contextKey: token.contextKey,
          generation: token.generation,
          contextType: token.snapshot.contextType,
          keyword: token.snapshot.keyword || ""
        }, location.origin);
      }
      return;
    }
    if (currentSnapshot.contextType === "search" && !PageModel.isBatchSearch(currentSnapshot)) {
      // Creator entities, user results and live results are navigation
      // surfaces, not batch-work catalogs. Their underlying organic grid can
      // remain mounted in Douyin's SPA, so stop before DOM/React discovery and
      // let the side panel guide the user to the selected creator/profile.
      return;
    }
    let discovery = extractVisibleDomWorks();
    discovery = await settleVisibleWorkSurface(token, discovery);
    if (discovery.staleContext || !workContextIsCurrent(token)) return;
    if (!discovery.settled) {
      // SPA transitions briefly expose the previous search grid or just the first
      // creator card. Never persist that transient snapshot under the new page.
      workDiscoveryDeferred = true;
      return;
    }
    const { snapshot, works } = discovery;
    if (!workContextIsCurrent(token) || contextKeyForSnapshot(snapshot) !== token.contextKey) return;
    if (works.length && disclosureAccepted && !discovery.deferDomCapture) {
      await sendRuntimeMessageWithTimeout({
        type: "CAPTURE_DOM_WORKS",
        page: snapshot,
        contextKey: token.contextKey,
        generation: token.generation,
        works
      }).catch(() => null);
      requestMissingCreatorCovers(works, token);
    }
    if (!workContextIsCurrent(token)) return;
    const now = Date.now();
    // DOM cards and search-cover calibration already provide the visible-page
    // contract. The React fallback is substantially more expensive, so keep it
    // for an explicit refresh or a page where DOM discovery found nothing.
    const needsVisibleBridge = options.reset === true
      || !works.length
      || discovery.forceVisibleBridge === true
      || (snapshot.contextType === "creator" && works.length <= 1);
    if (["creator", "search", "feed"].includes(snapshot.contextType)
        && needsVisibleBridge
        && (options.reset === true || now - lastVisibleWorkDiscoveryAt >= 1_000)) {
      lastVisibleWorkDiscoveryAt = now;
      await requestVisibleWorkDiscovery(token);
    }
    if (snapshot.contextType === "search") {
      await captureSearchVisuals(snapshot, token, { resetOrder: options.reset === true });
    }
    // The React fallback can be expensive on a creator page with many mounted
    // cards. DOM links are enough for the visible-page experience, so only ask
    // the main-world bridge to inspect React state when DOM discovery found
    // nothing at all.
    if ((!works.length || (snapshot.contextType === "creator" && works.length <= 1)) && disclosureAccepted) {
      window.postMessage({
        type: MAIN_WORK_DISCOVERY_REQUEST,
        contextKey: token.contextKey,
        generation: token.generation,
        contextType: token.snapshot.contextType,
        keyword: token.snapshot.keyword || ""
      }, location.origin);
    }
  }

  function workHasPrimaryDownloadAsset(work, options = {}) {
    if (!work) return false;
    if (work.type === "图文" && options.images !== false
        && (!work.imageCandidates?.length || work.imageCompleteness === "visible_preview_only")) return false;
    if (work.type !== "图文" && options.video !== false && !work.videoVariants?.length) return false;
    if (options.cover && !work.coverCandidates?.length) return false;
    if (options.audio && work.type !== "图文" && !work.videoVariants?.length) return false;
    return true;
  }

  let activeWorkHydration = null;
  async function hydrateWorksForDownload(message) {
    if (activeWorkHydration) return { ok: false, errorCode: "hydration_busy" };
    const operation = performWorkHydration(message);
    activeWorkHydration = operation;
    try { return await operation; }
    finally { if (activeWorkHydration === operation) activeWorkHydration = null; }
  }

  async function performWorkHydration(message) {
    if (!(await requireCurrentDisclosureConsent())) {
      return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
    }
    const awemeIds = Array.from(new Set((Array.isArray(message.awemeIds) ? message.awemeIds : [])
      .map((value) => String(value || "").trim())
      .filter((value) => /^\d{8,}$/.test(value))));
    if (!awemeIds.length) return { ok: true, requestedCount: 0, hydratedCount: 0 };
    const currentSnapshot = pageSnapshot();
    const currentToken = activateWorkContext(currentSnapshot);
    const currentDomWork = currentOverlayDomWork(currentSnapshot) || currentDirectDomWork(currentSnapshot);
    if (currentDomWork && awemeIds.includes(currentDomWork.awemeId)) {
      await sendRuntimeMessageWithTimeout({
        type: "CAPTURE_DOM_WORKS",
        page: currentSnapshot,
        contextKey: currentToken.contextKey,
        generation: currentToken.generation,
        works: [currentDomWork]
      }).catch(() => null);
    }
    if (message.snapshotOnly === true) {
      return { ok: true, requestedCount: awemeIds.length, hydratedCount: currentDomWork ? 1 : 0 };
    }
    if (!mainBridgeInstalled) {
      const installed = await chrome.runtime.sendMessage({ type: "INSTALL_MAIN_BRIDGE", platform: "douyin" }).catch(() => null);
      mainBridgeInstalled = Boolean(installed?.ok);
    }
    if (!mainBridgeInstalled) return { ok: false, errorCode: "bridge_unavailable", requestedCount: awemeIds.length, hydratedCount: 0 };

    const remaining = new Set(awemeIds);
    const detailErrors = {};
    let hydratedCount = 0;
    let detailCount = 0;
    let rounds = 0;
    let errorCode = "";
    async function refreshHydratedWorks() {
      const response = await chrome.runtime.sendMessage({ type: "LIST_WORKS", awemeId: awemeIds.length === 1 ? awemeIds[0] : "" }).catch(() => null);
      for (const work of response?.works || []) {
        if (work.availability === "network" && work.author && (work.createTime || work.publishTimeText)
            && workHasPrimaryDownloadAsset(work, message.options)) {
          for (const id of [work.awemeId, ...(work.identityIds || [])]) remaining.delete(id);
        }
      }
      hydratedCount = awemeIds.length - remaining.size;
    }
    await refreshHydratedWorks();
    // Freeze the requested order, use small sequential chunks, and attempt each
    // unresolved ID once. Do not silently truncate selections beyond 100 works.
    const pendingIds = Array.from(remaining);
    for (let offset = 0; offset < pendingIds.length; offset += 10) {
      if (!workContextIsCurrent(currentToken)) return { ok: false, errorCode: "stale_context" };
      const selectedChunk = pendingIds.slice(offset, offset + 10);
      if (!selectedChunk.some((id) => remaining.has(id))) continue;
      rounds += 1;
      // First consume the current page's existing data without any detail GET.
      // Only IDs still incomplete after ingestion enter the transport phase.
      for (const discoveryOnly of [true, false]) {
        const chunk = selectedChunk.filter((id) => remaining.has(id));
        if (!chunk.length) break;
        // PING_PAGE intentionally responds before data discovery. Re-announce the
        // frozen modal context here so the main-world detail request cannot use a
        // stale search generation after a fast overlay navigation.
        announceBridgeContext(currentToken);
        const requestId = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
        const completion = new Promise((resolve) => pendingMainWorkDiscoveries.set(requestId, resolve));
        window.postMessage({
          type: MAIN_WORK_DISCOVERY_REQUEST,
          awemeIds: chunk,
          requestId,
          discoveryOnly,
          contextKey: currentToken.contextKey,
          generation: currentToken.generation,
          contextType: currentToken.snapshot.contextType,
          keyword: currentToken.snapshot.keyword || "",
          reason: "download_hydration"
        }, location.origin);
        let waitTimer;
        let completed;
        try {
          completed = await Promise.race([
            completion,
            new Promise((resolve) => { waitTimer = setTimeout(() => resolve(null), 40_000); })
          ]);
        } finally {
          clearTimeout(waitTimer);
          pendingMainWorkDiscoveries.delete(requestId);
          if (!completed) window.postMessage({ type: MAIN_WORK_DISCOVERY_CANCEL, requestId }, location.origin);
      }
      if (!workContextIsCurrent(currentToken)) return { ok: false, errorCode: "stale_context" };
      errorCode = completed?.errorCode || (!completed ? "hydration_timeout" : "");
      for (const id of chunk) {
        const code = completed?.detailErrors?.[id];
        if (code) detailErrors[id] = code;
      }
      detailCount += Number(completed?.detailCount || 0);
      for (let attempt = 0; attempt < 12; attempt += 1) {
        if (attempt) await sleep(200);
        await refreshHydratedWorks();
        if (!chunk.some((id) => remaining.has(id))) break;
      }
      if (["access_restricted", "detail_invalid_response", "stale_context", "hydration_timeout", "hydration_cancelled", "bridge_unavailable"].includes(errorCode)) break;
      }
      if (["access_restricted", "detail_invalid_response", "stale_context", "hydration_timeout", "hydration_cancelled", "bridge_unavailable"].includes(errorCode)) break;
    }
    if (!workContextIsCurrent(currentToken)) return { ok: false, errorCode: "stale_context" };
    return { ok: true, requestedCount: awemeIds.length, hydratedCount, detailCount, rounds, detailErrors,
      errorCode: hydratedCount < awemeIds.length ? errorCode : "" };
  }

  function workScrollTarget() {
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
    if (autoLoadingWorks) throw new Error("当前页面正在加载更多作品，请稍候");
    const snapshot = pageSnapshot();
    const token = activateWorkContext(snapshot);
    if (!["creator", "search", "feed"].includes(snapshot.contextType)) {
      throw new Error("请在抖音首页、达人主页或搜索结果页使用自动加载");
    }
    const target = workScrollTarget();
    if (!target) throw new Error("当前页面没有可继续滚动的作品列表");
    const beforeResult = await sendRuntimeMessageWithTimeout({ type: "LIST_WORKS" }, 2_500);
    const beforeCount = beforeResult.response?.works?.length || 0;
    const discovered = new Map();
    const rememberVisibleWorks = () => {
      if (!workContextIsCurrent(token)) return { snapshot: pageSnapshot(), works: [] };
      const found = extractVisibleDomWorks();
      if (contextKeyForSnapshot(found.snapshot) !== token.contextKey) return found;
      for (const work of found.works) discovered.set(work.awemeId, work);
      return found;
    };
    rememberVisibleWorks();
    let previousCount = discovered.size;
    let noGrowthRounds = 0;
    const safeRounds = Math.min(20, Math.max(1, Number(rounds) || 6));
    autoLoadingWorks = true;
    workDiscoveryDeferred = false;
    if (workDiscoveryTimer) {
      clearTimeout(workDiscoveryTimer);
      workDiscoveryTimer = 0;
    }
    try {
      if (workDiscoveryInFlight) {
        await Promise.race([workDiscoveryInFlight, sleep(800)]);
      }
      for (let index = 0; index < safeRounds; index += 1) {
        chrome.runtime.sendMessage({
          type: "WORK_LOAD_MORE_PROGRESS",
          stage: "scroll",
          round: index + 1,
          rounds: safeRounds
        }).catch(() => {});
        if (drawerDocument) drawerStatus(`正在滚动到页面底部并识别更多作品 ${index + 1}/${safeRounds}……`);
        const previousHeight = target.scrollHeight;
        target.scrollTo({ top: Math.max(0, previousHeight - target.clientHeight), behavior: "auto" });
        target.dispatchEvent(new Event("scroll", { bubbles: true }));
        await sleep(550);
        rememberVisibleWorks();
        await sleep(180);
        const currentCount = discovered.size;
        const heightGrew = target.scrollHeight > previousHeight + 8;
        noGrowthRounds = currentCount > previousCount || heightGrew ? 0 : noGrowthRounds + 1;
        previousCount = currentCount;
        if (noGrowthRounds >= 3) break;
      }
      rememberVisibleWorks();
      const orderedWorks = Array.from(discovered.values()).map((work, index) => ({ ...work, rank: index + 1 }));
      chrome.runtime.sendMessage({ type: "WORK_LOAD_MORE_PROGRESS", stage: "saving" }).catch(() => {});
      if (drawerDocument) drawerStatus("页面滚动完成，正在保存识别结果……");
      const captureResult = await sendRuntimeMessageWithTimeout({
        type: "CAPTURE_DOM_WORKS",
        page: snapshot,
        contextKey: token.contextKey,
        generation: token.generation,
        works: orderedWorks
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
        pageFound: orderedWorks.length,
        timedOut,
        error: captureResult.response?.error || ""
      };
    } finally {
      autoLoadingWorks = false;
      workDiscoveryDeferred = false;
    }
  }

  function runScheduledWorkDiscovery() {
    if (batchPageScanningSuspended() || document.visibilityState === "hidden") return;
    if (activeRecognitionTransaction?.active) {
      workDiscoveryDeferred = true;
      return;
    }
    if (autoLoadingWorks) {
      workDiscoveryDeferred = true;
      return;
    }
    if (workDiscoveryInFlight) {
      workDiscoveryDeferred = true;
      return;
    }
    lastScheduledWorkDiscoveryAt = Date.now();
    workDiscoveryInFlight = discoverVisibleWorks()
      .catch(() => {})
      .finally(() => {
        workDiscoveryInFlight = null;
        if (!workDiscoveryDeferred || autoLoadingWorks) return;
        workDiscoveryDeferred = false;
        scheduleWorkDiscovery();
      });
  }

  function scheduleWorkDiscovery() {
    // Douyin feeds can mutate continuously (playback state, counters and lazy
    // cards). A resetting debounce may therefore never fire after the first
    // paint. Keep the first scheduled run so every mutation burst is
    // guaranteed to produce one discovery pass.
    if (batchPageScanningSuspended()) return;
    if (activeRecognitionTransaction?.active) {
      workDiscoveryDeferred = true;
      return;
    }
    if (autoLoadingWorks || workDiscoveryInFlight) {
      workDiscoveryDeferred = true;
      return;
    }
    if (workDiscoveryTimer) return;
    const delay = Math.max(350, WORK_DISCOVERY_MIN_INTERVAL_MS - (Date.now() - lastScheduledWorkDiscoveryAt));
    workDiscoveryTimer = setTimeout(() => {
      workDiscoveryTimer = 0;
      runScheduledWorkDiscovery();
    }, delay);
  }

  function currentCommentScope() {
    const lists = Array.from(document.querySelectorAll('[data-e2e="comment-list"]'))
      .filter((node) => isVisible(node)
        && !node.closest('[hidden],[inert],[aria-hidden="true"],[id^="brandbai-"]'))
      .sort((left, right) => {
        const visibleItems = (list) => Array.from(list.querySelectorAll('[data-e2e="comment-item"]')).filter(isVisible).length;
        return visibleItems(right) - visibleItems(left);
      });
    const list = lists[0];
    if (!list) return null;
    const items = Array.from(list.querySelectorAll('[data-e2e="comment-item"]'))
      .filter((item) => !item.parentElement?.closest('[data-e2e="comment-item"]') && isRendered(item));
    return { list, items, container: list.parentElement?.parentElement || list.parentElement || list };
  }

  function currentCommentRun(run) {
    return Boolean(run && activeCommentRun === run && run.token === runToken);
  }

  function commentRunOnCurrentPage(run) {
    return currentCommentRun(run) && String(pageSnapshot().awemeId || "") === run.awemeId
      && (!globalThis.BrandbaiDouyinCommerceReviewCollector || currentCommerceSurfaceMode() !== "product");
  }

  function commentRunIdentity(run) {
    return { taskId: run.taskId, awemeId: run.awemeId };
  }

  function resetCommentCollection(expected = {}) {
    const taskId = String(expected.taskId || "");
    if (activeCommentRun && taskId && activeCommentRun.taskId !== taskId) {
      return { ok: false, error: "评论任务已切换，请重新识别后操作" };
    }
    if (activeCommentRun && expected.awemeId && activeCommentRun.awemeId !== String(expected.awemeId)) {
      return { ok: false, error: "评论所属作品已切换" };
    }
    const retiredId = taskId || activeCommentRun?.taskId || inlineTask?.id;
    if (retiredId) retiredCommentTaskIds.add(String(retiredId));
    if (retiredCommentTaskIds.size > 64) retiredCommentTaskIds.delete(retiredCommentTaskIds.values().next().value);
    captureActive = false;
    runToken += 1;
    activeCommentRun = null;
    terminalSeen = false;
    domCapturePending = [];
    domCaptureKnownKeys = new Set();
    domCaptureInFlight = null;
    if (!taskId || !inlineTask || inlineTask.id === taskId) inlineTask = null;
    inlineError = "";
    updateInlineButton();
    renderDrawerTask();
    return { ok: true };
  }

  async function stopCommentCollection(expected = {}) {
    const run = activeCommentRun;
    if (run && ((expected.taskId && String(expected.taskId) !== run.taskId)
      || (expected.awemeId && String(expected.awemeId) !== run.awemeId))) {
      return { ok: false, error: "评论任务已切换，请重新识别后操作" };
    }
    captureActive = false;
    if (run && commentRunOnCurrentPage(run)) await sendDomFallback({ flushAll: true, run });
    if (currentCommentRun(run)) {
      runToken += 1;
      activeCommentRun = null;
    }
    return { ok: true, task: inlineTask };
  }

  function commentSurfaceState() {
    const scope = currentCommentScope();
    const loginGate = Array.from(document.querySelectorAll('.video-comment-cover__btn,button'))
      .some((node) => /^(?:立即登录|登录后查看|登录后展开|扫码登录)$/.test((node.innerText || "").trim()) && isVisible(node));
    return { itemCount: scope?.items.length || 0, listCount: scope ? 1 : 0, loginGate };
  }

  function openCommentPanel() {
    const direct = Array.from(document.querySelectorAll(
      '[data-e2e="feed-comment-icon"],[data-e2e="comment-icon"],[data-e2e="video-comment-icon"]'
    ))
      .filter(isVisible)
      .sort((left, right) => {
        const leftRect = left.getBoundingClientRect();
        const rightRect = right.getBoundingClientRect();
        const viewportMiddle = window.innerHeight / 2;
        return Math.abs((leftRect.top + leftRect.bottom) / 2 - viewportMiddle)
          - Math.abs((rightRect.top + rightRect.bottom) / 2 - viewportMiddle);
      })[0];
    if (direct) {
      try {
        direct.click();
        return true;
      } catch (_error) {
        // Continue with text and accessible-name fallbacks below.
      }
    }
    const nodes = Array.from(document.querySelectorAll('button,[role="tab"],[role="button"],a,div,span'))
      .filter(isVisible);
    const exact = nodes.filter((node) => {
      const text = (node.innerText || node.textContent || "").replace(/\s+/g, "").trim();
      return /^评论(?:[（(]?\d+[）)]?)?$/.test(text);
    });
    const minimal = exact.filter((node) => !Array.from(node.children).some((child) => exact.includes(child)));
    let target = minimal[0] || nodes.find((node) => {
      const label = [node.getAttribute("aria-label"), node.getAttribute("title")]
        .filter(Boolean).join(" ").trim();
      return label.length <= 30 && /评论/.test(label);
    });
    if (!target) return false;
    target = target.closest('button,[role="tab"],[role="button"],a') || target;
    try {
      target.click();
      return true;
    } catch (_error) {
      return false;
    }
  }

  async function waitForCommentSurface(token, waitSeconds = 30) {
    const deadline = Date.now() + waitSeconds * 1000;
    let attempt = 0;
    while (captureActive && token === runToken && Date.now() < deadline) {
      if (activeCommentRun && !commentRunOnCurrentPage(activeCommentRun)) return commentSurfaceState();
      const state = commentSurfaceState();
      if (!state.loginGate && (state.itemCount > 0 || state.listCount > 0)) return state;
      if (attempt % 3 === 0) openCommentPanel();
      attempt += 1;
      await sleep(1000);
    }
    return commentSurfaceState();
  }

  function commentBodyText(node, item) {
    if (!node || node.closest('[data-e2e="comment-item"]') !== item) return "";
    const read = (child) => {
      if (child.nodeType === 3) return child.textContent || "";
      if (child.nodeType !== 1 || child.closest('[data-e2e="comment-item"]') !== item) return "";
      if (/^(?:SCRIPT|STYLE|SVG|BUTTON|VIDEO|AUDIO)$/.test(child.tagName)) return "";
      if (child.getAttribute("aria-hidden") === "true") return "";
      if (child.tagName === "IMG") return child.getAttribute("alt") || "";
      if (child.tagName === "BR") return "\n";
      return Array.from(child.childNodes).map(read).join("");
    };
    return read(node).replace(/[\t ]+\n/g, "\n").trim();
  }

  function commentContentNode(item) {
    for (const selector of ['[data-e2e="comment-content"]', '[data-e2e="comment-text"]', '.FduGc_lz']) {
      const node = item.querySelector(selector);
      if (commentBodyText(node, item)) return node;
    }
    // The modern comment card exposes a stable author/info row followed by its
    // body row. Do not couple text extraction to rotating CSS class names, or
    // fall back to the whole card (which would mix author, time and actions).
    const info = item.querySelector('.comment-item-info-wrap');
    const body = info?.nextElementSibling;
    if (info?.closest('[data-e2e="comment-item"]') !== item || !body
      || body.closest('[data-e2e="comment-item"]') !== item
      || body.matches('.comment-item-stats-container')
      || body.querySelector('.comment-item-stats-container,[data-e2e="video-comment-more"]')) return null;
    return body;
  }

  function extractVisibleDomComments(scope = currentCommentScope()) {
    if (!scope) return [];
    return scope.items
      .slice(0, 5000)
      .map((item) => {
        const ownNodes = (selector) => Array.from(item.querySelectorAll(selector))
          .filter((node) => node.closest('[data-e2e="comment-item"]') === item);
        const userLinks = ownNodes('a[href*="/user/"]');
        const userLink = userLinks.find((node) => (node.innerText || node.textContent || "").trim())
          || userLinks[0]
          || null;
        const nickname = (userLink?.innerText || userLink?.getAttribute("title")
          || userLink?.querySelector("img")?.getAttribute("alt") || "")
          .replace(/\s*作者\s*$/u, "")
          .trim();
        const contentNode = commentContentNode(item);
        let text = commentBodyText(contentNode, item);
        text = text.replace(/\n?作者赞过\s*$/u, "").trim();
        if (/^(?:\.{3}|…+)$/.test(text)) text = "";
        const replyText = ownNodes('button,[role="button"],span,div')
          .map((node) => (node.innerText || "").trim())
          .find((value) => /(?:展开|查看|更多|继续)?\s*\d+\s*条?回复/.test(value) && value.length < 30) || "";
        const replyMatch = replyText.match(/(\d+)\s*条?回复/);
        const likeNode = ownNodes('[data-e2e*="like" i], [aria-label*="赞"], [aria-label*="like" i],.comment-item-stats-container p')[0];
        const likeText = (likeNode?.innerText || likeNode?.textContent || "").trim();
        const timeNode = ownNodes('.VAQA49VP,[data-e2e*="time" i]')[0] || contentNode?.nextElementSibling;
        const timeRegionText = timeNode?.closest('[data-e2e="comment-item"]') === item
          && !timeNode.querySelector('.comment-item-stats-container') ? (timeNode.innerText || "").trim() : "";
        const timeRegionParts = timeRegionText.split(/[·•]/).map((value) => value.trim()).filter(Boolean);
        return {
          commentId: item.getAttribute("data-comment-id") || item.getAttribute("data-id") || "",
          nickname,
          userUrl: userLink?.href || userLink?.getAttribute("href") || "",
          text,
          timeText: timeRegionParts[0] || timeRegionText,
          ipLabel: timeRegionParts.slice(1).join("·"),
          replyCount: replyMatch ? Number(replyMatch[1]) : 0,
          likeCount: /^\d+$/.test(likeText) ? Number(likeText) : 0
        };
      })
      .filter((item) => item.text);
  }

  function domCommentLocalKey(comment) {
    return [comment.userUrl || comment.nickname, comment.timeText, comment.text]
      .map((value) => String(value || "").normalize("NFKC").replace(/\s+/g, " ").trim())
      .join("|");
  }

  function queueNewDomComments(run = activeCommentRun) {
    if (!commentRunOnCurrentPage(run)) return 0;
    for (const comment of extractVisibleDomComments()) {
      const key = domCommentLocalKey(comment);
      if (!key || domCaptureKnownKeys.has(key)) continue;
      domCaptureKnownKeys.add(key);
      domCapturePending.push(comment);
    }
    return domCapturePending.length;
  }

  function findPrimaryCommentScrollTarget(scope = currentCommentScope()) {
    // The comment list and its own ancestors are the only eligible surfaces.
    // A cached marker or unrelated page scroller must not redirect a new run.
    for (let node = scope?.list; node && node !== document.body && node !== document.documentElement; node = node.parentElement) {
      if (isVisible(node) && /(auto|scroll)/.test(getComputedStyle(node).overflowY)
        && node.scrollHeight - node.clientHeight > 2) return node;
    }
    return null;
  }

  function setScrollTop(target, top) {
    if (!target) return 0;
    const nextTop = Math.max(0, Number(top) || 0);
    if (typeof target.scrollTo === "function") {
      target.scrollTo({ top: nextTop, left: target.scrollLeft || 0, behavior: "instant" });
    } else {
      target.scrollTop = nextTop;
    }
    target.dispatchEvent(new window.Event("scroll", { bubbles: true }));
    return target.scrollTop;
  }

  function scrollPrimaryCommentSurface(scope = currentCommentScope()) {
    const target = findPrimaryCommentScrollTarget(scope);
    if (target) {
      target.setAttribute("data-brandbai-comment-scroll", "1");
      const before = target.scrollTop;
      const maxTop = Math.max(0, target.scrollHeight - target.clientHeight);
      const step = Math.max(520, target.clientHeight * 0.78);
      const after = setScrollTop(target, Math.min(maxTop, before + step));
      return {
        moved: Math.abs(after - before) > 2,
        atEnd: after >= maxTop - 2,
        itemCount: scope?.items.length || 0,
        before,
        after,
        maxTop
      };
    }
    return {
      moved: false,
      atEnd: Boolean(scope),
      itemCount: scope?.items.length || 0,
      before: 0,
      after: 0,
      maxTop: 0
    };
  }

  async function sendDomFallback({ flushAll = false, run = activeCommentRun } = {}) {
    if (!commentRunOnCurrentPage(run)) return null;
    queueNewDomComments(run);
    if (domCaptureInFlight) await domCaptureInFlight;
    if (!commentRunOnCurrentPage(run)) return null;
    let lastResponse = null;
    while (domCapturePending.length && currentCommentRun(run) && (captureActive || flushAll)) {
      const batch = domCapturePending.slice(0, 180);
      const request = chrome.runtime.sendMessage({ type: "CAPTURE_DOM", ...commentRunIdentity(run), comments: batch })
        .catch((error) => ({ ok: false, error: error?.message || String(error) }));
      domCaptureInFlight = request;
      try {
        lastResponse = await request;
      } finally {
        if (domCaptureInFlight === request) domCaptureInFlight = null;
      }
      if (!commentRunOnCurrentPage(run)) return null;
      if (!lastResponse?.ok || lastResponse?.ignored) {
        if (lastResponse?.error) throw new Error(lastResponse.error);
        break;
      }
      if (lastResponse.task && (lastResponse.task.id !== run.taskId || String(lastResponse.task.awemeId) !== run.awemeId)) return null;
      domCapturePending.splice(0, batch.length);
      if (lastResponse.task?.id === run.taskId && String(lastResponse.task.awemeId) === run.awemeId) {
        inlineTask = lastResponse.task;
        updateInlineButton();
        renderDrawerTask();
      }
      if (!flushAll) break;
    }
    return lastResponse;
  }

  function panelDeclaredCommentCount(commentScope = currentCommentScope()) {
    const scope = commentScope?.container;
    if (!scope) return null;
    const candidates = Array.from(scope.querySelectorAll('div,span,h1,h2,h3'))
      .map((node) => (node.innerText || node.textContent || "").replace(/\s+/g, "").trim())
      .filter((value) => value && value.length < 30);
    for (const value of candidates) {
      const match = value.match(/(?:全部)?评论[（(]?(\d+)[）)]?/);
      if (match) return Number(match[1]);
    }
    return null;
  }

  async function saveCommentMetrics(detail = {}, run = activeCommentRun) {
    if (!commentRunOnCurrentPage(run)) return null;
    const scope = currentCommentScope();
    const response = await chrome.runtime.sendMessage({
      type: "UPDATE_COMMENT_TASK_METRICS",
      ...commentRunIdentity(run),
      metrics: {
        panelCommentCount: panelDeclaredCommentCount(scope),
        loadedFirstLevelCount: scope?.items.length || 0,
        unexpandedReplyCount: 0,
        surfaceAvailable: Boolean(scope),
        pageState: scope ? "available" : "unavailable",
        scrollRounds: detail.actions || 0,
        idleRounds: detail.idleRounds || 0,
        reachedVisibleEnd: Boolean(detail.reachedVisibleEnd)
      }
    }).catch(() => null);
    if (!currentCommentRun(run)) return null;
    if (response?.task?.id === run.taskId && String(response.task.awemeId) === run.awemeId) inlineTask = response.task;
    return response?.task || inlineTask;
  }

  function reportProgress(status, detail = {}, run = activeCommentRun) {
    if (!currentCommentRun(run)) return;
    chrome.runtime.sendMessage({
      type: "COLLECTOR_PROGRESS",
      ...commentRunIdentity(run),
      progress: { status, ...detail, at: new Date().toISOString() }
    }).catch(() => {});
  }

  function resetCommentScroll() {
    const target = findPrimaryCommentScrollTarget();
    if (!target) return;
    target.setAttribute("data-brandbai-comment-scroll", "1");
    setScrollTop(target, 0);
  }

  function commerceInlineLeaseKey(lease) {
    const fields = ["documentToken", "contextKey", "generation", "sourceWorkId", "sourceSurfaceInstance", "productPanelInstanceId", "reviewSurfaceInstanceId", "filterKey"];
    return fields.every((key) => typeof lease?.[key] === "string" && lease[key])
      ? JSON.stringify(fields.map((key) => lease[key])) : "";
  }

  function removeCommerceReviewInline() {
    document.getElementById("brandbai-commerce-review-root")?.remove();
    commerceInlineState = null;
    commerceInlineTask = null;
    commerceInlineHydrationKey = "";
    commerceInlineError = "";
    commerceInlineRevision += 1;
    if (commerceInlinePending) clearTimeout(commerceInlinePending.timer);
    commerceInlinePending = null;
  }

  function commerceReviewInlinePresentation(surface, task, pending = false, error = "") {
    const sameTask = Boolean(task && commerceInlineLeaseKey(task.lease)
      && commerceInlineLeaseKey(task.lease) === commerceInlineLeaseKey(surface?.lease));
    const current = sameTask ? task : null;
    const observedCount = Number(current?.reviewCount);
    const count = Number.isFinite(observedCount) && observedCount >= 0 ? Math.floor(observedCount) : 0;
    const suffix = count ? ` · ${count}条` : "";
    const running = current?.status === "running";
    const pausing = current?.status === "pausing";
    const complete = current?.status === "finished" && current.completeness === "complete_visible_panel_exhausted"
      && (count > 0 || current.emptyConfirmed === true);
    const resumable = ["paused", "interrupted", "failed"].includes(current?.status);
    const action = running ? "pause" : complete ? "export" : resumable ? "resume" : "start";
    const progress = current?.progress || {};
    const phaseLabels = { preparing: "正在准备", reading: "正在读取评价", saving: "正在保存评价", scrolling: "正在向下加载", waiting: "等待页面加载" };
    // Collection status is authoritative. A persisted waiting/saving phase
    // must never keep moving after its task has paused, failed or completed.
    const phase = running && Object.hasOwn(phaseLabels, progress.phase) ? progress.phase : "";
    const activity = pending ? "等待侧栏确认" : error ? "评价操作未完成" : pausing ? "正在暂停并保存"
      : current?.status === "paused" ? "已暂停" : complete ? "评价已保存，可导出"
        : current?.status === "interrupted" ? "读取已中断" : current?.status === "failed" ? "读取未完成"
          : running ? phaseLabels[phase] || "正在自动滚动读取" : current ? "读取已结束" : "";
    const metric = (value) => typeof value === "number" && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
    const savedThisRun = metric(progress.savedThisRun), added = metric(progress.lastAddedCount);
    const scrollActions = metric(progress.scrollActions), elapsedMs = metric(progress.elapsedMs);
    const progressDetails = [`已保存 ${count} 条`,
      savedThisRun !== null && savedThisRun <= count ? `本轮新增 ${savedThisRun} 条` : "",
      added !== null && added <= count ? `最近新增 ${added} 条` : "",
      scrollActions !== null ? `已滚动 ${scrollActions} 次` : "",
      elapsedMs !== null ? `已用 ${Math.floor(elapsedMs / 1000)} 秒` : ""
    ].filter(Boolean).join(" · ");
    return {
      action, count,
      phase, animated: Boolean(running && !pending && !error),
      progressText: activity ? `${activity} · 已保存 ${count} 条` : "",
      progressDetails,
      label: pending ? "正在打开评价操作…" : pausing ? `正在保存评价${suffix}`
        : running ? `暂停评价${suffix}` : complete ? `导出评价${suffix}`
          : resumable ? `继续评价${suffix}` : "下载评价",
      state: error ? "error" : running || pausing ? "running" : complete ? "finished" : "idle",
      disabled: Boolean(pending || pausing || (!surface?.ready && !running) || (complete && !count)),
      canExport: Boolean(count && !running && !pausing && !complete && !pending),
      title: error || (complete ? count ? "当前筛选下页面已加载的评价已保存，点击导出" : "页面明确显示暂无评价"
        : running ? "暂停自动加载并保存当前商品评价进度"
          : surface?.reason || "自动加载当前商品、当前筛选的评价；可在此处或侧栏暂停和继续")
    };
  }

  function renderCommerceReviewInline() {
    const root = document.getElementById("brandbai-commerce-review-root");
    if (!root || !commerceInlineState) return;
    const display = commerceReviewInlinePresentation(commerceInlineState.surface, commerceInlineTask, Boolean(commerceInlinePending), commerceInlineError);
    const button = root.querySelector(".brandbai-commerce-review-primary");
    const label = button.querySelector(".brandbai-inline-label");
    if (label.textContent !== display.label) label.textContent = display.label;
    button.disabled = display.disabled;
    button.dataset.state = display.state;
    button.dataset.action = display.action;
    button.title = display.title;
    button.setAttribute("aria-label", display.label);
    root.dataset.activity = display.animated ? "running" : "stopped";
    root.dataset.phase = display.phase;
    root.dataset.state = display.state;
    const progress = root.querySelector(".brandbai-commerce-review-progress");
    progress.hidden = !display.progressText;
    progress.title = display.progressDetails;
    const progressText = progress.querySelector(".brandbai-commerce-review-progress-text");
    if (progressText.textContent !== display.progressText) progressText.textContent = display.progressText;
    const exportButton = root.querySelector(".brandbai-commerce-review-export");
    exportButton.hidden = !display.canExport;
    exportButton.disabled = !display.canExport;
    const feedback = root.querySelector(".brandbai-commerce-review-feedback");
    feedback.hidden = !commerceInlineError;
    if (feedback.textContent !== commerceInlineError) feedback.textContent = commerceInlineError;
  }

  async function commerceReviewInlineClicked(event, requestedAction = "") {
    if (!event.isTrusted) return;
    event.preventDefault();
    event.stopPropagation();
    if (commerceInlinePending) return;
    const state = commerceInlineState;
    const root = document.getElementById("brandbai-commerce-review-root");
    if (!state?.anchor?.isConnected || !root?.isConnected || !isRendered(root)
      || state.anchor.closest('[hidden],[inert],[aria-hidden="true"]')) return;
    const display = commerceReviewInlinePresentation(state.surface, commerceInlineTask);
    if (requestedAction === "export" ? !display.canExport : display.disabled) return;
    const lease = state.surface?.lease;
    if (!commerceInlineLeaseKey(lease)) return;
    const intentId = crypto.randomUUID();
    const pending = { intentId, timer: 0 };
    commerceInlinePending = pending;
    commerceInlineError = "";
    const panelIdentity = Object.fromEntries(["documentToken", "contextKey", "generation", "productPanelInstanceId"].map((field) => [field, lease[field]]));
    // The rendered lease is an intent, not collection authority. Send before
    // any await so open() receives this real click. The sidepanel must claim
    // once, check consent and reacquire the full live lease before acting.
    let opening;
    try {
      opening = chrome.runtime.sendMessage({
        type: "OPEN_DOUYIN_COMMERCE_REVIEW_INTENT", expectedBuild: CONTENT_SCRIPT_BUILD,
        intentId, action: requestedAction || display.action, panelIdentity, lease: { ...lease },
        taskId: commerceInlineTask?.id || "", runId: commerceInlineTask?.runId || ""
      });
    } catch (error) {
      commerceInlinePending = null;
      commerceInlineError = /context invalidated/i.test(error?.message || "")
        ? "插件已更新，请刷新页面后重试" : error?.message || "插件连接已失效，请刷新页面后重试";
      renderCommerceReviewInline();
      return;
    }
    pending.timer = setTimeout(() => {
      if (commerceInlinePending !== pending) return;
      commerceInlinePending = null;
      commerceInlineError = "侧栏操作未确认，请在侧栏重试";
      renderCommerceReviewInline();
    }, 35_000);
    renderCommerceReviewInline();
    try {
      const response = await opening;
      if (!response?.ok) throw new Error(response?.error || "无法打开评价侧栏，请重试");
    } catch (error) {
      if (commerceInlinePending !== pending) return;
      clearTimeout(pending.timer);
      commerceInlinePending = null;
      commerceInlineError = error?.message || String(error);
      renderCommerceReviewInline();
    }
  }

  async function ensureCommerceReviewInline() {
    if (commerceInlineRead) return commerceInlineRead;
    const refresh = (async () => {
      const consent = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
      if (!RuntimePolicy.isCurrentConsent(consent)) { removeCommerceReviewInline(); return; }
      const state = getCommerceReviewCollector().getInlineReviewAnchor();
      const key = commerceInlineLeaseKey(state?.surface?.lease);
      if (!state?.anchor?.isConnected || !key || state.surface.mode !== "product") { removeCommerceReviewInline(); return; }
      if (commerceInlineLeaseKey(commerceInlineState?.surface?.lease) !== key) removeCommerceReviewInline();
      commerceInlineState = state;
      let root = document.getElementById("brandbai-commerce-review-root");
      if (!root) {
        ensureInlineStyle();
        root = document.createElement("span");
        root.id = "brandbai-commerce-review-root";
        root.dataset.brandbaiUi = "1";
        const primary = document.createElement("button");
        primary.className = "brandbai-commerce-review-primary";
        primary.type = "button";
        const mark = document.createElement("img");
        mark.className = "brandbai-inline-mark";
        mark.src = chrome.runtime.getURL("assets/brandbai-logo.png"); mark.alt = "";
        const label = document.createElement("span"); label.className = "brandbai-inline-label";
        primary.appendChild(mark); primary.appendChild(label);
        primary.addEventListener("click", (event) => commerceReviewInlineClicked(event), true);
        const exportButton = document.createElement("button");
        exportButton.className = "brandbai-commerce-review-export";
        exportButton.type = "button"; exportButton.textContent = "导出已读取";
        exportButton.addEventListener("click", (event) => commerceReviewInlineClicked(event, "export"), true);
        const feedback = document.createElement("span");
        feedback.className = "brandbai-commerce-review-feedback";
        feedback.setAttribute("role", "status");
        const progress = document.createElement("span");
        progress.className = "brandbai-commerce-review-progress";
        progress.setAttribute("role", "status");
        progress.setAttribute("aria-live", "polite");
        progress.setAttribute("aria-atomic", "true");
        const dot = document.createElement("span");
        dot.className = "brandbai-commerce-review-progress-dot";
        dot.setAttribute("aria-hidden", "true");
        const progressText = document.createElement("span");
        progressText.className = "brandbai-commerce-review-progress-text";
        progress.appendChild(dot); progress.appendChild(progressText);
        root.appendChild(primary); root.appendChild(exportButton); root.appendChild(progress); root.appendChild(feedback);
      }
      if (root.parentElement !== state.anchor) state.anchor.appendChild(root);
      renderCommerceReviewInline();
      if (commerceInlineHydrationKey !== key) {
        commerceInlineHydrationKey = key;
        const revision = commerceInlineRevision;
        const result = await chrome.runtime.sendMessage({ type: "GET_DOUYIN_COMMERCE_REVIEWS", lease: state.surface.lease });
        if (revision !== commerceInlineRevision || key !== commerceInlineLeaseKey(commerceInlineState?.surface?.lease)) return;
        if (!result?.ok) { commerceInlineHydrationKey = ""; throw new Error(result?.error || "无法读取评价进度"); }
        commerceInlineTask = commerceInlineLeaseKey(result.task?.lease) === key ? result.task : null;
        renderCommerceReviewInline();
      }
    })();
    commerceInlineRead = refresh;
    try { await refresh; }
    catch (error) { commerceInlineError = error?.message || String(error); renderCommerceReviewInline(); }
    finally { if (commerceInlineRead === refresh) commerceInlineRead = null; }
  }

  function acceptCommerceReviewInlineTask(task) {
    const key = commerceInlineLeaseKey(commerceInlineState?.surface?.lease);
    if (!key || commerceInlineLeaseKey(task?.lease) !== key) return false;
    const sameTask = commerceInlineTask?.id === task.id;
    const revisionOrdered = sameTask && Number.isInteger(commerceInlineTask.updateRevision) && commerceInlineTask.updateRevision >= 0
      && Number.isInteger(task.updateRevision) && task.updateRevision >= 0;
    if (revisionOrdered && task.updateRevision <= commerceInlineTask.updateRevision) return false;
    if (commerceInlineTask?.id === task.id && commerceInlineTask?.runId === task.runId) {
      const before = commerceInlineTask.progress?.sequence, next = task.progress?.sequence;
      if (!revisionOrdered && Number.isFinite(before) && Number.isFinite(next) && next < before) return false;
      if (["paused", "finished", "interrupted", "failed"].includes(commerceInlineTask.status)
          && ["running", "pausing"].includes(task.status)) return false;
    }
    if (!revisionOrdered && commerceInlineTask && String(task.updatedAt || "") < String(commerceInlineTask.updatedAt || "")) return false;
    commerceInlineRevision += 1;
    commerceInlineTask = task;
    commerceInlineError = "";
    renderCommerceReviewInline();
    return true;
  }

  function completeCommerceReviewInlineIntent(message) {
    if (!commerceInlinePending || message.intentId !== commerceInlinePending.intentId) return false;
    clearTimeout(commerceInlinePending.timer);
    commerceInlinePending = null;
    commerceInlineError = message.ok ? "" : String(message.error || "评价操作未完成，请在侧栏重试");
    renderCommerceReviewInline();
    return true;
  }

  function inlineButtonLabel() {
    if (inlineError) return "评论下载中断";
    if (captureActive || (inlineTask && inlineTask.status === "running")) {
      return `暂停评论${inlineTask?.commentCount ? ` · ${inlineTask.commentCount}条` : ""}`;
    }
    if (commentTaskComplete(inlineTask)) return `评论已完成 · ${inlineTask.commentCount || 0}条`;
    if (inlineTask && inlineTask.commentCount > 0) return `继续或导出 · ${inlineTask.commentCount}条`;
    return "下载评论";
  }

  function commentTaskComplete(task) {
    return task?.status === "finished" && task.completeness === "complete_source_visible"
      && (Number(task.commentCount) > 0
        || ![task.pageCommentCount, task.panelCommentCount, task.loadedFirstLevelCount].some((count) => Number(count) > 0));
  }

  function updateInlineButton() {
    const button = document.getElementById("brandbai-comment-download-button");
    if (!button) return;
    const running = captureActive || (inlineTask && inlineTask.status === "running");
    button.dataset.state = inlineError ? "error" : running ? "running" : inlineTask?.commentCount > 0 ? "finished" : "idle";
    const label = button.querySelector(".brandbai-inline-label");
    const nextLabel = inlineButtonLabel();
    if (label && label.textContent !== nextLabel) label.textContent = nextLabel;
    button.title = inlineError || (commentTaskComplete(inlineTask)
      ? "当前页面可访问的一级评论已加载到底，点击查看或导出"
      : running
        ? "点击暂停评论下载，现有进度会保留"
        : inlineTask?.commentCount > 0
          ? "点击继续下载或导出当前评论"
          : "下载当前作品可访问的一级评论");
  }

  function ensureInlineStyle() {
    if (document.getElementById("brandbai-comment-download-style")) return;
    const style = document.createElement("style");
    style.id = "brandbai-comment-download-style";
    style.textContent = `
      #brandbai-comment-download-root{display:inline-flex!important;align-items:center!important;margin-left:8px!important;vertical-align:middle!important;}
      #brandbai-comment-download-button{all:initial;box-sizing:border-box!important;height:36px!important;padding:0 12px 0 7px!important;display:inline-flex!important;align-items:center!important;gap:7px!important;border:1px solid #1677ff!important;border-radius:10px!important;background:#1677ff!important;color:#fff!important;font:600 13px/1 "Microsoft YaHei","PingFang SC",sans-serif!important;white-space:nowrap!important;cursor:pointer!important;box-shadow:0 4px 12px rgba(22,119,255,.24)!important;transition:transform .16s ease,filter .16s ease!important;}
      #brandbai-comment-download-button:hover{filter:brightness(1.1)!important;transform:translateY(-1px)!important;}
      #brandbai-comment-download-button[data-state="running"]{border-color:#d79128!important;background:#c47b1f!important;}
      #brandbai-comment-download-button[data-state="finished"]{border-color:#1d9f77!important;background:#17815f!important;}
      #brandbai-comment-download-button[data-state="error"]{border-color:#c95561!important;background:#b33c4a!important;}
      #brandbai-comment-download-button .brandbai-inline-mark{width:23px!important;height:23px!important;display:block!important;flex:0 0 23px!important;border-radius:50%!important;object-fit:cover!important;box-shadow:0 0 0 1px rgba(255,255,255,.22)!important;}
      #brandbai-commerce-review-root{display:inline-flex!important;align-items:center!important;flex-wrap:wrap!important;gap:6px!important;margin-left:12px!important;margin-block:6px!important;max-width:100%!important;vertical-align:middle!important;}
      #brandbai-commerce-review-root button{all:initial;box-sizing:border-box!important;display:inline-flex!important;align-items:center!important;gap:6px!important;min-height:34px!important;padding:0 10px!important;border:1px solid #1677ff!important;border-radius:9px!important;background:#1677ff!important;color:#fff!important;font:600 12px/1.35 "Microsoft YaHei","PingFang SC",sans-serif!important;white-space:nowrap!important;cursor:pointer!important;}
      #brandbai-commerce-review-root .brandbai-inline-mark{width:22px!important;height:22px!important;border-radius:50%!important;object-fit:cover!important;}
      #brandbai-commerce-review-root button[data-state="running"]{background:#b7771d!important;border-color:#b7771d!important;}
      #brandbai-commerce-review-root button[data-state="finished"]{background:#17815f!important;border-color:#17815f!important;}
      #brandbai-commerce-review-root button[data-state="error"]{background:#b33c4a!important;border-color:#b33c4a!important;}
      #brandbai-commerce-review-root .brandbai-commerce-review-export{background:#fff!important;color:#1769c7!important;border-color:#bad8f7!important;}
      #brandbai-commerce-review-root button:disabled{opacity:.62!important;cursor:default!important;}
      #brandbai-commerce-review-root button:focus-visible{outline:3px solid #83baff!important;outline-offset:2px!important;}
      #brandbai-commerce-review-root [hidden]{display:none!important;}
      #brandbai-commerce-review-root .brandbai-commerce-review-feedback{font:500 12px/1.5 "Microsoft YaHei",sans-serif!important;color:#b33c4a!important;white-space:normal!important;max-width:300px!important;}
      #brandbai-commerce-review-root .brandbai-commerce-review-progress{display:flex!important;align-items:center!important;gap:6px!important;flex-basis:100%!important;min-width:0!important;color:#66758a!important;font:500 12px/1.5 "Microsoft YaHei",sans-serif!important;white-space:normal!important;}
      #brandbai-commerce-review-root .brandbai-commerce-review-progress-dot{display:block!important;flex:0 0 6px!important;width:6px!important;height:6px!important;border-radius:50%!important;background:#8390a2!important;animation:none!important;}
      #brandbai-commerce-review-root[data-state="finished"] .brandbai-commerce-review-progress-dot{background:#17815f!important;}
      #brandbai-commerce-review-root[data-state="error"] .brandbai-commerce-review-progress-dot{background:#b33c4a!important;}
      #brandbai-commerce-review-root[data-activity="running"] .brandbai-commerce-review-progress-dot{background:#1677ff!important;animation:brandbai-commerce-review-pulse 1.2s ease-in-out infinite!important;}
      @keyframes brandbai-commerce-review-pulse{0%,100%{opacity:.35}50%{opacity:1}}
      #brandbai-commerce-review-root .brandbai-commerce-review-progress[hidden]{display:none!important;}
      @media (prefers-reduced-motion:reduce){#brandbai-commerce-review-root[data-activity] .brandbai-commerce-review-progress-dot{animation:none!important;}}
      #brandbai-page-actions{all:initial;position:fixed!important;z-index:2147483646!important;display:flex!important;align-items:center!important;pointer-events:none!important;font-family:"Microsoft YaHei","PingFang SC",sans-serif!important;filter:drop-shadow(0 8px 18px rgba(0,0,0,.24))!important;will-change:left,top!important;}
      #brandbai-page-actions[data-kind="work"]{top:112px!important;right:24px!important;}
      #brandbai-page-actions[data-kind="batch"]{top:16px!important;left:400px!important;}
      #brandbai-page-action-button{all:initial;box-sizing:border-box!important;height:42px!important;padding:0 14px 0 7px!important;display:inline-flex!important;align-items:center!important;gap:8px!important;border:1px solid #1677ff!important;border-radius:13px!important;background:#1677ff!important;color:#fff!important;font:700 13px/1 "Microsoft YaHei","PingFang SC",sans-serif!important;white-space:nowrap!important;cursor:grab!important;touch-action:none!important;user-select:none!important;-webkit-user-select:none!important;pointer-events:auto!important;}
      #brandbai-page-action-button:hover{filter:brightness(1.15)!important;transform:translateY(-1px)!important;}
      #brandbai-page-actions[data-dragging="1"] #brandbai-page-action-button{cursor:grabbing!important;transform:none!important;filter:brightness(1.08)!important;}
      #brandbai-page-action-button:focus-visible,#brandbai-comment-download-button:focus-visible,#brandbai-page-drawer-close:focus-visible{outline:3px solid rgba(84,185,255,.5)!important;outline-offset:3px!important;}
      #brandbai-page-action-button img{width:28px!important;height:28px!important;display:block!important;border-radius:50%!important;object-fit:cover!important;}
      #brandbai-page-action-button .brandbai-action-note{font-size:10px!important;font-weight:500!important;color:#a9d8ef!important;margin-left:1px!important;}
      .brandbai-card-action{all:initial;box-sizing:border-box!important;position:absolute!important;z-index:2147483000!important;top:10px!important;left:8px!important;right:8px!important;max-width:calc(100% - 16px)!important;display:grid!important;grid-template-columns:minmax(0,1fr) auto!important;align-items:center!important;gap:6px!important;opacity:0!important;transform:translateY(-3px)!important;pointer-events:none!important;transition:opacity .16s ease,transform .16s ease!important;font-family:"Microsoft YaHei","PingFang SC",sans-serif!important;}
      [data-brandbai-card-host="1"]:hover>.brandbai-card-action,[data-brandbai-card-host="1"]:focus-within>.brandbai-card-action,.brandbai-card-action:hover,.brandbai-card-action:focus-within{opacity:1!important;transform:translateY(0)!important;}
      .brandbai-card-action button{all:initial;box-sizing:border-box!important;min-width:0!important;min-height:36px!important;padding:0 9px!important;display:inline-flex!important;align-items:center!important;justify-content:center!important;gap:6px!important;overflow:hidden!important;border:1px solid rgba(255,255,255,.45)!important;border-radius:999px!important;background:#1677ff!important;color:#fff!important;font:700 12px/1 "Microsoft YaHei","PingFang SC",sans-serif!important;white-space:nowrap!important;cursor:pointer!important;pointer-events:none!important;box-shadow:0 7px 18px rgba(0,0,0,.28)!important;}
      [data-brandbai-card-host="1"]:hover>.brandbai-card-action button,[data-brandbai-card-host="1"]:focus-within>.brandbai-card-action button,.brandbai-card-action:hover button,.brandbai-card-action:focus-within button{pointer-events:auto!important;}
      .brandbai-card-action button[data-kind="bundle"] span{min-width:0!important;overflow:hidden!important;text-overflow:ellipsis!important;}
      .brandbai-card-action button[data-kind="data"]{min-width:52px!important;background:#fff!important;color:#145da8!important;border-color:#bad8f7!important;}
      .brandbai-card-action button:hover{filter:brightness(1.08)!important;transform:translateY(-1px)!important;}
      .brandbai-card-action button:focus-visible{outline:3px solid rgba(84,185,255,.58)!important;outline-offset:2px!important;}
      .brandbai-card-action img{width:24px!important;height:24px!important;display:block!important;flex:0 0 24px!important;border-radius:50%!important;object-fit:cover!important;}
      .brandbai-card-action[data-busy="true"]{opacity:.72!important;pointer-events:none!important;}
      #brandbai-page-drawer-backdrop{all:initial;position:fixed!important;inset:0!important;z-index:2147483647!important;background:rgba(4,10,18,.48)!important;backdrop-filter:blur(1px)!important;display:none!important;visibility:hidden!important;pointer-events:none!important;}
      #brandbai-page-drawer-backdrop[data-open="1"]{display:block!important;visibility:visible!important;pointer-events:auto!important;}
      #brandbai-page-drawer{all:initial;box-sizing:border-box!important;position:absolute!important;top:0!important;right:0!important;width:min(450px,100vw)!important;height:100vh!important;background:#f5f7fa!important;box-shadow:-18px 0 48px rgba(0,0,0,.28)!important;display:block!important;}
      #brandbai-page-drawer iframe{all:initial;width:100%!important;height:100%!important;border:0!important;display:block!important;background:#f5f7fa!important;}
      #brandbai-page-drawer-close{all:initial;box-sizing:border-box!important;position:absolute!important;z-index:3!important;top:10px!important;right:10px!important;width:38px!important;height:38px!important;display:grid!important;place-items:center!important;border-radius:50%!important;color:#3a5062!important;background:rgba(231,238,244,.96)!important;font:700 20px/1 system-ui!important;cursor:pointer!important;box-shadow:0 3px 10px rgba(0,0,0,.12)!important;}
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  async function openSidePanel() {
    const response = await chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" });
    if (!response?.ok) throw new Error(response?.error || "无法打开扩展侧栏");
  }

  function closePageDrawer() {
    const backdrop = document.getElementById("brandbai-page-drawer-backdrop");
    if (!backdrop) return;
    backdrop.dataset.open = "0";
    backdrop.setAttribute("aria-hidden", "true");
    document.getElementById("brandbai-page-action-button")?.focus({ preventScroll: true });
  }

  function ensurePageDrawer() {
    ensureInlineStyle();
    if (document.getElementById("brandbai-page-drawer-backdrop")) return;
    const backdrop = document.createElement("div");
    backdrop.id = "brandbai-page-drawer-backdrop";
    backdrop.setAttribute("aria-hidden", "true");
    backdrop.innerHTML = '<aside id="brandbai-page-drawer" role="dialog" aria-modal="true" aria-label="电商采集大师 · BrandBAI"><button id="brandbai-page-drawer-close" type="button" aria-label="关闭电商采集大师">×</button><iframe title="电商采集大师 · BrandBAI"></iframe></aside>';
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop || event.target.closest("#brandbai-page-drawer-close")) closePageDrawer();
    }, true);
    backdrop.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closePageDrawer();
    }, true);
    document.documentElement.appendChild(backdrop);
    drawerHydration = hydratePageDrawer(backdrop.querySelector("iframe"));
  }

  function drawerEscape(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[char]);
  }

  async function hydratePageDrawer(iframe) {
    try {
      const [htmlResponse, cssResponse] = await Promise.all([
        fetch(chrome.runtime.getURL("sidepanel.html")),
        fetch(chrome.runtime.getURL("sidepanel.css"))
      ]);
      let html = await htmlResponse.text();
      const css = await cssResponse.text();
      const extensionRoot = chrome.runtime.getURL("");
      html = html
        .replace("<head>", `<head><base href="${extensionRoot}">`)
        .replace(/<link[^>]+sidepanel\.css[^>]*>/i, `<style>${css}</style>`)
        .replace(/<script[^>]+runtime-policy\.js[^>]*><\/script>/i, "")
        .replace(/<script[^>]+sidepanel\.js[^>]*><\/script>/i, "")
        .replace("<body>", '<body class="embedded-drawer">');
      await new Promise((resolve) => {
        iframe.addEventListener("load", resolve, { once: true });
        iframe.srcdoc = html;
      });
      drawerDocument = iframe.contentDocument;
      if (!drawerDocument) throw new Error("页内面板加载失败");
      wireDrawerDocument();
      await refreshDrawerWorks();
    } catch (error) {
      iframe.srcdoc = `<p style="padding:28px;font:14px Microsoft YaHei;color:#9b2f3d">BrandBAI 面板加载失败：${drawerEscape(error?.message || String(error))}</p>`;
    }
  }

  function drawerUi(id) {
    return drawerDocument?.getElementById(id) || null;
  }

  function safeDrawerPreviewUrl(value) {
    const url = String(value || "").trim();
    return RuntimePolicy.isAllowedMediaUrl(url, "douyin")
      ? url
      : chrome.runtime.getURL("assets/brandbai-logo.png");
  }

  async function drawerCopyText(text) {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        return;
      }
    } catch {
      // The page drawer runs in an embedded document. Use a selection-based
      // local copy when the Clipboard API is unavailable in that context.
    }
    const textarea = drawerDocument.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0";
    drawerDocument.body.appendChild(textarea);
    textarea.select();
    const copied = drawerDocument.execCommand("copy");
    textarea.remove();
    if (!copied) throw new Error("复制失败，请手动选择并复制");
  }

  let drawerContactStatusTimer = null;
  function showDrawerContactStatus(message) {
    const status = drawerUi("contactStatus");
    if (!status) return;
    clearTimeout(drawerContactStatusTimer);
    status.textContent = message;
    status.hidden = false;
    drawerContactStatusTimer = setTimeout(() => {
      status.hidden = true;
      status.textContent = "";
    }, 2200);
  }

  function drawerStatus(text, kind = "info", options = {}) {
    if (kind === true) kind = "error";
    const node = drawerUi("downloadStatus");
    if (!node) return;
    node.hidden = !text;
    const textNode = drawerUi("downloadStatusText") || node;
    textNode.textContent = text || "";
    node.className = `status-message${kind && kind !== "info" ? ` ${kind}` : ""}`;
    const action = drawerUi("showDownloads");
    if (action) action.hidden = !text || !options.showDownloads;
  }

  function drawerFormatBytes(value) {
    const bytes = Number(value || 0);
    if (!bytes) return "";
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
  }

  function drawerErrorText(error) {
    const raw = error?.message || String(error || "未知错误");
    if (/网页或接口内容|content-type|类型未知/i.test(raw)) return "当前素材地址暂时不可用，已跳过并记录。";
    if (/failed to fetch|fetch failed|networkerror|网络请求失败/i.test(raw)) return "当前网络不稳定，请保持抖音页面打开后重试。";
    if (/timeout|timed out|stalled|长时间没有新数据/i.test(raw)) return "下载长时间没有进展，任务已安全停止，请重试。";
    if (/offscreen|断点已失效|打包进程/i.test(raw)) return "上次批量下载已结束，请重新创建 ZIP。";
    return raw;
  }

  function renderDrawerBatchJob(job) {
    setBatchPageScanningStatus(job);
    drawerBatchJob = job || null;
    const card = drawerUi("batchTaskCard");
    if (!card) return;
    card.hidden = !drawerBatchJob;
    if (!drawerBatchJob) {
      drawerBatchJobId = null;
      return;
    }
    drawerBatchJobId = drawerBatchJob.jobId;
    const status = drawerBatchJob.status || "running";
    const total = Number(drawerBatchJob.total || 0);
    const completed = Math.min(total, Number(drawerBatchJob.completed || 0));
    const unavailableCount = Number(drawerBatchJob.unavailableCount || 0);
    const audioUnavailableWithVideoCount = Math.min(
      unavailableCount,
      Number(drawerBatchJob.audioUnavailableWithVideoCount || 0)
    );
    const otherUnavailableCount = Math.max(0, unavailableCount - audioUnavailableWithVideoCount);
    const expectedCount = Number(drawerBatchJob.expectedCount || (total + unavailableCount));
    const processedCount = Number(drawerBatchJob.processedCount || (completed + unavailableCount));
    const currentBytes = Number(drawerBatchJob.currentBytes || 0);
    const currentTotalBytes = Number(drawerBatchJob.currentTotalBytes || 0);
    const currentFraction = currentTotalBytes > 0 ? Math.min(0.99, currentBytes / currentTotalBytes) : 0;
    const rawPercent = total ? ((completed + (status === "running" ? currentFraction : 0)) / total) * 100 : 0;
    const percent = ["saving", "finished", "completed_with_gaps", "partial_exported"].includes(status) ? 100 : Math.max(0, Math.min(100, Math.round(rawPercent)));
    const labels = {
      starting: ["正在启动", "正在准备批量下载 ZIP"],
      running: ["正在下载", "正在创建批量下载 ZIP"],
      pausing: ["正在暂停", "正在保存当前下载进度"],
      paused: ["已暂停", "批量下载已暂停"],
      exporting: ["正在整理", "正在生成当前成果 ZIP"],
      saving: ["正在保存", drawerBatchJob.partial ? "正在保存当前成果" : "正在保存完整 ZIP"],
      finished: ["已完成", "批量下载已完成"],
      completed_with_gaps: ["部分完成", "批量下载有资料缺口"],
      partial_exported: ["部分完成", "当前已下载内容已导出"],
      interrupted: ["已中断", "批量下载暂时中断"],
      failed: ["下载失败", "批量下载未完成"]
    };
    const [stateLabel, title] = labels[status] || ["处理中", "正在处理批量任务"];
    card.dataset.status = status;
    const setText = (id, value) => { const node = drawerUi(id); if (node) node.textContent = value; };
    setText("batchTaskState", stateLabel);
    setText("batchTaskTitle", title);
    setText("batchTaskPercent", `${percent}%`);
    setText("batchProcessedCount", `${Math.min(expectedCount, processedCount)}/${expectedCount}`);
    setText("batchSuccessCount", String(drawerBatchJob.successCount || 0));
    setText("batchUnavailableCount", String(unavailableCount));
    setText("batchFailureCount", String(drawerBatchJob.failureCount || 0));
    const progressBar = drawerUi("batchProgressBar");
    if (progressBar) progressBar.style.width = `${percent}%`;
    const progressTrack = drawerUi("batchProgressTrack");
    if (progressTrack) progressTrack.setAttribute("aria-valuenow", String(percent));
    card.setAttribute("aria-busy", String(["starting", "running", "pausing", "exporting", "saving"].includes(status)));
    const transfer = currentBytes
      ? ` · ${drawerFormatBytes(currentBytes)}${currentTotalBytes ? ` / ${drawerFormatBytes(currentTotalBytes)}` : ""}`
      : "";
    setText("batchTaskHint", drawerBatchJob.error
      ? drawerErrorText(drawerBatchJob.error)
      : (status === "paused"
        ? `已保留 ${drawerBatchJob.successCount || 0} 个文件，可继续下载、导出当前成果或清空本次任务。`
        : status === "partial_exported"
          ? `已导出阶段成果，尚有 ${drawerBatchJob.pendingCount || 0} 个文件未处理。`
          : status === "completed_with_gaps"
            ? [
              audioUnavailableWithVideoCount
                ? `${audioUnavailableWithVideoCount} 项成片音频无法提取（对应视频已保存，可直接播放检查声音）`
                : "",
              otherUnavailableCount ? `页面未提供 ${otherUnavailableCount} 项` : "",
              drawerBatchJob.failureCount ? `下载失败 ${drawerBatchJob.failureCount} 项` : ""
            ].filter(Boolean).join("，") + "；详情已写入压缩包说明。"
          : drawerBatchJob.currentName
            ? `当前：${drawerBatchJob.currentName}${transfer}`
            : "正在准备任务……"));
    const pause = drawerUi("batchPause");
    const resume = drawerUi("batchResume");
    const exportCurrent = drawerUi("batchExportCurrent");
    const clear = drawerUi("batchClear");
    if (pause) pause.hidden = status !== "running";
    if (resume) resume.hidden = status !== "paused";
    if (exportCurrent) {
      exportCurrent.hidden = status !== "paused";
      exportCurrent.disabled = status !== "paused" || !(Number(drawerBatchJob.successCount || 0) > 0);
    }
    if (clear) clear.hidden = status !== "paused";
    drawerUpdateButtons();
  }

  function drawerSelectedOptions() {
    return {
      video: Boolean(drawerUi("optionPrimary")?.checked),
      images: Boolean(drawerUi("optionPrimary")?.checked),
      cover: Boolean(drawerUi("optionCover")?.checked),
      audio: Boolean(drawerUi("optionAudio")?.checked),
      caption: Boolean(drawerUi("optionCaption")?.checked),
      targetShortEdge: drawerUi("batchQualityHd")?.checked ? 1080 : 720
    };
  }

  function renderDrawerBatchPlan() {
    const summary = drawerUi("batchPlanSummary");
    if (!summary) return;
    const options = drawerSelectedOptions();
    const selectedWorks = drawerWorks.filter((work) => drawerSelectedIds.has(work.awemeId));
    let fileCount = 0;
    let unavailable = 0;
    for (const work of selectedWorks) {
      if (options.video || options.images) {
        const primaryCount = work.type === "图文" ? work.imageCandidates?.length || 0 : work.videoVariants?.length ? 1 : 0;
        fileCount += primaryCount;
        if (!primaryCount) unavailable += 1;
      }
      if (options.cover) work.coverCandidates?.length ? fileCount += 1 : unavailable += 1;
      if (options.audio && work.type !== "图文") work.videoVariants?.length ? fileCount += 1 : unavailable += 1;
      if (options.caption) fileCount += 1;
    }
    const kindCount = [options.video || options.images, options.cover, options.audio, options.caption].filter(Boolean).length;
    const hasSelectedVideo = options.video && selectedWorks.some((work) => work.type !== "图文");
    const qualityText = hasSelectedVideo ? ` · ${options.targetShortEdge === 1080 ? "高清 1080p" : "标准 720p"} 优先` : "";
    const downloadButton = drawerUi("batchDownload");
    const exportButton = drawerUi("batchExport");
    if (downloadButton) downloadButton.textContent = selectedWorks.length ? `创建ZIP · ${selectedWorks.length} 条` : "创建ZIP";
    if (exportButton) exportButton.textContent = selectedWorks.length ? `导出作品数据 · ${selectedWorks.length} 条` : "导出作品数据";
    summary.className = `plan-summary${kindCount ? "" : " warning"}`;
    summary.textContent = !selectedWorks.length
      ? "请选择需要下载的作品。"
      : !kindCount
        ? "请至少选择一种素材类型。"
        : `将整理 ${selectedWorks.length} 条作品 · ZIP 内预计 ${fileCount} 个文件${qualityText}${unavailable ? ` · ${unavailable} 项暂未找到` : ""}`;
  }

  function drawerCurrentWork() {
    const id = pageSnapshot().awemeId;
    return drawerWorks.find((work) => work.awemeId === id) || null;
  }

  function drawerUpdateButtons() {
    if (!drawerDocument) return;
    const accepted = Boolean(drawerUi("consent")?.checked);
    const work = drawerCurrentWork();
    const selectedOptions = drawerSelectedOptions();
    const hasDownloadOption = [selectedOptions.video, selectedOptions.images, selectedOptions.cover, selectedOptions.audio, selectedOptions.caption].some(Boolean);
    const running = captureActive || inlineTask?.status === "running";
    const batchLocked = drawerBatchJob && ["starting", "collecting", "running", "pausing", "paused", "exporting", "saving"].includes(drawerBatchJob.status);
    const setDisabled = (id, value) => { const node = drawerUi(id); if (node) node.disabled = value; };
    setDisabled("singleBundle", !accepted || !work);
    setDisabled("singleMedia", !accepted || !work || (work.type === "视频" ? !work.videoVariants?.length : !work.imageCandidates?.length));
    setDisabled("singleCover", !accepted || !work?.coverCandidates?.length);
    setDisabled("singleAudio", !accepted || work?.type === "图文" || !work?.videoVariants?.length);
    setDisabled("singleCaption", !accepted || !work);
    setDisabled("singleData", !accepted || !work);
    setDisabled("batchDownload", !accepted || !drawerSelectedIds.size || !hasDownloadOption || batchLocked);
    setDisabled("batchExport", !accepted || !drawerSelectedIds.size || batchLocked);
    setDisabled("startButton", !accepted || !pageSnapshot().awemeId || running);
    setDisabled("stopButton", !running);
    setDisabled("exportButton", !inlineTask?.commentCount);
    setDisabled("clearButton", !inlineTask || running);
    for (const button of drawerBusyButtons) button.disabled = true;
    renderDrawerBatchPlan();
  }

  function renderDrawerTask() {
    if (!drawerDocument) return;
    const setText = (id, value) => { const node = drawerUi(id); if (node) node.textContent = value; };
    const count = inlineTask?.commentCount || 0;
    const status = inlineTask?.status === "stopped" ? "paused" : inlineTask?.status;
    const running = status === "running";
    const complete = inlineTask?.completeness === "complete_source_visible";
    const interrupted = status === "interrupted";
    const commentCard = drawerUi("commentSection");
    if (commentCard) {
      commentCard.dataset.status = complete ? "finished" : interrupted ? "interrupted" : status === "paused" ? "paused" : running ? "running" : "idle";
      commentCard.setAttribute("aria-busy", String(running));
    }
    setText("commentCount", `${count} 条`);
    setText("taskStatus", running ? "正在下载" : status === "paused" ? "已暂停" : interrupted ? "暂时中断" : complete ? "已完成" : "尚未开始");
    setText("completeness", DRAWER_COMPLETENESS_LABELS[inlineTask?.completeness] || inlineTask?.completeness || "—");
    setText("workId", inlineTask?.awemeId || pageSnapshot().awemeId || "—");
    setText("responseCount", String(inlineTask?.responseCount || 0));
    setText("domCount", String(inlineTask?.domFallbackCount || 0));
    const bar = drawerUi("progressBar");
    if (bar) bar.className = `progress-bar ${running ? "running" : complete ? "finished" : interrupted ? "interrupted" : status === "paused" ? "paused" : ""}`;
    const start = drawerUi("startButton");
    const stop = drawerUi("stopButton");
    const exportButton = drawerUi("exportButton");
    if (start) start.hidden = running;
    if (stop) stop.hidden = !running;
    if (!inlineTask) {
      setText("commentStateTitle", "下载当前作品评论");
      setText("commentStateHint", "获取当前页面可访问的一级评论。");
      setText("progressDetail", "开始后会自动保存进度。");
      if (start) start.textContent = "开始下载";
      if (exportButton) exportButton.textContent = "导出当前评论";
    } else if (running) {
      setText("commentStateTitle", "正在下载评论");
      setText("commentStateHint", `已获取 ${count} 条 · 进度已保存`);
      setText("progressDetail", "正在加载更多评论，请保持当前作品页面打开。");
    } else if (complete) {
      setText("commentStateTitle", "评论下载已完成");
      setText("commentStateHint", `已获取当前页面可访问的 ${count} 条评论`);
      setText("progressDetail", "当前页面的一级评论已经加载到底。");
      if (start) start.textContent = "重新下载";
      if (exportButton) exportButton.textContent = "导出评论明细";
    } else if (interrupted) {
      setText("commentStateTitle", "评论下载暂时中断");
      setText("commentStateHint", `已保存 ${count} 条，可继续尝试或先导出`);
      setText("progressDetail", "已保存内容不会丢失。");
      if (start) start.textContent = "继续下载";
      if (exportButton) exportButton.textContent = "导出当前评论";
    } else {
      setText("commentStateTitle", "评论下载已暂停");
      setText("commentStateHint", `已保存 ${count} 条，可继续下载或先导出`);
      setText("progressDetail", "暂停期间进度会保留。");
      if (start) start.textContent = "继续下载";
      if (exportButton) exportButton.textContent = "导出当前评论";
    }
    drawerUpdateButtons();
  }

  function renderDrawerWorks() {
    if (!drawerDocument) return;
    const snapshot = pageSnapshot();
    const single = drawerUi("singleSection");
    const batch = drawerUi("batchSection");
    const comments = drawerUi("commentSection");
    const isBatch = !snapshot.awemeId && ["creator", "search", "feed"].includes(snapshot.contextType);
    const current = drawerCurrentWork();
    if (single) single.hidden = !snapshot.awemeId;
    if (batch) batch.hidden = !isBatch;
    if (comments) comments.hidden = !snapshot.awemeId;
    const badge = drawerUi("pageBadge");
    if (badge) {
      badge.textContent = snapshot.awemeId ? "单条作品" : snapshot.contextType === "creator" ? "达人主页" : snapshot.contextType === "search" ? "搜索结果" : snapshot.contextType === "feed" ? "抖音首页" : "暂不支持";
      badge.className = `badge ${snapshot.awemeId || isBatch ? "ok" : "warn"}`;
    }
    const title = drawerUi("pageTitle");
    if (title) title.textContent = snapshot.awemeId
      ? current?.title || snapshot.title || `抖音作品 ${snapshot.awemeId}`
      : snapshot.keyword ? `搜索结果：${snapshot.keyword}` : snapshot.title || "当前抖音页面";
    const hint = drawerUi("pageHint");
    if (hint) hint.textContent = snapshot.awemeId
      ? [current?.author, current?.createTime?.slice(0, 10)].filter(Boolean).join(" · ")
        || "可以下载作品内容、作品数据和一级评论"
      : snapshot.contextType === "creator"
        ? `达人主页 · 当前找到 ${drawerWorks.length} 条作品`
        : snapshot.contextType === "feed"
          ? `抖音首页 · 当前找到 ${drawerWorks.length} 条作品`
          : `当前找到 ${drawerWorks.length} 条作品 · 仅处理当前页面已加载内容`;
    const found = drawerUi("foundCount");
    if (found) found.textContent = `当前找到 ${drawerWorks.length} 条作品`;
    const selected = drawerUi("selectedCount");
    if (selected) selected.textContent = `已选择 ${drawerSelectedIds.size} 条`;
    const rangeLabel = drawerUi("rangeModeLabel");
    if (rangeLabel) rangeLabel.textContent = snapshot.contextType === "creator"
      ? "置顶＋最近"
      : snapshot.contextType === "search" ? "当前结果前" : "当前列表前";
    const recentInput = drawerUi("recentN");
    if (recentInput) recentInput.setAttribute("aria-label", snapshot.contextType === "creator"
      ? "最近作品数量"
      : snapshot.contextType === "search" ? "搜索结果作品数量" : "当前列表作品数量");
    const pageIcon = drawerUi("pageIcon");
    const representativeWork = current || drawerWorks.find((work) => work.coverCandidates?.length) || null;
    const pagePreviewCandidates = snapshot.contextType === "creator"
      ? [snapshot.profileAvatarUrl]
      : representativeWork?.coverCandidates || [];
    if (pageIcon) {
      pageIcon.referrerPolicy = "no-referrer";
      pageIcon.src = safeDrawerPreviewUrl(pagePreviewCandidates[0]);
    }
    const assetBadge = drawerUi("singleAssetBadge");
    if (assetBadge) assetBadge.textContent = current
      ? `${current.type} · ${current.availability === "network" ? "素材已识别" : "页面信息"}`
      : "等待页面数据";
    const list = drawerUi("workList");
    if (list) {
      if (!drawerWorks.length) list.innerHTML = '<p class="empty-state">请在页面滚动加载作品，然后点击“刷新作品”。</p>';
      else {
        const drawerWorkModel = drawerDocument?.defaultView?.BrandbaiWorkModel;
        const displayedWorks = snapshot.contextType === "creator" || !drawerWorkModel?.selectCurrentRange
          ? drawerWorks
          : drawerWorkModel.selectCurrentRange(drawerWorks, drawerWorks.length);
        list.innerHTML = displayedWorks.map((work) => {
          const showPinned = snapshot.contextType === "creator" && work.isPinned;
          const authorLabel = work.author || "达人待补充";
          const timeLabel = work.createTime?.slice(0, 10) || work.publishTimeText || "时间待补充";
          return `<label class="work-row"><input type="checkbox" data-aweme-id="${drawerEscape(work.awemeId)}" ${drawerSelectedIds.has(work.awemeId) ? "checked" : ""}><img class="work-cover" src="${drawerEscape(safeDrawerPreviewUrl(work.coverCandidates?.[0]))}" alt="作品缩略图" loading="lazy" referrerpolicy="no-referrer"><span class="work-copy"><span class="work-title">${drawerEscape(work.title || `作品 ${work.awemeId}`)}</span><span class="work-meta">${drawerEscape(`${authorLabel} · ${timeLabel}`)}</span></span><span class="work-type${showPinned ? " pinned" : ""}">${showPinned ? "置顶" : drawerEscape(work.type)}</span></label>`;
        }).join("");
      }
      for (const checkbox of list.querySelectorAll("input[data-aweme-id]")) checkbox.addEventListener("change", (event) => {
        if (!event.isTrusted) return;
        drawerStatus("");
        if (checkbox.checked) drawerSelectedIds.add(checkbox.dataset.awemeId);
        else drawerSelectedIds.delete(checkbox.dataset.awemeId);
        renderDrawerWorks();
      });
      const fallbackCover = chrome.runtime.getURL("assets/brandbai-logo.png");
      for (const image of list.querySelectorAll("img.work-cover")) {
        image.addEventListener("error", () => { image.src = fallbackCover; }, { once: true });
      }
    }
    renderDrawerTask();
  }

  async function refreshDrawerWorks() {
    if (!drawerDocument) return;
    const snapshot = pageSnapshot();
    const response = await chrome.runtime.sendMessage({ type: "LIST_WORKS", awemeId: snapshot.awemeId || "" });
    if (!response?.ok) {
      drawerStatus(response?.error || "读取作品失败", true);
      return;
    }
    drawerWorks = response.works || [];
    const valid = new Set(drawerWorks.map((work) => work.awemeId));
    for (const id of Array.from(drawerSelectedIds)) if (!valid.has(id)) drawerSelectedIds.delete(id);
    const currentId = snapshot.awemeId;
    if (currentId && !snapshot.isOverlayWork && valid.has(currentId)) drawerSelectedIds.add(currentId);
    renderDrawerWorks();
    const batch = await chrome.runtime.sendMessage({ type: "GET_ACTIVE_BATCH_JOB" });
    renderDrawerBatchJob(batch?.ok ? batch.job : null);
  }

  async function drawerDownload(ids, options, mode = "single") {
    drawerStatus(`正在准备 ${ids.length} 条作品，请稍候……`);
    const response = await chrome.runtime.sendMessage({
      type: "DOWNLOAD_WORKS",
      awemeIds: ids,
      pageType: pageSnapshot().contextType,
      options,
      mode
    });
    if (!response?.ok) throw new Error(response?.error || "下载任务创建失败");
    if (response.packaging) {
      renderDrawerBatchJob(response);
      drawerStatus(`正在整理 ${response.works} 条作品并创建 ZIP，请保持浏览器打开。`);
      return;
    }
    const unavailable = response.unavailable?.length || 0;
    const failed = response.failures?.length || 0;
    drawerLastDownloadId = response.firstDownloadId || null;
    const folder = response.folder ? ` 文件保存在：下载文件夹\\${response.folder.replaceAll("/", "\\")}` : "";
    const kind = response.filesQueued === 0 ? "error" : failed || unavailable ? "warning" : "success";
    const lead = response.filesQueued === 0 ? "本次未能下载文件，请保持抖音页面打开后重试。" : `已开始下载 ${response.works} 条作品，共 ${response.filesQueued} 个文件。`;
    drawerStatus(`${lead}${folder}${unavailable ? ` ${unavailable} 项暂未找到。` : ""}${failed ? ` ${failed} 项下载失败。` : ""}`, kind, { showDownloads: Boolean(drawerLastDownloadId) });
  }

  async function drawerExport(ids) {
    drawerStatus("正在生成作品清单 Excel……");
    const response = await chrome.runtime.sendMessage({ type: "EXPORT_WORKS", awemeIds: ids });
    if (!response?.ok) throw new Error(response?.error || "数据导出失败");
    drawerLastDownloadId = response.downloadId || null;
    drawerStatus(`已生成 ${response.works} 条作品的 Excel。`, "success", { showDownloads: Boolean(drawerLastDownloadId) });
  }

  function wireDrawerDocument() {
    if (!drawerDocument) return;
    const taskCenter = drawerUi("taskCenter");
    for (const id of ["downloadStatus", "commentSection"]) {
      const node = drawerUi(id);
      if (taskCenter && node && node.parentElement !== taskCenter) taskCenter.appendChild(node);
    }
    const syncDrawerTaskCenter = () => {
      if (!taskCenter) return;
      const batch = drawerUi("batchTaskCard");
      const status = drawerUi("downloadStatus");
      const comments = drawerUi("commentSection");
      taskCenter.dataset.active = String(Boolean(
        (batch && !batch.hidden)
        || (status && !status.hidden)
        || (comments && !comments.hidden && comments.dataset.status !== "idle")
      ));
    };
    if (taskCenter) {
      new MutationObserver(syncDrawerTaskCenter).observe(taskCenter, {
        attributes: true,
        attributeFilter: ["hidden", "data-status"],
        childList: true,
        subtree: true
      });
      syncDrawerTaskCenter();
    }
    const bind = (id, action) => drawerUi(id)?.addEventListener("click", async (event) => {
      if (!event.isTrusted) return;
      const button = drawerUi(id);
      if (!button || drawerBusyButtons.has(button)) return;
      drawerBusyButtons.add(button);
      button.setAttribute("aria-busy", "true");
      button.disabled = true;
      try {
        await action(event);
      } catch (error) {
        drawerStatus(drawerErrorText(error), "error");
      } finally {
        drawerBusyButtons.delete(button);
        button.removeAttribute("aria-busy");
        // Restore one-shot utility actions after they finish. Controls whose
        // enabled state depends on consent or task state are recalculated next.
        button.disabled = false;
        drawerUpdateButtons();
      }
    });
    chrome.storage.local.get(RuntimePolicy.consentStorageKeys()).then((stored) => {
      const accepted = RuntimePolicy.isCurrentConsent(stored);
      const consent = drawerUi("consent");
      if (consent) consent.checked = accepted;
      const disclosure = drawerUi("disclosureCard");
      if (disclosure) disclosure.hidden = accepted;
      drawerUpdateButtons();
    });
    const embeddedConsent = drawerUi("consent");
    if (embeddedConsent) {
      embeddedConsent.disabled = true;
      embeddedConsent.closest("label")?.setAttribute("title", "请在 Chrome 扩展侧栏中完成确认");
    }
    bind("copyOfficialAccount", async () => {
      await drawerCopyText("布兰德老白BrandBai");
      showDrawerContactStatus("公众号名称已复制");
    });
    bind("copySupportEmail", async () => {
      await drawerCopyText("brandlaobai@163.com");
      showDrawerContactStatus("邮箱地址已复制");
    });
    bind("refreshPage", async () => {
      await discoverVisibleWorks({ reset: true, reason: "manual_refresh" });
      await sleep(500);
      await refreshDrawerWorks();
      drawerStatus(`已识别 ${drawerWorks.length} 条作品。`, "success");
    });
    bind("singleBundle", () => drawerDownload([pageSnapshot().awemeId], { video: true, images: true, cover: true, audio: true, caption: false }, "single_bundle"));
    bind("singleMedia", () => drawerDownload([pageSnapshot().awemeId], { video: true, images: true }));
    bind("singleCover", () => drawerDownload([pageSnapshot().awemeId], { video: false, images: false, cover: true }));
    bind("singleAudio", () => drawerDownload([pageSnapshot().awemeId], { video: false, images: false, audio: true }));
    bind("singleCaption", () => drawerDownload([pageSnapshot().awemeId], { video: false, images: false, caption: true }));
    bind("singleData", () => drawerExport([pageSnapshot().awemeId]));
    bind("selectAll", () => { drawerStatus(""); drawerWorks.forEach((work) => drawerSelectedIds.add(work.awemeId)); renderDrawerWorks(); });
    bind("clearSelection", () => { drawerStatus(""); drawerSelectedIds.clear(); renderDrawerWorks(); });
    bind("loadMoreWorks", async () => {
      drawerStatus("正在自动滚动页面并识别更多作品……");
      const result = await autoLoadMoreWorks(6);
      await refreshDrawerWorks();
      if (result.timedOut) {
        drawerStatus(`页面已完成滚动，后台识别未能及时结束；当前显示 ${drawerWorks.length} 条，可稍后重试。`, "warning");
      } else {
        drawerStatus(`本轮新增识别 ${result.added || 0} 条，当前共 ${drawerWorks.length} 条作品。`, result.added ? "success" : "warning");
      }
    });
    bind("selectPinnedRecent", async () => {
      const response = await chrome.runtime.sendMessage({
        type: "SELECT_PINNED_RECENT",
        pageType: pageSnapshot().contextType,
        recentN: Number(drawerUi("recentN")?.value) || 5
      });
      if (!response?.ok) throw new Error(response?.error || "选择失败");
      drawerSelectedIds.clear();
      response.works.forEach((work) => drawerSelectedIds.add(work.awemeId));
      drawerStatus("");
      renderDrawerWorks();
    });
    for (const id of ["optionPrimary", "optionCover", "optionAudio", "optionCaption", "batchQualityStandard", "batchQualityHd"]) {
      drawerUi(id)?.addEventListener("change", (event) => {
        if (!event.isTrusted) return;
        drawerStatus("");
        drawerUpdateButtons();
      });
    }
    drawerUi("recentN")?.addEventListener("change", (event) => {
      if (!event.isTrusted) return;
      event.target.value = String(Math.min(100, Math.max(1, Number(event.target.value) || 5)));
    });
    bind("batchDownload", () => drawerDownload(Array.from(drawerSelectedIds), drawerSelectedOptions(), "batch"));
    bind("batchExport", () => drawerExport(Array.from(drawerSelectedIds)));
    bind("batchPause", async () => {
      const response = await chrome.runtime.sendMessage({ type: "PAUSE_BATCH_JOB", jobId: drawerBatchJob?.jobId });
      if (!response?.ok) throw new Error(response?.error || "批量任务暂停失败");
      renderDrawerBatchJob(response.job);
    });
    bind("batchResume", async () => {
      const response = await chrome.runtime.sendMessage({ type: "RESUME_BATCH_JOB", jobId: drawerBatchJob?.jobId });
      if (!response?.ok) throw new Error(response?.error || "批量任务继续失败");
      renderDrawerBatchJob(response.job);
    });
    bind("batchExportCurrent", async () => {
      if (!window.confirm("导出当前成果后，本批任务会以“部分完成”结束，尚未处理的文件不会进入 ZIP。\n\n如果还需要剩余内容，请选择“继续下载”。确认导出当前成果吗？")) return;
      const response = await chrome.runtime.sendMessage({ type: "EXPORT_PARTIAL_BATCH_JOB", jobId: drawerBatchJob?.jobId });
      if (!response?.ok) throw new Error(response?.error || "当前成果导出失败");
      renderDrawerBatchJob(response.job);
    });
    bind("batchClear", async () => {
      if (!window.confirm("清空后，本次批量任务已下载但尚未导出的临时文件和进度都会删除，且无法恢复。\n\n确认清空本次任务吗？")) return;
      const response = await chrome.runtime.sendMessage({ type: "CLEAR_BATCH_JOB", jobId: drawerBatchJob?.jobId });
      if (!response?.ok) throw new Error(response?.error || "批量任务清空失败");
      renderDrawerBatchJob(null);
      drawerStatus("本次批量下载任务已清空。", "success");
    });
    bind("showDownloads", async () => {
      const response = await chrome.runtime.sendMessage({ type: "SHOW_DOWNLOAD", downloadId: drawerLastDownloadId });
      if (!response?.ok) throw new Error(response?.error || "无法打开下载文件夹");
    });
    bind("startButton", (event) => inlineButtonClicked(event, true));
    bind("stopButton", async () => {
      const task = inlineTask;
      await stopCommentCollection({ taskId: task?.id, awemeId: task?.awemeId });
      const response = await chrome.runtime.sendMessage({ type: "PAUSE_TASK", taskId: task?.id, awemeId: task?.awemeId, reason: "user_paused" });
      if (response?.task) inlineTask = response.task;
      renderDrawerTask();
    });
    bind("exportButton", async () => {
      const response = await chrome.runtime.sendMessage({ type: "EXPORT_TASK", taskId: inlineTask?.id });
      if (!response?.ok) throw new Error(response?.error || "评论导出失败");
      inlineTask = response.task;
      drawerLastDownloadId = response.downloadId || null;
      drawerStatus(`已生成 ${response.commentCount} 条一级评论 Excel。`, "success", { showDownloads: Boolean(drawerLastDownloadId) });
      renderDrawerTask();
    });
    bind("clearButton", async () => {
      if (!inlineTask || !window.confirm("删除后将无法继续本次评论下载，已导出的文件不会受到影响。\n\n确认删除本次记录吗？")) return;
      const task = inlineTask;
      const reset = resetCommentCollection({ taskId: task.id, awemeId: task.awemeId });
      if (!reset.ok) throw new Error(reset.error);
      const response = await chrome.runtime.sendMessage({ type: "CLEAR_TASK", taskId: task.id, awemeId: task.awemeId });
      if (!response?.ok) throw new Error(response?.error || "评论记录删除失败");
      renderDrawerTask();
    });
    renderDrawerWorks();
  }

  async function inlineButtonClicked(event, forceStart = false) {
    if (!event.isTrusted) return;
    event.preventDefault();
    event.stopPropagation();
    await openSidePanel();
    if (captureActive || (inlineTask && inlineTask.status === "running")) {
      inlineError = "";
      const task = inlineTask;
      await stopCommentCollection({ taskId: task?.id, awemeId: task?.awemeId });
      const response = await chrome.runtime.sendMessage({
        type: "PAUSE_TASK",
        taskId: task?.id,
        awemeId: task?.awemeId,
        reason: "user_paused"
      });
      if (response?.task) inlineTask = response.task;
      updateInlineButton();
      return;
    }
    if (!forceStart && inlineTask?.commentCount > 0) {
      return;
    }
    inlineError = "";
    if (!(await requireCurrentDisclosureConsent())) return;
    const snapshot = pageSnapshot();
    if (!snapshot.awemeId) return;
    const resumable = inlineTask
      && inlineTask.awemeId === snapshot.awemeId
      && ["paused", "stopped", "interrupted"].includes(inlineTask.status);
    const response = await chrome.runtime.sendMessage(resumable ? {
      type: "RESUME_TASK",
      taskId: inlineTask.id,
      sourceUrl: snapshot.url
    } : {
      type: "START_TASK",
      sourceUrl: snapshot.url,
      sourceTitle: snapshot.title,
      sourceAuthor: drawerCurrentWork()?.author || "",
      autoExport: false
    });
    if (!response?.ok) {
      window.alert(response?.error || "无法创建评论下载任务");
      return;
    }
    inlineTask = response.task;
    updateInlineButton();
    launchCommentCollection({ taskId: response.task.id, awemeId: response.task.awemeId });
  }

  function ensureInlineButton() {
    ensureInlineStyle();
    if (currentCommerceSurfaceMode() === "product") {
      document.getElementById("brandbai-comment-download-root")?.remove();
      return;
    }
    const list = currentCommentScope()?.list;
    if (!list || !isRendered(list)) return;
    const header = list.previousElementSibling;
    if (!header) return;
    let root = document.getElementById("brandbai-comment-download-root");
    if (!root) {
      root = document.createElement("span");
      root.id = "brandbai-comment-download-root";
      const logoUrl = chrome.runtime.getURL("assets/brandbai-logo.png");
      root.innerHTML = `<button id="brandbai-comment-download-button" type="button"><img class="brandbai-inline-mark" src="${logoUrl}" alt=""><span class="brandbai-inline-label">下载评论</span></button>`;
      root.querySelector("button").addEventListener("click", inlineButtonClicked, true);
    }
    let actionRow = Array.from(header.children).find((child) => {
      const text = (child.innerText || child.textContent || "").trim();
      return child !== root && /获取评论|下载评论/.test(text) && child.getBoundingClientRect().height >= 28;
    });
    if (!actionRow) {
      actionRow = document.createElement("div");
      actionRow.dataset.brandbaiActionRow = "1";
      header.appendChild(actionRow);
    }
    actionRow.style.setProperty("display", "flex", "important");
    actionRow.style.setProperty("align-items", "center", "important");
    actionRow.style.setProperty("gap", "6px", "important");
    if (root.parentElement !== actionRow) actionRow.appendChild(root);
    updateInlineButton();
  }

  function positionPageAction(root, isBatch) {
    if (pageActionPositionLoaded && pageActionPosition) {
      applySavedPageActionPosition(root);
      return;
    }
    if (!root || !isBatch) {
      root?.style.removeProperty("top");
      root?.style.removeProperty("left");
      return;
    }
    const searchBoxes = Array.from(document.querySelectorAll('input[placeholder*="搜索"],textarea[placeholder*="搜索"],[role="searchbox"]'))
      .filter((node) => !node.closest('[id^="brandbai-"]') && isVisible(node))
      .sort((left, right) => right.getBoundingClientRect().width - left.getBoundingClientRect().width);
    const searchBox = searchBoxes[0];
    if (!searchBox) {
      root.style.setProperty("top", "96px", "important");
      root.style.setProperty("left", "260px", "important");
      return;
    }
    const rect = searchBox.getBoundingClientRect();
    root.style.setProperty("top", `${Math.max(10, Math.round(rect.top + (rect.height - 42) / 2))}px`, "important");
    root.style.setProperty("left", `${Math.max(190, Math.round(rect.left - 140))}px`, "important");
  }

  function pageActionBounds(root) {
    const rect = root.getBoundingClientRect();
    const margin = 8;
    return {
      margin,
      width: rect.width || 132,
      height: rect.height || 42,
      maxLeft: Math.max(margin, window.innerWidth - (rect.width || 132) - margin),
      maxTop: Math.max(margin, window.innerHeight - (rect.height || 42) - margin)
    };
  }

  function setPageActionPixels(root, left, top) {
    const bounds = pageActionBounds(root);
    const safeLeft = Math.min(bounds.maxLeft, Math.max(bounds.margin, Number(left) || bounds.margin));
    const safeTop = Math.min(bounds.maxTop, Math.max(bounds.margin, Number(top) || bounds.margin));
    root.style.setProperty("left", `${Math.round(safeLeft)}px`, "important");
    root.style.setProperty("top", `${Math.round(safeTop)}px`, "important");
    root.style.setProperty("right", "auto", "important");
    root.style.setProperty("bottom", "auto", "important");
    return { left: safeLeft, top: safeTop, bounds };
  }

  function normalizedPageActionPosition(root) {
    const rect = root.getBoundingClientRect();
    const bounds = pageActionBounds(root);
    const rangeX = Math.max(1, bounds.maxLeft - bounds.margin);
    const rangeY = Math.max(1, bounds.maxTop - bounds.margin);
    return {
      x: Math.min(1, Math.max(0, (rect.left - bounds.margin) / rangeX)),
      y: Math.min(1, Math.max(0, (rect.top - bounds.margin) / rangeY))
    };
  }

  function applySavedPageActionPosition(root) {
    if (!root || !pageActionPosition) return;
    const bounds = pageActionBounds(root);
    const left = bounds.margin + Math.min(1, Math.max(0, Number(pageActionPosition.x) || 0)) * Math.max(0, bounds.maxLeft - bounds.margin);
    const top = bounds.margin + Math.min(1, Math.max(0, Number(pageActionPosition.y) || 0)) * Math.max(0, bounds.maxTop - bounds.margin);
    setPageActionPixels(root, left, top);
  }

  function loadPageActionPosition() {
    if (pageActionPositionLoaded || pageActionPositionLoading) return pageActionPositionLoading;
    pageActionPositionLoading = chrome.storage.local.get(PAGE_ACTION_POSITION_KEY)
      .then((stored) => {
        const saved = stored[PAGE_ACTION_POSITION_KEY];
        pageActionPosition = saved && Number.isFinite(Number(saved.x)) && Number.isFinite(Number(saved.y))
          ? { x: Number(saved.x), y: Number(saved.y) }
          : null;
        pageActionPositionLoaded = true;
        applySavedPageActionPosition(document.getElementById("brandbai-page-actions"));
      })
      .catch(() => { pageActionPositionLoaded = true; })
      .finally(() => { pageActionPositionLoading = null; });
    return pageActionPositionLoading;
  }

  function finishPageActionDrag(event) {
    if (!pageActionDrag || event.pointerId !== pageActionDrag.pointerId) return;
    const drag = pageActionDrag;
    pageActionDrag = null;
    drag.root.dataset.dragging = "0";
    try {
      if (drag.button.hasPointerCapture?.(event.pointerId)) {
        drag.button.releasePointerCapture?.(event.pointerId);
      }
    } catch (_error) {
      // The page may have rebuilt the button during navigation; position state is still valid.
    }
    if (!drag.moved) return;
    suppressPageActionClick = true;
    pageActionPosition = normalizedPageActionPosition(drag.root);
    pageActionPositionLoaded = true;
    chrome.storage.local.set({ [PAGE_ACTION_POSITION_KEY]: pageActionPosition }).catch(() => {});
    setTimeout(() => { suppressPageActionClick = false; }, 0);
    event.preventDefault();
    event.stopPropagation();
  }

  function bindPageActionDrag(root, button) {
    if (!root || !button || button.dataset.dragBound === "1") return;
    button.dataset.dragBound = "1";
    button.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      const rect = root.getBoundingClientRect();
      pageActionDrag = {
        root,
        button,
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        startLeft: rect.left,
        startTop: rect.top,
        moved: false
      };
      root.dataset.dragging = "1";
      button.setPointerCapture?.(event.pointerId);
    }, true);
    button.addEventListener("pointermove", (event) => {
      const drag = pageActionDrag;
      if (!drag || event.pointerId !== drag.pointerId) return;
      const deltaX = event.clientX - drag.startX;
      const deltaY = event.clientY - drag.startY;
      if (!drag.moved && Math.hypot(deltaX, deltaY) < 5) return;
      drag.moved = true;
      setPageActionPixels(root, drag.startLeft + deltaX, drag.startTop + deltaY);
      event.preventDefault();
      event.stopPropagation();
    }, true);
    button.addEventListener("pointerup", finishPageActionDrag, true);
    button.addEventListener("pointercancel", finishPageActionDrag, true);
  }

  function ensurePageActions() {
    ensureInlineStyle();
    const snapshot = pageSnapshot();
    const supported = snapshot.pageType === "work"
      || snapshot.contextType === "creator"
      || snapshot.contextType === "search"
      || snapshot.contextType === "feed";
    let root = document.getElementById("brandbai-page-actions");
    if (!supported) {
      root?.remove();
      return;
    }
    if (!root) {
      root = document.createElement("div");
      root.id = "brandbai-page-actions";
      const logoUrl = chrome.runtime.getURL("assets/brandbai-logo.png");
      root.innerHTML = `<button id="brandbai-page-action-button" type="button"><img src="${logoUrl}" alt=""><span class="brandbai-page-action-label"></span><span class="brandbai-action-note">免费</span></button>`;
      const actionButton = root.querySelector("button");
      bindPageActionDrag(root, actionButton);
      actionButton.addEventListener("click", async (event) => {
        if (!event.isTrusted) return;
        event.preventDefault();
        event.stopPropagation();
        if (suppressPageActionClick) return;
        await openSidePanel();
        if (currentCommerceSurfaceMode() !== "product") discoverVisibleWorks().catch(() => {});
      }, true);
      document.documentElement.appendChild(root);
    }
    loadPageActionPosition();
    const productMode = currentCommerceSurfaceMode() === "product";
    const isBatch = !productMode && !snapshot.awemeId && ["creator", "search", "feed"].includes(snapshot.contextType);
    root.dataset.kind = isBatch ? "batch" : "work";
    root.dataset.contextMode = productMode ? "product" : "work";
    const label = root.querySelector(".brandbai-page-action-label");
    const actionLabel = productMode ? "下载商品" : isBatch ? "批量下载" : "下载作品";
    if (label && label.textContent !== actionLabel) label.textContent = actionLabel;
    const actionButton = root.querySelector("#brandbai-page-action-button");
    actionButton?.setAttribute("aria-label", `打开电商采集大师：${actionLabel}`);
    if (actionButton) actionButton.title = `按住可拖动位置；点击${actionLabel}`;
    positionPageAction(root, isBatch);
    root.title = productMode ? "按住可拖动位置；点击打开当前商品资料与评价"
      : isBatch
      ? "按住可拖动位置；点击选择当前页面已经加载的作品"
      : "按住可拖动位置；点击下载当前作品内容";
  }

  function scheduleInlineButton() {
    if (batchPageScanningSuspended() || buttonRefreshTimer) return;
    const delay = Math.max(250, INLINE_BUTTON_MIN_INTERVAL_MS - (Date.now() - lastInlineButtonRefreshAt));
    buttonRefreshTimer = setTimeout(() => {
      buttonRefreshTimer = 0;
      lastInlineButtonRefreshAt = Date.now();
      ensureInlineButton();
      ensureCommerceReviewInline();
      ensurePageActions();
    }, delay);
  }

  function pageStateSignature(snapshot = pageSnapshot()) {
    return `${contextKeyForSnapshot(snapshot)}|${String(snapshot.navigationId || "")}|${snapshot.isOverlayWork ? "overlay" : "page"}|${String(snapshot.surfaceInstance || "")}`;
  }

  function schedulePageStateCheck(options = {}) {
    if (batchPageScanningSuspended() || pageStateCheckTimer) return;
    const delay = options.immediate === true
      ? 0
      : Math.max(300, PAGE_STATE_CHECK_MIN_INTERVAL_MS - (Date.now() - lastPageStateCheckAt));
    pageStateCheckTimer = setTimeout(() => {
      pageStateCheckTimer = 0;
      lastPageStateCheckAt = Date.now();
      visibleWorkOverlayCacheAt = 0;
      const snapshot = pageSnapshot();
      const signature = pageStateSignature(snapshot);
      if (!lastPageStateSignature) {
        lastPageStateSignature = signature;
        return;
      }
      if (signature === lastPageStateSignature) return;
      lastPageStateSignature = signature;
      lastObservedLocationHref = location.href;
      visibleWorkOverlayCache = null;
      visibleSearchSurfaceCache.at = 0;
      visibleSearchEntityCache.at = 0;
      visibleDiscoveryStats = null;
      lastContextKey = "";
      const token = activateWorkContext(snapshot);
      chrome.runtime.sendMessage({
        type: "DOUYIN_PAGE_CHANGED",
        page: snapshot,
        contextKey: token.contextKey,
        generation: token.generation
      }).catch(() => {});
      if (disclosureAccepted) {
        ensureFreshWorkScope("page_state_changed", false, token)
          .then(() => {
            if (workContextIsCurrent(token)) scheduleWorkDiscovery();
          })
          .catch(() => {});
      }
      if (drawerDocument) {
        discoverVisibleWorks({ reason: "page_state_changed" })
          .then(refreshDrawerWorks)
          .catch(() => renderDrawerWorks());
      }
    }, delay);
  }

  function checkForSpaRouteChange() {
    const href = location.href;
    const hrefChanged = href !== lastObservedLocationHref;
    // A search page commonly caches "no overlay" immediately before Douyin
    // appends modal_id. Invalidate that route-bound cache before taking the
    // first snapshot, otherwise the new single-work route is reported as the
    // old search surface and the background correctly clears the wrong scope.
    if (hrefChanged) {
      visibleWorkOverlayCache = null;
      visibleWorkOverlayCacheAt = 0;
      visibleWorkOverlayCacheKey = "";
    }
    const snapshot = pageSnapshot();
    const signature = pageStateSignature(snapshot);
    const pageIdentityChanged = signature !== lastPageStateSignature;
    if (!hrefChanged && !pageIdentityChanged) return false;
    lastObservedLocationHref = href;
    lastPageStateSignature = signature;
    visibleWorkOverlayCache = null;
    visibleWorkOverlayCacheAt = 0;
    visibleWorkOverlayCacheKey = "";
    visibleSearchSurfaceCache.at = 0;
    visibleSearchEntityCache.at = 0;
    visibleDiscoveryStats = null;
    lastContextKey = "";
    lastPageStateCheckAt = 0;
    clearTimeout(pageStateCheckTimer);
    pageStateCheckTimer = 0;
    const token = activateWorkContext(snapshot);
    chrome.runtime.sendMessage({ type: "DOUYIN_PAGE_CHANGED", page: snapshot, contextKey: token.contextKey, generation: token.generation }).catch(() => {});
    if (disclosureAccepted) ensureFreshWorkScope("route_changed", false, token).catch(() => {});
    scheduleInlineButton();
    scheduleWorkDiscovery();
    schedulePageStateCheck({ immediate: true });
    return true;
  }

  let lastSearchViewportWidth = Math.round(window.innerWidth || 0);
  window.addEventListener("resize", () => {
    scheduleInlineButton();
    const nextWidth = Math.round(window.innerWidth || 0);
    if (Math.abs(nextWidth - lastSearchViewportWidth) < 8) return;
    lastSearchViewportWidth = nextWidth;
    const snapshot = pageSnapshot();
    if (snapshot.contextType !== "search" || snapshot.isOverlayWork) return;
    // Opening or closing Chrome's side panel changes the masonry layout without
    // adding/removing cards, so MutationObserver cannot see the reorder.
    visibleSearchSurfaceCache.at = 0;
    visibleSearchEntityCache.at = 0;
    scheduleWorkDiscovery();
  }, { passive: true });

  function launchCommentCollection(request) {
    if (captureActive) throw new Error("当前页面已经有采集任务在运行");
    if (globalThis.BrandbaiDouyinCommerceReviewCollector
      && (commercePreparationPending || activeRecognitionTransaction?.active || currentCommerceSurfaceMode() === "product")) {
      throw new Error("当前正在查看或读取商品，请关闭商品面板后再下载作品评论");
    }
    const snapshot = pageSnapshot();
    if (!snapshot.awemeId) throw new Error("请先打开一条抖音视频或图文详情页");
    if (!request?.taskId || !request.awemeId || String(request.awemeId) !== String(snapshot.awemeId)) {
      throw new Error("评论任务未绑定当前作品，请重新识别后重试");
    }
    const run = { taskId: String(request.taskId), awemeId: String(request.awemeId), token: ++runToken };
    activeCommentRun = run;
    retiredCommentTaskIds.delete(run.taskId);
    captureActive = true;
    terminalSeen = false;
    domCapturePending = [];
    domCaptureKnownKeys = new Set();
    domCaptureInFlight = null;
    if (inlineTask?.id !== run.taskId) inlineTask = { id: run.taskId, awemeId: run.awemeId, status: "running", commentCount: 0 };
    run.completion = runCommentCollection(run).catch(async (error) => {
      if (!currentCommentRun(run)) return;
      inlineError = error?.message || String(error);
      reportProgress("error", { message: inlineError }, run);
      await finishCommentCollection(run, "collector_error");
    });
    // A rejected background finish must not become an unhandled promise.
    run.completion.catch(() => {});
    return { ok: true };
  }

  async function finishCommentCollection(run, reason) {
    if (!currentCommentRun(run)) return null;
    if (run.finishPromise) return run.finishPromise;
    run.finishPromise = (async () => {
      captureActive = false;
      const response = await chrome.runtime.sendMessage({ type: "FINISH_TASK", ...commentRunIdentity(run), reason });
      if (!currentCommentRun(run)) return null;
      if (response?.task?.id === run.taskId && String(response.task.awemeId) === run.awemeId) inlineTask = response.task;
      updateInlineButton();
      renderDrawerTask();
      reportProgress("finished", { reason, task: response?.task }, run);
      return response;
    })();
    return run.finishPromise;
  }

  async function runCommentCollection(run) {
    const activeVideo = Array.from(document.querySelectorAll("video")).find(isVisible);
    if (activeVideo && !activeVideo.paused) activeVideo.pause();
    reportProgress("opening_comment_surface", { awemeId: run.awemeId }, run);
    const surface = await waitForCommentSurface(run.token, 30);
    if (!captureActive || !currentCommentRun(run)) return;
    if (!commentRunOnCurrentPage(run)) return finishCommentCollection(run, "page_changed");
    if (surface.loginGate) {
      reportProgress("error", { message: "请先在当前页面完成抖音登录" }, run);
      return finishCommentCollection(run, "login_required");
    }
    if (!surface.itemCount && !surface.listCount) {
      reportProgress("error", { message: "没有检测到可见评论区" }, run);
      return finishCommentCollection(run, "comment_surface_unavailable");
    }

    reportProgress("collecting", { awemeId: run.awemeId }, run);
    resetCommentScroll();
    await sleep(350);
    let idleRounds = 0;
    let visibleEndRounds = 0;
    let previousItemCount = -1;
    let actions = 0;
    while (captureActive && currentCommentRun(run) && actions < 800) {
      if (!commentRunOnCurrentPage(run)) return finishCommentCollection(run, "page_changed");
      const captureResponse = await sendDomFallback({ flushAll: true, run });
      if (!captureActive || !currentCommentRun(run)) return;
      if (!commentRunOnCurrentPage(run)) return finishCommentCollection(run, "page_changed");
      if (terminalSeen) break;
      const scroll = scrollPrimaryCommentSurface(currentCommentScope());
      actions += 1;
      await sleep(900);
      if (!captureActive || !currentCommentRun(run)) return;
      if (!commentRunOnCurrentPage(run)) return finishCommentCollection(run, "page_changed");
      const currentItemCount = currentCommentScope()?.items.length || 0;
      if (!scroll.moved && currentItemCount <= previousItemCount) idleRounds += 1;
      else idleRounds = 0;
      if (scroll.atEnd && currentItemCount <= previousItemCount) visibleEndRounds += 1;
      else visibleEndRounds = 0;
      previousItemCount = currentItemCount;
      const reachedVisibleEnd = visibleEndRounds >= 8;
      await saveCommentMetrics({ actions, idleRounds, reachedVisibleEnd }, run);
      if (!captureActive || !currentCommentRun(run)) return;
      reportProgress("collecting", {
        actions,
        visibleItems: currentItemCount,
        savedComments: captureResponse?.task?.commentCount || inlineTask?.commentCount || 0,
        queuedComments: domCapturePending.length,
        idleRounds,
        scrollTop: scroll.after,
        scrollMax: scroll.maxTop,
        reachedVisibleEnd
      }, run);
      if (idleRounds >= 10 || reachedVisibleEnd) break;
    }
    await sendDomFallback({ flushAll: true, run });
    await saveCommentMetrics({ actions, idleRounds, reachedVisibleEnd: visibleEndRounds >= 8 }, run);
    await sleep(500);
    if (!captureActive || !currentCommentRun(run)) return;
    if (!commentRunOnCurrentPage(run)) return finishCommentCollection(run, "page_changed");
    const uncapturedVisibleComments = (currentCommentScope()?.items.length > 0 || panelDeclaredCommentCount() > 0)
      && !(inlineTask?.id === run.taskId && Number(inlineTask.commentCount) > 0);
    const reason = uncapturedVisibleComments ? "dom_capture_unavailable"
      : terminalSeen || visibleEndRounds >= 8 ? "source_exhausted" : actions >= 800 ? "action_budget" : "browser_idle";
    inlineError = "";
    return finishCommentCollection(run, reason);
  }

  async function captureCommentNetworkPayload(data) {
    const run = activeCommentRun;
    if (!captureActive || !commentRunOnCurrentPage(run)) return;
    const parsed = RuntimePolicy.parseHttpsUrl(data.url);
    const requestedWorkId = parsed?.searchParams.get("aweme_id");
    if ((requestedWorkId && requestedWorkId !== run.awemeId)
      || (data.requestContext?.workId && String(data.requestContext.workId) !== run.awemeId)) return;
    const response = await chrome.runtime.sendMessage({
      type: "CAPTURE_PAYLOAD",
      ...commentRunIdentity(run),
      url: data.url.slice(0, 4096),
      payload: data.payload
    });
    if (!captureActive || !commentRunOnCurrentPage(run) || response?.ignored) return;
    if (response?.task?.id !== run.taskId || String(response.task.awemeId) !== run.awemeId) return;
    if (response.task.terminalKnown && response.task.hasMore === false) terminalSeen = true;
    inlineTask = response.task;
    updateInlineButton();
  }

  window.addEventListener("message", async (event) => {
    if (event.source !== window || event.origin !== location.origin) return;
    const data = event.data;
    if (data?.type === MAIN_WORK_DISCOVERY_COMPLETE) {
      pendingMainWorkDiscoveries.get(String(data.requestId || ""))?.(data);
      return;
    }
    if (data?.type === VISIBLE_WORK_DISCOVERY_COMPLETE) {
      const completionContextKey = String(data.contextKey || "");
      const currentContextKey = contextKeyForSnapshot(pageSnapshot());
      if (completionContextKey && completionContextKey !== currentContextKey) {
        pendingVisibleWorkDiscoveries.get(String(data.requestId || ""))?.({ ...data, staleContext: true });
        return;
      }
      visibleDiscoveryStats = {
        mediaCount: Number(data.mediaCount || 0),
        cardCount: Number(data.cardCount || 0),
        hintedCount: Number(data.hintedCount || 0),
        discoveredCount: Number(data.discoveredCount || 0),
        cachedSearchCount: Number(data.cachedSearchCount || 0),
        matchedMediaCount: Number(data.matchedMediaCount || 0),
        savedCount: Number(visibleDiscoveryStats?.savedCount || 0)
      };
      if (Number(data.discoveredCount || 0) === 0) {
        pendingVisibleWorkDiscoveries.get(String(data.requestId || ""))?.(data);
      }
      return;
    }
    if (!data || data.type !== NETWORK_MESSAGE || typeof data.url !== "string") return;
    if (!disclosureAccepted || !RuntimePolicy.isPageUrlForPlatform(data.url, "douyin")) return;
    if (!data.payload || typeof data.payload !== "object") return;
    const parsed = RuntimePolicy.parseHttpsUrl(data.url);
    const target = `${parsed.pathname}${parsed.search}`.toLowerCase();
    try {
      if (target.includes("comment")) {
        await captureCommentNetworkPayload(data);
      } else {
        if (batchPageScanningSuspended()) return;
        const snapshot = pageSnapshot();
        const token = activateWorkContext(snapshot);
        if (!networkContextMatches(data.requestContext, token)) return;
        const syntheticContextKey = target.includes("/brandbai/")
          ? String(parsed.searchParams.get("context_key") || "")
          : "";
        if (syntheticContextKey && syntheticContextKey !== token.contextKey) return;
        const isSearchPayload = [
          "/aweme/v1/web/general/search/stream/",
          "/aweme/v1/web/general/search/single/",
          "/aweme/v1/web/search/item/"
        ].includes(parsed.pathname);
        if (isSearchPayload && snapshot.contextType !== "search") return;
        await ensureFreshWorkScope("page_loaded", false, token);
        if (!workContextIsCurrent(token)) return;
        const workResponse = await chrome.runtime.sendMessage({
          type: "CAPTURE_WORK_PAYLOAD",
          url: data.url.slice(0, 4096),
          payload: data.payload,
          page: snapshot,
          contextKey: token.contextKey,
          generation: token.generation,
          capturedAt: data.capturedAt || new Date().toISOString()
        });
        if (!workContextIsCurrent(token)) return;
        if (snapshot.contextType === "search") {
          await captureSearchVisuals(snapshot, token);
        }
        if (target.includes("/brandbai/visible-react-discovery")) {
          visibleDiscoveryStats = {
            ...(visibleDiscoveryStats || {}),
            savedCount: Number(workResponse?.found || 0)
          };
          pendingVisibleWorkDiscoveries.get(parsed.searchParams.get("request_id") || "")?.({
            requestId: parsed.searchParams.get("request_id") || "",
            contextKey: token.contextKey,
            savedCount: Number(workResponse?.found || 0),
            timedOut: false
          });
        }
        if (workResponse?.ok && drawerDocument) await refreshDrawerWorks();
      }
    } catch (_error) {
      // The service worker may restart; the next page response will retry naturally.
    }
  });

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") return false;
    if (message.type === "PING_PAGE") {
      // Page identity is a fast control-plane response. Discovery is a
      // separate data-plane task and must not make the side panel wait, time
      // out, or render an empty page when Douyin's DOM/network layer is slow.
      try {
        assertExpectedCollectorBuild(message.expectedCollectorBuild);
        sendResponse({ ok: true, collectorBuild: CONTENT_SCRIPT_BUILD, page: pageSnapshot() });
      } catch (error) {
        sendResponse({ ok: false, collectorBuild: CONTENT_SCRIPT_BUILD, error: error?.message || String(error), page: pageSnapshot() });
      }
      discoverVisibleWorks().catch(() => {});
      return false;
    }
    if (message.type === "DISCOVER_WORKS") {
      discoverVisibleWorks({ reset: message.reset === true, reason: message.reset ? "manual_refresh" : "page_loaded" })
        .then(() => sendResponse({ ok: true, page: pageSnapshot() }))
        .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "HYDRATE_DOUYIN_WORKS_FOR_DOWNLOAD") {
      hydrateWorksForDownload(message)
        .then(sendResponse)
        .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "COLLECT_DOUYIN_COMMERCE_PRODUCTS") {
      collectCurrentCommerceProducts(message)
        .then(sendResponse)
        .catch((error) => sendResponse({ ok: false, collectorBuild: CONTENT_SCRIPT_BUILD, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "DOUYIN_COMMERCE_REVIEWS_UPDATED") {
      const accepted = acceptCommerceReviewInlineTask(message.task);
      scheduleInlineButton();
      sendResponse({ ok: true, ignored: !accepted });
      return false;
    }
    if (message.type === "DOUYIN_COMMERCE_REVIEW_INTENT_RESULT") {
      sendResponse({ ok: true, ignored: !completeCommerceReviewInlineIntent(message) });
      return false;
    }
    if (message.type === "GET_DOUYIN_COMMERCE_DIAGNOSTIC") {
      (async () => {
        assertExpectedCollectorBuild(message.expectedBuild);
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        return { ok: true, collectorBuild: CONTENT_SCRIPT_BUILD, diagnostic: getCommerceDomInspector().diagnose() };
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, collectorBuild: CONTENT_SCRIPT_BUILD, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "GET_DOUYIN_COMMERCE_REVIEW_STATE") {
      (async () => {
        assertExpectedCollectorBuild(message.expectedBuild || message.expectedCollectorBuild);
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, collectorBuild: CONTENT_SCRIPT_BUILD, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        return { ok: true, collectorBuild: CONTENT_SCRIPT_BUILD, surface: getCommerceReviewCollector().getSurfaceState() };
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, collectorBuild: CONTENT_SCRIPT_BUILD, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "COLLECT_DOUYIN_COMMERCE_REVIEWS") {
      (async () => {
        assertExpectedCollectorBuild(message.expectedBuild || message.expectedCollectorBuild);
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        await prepareForCommerceCapture();
        return getCommerceReviewCollector().start(message.task);
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "LOCATE_DOUYIN_COMMERCE_REVIEW_TAB") {
      (async () => {
        assertExpectedCollectorBuild(message.expectedBuild || message.expectedCollectorBuild);
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, found: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        return getCommerceReviewCollector().locateReviewTab(message.panelIdentity);
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, found: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "PAUSE_DOUYIN_COMMERCE_REVIEWS") {
      // Pause remains available even if disclosure or build state changed.
      getCommerceReviewCollector().pause(message).then(sendResponse)
        .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "AUTO_LOAD_MORE_WORKS") {
      (async () => {
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        return autoLoadMoreWorks(message.rounds);
      })()
        .then(sendResponse)
        .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "DOWNLOAD_PROGRESS") {
      if (drawerDocument) drawerStatus(`正在加入下载队列：${message.current}/${message.total}，作品 ${message.awemeId}`);
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_PROGRESS" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus({ ...message, status: message.status || "running" });
      if (drawerDocument) renderDrawerBatchJob({ ...(drawerBatchJob || {}), ...message, status: message.status || "running" });
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_PAUSING" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus({ ...message, status: "pausing" });
      if (drawerDocument) renderDrawerBatchJob({ ...(drawerBatchJob || {}), ...message, status: "pausing" });
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_PAUSED" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus({ ...message, status: "paused" });
      if (drawerDocument) renderDrawerBatchJob({ ...(drawerBatchJob || {}), ...message, status: "paused" });
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_RESUMED" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus({ ...message, status: "running" });
      if (drawerDocument) renderDrawerBatchJob({ ...(drawerBatchJob || {}), ...message, status: "running" });
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_CLEARED" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus(null);
      if (drawerDocument) {
        renderDrawerBatchJob(null);
        drawerStatus("本次批量下载任务已清空。", "success");
      }
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_DOWNLOAD_STARTED" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus({ ...message, status: "saving" });
      if (drawerDocument) renderDrawerBatchJob({ ...(drawerBatchJob || {}), ...message, status: "saving" });
      drawerLastDownloadId = message.downloadId || null;
      if (drawerDocument) drawerStatus(`ZIP 已生成，正在保存：${message.filename}`, "success", { showDownloads: Boolean(drawerLastDownloadId) });
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_DONE" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus({ ...message, status: "finished" });
      const audioUnavailableWithVideoCount = Math.min(
        Number(message.unavailableCount || 0),
        Number(message.audioUnavailableWithVideoCount || 0)
      );
      const otherUnavailableCount = Math.max(0, Number(message.unavailableCount || 0) - audioUnavailableWithVideoCount);
      const hasGap = otherUnavailableCount || audioUnavailableWithVideoCount || Number(message.failureCount || 0) || Number(message.pendingCount || 0);
      if (drawerDocument) renderDrawerBatchJob({
        ...(drawerBatchJob || {}),
        ...message,
        status: message.partial ? "partial_exported" : hasGap ? "completed_with_gaps" : "finished"
      });
      drawerLastDownloadId = message.downloadId || drawerLastDownloadId;
      const counts = [
        audioUnavailableWithVideoCount
          ? `${audioUnavailableWithVideoCount} 项成片音频无法提取（对应视频已保存，可直接播放检查声音）`
          : "",
        otherUnavailableCount ? `${otherUnavailableCount} 项页面未提供` : "",
        message.failureCount ? `${message.failureCount} 项下载失败` : ""
      ].filter(Boolean);
      const note = counts.length ? `；${counts.join("、")}，详情已写入压缩包说明` : "";
      const lead = message.partial ? "当前已下载内容已导出" : "批量下载完成";
      if (drawerDocument) drawerStatus(`${lead}：${message.filename}${note}。`, counts.length || message.partial ? "warning" : "success", { showDownloads: Boolean(drawerLastDownloadId) });
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "BATCH_ZIP_FAILED" && message.pageTargeted === true && (!drawerBatchJobId || drawerBatchJobId === message.jobId)) {
      if (message.pageTargeted) setBatchPageScanningStatus({ ...message, status: message.status || "failed" });
      if (drawerDocument) renderDrawerBatchJob({ ...(drawerBatchJob || {}), ...message, status: message.status || "failed", resumable: Boolean(message.resumable) });
      if (drawerDocument) drawerStatus(`ZIP 创建失败：${drawerErrorText(message.error || "请保持抖音页面打开后重试")}`, "error");
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "START_COMMENTS") {
      (async () => {
        if (!(await requireCurrentDisclosureConsent())) return { ok: false, error: RuntimePolicy.CONSENT_REQUIRED_ERROR };
        return launchCommentCollection(message);
      })().then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "STOP_COMMENTS") {
      stopCommentCollection(message).then(sendResponse).catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
      return true;
    }
    if (message.type === "RESET_COMMENTS") {
      sendResponse(resetCommentCollection(message));
      return false;
    }
    if (message.type === "TASK_UPDATED" && message.task) {
      if (retiredCommentTaskIds.has(String(message.task.id))
        || String(message.task.awemeId || "") !== String(pageSnapshot().awemeId || "")
        || (activeCommentRun && message.task.id !== activeCommentRun.taskId)) {
        sendResponse({ ok: true, ignored: true });
        return false;
      }
      inlineTask = message.task;
      updateInlineButton();
      renderDrawerTask();
      sendResponse({ ok: true });
      return false;
    }
    return false;
  });

  function brandbaiOwnedNode(node) {
    const element = node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentElement;
    return Boolean(element?.closest?.('[id^="brandbai-"],.brandbai-card-action'));
  }

  const WORK_MUTATION_SELECTOR = [
    '[href*="/video/"]', '[href*="/note/"]', '[href*="modal_id="]',
    '[data-aweme-id]', '[data-group-id]', '[data-item-id]',
    '[data-e2e*="post" i]', '[data-e2e*="feed" i]', 'video', 'canvas'
  ].join(",");
  const PAGE_STATE_MUTATION_SELECTOR = [
    '[role="dialog"]', '[aria-modal="true"]',
    '[data-e2e*="detail" i]', '[data-e2e*="modal" i]',
    '[data-e2e*="desc" i]', '[class*="caption" i]', 'video',
    '[role="tab"]', 'input[type="search"]', 'input[placeholder*="搜索"]'
  ].join(",");
  const INLINE_UI_MUTATION_SELECTOR = [
    '[data-e2e="comment-list"]', '[data-e2e="comment-item"]',
    '.eRfaxg7R', '.lqrK15Gt', '.NGeinxLS', '.yVU8TMWn', '.FDag2E0P', '.PEzhiR4O',
    'input[placeholder*="搜索"]', 'textarea[placeholder*="搜索"]', '[role="searchbox"]'
  ].join(",");

  function mutationNodeContains(node, selector) {
    if (!node || brandbaiOwnedNode(node)) return false;
    const queryRoot = node.nodeType === Node.ELEMENT_NODE || node.nodeType === Node.DOCUMENT_FRAGMENT_NODE
      ? node
      : null;
    if (!queryRoot) return false;
    try {
      return Boolean(queryRoot.matches?.(selector) || queryRoot.querySelector?.(selector));
    } catch (_error) {
      return false;
    }
  }

  function pageMutationImpact(mutation) {
    if (brandbaiOwnedNode(mutation.target)) return { work: false, pageState: false, inlineUi: false };
    const changedNodes = [...mutation.addedNodes, ...mutation.removedNodes];
    return {
      work: changedNodes.some((node) => mutationNodeContains(node, WORK_MUTATION_SELECTOR)),
      pageState: changedNodes.some((node) => mutationNodeContains(node, PAGE_STATE_MUTATION_SELECTOR)),
      inlineUi: changedNodes.some((node) => mutationNodeContains(node, INLINE_UI_MUTATION_SELECTOR))
    };
  }

  const observer = new MutationObserver((mutations) => {
    if (batchPageScanningSuspended() || document.visibilityState === "hidden") return;
    let needsWorkDiscovery = false;
    let needsPageStateCheck = false;
    let needsInlineUi = false;
    for (const mutation of mutations) {
      const impact = pageMutationImpact(mutation);
      needsWorkDiscovery ||= impact.work;
      needsPageStateCheck ||= impact.pageState;
      needsInlineUi ||= impact.inlineUi;
      if (needsWorkDiscovery && needsPageStateCheck && needsInlineUi) break;
    }
    if (needsInlineUi) scheduleInlineButton();
    if (needsWorkDiscovery) scheduleWorkDiscovery();
    if (needsPageStateCheck) schedulePageStateCheck();
  });
  observer.observe(document.documentElement, { childList: true, subtree: true });
  lastPageStateSignature = pageStateSignature();
  scheduleInlineButton();
  scheduleWorkDiscovery();
  window.setInterval(checkForSpaRouteChange, SPA_ROUTE_WATCH_INTERVAL_MS);
  window.addEventListener("popstate", checkForSpaRouteChange, { passive: true });
  window.addEventListener("hashchange", checkForSpaRouteChange, { passive: true });
  document.addEventListener("input", (event) => {
    if (!(event.target instanceof Element) || !event.target.matches('input[type="search"],input[placeholder*="搜索"],[role="searchbox"]')) return;
    visibleSearchSurfaceCache.at = 0;
    schedulePageStateCheck({ immediate: true });
  }, { passive: true, capture: true });
  document.addEventListener("click", (event) => {
    if (brandbaiOwnedNode(event.target)) return;
    if (event.target?.closest?.(".yVU8TMWn,.FDag2E0P")) scheduleInlineButton();
  }, { passive: true, capture: true });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") {
      closePageDrawer();
      removeCommerceReviewInline();
      return;
    }
    checkForSpaRouteChange();
    scheduleInlineButton();
    scheduleWorkDiscovery();
    schedulePageStateCheck();
  }, { passive: true });
  refreshDisclosurePolicy().catch(() => {});
  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local" || !RuntimePolicy.consentStorageKeys().some((key) => Object.hasOwn(changes, key))) return;
    refreshDisclosurePolicy().catch(() => {});
  });
  chrome.runtime.sendMessage({ type: "GET_ACTIVE_TASK", awemeId: pageSnapshot().awemeId }).then(async (response) => {
    if (response?.task && !retiredCommentTaskIds.has(String(response.task.id))
      && String(response.task.awemeId || "") === String(pageSnapshot().awemeId || "")
      && (!activeCommentRun || activeCommentRun.taskId === response.task.id)) {
      inlineTask = response.task;
      if (inlineTask.status === "running" && !captureActive) {
        const paused = await chrome.runtime.sendMessage({
          type: "PAUSE_TASK",
          taskId: inlineTask.id,
          reason: "page_reloaded"
        });
        if (paused?.task) inlineTask = paused.task;
      }
    }
    scheduleInlineButton();
  }).catch(() => {});
  chrome.runtime.sendMessage({ type: "GET_ACTIVE_BATCH_JOB" }).then((response) => {
    if (response?.ok) {
      setBatchPageScanningStatus(response.job || null);
      if (response.job) {
        drawerBatchJob = response.job;
        drawerBatchJobId = response.job.jobId || null;
      }
    }
  }).catch(() => {});
})();
