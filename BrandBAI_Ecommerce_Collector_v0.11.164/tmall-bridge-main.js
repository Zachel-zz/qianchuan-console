(function installBrandbaiTmallMediaBridge() {
  "use strict";

  if (window.__BRANDBAI_TMALL_MEDIA_BRIDGE_INSTALLED__) return;
  window.__BRANDBAI_TMALL_MEDIA_BRIDGE_INSTALLED__ = true;

  const REQUEST_TYPE = "BRANDBAI_TMALL_RESOLVE_VIDEO";
  const RESPONSE_TYPE = "BRANDBAI_TMALL_RESOLVED_VIDEO";
  const DISABLE_EVENT_TYPE = "BRANDBAI_TMALL_DISABLE_BRIDGE";
  const SOURCE_HOSTS = new Set(["cloud.video.taobao.com", "video.alicdn.com"]);
  const FINAL_HOSTS = new Set(["tbm-auth.alicdn.com"]);
  let active = true;
  let requestCount = 0;
  const controllers = new Set();

  function allowedUrl(value, hosts) {
    try {
      const url = new URL(String(value || ""));
      return url.protocol === "https:" && hosts.has(url.hostname.toLowerCase()) ? url.href : "";
    } catch (_error) {
      return "";
    }
  }

  function publish(requestId, payload) {
    window.postMessage({ type: RESPONSE_TYPE, requestId, ...payload }, location.origin);
  }

  async function onBridgeMessage(event) {
    if (event.source !== window || event.origin !== location.origin || event.data?.type !== REQUEST_TYPE) return;
    if (!active) return;
    requestCount += 1;
    if (requestCount > 24) {
      disableBridge();
      return;
    }
    const requestId = String(event.data?.requestId || "");
    const sourceUrl = allowedUrl(event.data?.url, SOURCE_HOSTS);
    if (!/^[a-z0-9-]{8,80}$/i.test(requestId) || !sourceUrl) return;
    const controller = new AbortController();
    controllers.add(controller);
    try {
      const response = await fetch(sourceUrl, {
        method: "GET",
        cache: "no-store",
        credentials: "omit",
        redirect: "follow",
        signal: controller.signal
      });
      const finalUrl = allowedUrl(response.url, FINAL_HOSTS);
      const contentType = String(response.headers.get("content-type") || "").toLowerCase();
      if (!response.ok || !finalUrl || (!contentType.startsWith("video/") && !contentType.includes("octet-stream"))) {
        await response.body?.cancel().catch(() => {});
        publish(requestId, { ok: false, error: "商品视频临时地址未通过下载校验" });
        return;
      }
      await response.body?.cancel().catch(() => {});
      publish(requestId, { ok: true, finalUrl, contentType });
    } catch (_error) {
      if (active) publish(requestId, { ok: false, error: "商品视频临时地址解析失败" });
    } finally {
      controllers.delete(controller);
    }
  }
  window.addEventListener("message", onBridgeMessage);

  function disableBridge() {
    if (!active) return;
    active = false;
    window.removeEventListener("message", onBridgeMessage);
    window.removeEventListener(DISABLE_EVENT_TYPE, disableBridge, true);
    for (const controller of controllers) controller.abort();
    controllers.clear();
    window.__BRANDBAI_TMALL_MEDIA_BRIDGE_INSTALLED__ = false;
    delete window.__BRANDBAI_TMALL_MEDIA_BRIDGE_TEARDOWN__;
  }
  window.addEventListener(DISABLE_EVENT_TYPE, disableBridge, true);
  window.__BRANDBAI_TMALL_MEDIA_BRIDGE_TEARDOWN__ = disableBridge;
  setTimeout(disableBridge, 30000);
})();
