(function installBrandbaiTiktokNetworkBridge() {
  "use strict";

  if (window.__BRANDBAI_TIKTOK_BRIDGE_INSTALLED__) return;
  window.__BRANDBAI_TIKTOK_BRIDGE_INSTALLED__ = true;

  const MESSAGE_TYPE = "BRANDBAI_TIKTOK_NETWORK_JSON";
  const REPLAY_TYPE = "BRANDBAI_TIKTOK_REPLAY_WORKS";
  const DISABLE_EVENT_TYPE = "BRANDBAI_TIKTOK_DISABLE_BRIDGE";
  const TARGET_MARKERS = [
    "/api/item/detail/", "/api/post/item_list/", "/api/search/", "/api/recommend/",
    "/api/comment/list/", "/api/comment/list/reply/", "item_list", "item/detail"
  ];
  const MAX_JSON_BYTES = 8 * 1024 * 1024;
  const recentWorkPayloads = [];
  let active = true;
  const originalFetch = window.fetch;
  const OriginalResponse = window.Response;
  const originalJson = typeof OriginalResponse === "function" ? OriginalResponse.prototype.json : null;
  const OriginalXhr = window.XMLHttpRequest;
  const originalXhrOpen = typeof OriginalXhr === "function" ? OriginalXhr.prototype.open : null;
  const originalXhrSend = typeof OriginalXhr === "function" ? OriginalXhr.prototype.send : null;
  let observedFetch = null;
  let observedJson = null;
  let observedXhrOpen = null;
  let observedXhrSend = null;

  function markObserved(wrapper, original) {
    try {
      Object.defineProperty(wrapper, "__brandbaiOriginal", { value: original, configurable: false, enumerable: false, writable: false });
    } catch (_error) {
      // Teardown still has its closure copy when function metadata is unavailable.
    }
    return wrapper;
  }

  function absoluteUrl(value) {
    try { return new URL(String(value || ""), location.href).href; } catch { return ""; }
  }

  function shouldInspect(value) {
    if (!active) return false;
    const absolute = absoluteUrl(value);
    if (!absolute) return false;
    const parsed = new URL(absolute);
    const target = `${parsed.pathname}${parsed.search}`.toLowerCase();
    return parsed.protocol === "https:" && parsed.hostname === "www.tiktok.com"
      && TARGET_MARKERS.some((marker) => target.includes(marker));
  }

  function publish(url, payload) {
    if (!active || !shouldInspect(url) || !payload || typeof payload !== "object") return;
    const parsed = new URL(absoluteUrl(url));
    if (!`${parsed.pathname}${parsed.search}`.toLowerCase().includes("comment")) {
      recentWorkPayloads.push({ url, payload, capturedAt: new Date().toISOString() });
      if (recentWorkPayloads.length > 16) recentWorkPayloads.shift();
    }
    window.postMessage({ type: MESSAGE_TYPE, url, payload, capturedAt: new Date().toISOString() }, location.origin);
  }

  async function inspectResponse(url, response) {
    if (!active || !response || response.status !== 200 || !shouldInspect(url)) return;
    const length = Number(response.headers?.get("content-length"));
    if (Number.isFinite(length) && length > MAX_JSON_BYTES) return;
    try {
      if (!active) return;
      const clone = response.clone();
      const payload = await clone.json();
      if (active) publish(url, payload);
    } catch { /* ignore non-JSON */ }
  }

  if (typeof originalFetch === "function") {
    observedFetch = async function brandbaiTiktokObservedFetch(input) {
      const response = await originalFetch.apply(this, arguments);
      if (!active) return response;
      const url = absoluteUrl(typeof input === "string" || input instanceof URL ? input : input?.url);
      void inspectResponse(url, response);
      return response;
    };
    markObserved(observedFetch, originalFetch);
    window.fetch = observedFetch;
  }

  if (typeof OriginalResponse === "function" && typeof originalJson === "function") {
    observedJson = async function brandbaiTiktokObservedJson() {
      const payload = await originalJson.apply(this, arguments);
      if (active && shouldInspect(this.url)) publish(absoluteUrl(this.url), payload);
      return payload;
    };
    markObserved(observedJson, originalJson);
    OriginalResponse.prototype.json = observedJson;
  }

  if (typeof OriginalXhr === "function") {
    observedXhrOpen = function brandbaiTiktokObservedOpen(_method, url) {
      if (active) this.__brandbaiTiktokUrl = absoluteUrl(url);
      return originalXhrOpen.apply(this, arguments);
    };
    markObserved(observedXhrOpen, originalXhrOpen);
    OriginalXhr.prototype.open = observedXhrOpen;
    observedXhrSend = function brandbaiTiktokObservedSend() {
      if (active && !this.__brandbaiTiktokListener) {
        this.__brandbaiTiktokListener = true;
        this.addEventListener("load", function brandbaiTiktokObservedLoad() {
          if (!active) return;
          const url = this.__brandbaiTiktokUrl || absoluteUrl(this.responseURL);
          if (!shouldInspect(url) || this.status !== 200) return;
          try {
            const payload = this.responseType === "json" ? this.response : JSON.parse(String(this.responseText || ""));
            publish(url, payload);
          } catch { /* ignore non-JSON */ }
        });
      }
      return originalXhrSend.apply(this, arguments);
    };
    markObserved(observedXhrSend, originalXhrSend);
    OriginalXhr.prototype.send = observedXhrSend;
  }

  function onBridgeMessage(event) {
    if (event.source !== window || event.origin !== location.origin) return;
    if (event.data?.type === REPLAY_TYPE && active) {
      recentWorkPayloads.forEach((item) => window.postMessage({ type: MESSAGE_TYPE, ...item }, location.origin));
    }
  }
  window.addEventListener("message", onBridgeMessage);

  function disableBridge() {
    if (!active) return;
    active = false;
    recentWorkPayloads.length = 0;
    window.removeEventListener("message", onBridgeMessage);
    window.removeEventListener(DISABLE_EVENT_TYPE, disableBridge, true);
    if (observedFetch && window.fetch === observedFetch) window.fetch = originalFetch;
    if (observedJson && OriginalResponse?.prototype.json === observedJson) OriginalResponse.prototype.json = originalJson;
    if (observedXhrOpen && OriginalXhr?.prototype.open === observedXhrOpen) OriginalXhr.prototype.open = originalXhrOpen;
    if (observedXhrSend && OriginalXhr?.prototype.send === observedXhrSend) OriginalXhr.prototype.send = originalXhrSend;
    window.__BRANDBAI_TIKTOK_BRIDGE_INSTALLED__ = false;
    delete window.__BRANDBAI_TIKTOK_BRIDGE_TEARDOWN__;
  }
  window.addEventListener(DISABLE_EVENT_TYPE, disableBridge, true);
  window.__BRANDBAI_TIKTOK_BRIDGE_TEARDOWN__ = disableBridge;
})();
