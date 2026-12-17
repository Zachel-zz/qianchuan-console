"use strict";

(() => {
  const OFFSCREEN_MESSAGE_TARGET = "brandbai-offscreen-v1";
  const CONTROL_TYPES = new Set([
    "OFFSCREEN_PING", "OFFSCREEN_BUILD_ZIP", "OFFSCREEN_DOWNLOAD_REMOTE",
    "OFFSCREEN_CLEANUP_ZIP", "OFFSCREEN_GET_ZIP_JOB", "OFFSCREEN_CLEANUP_REMOTE",
    "OFFSCREEN_REVOKE_CONSENT", "OFFSCREEN_PAUSE_ZIP", "OFFSCREEN_RESUME_ZIP",
    "OFFSCREEN_EXPORT_ZIP"
  ]);
  const queuedMessages = [];
  let dispatcher = null;
  let startupError = "";

  globalThis.addEventListener?.("error", (event) => {
    startupError = String(event?.error?.message || event?.message || "压缩模块脚本加载失败");
  });
  globalThis.addEventListener?.("unhandledrejection", (event) => {
    startupError = String(event?.reason?.message || event?.reason || "压缩模块初始化失败");
  });

  function isTrustedControllerSender(sender) {
    if (sender?.id !== chrome.runtime.id || sender?.tab) return false;
    const senderUrl = String(sender?.url || "").trim();
    if (!senderUrl) return true;
    try {
      const url = new URL(senderUrl);
      return url.protocol === "chrome-extension:" && url.hostname === chrome.runtime.id;
    } catch (_error) {
      return false;
    }
  }

  function dispatch(message, sendResponse) {
    Promise.resolve()
      .then(() => dispatcher(message))
      .then((response) => sendResponse(response))
      .catch((error) => sendResponse({ accepted: false, ok: false, error: error?.message || String(error) }));
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!CONTROL_TYPES.has(message?.type)) return false;
    if (message?.target !== OFFSCREEN_MESSAGE_TARGET || !isTrustedControllerSender(sender)) return false;
    if (message.type === "OFFSCREEN_PING") {
      sendResponse({ accepted: true, ready: typeof dispatcher === "function" && !startupError, error: startupError });
      return false;
    }
    if (typeof dispatcher === "function") {
      dispatch(message, sendResponse);
      return true;
    }

    const queued = { message, sendResponse, timer: null };
    queued.timer = setTimeout(() => {
      const index = queuedMessages.indexOf(queued);
      if (index >= 0) queuedMessages.splice(index, 1);
      sendResponse({ accepted: false, ok: false, error: "压缩模块初始化超时" });
    }, 8000);
    queuedMessages.push(queued);
    return true;
  });

  globalThis.BrandbaiOffscreenInstall = (handler) => {
    if (typeof handler !== "function") throw new TypeError("offscreen dispatcher must be a function");
    dispatcher = handler;
    for (const queued of queuedMessages.splice(0)) {
      clearTimeout(queued.timer);
      dispatch(queued.message, queued.sendResponse);
    }
  };
})();
