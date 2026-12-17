"use strict";

importScripts("lib/runtime-policy.js", "lib/batch-outcome.js", "lib/collector-model.js", "lib/recognition-state.js", "lib/commerce-model.js", "lib/douyin-commerce-review-model.js", "lib/work-model.js", "lib/douyin-page-model.js", "lib/tiktok-model.js", "lib/translation-model.js", "lib/download-naming.js", "lib/xlsx-exporter.js", "lib/tmall-model.js", "lib/xiaohongshu-model.js", "lib/xhs-comment-task.js", "lib/weibo-model.js");

const Model = globalThis.BrandbaiCollectorModel;
const WorkModel = globalThis.BrandbaiWorkModel;
const CommerceModel = globalThis.BrandbaiCommerceModel;
const DouyinCommerceReviewModel = globalThis.BrandbaiDouyinCommerceReviewModel;
const DouyinPageModel = globalThis.BrandbaiDouyinPageModel;
const TiktokModel = globalThis.BrandbaiTiktokModel;
const DownloadNaming = globalThis.BrandbaiDownloadNaming;
const XlsxExporter = globalThis.BrandbaiXlsxExporter;
const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
const BatchOutcome = globalThis.BrandbaiBatchOutcome;
const TmallModel = globalThis.BrandbaiTmallModel;
const WeiboModel = globalThis.BrandbaiWeiboModel;
const XhsCommentTaskModel = globalThis.XhsCommentTaskModel;
const EXTENSION_VERSION = chrome.runtime.getManifest().version;
const DB_NAME = "brandbai-douyin-download";
const DB_VERSION = 4;
const TASK_STORE = "tasks";
const COMMENT_STORE = "comments";
const WORK_STORE = "works";
const TMALL_PRODUCT_STORE = "tmallProducts";
const TMALL_REVIEW_STORE = "tmallReviews";
const TMALL_TASK_STORE = "tmallTasks";
const DOUYIN_COMMERCE_REVIEW_TASK_STORE = "douyinCommerceReviewTasks";
const DOUYIN_COMMERCE_REVIEW_STORE = "douyinCommerceReviews";
// Lazily created only for an explicit start; a cold worker cannot claim that
// a persisted collector is still alive before that user action.
let DOUYIN_COMMERCE_REVIEW_WORKER = "";
let douyinCommerceReviewQueue = Promise.resolve();
// Ephemeral UI intents are not tasks. A cold sidepanel claims one exactly once
// before revalidating the live page and invoking the existing review lifecycle.
const douyinCommerceReviewIntents = new Map();
const douyinCommerceReviewIntentReceipts = new Map();
const XHS_BUSINESS_PROJECT_KEY = "brandbai_xhs_business_project_v1";
const XHS_COMMENT_TASKS_KEY = "brandbai_xhs_comment_tasks_v1";
const XHS_COMMENT_TASK_MAX_COUNT = 5;
const XHS_COMMENT_TASK_MAX_BYTES = 6 * 1024 * 1024;
const XHS_TOTAL_LOCAL_STORAGE_BLOCK_BYTES = 9 * 1024 * 1024;
const PROTECTED_LOCAL_DATA_KEYS = new Set([XHS_BUSINESS_PROJECT_KEY, XHS_COMMENT_TASKS_KEY, "brandbai_translation_cache_v1"]);
const WORK_WRITE_TIMEOUT_MS = 12_000;
let captureWriteQueue = Promise.resolve();
let workWriteQueue = Promise.resolve();
let offscreenCreation = null;
const OFFSCREEN_MESSAGE_TARGET = "brandbai-offscreen-v1";
let consentEpoch = 0;
let consentRevision = "";
let pendingConsentMutations = 0;
let batchJobStorageQueue = Promise.resolve();
let xhsBusinessProjectMutationQueue = Promise.resolve();
const activeConsentTransactions = new Set();
const consentBoundDownloadIds = new Set();
const preparedRemoteDownloadJobs = new Map();
const MAIN_BRIDGE_FILES = Object.freeze({
  douyin: "bridge-main.js",
  tiktok: "tiktok-bridge-main.js",
  commerce: "tmall-bridge-main.js"
});
const DOUYIN_MAIN_BRIDGE_FILES = Object.freeze(["lib/douyin-page-model.js", MAIN_BRIDGE_FILES.douyin]);
const DOUYIN_EARLY_BRIDGE_ID = "brandbai-douyin-early-main-bridge";
const OFFSCREEN_CONTROL_MESSAGE_TYPES = new Set([
  "OFFSCREEN_PING", "OFFSCREEN_BUILD_ZIP", "OFFSCREEN_DOWNLOAD_REMOTE",
  "OFFSCREEN_CLEANUP_ZIP", "OFFSCREEN_GET_ZIP_JOB", "OFFSCREEN_CLEANUP_REMOTE",
  "OFFSCREEN_REVOKE_CONSENT", "OFFSCREEN_PAUSE_ZIP", "OFFSCREEN_RESUME_ZIP",
  "OFFSCREEN_EXPORT_ZIP"
]);
const OFFSCREEN_ONLY_MESSAGE_TYPES = new Set([
  "OFFSCREEN_FINALIZE_TMALL_PACKAGE", "OFFSCREEN_FINALIZE_CONTENT_PACKAGE", "OFFSCREEN_ZIP_PROGRESS", "OFFSCREEN_ZIP_PAUSING",
  "OFFSCREEN_ZIP_PAUSED", "OFFSCREEN_ZIP_RESUMED", "OFFSCREEN_ZIP_READY", "OFFSCREEN_ZIP_FAILED",
  "OFFSCREEN_CHECK_CONSENT", "OFFSCREEN_FETCH_WEIBO_ASSET"
]);
const ACTIVE_BATCH_JOB_STATUSES = new Set([
  "starting", "collecting", "running", "pausing", "paused", "exporting", "saving"
]);

const CONSENT_REQUIRED_MESSAGE_TYPES = new Set([
  "GET_DOUYIN_COMMERCE_REVIEWS", "START_DOUYIN_COMMERCE_REVIEWS", "CAPTURE_DOUYIN_COMMERCE_REVIEWS", "PROGRESS_DOUYIN_COMMERCE_REVIEWS", "FINISH_DOUYIN_COMMERCE_REVIEWS", "PAUSE_DOUYIN_COMMERCE_REVIEWS", "EXPORT_DOUYIN_COMMERCE_REVIEWS",
  "START_TASK", "RESUME_TASK", "PAUSE_TASK", "CAPTURE_PAYLOAD", "CAPTURE_DOM", "UPDATE_COMMENT_TASK_METRICS", "SYNC_PAGE_CONTEXT", "RESET_WORKS_FOR_TAB", "CAPTURE_WORK_PAYLOAD", "CAPTURE_DOM_WORKS", "CAPTURE_SEARCH_VISUALS",
  "SAVE_TMALL_PRODUCT", "SAVE_TMALL_QA", "GET_TMALL_STATE", "START_TMALL_TASK", "PAUSE_TMALL_TASK", "CAPTURE_TMALL_REVIEWS", "FINISH_TMALL_REVIEWS",
  "EXPORT_TMALL_PRODUCT", "EXPORT_TMALL_REVIEWS", "EXPORT_TMALL_QA", "DOWNLOAD_TMALL_PACKAGE", "OFFSCREEN_FINALIZE_TMALL_PACKAGE", "OFFSCREEN_FINALIZE_CONTENT_PACKAGE",
  "EXPORT_XHS_DATA", "EXPORT_XHS_COMMENTS", "EXPORT_XHS_COMMENT_TASK", "DOWNLOAD_XHS_PACKAGE", "DOWNLOAD_XHS_PROJECT_PACKAGE",
  "GET_XHS_COMMENT_TASK", "START_XHS_COMMENT_TASK", "CAPTURE_XHS_COMMENTS", "PAUSE_XHS_COMMENT_TASK", "FINISH_XHS_COMMENT_TASK", "CLEAR_XHS_COMMENT_TASK", "DISMISS_XHS_COMMENT_TASK",
  "EXPORT_WEIBO_DATA", "EXPORT_WEIBO_COMMENTS", "DOWNLOAD_WEIBO_PACKAGE", "FETCH_WEIBO_PREVIEW",
  "LIST_WORKS", "SELECT_PINNED_RECENT", "DOWNLOAD_WORKS", "DOWNLOAD_DOUYIN_COMMERCE_PACKAGE", "EXPORT_WORKS", "GET_ACTIVE_BATCH_JOB", "PAUSE_BATCH_JOB", "RESUME_BATCH_JOB", "EXPORT_PARTIAL_BATCH_JOB", "CLEAR_BATCH_JOB",
  "FINISH_TASK", "GET_ACTIVE_TASK", "LIST_COMMENTS", "EXPORT_TASK", "OFFSCREEN_ZIP_PROGRESS", "OFFSCREEN_ZIP_PAUSING", "OFFSCREEN_ZIP_PAUSED",
  "OFFSCREEN_ZIP_RESUMED", "OFFSCREEN_ZIP_READY", "INSTALL_MAIN_BRIDGE",
  "SAVE_XHS_BUSINESS_PROJECT_LOCAL", "MERGE_XHS_BUSINESS_PROJECT_LOCAL", "SAVE_TRANSLATION_CACHE_LOCAL", "OFFSCREEN_FETCH_WEIBO_ASSET"
]);

function queueXhsBusinessProjectMutation(operation) {
  const queued = xhsBusinessProjectMutationQueue.then(operation, operation);
  xhsBusinessProjectMutationQueue = queued.catch(() => {});
  return queued;
}

async function hasCurrentDisclosureConsent() {
  const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
  return RuntimePolicy.isCurrentConsent(stored);
}

async function xhsProjectStorageCapacity(project) {
  const projectUsage = XiaohongshuModel.businessProjectStorageUsage(project);
  if (typeof chrome.storage.local.getBytesInUse !== "function") {
    return { ...projectUsage, totalBytesBefore: 0, projectedTotalBytes: projectUsage.bytes, totalBlocked: false };
  }
  const [totalBytesBefore, currentProjectBytes] = await Promise.all([
    chrome.storage.local.getBytesInUse(null).catch(() => 0),
    chrome.storage.local.getBytesInUse(XHS_BUSINESS_PROJECT_KEY).catch(() => 0)
  ]);
  const projectedTotalBytes = Math.max(0, Number(totalBytesBefore || 0) - Number(currentProjectBytes || 0)) + projectUsage.bytes;
  return {
    ...projectUsage,
    totalBytesBefore: Number(totalBytesBefore || 0),
    projectedTotalBytes,
    totalBlocked: projectedTotalBytes >= XHS_TOTAL_LOCAL_STORAGE_BLOCK_BYTES
  };
}

function xhsCommentNoteSnapshot(rawNote, sourceUrl = "") {
  const note = XiaohongshuModel.normalizeNote(rawNote || {}, sourceUrl || rawNote?.canonicalUrl || "");
  if (!note?.noteId) throw new Error("请先重新识别当前小红书笔记");
  return {
    noteId: note.noteId,
    title: note.title,
    authorName: note.authorName,
    canonicalUrl: XiaohongshuModel.canonicalNoteUrl(note.noteId),
    metrics: { comments: XiaohongshuModel.asText(note.metrics?.comments) },
    collectedAt: note.collectedAt
  };
}

async function loadXhsCommentTasks() {
  const stored = await chrome.storage.local.get(XHS_COMMENT_TASKS_KEY);
  const tasks = stored?.[XHS_COMMENT_TASKS_KEY];
  return XhsCommentTaskModel.pruneTaskMap(tasks, XHS_COMMENT_TASK_MAX_COUNT);
}

async function saveXhsCommentTasks(rawTasks, currentNoteId = "") {
  let tasks = XhsCommentTaskModel.pruneTaskMap(rawTasks, XHS_COMMENT_TASK_MAX_COUNT);
  let serialized = JSON.stringify(tasks);
  if (new TextEncoder().encode(serialized).byteLength > XHS_COMMENT_TASK_MAX_BYTES) {
    const current = currentNoteId ? tasks[currentNoteId] : null;
    tasks = current ? { [currentNoteId]: current } : XhsCommentTaskModel.pruneTaskMap(tasks, 1);
    serialized = JSON.stringify(tasks);
  }
  if (new TextEncoder().encode(serialized).byteLength > XHS_COMMENT_TASK_MAX_BYTES) {
    throw new Error("当前评论任务已达到本地安全上限，请先导出已有评论，再删除记录后继续");
  }
  await consentStorageSet({ [XHS_COMMENT_TASKS_KEY]: tasks });
  return tasks;
}

function xhsCommentTaskByIdentity(tasks, message = {}) {
  const noteId = XiaohongshuModel.asText(message.noteId || message.note?.noteId);
  const taskId = XiaohongshuModel.asText(message.taskId || message.id);
  if (noteId) {
    const task = tasks[noteId];
    if (!task || (taskId && task.id !== taskId && task.taskId !== taskId)) return null;
    return task;
  }
  return taskId ? Object.values(tasks).find((task) => task?.id === taskId || task?.taskId === taskId) || null : null;
}

function assertXhsCommentTaskTab(task, message = {}, sender = {}) {
  const requestedTabId = Number(sender.tab?.id || message.tabId);
  if (task?.tabId && requestedTabId && task.tabId !== requestedTabId) throw new Error("评论任务与当前笔记标签页不一致");
  if ((message.comments || []).some((row) => row.noteId && String(row.noteId) !== String(task.noteId))) {
    throw new Error("评论内容与任务笔记不一致，本次结果未写入");
  }
}

async function notifyXhsCommentTask(task) {
  await chrome.runtime.sendMessage({ type: "XHS_COMMENT_TASK_UPDATED", task }).catch(() => {});
}

async function getXhsCommentTask(message = {}) {
  const tasks = await loadXhsCommentTasks();
  const task = xhsCommentTaskByIdentity(tasks, message);
  return task && !task.dismissed ? task : null;
}

async function startXhsCommentTask(message, sender = {}) {
  const note = xhsCommentNoteSnapshot(message.note, message.sourceUrl);
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) throw new Error("没有找到当前小红书标签页");
  const tasks = await loadXhsCommentTasks();
  const previous = message.reset === false ? tasks[note.noteId] : null;
  const id = previous?.id || `xhs-comment-${note.noteId}-${Date.now()}`;
  const task = XhsCommentTaskModel.upsertTask(previous, {
    id,
    taskId: id,
    noteId: note.noteId,
    note,
    tabId,
    limit: XhsCommentTaskModel.normalizeLimit(message.limit),
    declaredCommentText: note.metrics?.comments,
    status: "running",
    completeness: "collecting",
    dismissed: false,
    doneReason: "",
    comments: previous?.comments || []
  });
  tasks[note.noteId] = task;
  await saveXhsCommentTasks(tasks, note.noteId);
  await notifyXhsCommentTask(task);
  return task;
}

async function captureXhsComments(message, sender = {}) {
  const tasks = await loadXhsCommentTasks();
  const current = xhsCommentTaskByIdentity(tasks, message);
  if (!current) throw new Error("没有找到当前小红书评论任务");
  assertXhsCommentTaskTab(current, message, sender);
  const comments = XiaohongshuModel.normalizeComments(message.comments || [], current.noteId, false);
  const task = XhsCommentTaskModel.upsertTask(current, {
    comments,
    declaredCommentText: message.declared,
    rounds: message.rounds,
    status: current.status === "paused" ? "paused" : "running",
    completeness: current.status === "paused" ? "partial_user_paused" : "collecting"
  });
  tasks[current.noteId] = task;
  try {
    await saveXhsCommentTasks(tasks, current.noteId);
    await notifyXhsCommentTask(task);
    return task;
  } catch (error) {
    if (!/本地安全上限/i.test(error?.message || "")) throw error;
    const limited = XhsCommentTaskModel.upsertTask(current, {
      status: "interrupted",
      completeness: "partial_storage_limit",
      doneReason: "storage_limit"
    });
    tasks[current.noteId] = limited;
    await saveXhsCommentTasks(tasks, current.noteId);
    await notifyXhsCommentTask(limited);
    return limited;
  }
}

async function pauseXhsCommentTask(message, sender = {}) {
  const tasks = await loadXhsCommentTasks();
  const current = xhsCommentTaskByIdentity(tasks, message);
  if (!current) throw new Error("没有找到可暂停的小红书评论任务");
  assertXhsCommentTaskTab(current, message, sender);
  const task = XhsCommentTaskModel.upsertTask(current, {
    status: "paused",
    completeness: "partial_user_paused",
    doneReason: "user_paused"
  });
  tasks[current.noteId] = task;
  await saveXhsCommentTasks(tasks, current.noteId);
  await notifyXhsCommentTask(task);
  return task;
}

async function finishXhsCommentTask(message, sender = {}) {
  const tasks = await loadXhsCommentTasks();
  const current = xhsCommentTaskByIdentity(tasks, message);
  if (!current) throw new Error("没有找到当前小红书评论任务");
  assertXhsCommentTaskTab(current, message, sender);
  const comments = XiaohongshuModel.normalizeComments(message.comments || [], current.noteId, false);
  const completeness = XiaohongshuModel.asText(message.completeness || current.completeness || "partial_interrupted");
  const task = XhsCommentTaskModel.upsertTask(current, {
    comments,
    declaredCommentText: message.declared,
    rounds: message.rounds,
    completeness,
    status: XhsCommentTaskModel.statusFor(completeness, "interrupted"),
    doneReason: XiaohongshuModel.asText(message.doneReason)
  });
  tasks[current.noteId] = task;
  await saveXhsCommentTasks(tasks, current.noteId);
  await notifyXhsCommentTask(task);
  return task;
}

async function clearXhsCommentTask(message) {
  const tasks = await loadXhsCommentTasks();
  const current = xhsCommentTaskByIdentity(tasks, message);
  if (!current) return true;
  delete tasks[current.noteId];
  await saveXhsCommentTasks(tasks);
  return true;
}

async function dismissXhsCommentTask(message) {
  const tasks = await loadXhsCommentTasks();
  const current = xhsCommentTaskByIdentity(tasks, message);
  if (!current) return true;
  const task = XhsCommentTaskModel.upsertTask(current, { dismissed: true });
  tasks[current.noteId] = task;
  await saveXhsCommentTasks(tasks, current.noteId);
  return true;
}

function assertConsentEpoch(expectedEpoch) {
  if (!Number.isInteger(expectedEpoch) || expectedEpoch !== consentEpoch) {
    throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  }
}

function disclosureRevision(stored) {
  try { return JSON.stringify(stored?.[RuntimePolicy.CONSENT_KEY] ?? null); }
  catch (_error) { return String(stored?.[RuntimePolicy.CONSENT_KEY] ?? ""); }
}

function adoptConsentRevision(stored) {
  const next = disclosureRevision(stored);
  const changed = Boolean(consentRevision) && next !== consentRevision;
  if (changed) invalidateConsentOperations();
  consentRevision = next;
  return changed;
}

async function beginConsentOperation() {
  if (pendingConsentMutations > 0) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
  if (pendingConsentMutations > 0) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  adoptConsentRevision(stored);
  if (!RuntimePolicy.isCurrentConsent(stored)) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  return consentEpoch;
}

async function assertConsentOperation(expectedEpoch) {
  assertConsentEpoch(expectedEpoch);
  if (pendingConsentMutations > 0) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
  assertConsentEpoch(expectedEpoch);
  if (pendingConsentMutations > 0) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  if (disclosureRevision(stored) !== consentRevision) {
    adoptConsentRevision(stored);
    throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  }
  if (!RuntimePolicy.isCurrentConsent(stored)) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
}

async function requireCurrentDisclosureConsent() {
  await beginConsentOperation();
}

async function offscreenConsentCheckpoint(expectedToken = "") {
  const epoch = await beginConsentOperation();
  await assertConsentOperation(epoch);
  // The offscreen document can outlive a Manifest V3 service worker. Keep its
  // checkpoint token tied to the persisted disclosure record, not to the
  // worker's in-memory epoch, so a harmless worker restart does not interrupt
  // a valid long-running ZIP. A real consent change still changes this token.
  const token = `consent:${consentRevision}`;
  if (expectedToken && expectedToken !== token) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  return token;
}

function invalidateConsentOperations() {
  consentEpoch += 1;
  for (const tx of Array.from(activeConsentTransactions)) {
    try { tx.abort(); } catch (_error) { /* transaction already completed */ }
  }
  activeConsentTransactions.clear();
}

async function consentStorageSet(values, expectedEpoch = null) {
  const epoch = Number.isInteger(expectedEpoch) ? expectedEpoch : await beginConsentOperation();
  await assertConsentOperation(epoch);
  await chrome.storage.local.set(values);
  try {
    await assertConsentOperation(epoch);
  } catch (error) {
    const keys = Object.keys(values || {});
    const stored = keys.length ? await chrome.storage.local.get(keys).catch(() => ({})) : {};
    const staleKeys = keys.filter((key) => {
      try { return JSON.stringify(stored?.[key]) === JSON.stringify(values[key]); }
      catch (_error) { return stored?.[key] === values[key]; }
    });
    if (staleKeys.length) await chrome.storage.local.remove(staleKeys).catch(() => {});
    throw error;
  }
  return epoch;
}

function isTrustedOffscreenSender(sender) {
  try {
    const url = new URL(String(sender?.url || ""));
    return sender?.id === chrome.runtime.id
      && !sender?.tab
      && url.protocol === "chrome-extension:"
      && url.hostname === chrome.runtime.id
      && url.pathname === "/offscreen.html";
  } catch (_error) {
    return false;
  }
}

function isTrustedSidePanelSender(sender) {
  try {
    const url = new URL(String(sender?.url || ""));
    return sender?.id === chrome.runtime.id
      && !sender?.tab
      && url.protocol === "chrome-extension:"
      && url.hostname === chrome.runtime.id
      && url.pathname === "/sidepanel.html"
      && !url.search
      && !url.hash;
  } catch (_error) {
    return false;
  }
}

function isTrustedExtensionPageSender(sender) {
  try {
    const url = new URL(String(sender?.url || ""));
    return sender?.id === chrome.runtime.id
      && url.protocol === "chrome-extension:"
      && url.hostname === chrome.runtime.id
      && !url.username
      && !url.password;
  } catch (_error) {
    return false;
  }
}

async function installMainBridgeForTab(tabId, platform) {
  await requireCurrentDisclosureConsent();
  const numericTabId = Number(tabId);
  const file = MAIN_BRIDGE_FILES[String(platform || "")];
  if (!Number.isInteger(numericTabId) || !file) throw new Error("当前页面不支持网络资料识别");
  await chrome.scripting.executeScript({
    target: { tabId: numericTabId },
    world: "MAIN",
    files: platform === "douyin" ? DOUYIN_MAIN_BRIDGE_FILES : [file]
  });
  return { ok: true, platform, installed: true };
}

async function syncDouyinEarlyBridgeRegistration(accepted = null) {
  if (typeof chrome.scripting?.getRegisteredContentScripts !== "function"
      || typeof chrome.scripting?.registerContentScripts !== "function"
      || typeof chrome.scripting?.unregisterContentScripts !== "function") return false;
  const enabled = typeof accepted === "boolean" ? accepted : await hasCurrentDisclosureConsent();
  const registered = await chrome.scripting.getRegisteredContentScripts({ ids: [DOUYIN_EARLY_BRIDGE_ID] });
  if (!enabled) {
    if (registered.length) await chrome.scripting.unregisterContentScripts({ ids: [DOUYIN_EARLY_BRIDGE_ID] });
    return false;
  }
  if (!registered.length) {
    await chrome.scripting.registerContentScripts([{
      id: DOUYIN_EARLY_BRIDGE_ID,
      matches: ["https://www.douyin.com/*"],
      js: DOUYIN_MAIN_BRIDGE_FILES,
      runAt: "document_start",
      world: "MAIN",
      persistAcrossSessions: true
    }]);
  }
  return true;
}

async function disableMainBridgesForSupportedTabs() {
  let tabs = [];
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      tabs = await chrome.tabs.query({});
      break;
    } catch (_error) {
      if (attempt === 0) await new Promise((resolve) => setTimeout(resolve, 180));
    }
  }
  const supportedTabs = tabs.filter((tab) => Number.isInteger(tab.id) && RuntimePolicy.platformForPageUrl(tab.url));
  const reloads = supportedTabs.map(async (tab) => {
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        await chrome.tabs.reload(tab.id);
        return true;
      } catch (_error) {
        if (attempt === 0) await new Promise((resolve) => setTimeout(resolve, 180));
      }
    }
    console.warn(`BrandBAI consent withdrawal could not reload supported tab ${tab.id}`);
    return false;
  });
  const bestEffortTeardown = supportedTabs.map((tab) => chrome.scripting.executeScript({
      target: { tabId: tab.id },
      world: "MAIN",
      func: () => {
        for (const eventName of [
          "BRANDBAI_DOUYIN_DISABLE_BRIDGE",
          "BRANDBAI_TIKTOK_DISABLE_BRIDGE",
          "BRANDBAI_TMALL_DISABLE_BRIDGE"
        ]) {
          try { window.dispatchEvent(new Event(eventName)); } catch (_error) { /* best-effort one-way disable */ }
        }
        const restore = (target, key) => {
          try {
            const current = target?.[key];
            const original = current?.__brandbaiOriginal;
            if (typeof original === "function") target[key] = original;
          } catch (_error) {
            // Best-effort restoration; the named teardown below clears caches and listeners.
          }
        };
        restore(window, "fetch");
        restore(window.Response?.prototype, "json");
        restore(window.Response?.prototype, "text");
        restore(window.XMLHttpRequest?.prototype, "open");
        restore(window.XMLHttpRequest?.prototype, "send");
        for (const name of [
          "__BRANDBAI_DOUYIN_BRIDGE_TEARDOWN__",
          "__BRANDBAI_TIKTOK_BRIDGE_TEARDOWN__",
          "__BRANDBAI_TMALL_MEDIA_BRIDGE_TEARDOWN__"
        ]) {
          try {
            if (typeof window[name] === "function") window[name]();
          } catch (_error) {
            // Best-effort privacy teardown in the page's MAIN world.
          }
        }
      }
    }).catch(() => null));
  // A supported website controls its own MAIN world and can tamper with page
  // events or wrapper globals. Reloading is the only reliable way to discard
  // every current and legacy bridge closure after consent is withdrawn.
  await Promise.all([...reloads, ...bestEffortTeardown]);
}

async function cleanupActiveDownloadsAfterConsentWithdrawal(options = {}) {
  // Start the reliable page reset before any storage, download or offscreen
  // cleanup can stall. The rest of cleanup is deliberately independent.
  const bridgeReset = options.reloadTabs !== false
    ? disableMainBridgesForSupportedTabs().catch(() => {})
    : Promise.resolve();
  const stored = await chrome.storage.local.get(null).catch(() => ({}));
  const keysToRemove = [];
  const jobIds = new Set();
  const downloadIds = [];
  for (const [key, value] of Object.entries(stored || {})) {
    if (key.startsWith("brandbai_batch_download_")) {
      keysToRemove.push(key);
      const downloadId = Number(key.slice("brandbai_batch_download_".length));
      if (Number.isInteger(downloadId)) downloadIds.push(downloadId);
      if (value?.jobId) jobIds.add(String(value.jobId));
    }
    if (key.startsWith("brandbai_batch_job_")) {
      keysToRemove.push(key);
      if (value?.jobId) jobIds.add(String(value.jobId));
    }
    if (key.startsWith("brandbai_active_batch_job_")) keysToRemove.push(key);
  }
  await Promise.all(downloadIds.map(async (downloadId) => {
    const [item] = await chrome.downloads.search({ id: downloadId }).catch(() => []);
    if (item && item.state === "in_progress") await chrome.downloads.cancel(downloadId).catch(() => {});
    await chrome.downloads.erase({ id: downloadId }).catch(() => {});
  }));
  await Promise.all(Array.from(consentBoundDownloadIds).map(async (downloadId) => {
    await chrome.downloads.cancel(downloadId).catch(() => {});
    await chrome.downloads.erase({ id: downloadId }).catch(() => {});
    consentBoundDownloadIds.delete(downloadId);
  }));
  const preparedRemoteJobIds = Array.from(new Set(preparedRemoteDownloadJobs.values()));
  preparedRemoteDownloadJobs.clear();
  await Promise.all(preparedRemoteJobIds.map((jobId) => sendOffscreenMessage(
    "OFFSCREEN_CLEANUP_REMOTE",
    { jobId }
  ).catch(() => {})));
  await Promise.race([
    sendOffscreenMessage("OFFSCREEN_REVOKE_CONSENT", { jobIds: Array.from(jobIds) }).catch(() => {}),
    new Promise((resolve) => setTimeout(resolve, 2000))
  ]);
  if (keysToRemove.length) await chrome.storage.local.remove(Array.from(new Set(keysToRemove))).catch(() => {});
  await bridgeReset;
}

async function startConsentBoundDownload(options) {
  const epoch = await beginConsentOperation();
  const downloadId = await chrome.downloads.download(options);
  consentBoundDownloadIds.add(downloadId);
  try {
    await assertConsentOperation(epoch);
  } catch (error) {
    await chrome.downloads.cancel(downloadId).catch(() => {});
    await chrome.downloads.removeFile(downloadId).catch(() => {});
    await chrome.downloads.erase({ id: downloadId }).catch(() => {});
    consentBoundDownloadIds.delete(downloadId);
    throw error;
  }
  return downloadId;
}

function batchDownloadStorageKey(downloadId) {
  return `brandbai_batch_download_${downloadId}`;
}

function batchJobStorageKey(jobId) {
  return `brandbai_batch_job_${jobId}`;
}

function activeBatchJobStorageKey(tabId) {
  return `brandbai_active_batch_job_${tabId}`;
}

async function getBatchJob(jobId) {
  if (!jobId) return null;
  const key = batchJobStorageKey(jobId);
  const stored = await chrome.storage.local.get(key);
  return stored[key] || null;
}

function serializeBatchJobStorage(operation) {
  const run = batchJobStorageQueue.then(operation, operation);
  batchJobStorageQueue = run.catch(() => {});
  return run;
}

async function writeBatchJobUnlocked(job, options = {}) {
  if (!job?.jobId || !Number.isInteger(Number(job.tabId))) return job;
  const epoch = await beginConsentOperation();
  const normalized = { ...job, tabId: Number(job.tabId), updatedAt: new Date().toISOString() };
  const activeKey = activeBatchJobStorageKey(normalized.tabId);
  const active = await chrome.storage.local.get(activeKey);
  const values = { [batchJobStorageKey(normalized.jobId)]: normalized };
  if (options.claimActive || !active[activeKey] || active[activeKey] === normalized.jobId) {
    values[activeKey] = normalized.jobId;
  }
  await consentStorageSet(values, epoch);
  return normalized;
}

async function putBatchJob(job) {
  return serializeBatchJobStorage(() => writeBatchJobUnlocked(job));
}

async function updateBatchJob(jobId, patch) {
  return serializeBatchJobStorage(async () => {
    const current = await getBatchJob(jobId);
    if (!current) return null;
    return writeBatchJobUnlocked({ ...current, ...patch, jobId: current.jobId, tabId: current.tabId });
  });
}

async function transitionBatchJob(jobId, allowedStatuses, patch) {
  return serializeBatchJobStorage(async () => {
    const current = await getBatchJob(jobId);
    if (!current || !allowedStatuses.has(current.status)) return current;
    return writeBatchJobUnlocked({ ...current, ...patch, jobId: current.jobId, tabId: current.tabId });
  });
}

async function registerBatchJob(job) {
  return serializeBatchJobStorage(async () => {
    const tabId = Number(job?.tabId);
    if (!job?.jobId || !Number.isInteger(tabId)) throw new Error("批量任务缺少有效页面");
    const existing = await activeBatchJobForTab(tabId);
    if (existing && ACTIVE_BATCH_JOB_STATUSES.has(existing.status)) {
      throw new Error("当前页面已有资料包任务正在进行，请先等待完成或在任务卡中处理");
    }
    return writeBatchJobUnlocked({ ...job, tabId, status: "starting", resumable: false }, { claimActive: true });
  });
}

async function activeBatchJobForTab(tabId) {
  if (!Number.isInteger(Number(tabId))) return null;
  const key = activeBatchJobStorageKey(Number(tabId));
  const stored = await chrome.storage.local.get(key);
  return stored[key] ? getBatchJob(stored[key]) : null;
}

async function dismissBatchJob(tabId, jobId) {
  await serializeBatchJobStorage(async () => {
    const job = await getBatchJob(jobId);
    if (!job) return;
    if (!["finished", "completed_with_gaps", "partial_exported", "failed", "interrupted"].includes(job.status)) {
      throw new Error("任务仍在进行，请先暂停或等待完成");
    }
    const actualTabId = Number(tabId || job.tabId);
    const activeKey = activeBatchJobStorageKey(actualTabId);
    const active = await chrome.storage.local.get(activeKey);
    const keys = [batchJobStorageKey(jobId)];
    if (active[activeKey] === jobId) keys.push(activeKey);
    await chrome.storage.local.remove(keys);
  });
  sendOffscreenMessage("OFFSCREEN_CLEANUP_ZIP", { jobId }).catch(() => {});
  return true;
}

async function clearPausedBatchJob(tabId, jobId) {
  const job = await getBatchJob(jobId);
  if (!job) return true;
  if (job.status !== "paused") throw new Error("请先暂停批量任务，再清空本次下载进度");
  await ensureOffscreenReady();
  const cleaned = await sendOffscreenMessage("OFFSCREEN_CLEANUP_ZIP", { jobId });
  if (!cleaned?.cleaned) throw new Error(cleaned?.error || "临时下载文件清理失败，请稍后重试");
  await serializeBatchJobStorage(async () => {
    const actualTabId = Number(tabId || job.tabId);
    const activeKey = activeBatchJobStorageKey(actualTabId);
    const active = await chrome.storage.local.get(activeKey);
    const keys = [batchJobStorageKey(jobId)];
    if (active[activeKey] === jobId) keys.push(activeKey);
    await chrome.storage.local.remove(keys);
  });
  publicBatchMessage("BATCH_ZIP_CLEARED", { jobId, tabId: Number(tabId || job.tabId) });
  return true;
}

async function handleInstalled(details = {}) {
  await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  if (details.reason !== "update") return;
  const storedConsent = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys()).catch(() => ({}));
  const hasCurrentConsent = RuntimePolicy.isCurrentConsent(storedConsent);
  if (!hasCurrentConsent) {
    pendingConsentMutations += 1;
    invalidateConsentOperations();
    try {
      await chrome.storage.local.remove(RuntimePolicy.consentStorageKeys()).catch(() => {});
      adoptConsentRevision({});
    } finally {
      pendingConsentMutations = Math.max(0, pendingConsentMutations - 1);
    }
  }
  // The published 0.7.2 build injected an older MAIN-world bridge that cannot
  // understand the current one-way disable signal. Reload supported tabs as
  // soon as the old consent is invalidated so no legacy wrapper survives the
  // extension update in an already-open page.
  await disableMainBridgesForSupportedTabs();
  if (!hasCurrentConsent) await cleanupActiveDownloadsAfterConsentWithdrawal({ reloadTabs: false });
}

chrome.runtime.onInstalled.addListener((details) => {
  handleInstalled(details).then(() => replayStoredBatchDownloadReceipts()).catch(() => {});
});

chrome.runtime.onStartup.addListener(() => {
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  replayStoredBatchDownloadReceipts().catch(() => {});
});

function openDatabase() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(TASK_STORE)) {
        const tasks = db.createObjectStore(TASK_STORE, { keyPath: "id" });
        tasks.createIndex("tabId", "tabId", { unique: false });
        tasks.createIndex("updatedAt", "updatedAt", { unique: false });
      }
      if (!db.objectStoreNames.contains(COMMENT_STORE)) {
        const comments = db.createObjectStore(COMMENT_STORE, { keyPath: "key" });
        comments.createIndex("taskId", "taskId", { unique: false });
        comments.createIndex("awemeId", "awemeId", { unique: false });
      }
      if (!db.objectStoreNames.contains(WORK_STORE)) {
        const works = db.createObjectStore(WORK_STORE, { keyPath: "key" });
        works.createIndex("tabId", "tabId", { unique: false });
        works.createIndex("awemeId", "awemeId", { unique: false });
        works.createIndex("contextKey", "contextKey", { unique: false });
      }
      if (!db.objectStoreNames.contains(TMALL_PRODUCT_STORE)) {
        const products = db.createObjectStore(TMALL_PRODUCT_STORE, { keyPath: "key" });
        products.createIndex("itemId", "itemId", { unique: true });
        products.createIndex("updatedAt", "updatedAt", { unique: false });
      }
      if (!db.objectStoreNames.contains(TMALL_REVIEW_STORE)) {
        const reviews = db.createObjectStore(TMALL_REVIEW_STORE, { keyPath: "key" });
        reviews.createIndex("itemId", "itemId", { unique: false });
        reviews.createIndex("reviewId", "reviewId", { unique: false });
      }
      if (!db.objectStoreNames.contains(TMALL_TASK_STORE)) {
        const tasks = db.createObjectStore(TMALL_TASK_STORE, { keyPath: "id" });
        tasks.createIndex("tabId", "tabId", { unique: false });
        tasks.createIndex("itemId", "itemId", { unique: false });
        tasks.createIndex("updatedAt", "updatedAt", { unique: false });
      }
      // Additive schema only: product reviews never share work-comment or Tmall records.
      if (!db.objectStoreNames.contains(DOUYIN_COMMERCE_REVIEW_TASK_STORE)) {
        const tasks = db.createObjectStore(DOUYIN_COMMERCE_REVIEW_TASK_STORE, { keyPath: "id" });
        tasks.createIndex("tabId", "tabId", { unique: false });
        tasks.createIndex("updatedAt", "updatedAt", { unique: false });
      }
      if (!db.objectStoreNames.contains(DOUYIN_COMMERCE_REVIEW_STORE)) {
        const reviews = db.createObjectStore(DOUYIN_COMMERCE_REVIEW_STORE, { keyPath: "key" });
        reviews.createIndex("taskId", "taskId", { unique: false });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function transaction(storeNames, mode, operation, expectedEpoch = null) {
  const consentBound = mode === "readwrite" && Number.isInteger(expectedEpoch);
  if (consentBound) await assertConsentOperation(expectedEpoch);
  const db = await openDatabase();
  try {
    if (consentBound) await assertConsentOperation(expectedEpoch);
  } catch (error) {
    db.close();
    throw error;
  }
  return new Promise((resolve, reject) => {
    let tx;
    try {
      tx = db.transaction(storeNames, mode);
    } catch (error) {
      db.close();
      reject(error);
      return;
    }
    if (consentBound) activeConsentTransactions.add(tx);
    const stores = Object.fromEntries(storeNames.map((name) => [name, tx.objectStore(name)]));
    let result;
    try {
      if (consentBound) assertConsentEpoch(expectedEpoch);
      result = operation(stores, tx);
    } catch (error) {
      tx.abort();
      db.close();
      activeConsentTransactions.delete(tx);
      reject(error);
      return;
    }
    tx.oncomplete = () => {
      db.close();
      activeConsentTransactions.delete(tx);
      try {
        if (consentBound) assertConsentEpoch(expectedEpoch);
        resolve(result);
      } catch (error) {
        reject(error);
      }
    };
    tx.onerror = () => {
      db.close();
      activeConsentTransactions.delete(tx);
      reject(tx.error);
    };
    tx.onabort = () => {
      db.close();
      activeConsentTransactions.delete(tx);
      reject(tx.error || new Error("IndexedDB transaction aborted"));
    };
  });
}

async function consentTransaction(storeNames, operation, expectedEpoch = null) {
  const epoch = Number.isInteger(expectedEpoch) ? expectedEpoch : await beginConsentOperation();
  return transaction(storeNames, "readwrite", operation, epoch);
}

function requestValue(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function transactionCompletion(tx) {
  return new Promise((resolve, reject) => {
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error || new Error("IndexedDB transaction aborted"));
  });
}

function activeTaskStorageKey(tabId) {
  return `brandbai_active_task_${tabId}`;
}

async function getTask(taskId) {
  const db = await openDatabase();
  try {
    return await requestValue(db.transaction(TASK_STORE, "readonly").objectStore(TASK_STORE).get(taskId));
  } finally {
    db.close();
  }
}

async function putTask(task) {
  const epoch = await beginConsentOperation();
  await consentTransaction([TASK_STORE], ({ tasks }) => tasks.put(task), epoch);
  return task;
}

async function activeTaskForTab(tabId) {
  if (!Number.isInteger(tabId)) return null;
  const key = activeTaskStorageKey(tabId);
  const stored = await chrome.storage.local.get(key);
  const taskId = stored[key];
  const task = taskId ? await getTask(taskId) : null;
  return task?.dismissedAt ? null : task;
}

async function listAllTasks() {
  const db = await openDatabase();
  try {
    return await requestValue(db.transaction(TASK_STORE, "readonly").objectStore(TASK_STORE).getAll());
  } finally {
    db.close();
  }
}

async function taskForContext(tabId, awemeId) {
  const active = await activeTaskForTab(tabId);
  if (active && (!awemeId || active.awemeId === awemeId)) return active;
  const normalizedAwemeId = Model.asText(awemeId);
  if (!normalizedAwemeId) return active;
  const resumableStatuses = new Set(["running", "paused", "stopped", "interrupted"]);
  const candidates = (await listAllTasks())
    .filter((task) => task.awemeId === normalizedAwemeId)
    .sort((left, right) => String(right.updatedAt || "").localeCompare(String(left.updatedAt || "")));
  const latest = candidates[0] || null;
  return latest && !latest.dismissedAt && resumableStatuses.has(latest.status) ? latest : null;
}

async function startTask(message, sender = {}) {
  const tabId = Number(message.tabId || (sender.tab && sender.tab.id));
  if (!Number.isInteger(tabId)) throw new Error("没有找到当前内容标签页");
  const platform = RuntimePolicy.platformForPageUrl(message.sourceUrl);
  if (!new Set(["douyin", "tiktok"]).has(platform)) throw new Error("当前不是受支持的抖音或 TikTok 页面");
  const awemeId = Model.awemeIdFromUrl(message.sourceUrl);
  if (!awemeId) throw new Error("当前不是支持的视频或图文详情页");
  const now = new Date().toISOString();
  const task = {
    id: crypto.randomUUID(),
    tabId,
    awemeId,
    platform,
    sourceUrl: Model.asText(message.sourceUrl),
    sourceTitle: Model.asText(message.sourceTitle),
    sourceAuthor: Model.asText(message.sourceAuthor),
    autoExport: Boolean(message.autoExport),
    status: "running",
    completeness: "collecting",
    doneReason: "",
    commentCount: 0,
    responseCount: 0,
    domFallbackCount: 0,
    nextSequence: 1,
    terminalKnown: false,
    hasMore: null,
    cursor: "",
    pageCommentCount: TiktokModel.countOrNull(message.pageCommentCount),
    panelCommentCount: null,
    loadedFirstLevelCount: 0,
    unexpandedReplyCount: 0,
    surfaceAvailable: false,
    pageState: Model.asText(message.pageState || "unknown"),
    scrollRounds: 0,
    idleRounds: 0,
    reachedVisibleEnd: false,
    startedAt: now,
    updatedAt: now,
    finishedAt: ""
  };
  await putTask(task);
  await consentStorageSet({ [activeTaskStorageKey(tabId)]: task.id });
  return task;
}

async function resumeTask(message, sender = {}) {
  const tabId = Number(message.tabId || (sender.tab && sender.tab.id));
  if (!Number.isInteger(tabId)) throw new Error("没有找到当前抖音标签页");
  const task = await getTask(Model.asText(message.taskId));
  if (!task) throw new Error("没有找到可继续的评论任务");
  if (!["paused", "stopped", "interrupted"].includes(task.status)) {
    throw new Error(task.status === "finished" ? "本次评论已下载完成，请重新开始" : "当前任务无法继续");
  }
  const awemeId = Model.awemeIdFromUrl(message.sourceUrl || task.sourceUrl);
  if (!awemeId || awemeId !== task.awemeId) throw new Error("请返回原作品页面后继续下载");
  const now = new Date().toISOString();
  task.tabId = tabId;
  task.sourceUrl = Model.asText(message.sourceUrl || task.sourceUrl);
  task.status = "running";
  task.completeness = "collecting";
  task.doneReason = "";
  task.updatedAt = now;
  task.resumedAt = now;
  task.finishedAt = "";
  await putTask(task);
  await consentStorageSet({ [activeTaskStorageKey(tabId)]: task.id });
  notifyTaskUpdated(task);
  return task;
}

async function pauseTask(message, sender = {}) {
  const tabId = Number(message.tabId || (sender.tab && sender.tab.id));
  const task = message.taskId
    ? await getTask(Model.asText(message.taskId))
    : await activeTaskForTab(tabId);
  if (!task) throw new Error("没有找到正在下载的评论任务");
  if (task.status === "finished") return task;
  const now = new Date().toISOString();
  task.status = "paused";
  task.completeness = "partial_user_paused";
  task.doneReason = Model.asText(message.reason || "user_paused");
  task.updatedAt = now;
  task.pausedAt = now;
  task.finishedAt = "";
  await putTask(task);
  notifyTaskUpdated(task);
  return task;
}

async function upsertComments(task, records, sourceKind) {
  if (!records.length) return task;
  const epoch = await beginConsentOperation();
  const existingRows = await listComments(task.id);
  await assertConsentOperation(epoch);
  const existingByKey = new Map(existingRows.map((row) => [row.key, row]));
  const existingByFingerprint = new Map(
    existingRows.filter((row) => row.fingerprint).map((row) => [row.fingerprint, row])
  );
  const aliasTextKey = (row) => {
    const alias = String(row?.authorAlias || "");
    const normalizedText = String(row?.text || "")
      .normalize("NFKC")
      .toLowerCase()
      .replace(/\[[^\]]{1,16}\]/gu, "")
      .replace(/[^\p{L}\p{N}]+/gu, "") || "__symbol_only__";
    return alias ? `${alias}|${normalizedText}` : "";
  };
  const normalizedTextKey = (row) => String(row?.text || "")
    .normalize("NFKC")
    .toLowerCase()
    .replace(/\[[^\]]{1,16}\]/gu, "")
    .replace(/[^\p{L}\p{N}]+/gu, "") || "__symbol_only__";
  const existingByAliasText = new Map(
    existingRows.map((row) => [aliasTextKey(row), row]).filter(([key]) => key)
  );
  let inserted = 0;
  await consentTransaction([COMMENT_STORE], ({ comments: store }) => {
    for (const record of records) {
      assertConsentEpoch(epoch);
      const aliasCandidate = existingByAliasText.get(aliasTextKey(record));
      const aliasCandidateMayBeFallbackCopy = aliasCandidate && (
        !/^platform/.test(record.idSource || "")
        || !/^platform/.test(aliasCandidate.idSource || "")
      );
      const recordHasPlatformId = /^platform/.test(record.idSource || "");
      const uniqueOppositeSourceTextMatches = Array.from(existingByKey.values()).filter((candidate) => (
        normalizedTextKey(candidate) === normalizedTextKey(record)
        && /^platform/.test(candidate.idSource || "") !== recordHasPlatformId
      ));
      const uniqueTextCandidate = uniqueOppositeSourceTextMatches.length === 1 ? uniqueOppositeSourceTextMatches[0] : null;
      const existing = existingByKey.get(record.key)
        || (record.fingerprint ? existingByFingerprint.get(record.fingerprint) : null)
        || (aliasCandidateMayBeFallbackCopy ? aliasCandidate : null)
        || uniqueTextCandidate;
      if (existing) {
        const incomingHasPlatformId = recordHasPlatformId;
        const existingHasPlatformId = /^platform/.test(existing.idSource || "");
        const canonical = incomingHasPlatformId && !existingHasPlatformId ? record : existing;
        const merged = {
          ...existing,
          ...record,
          key: canonical.key,
          commentId: canonical.commentId,
          idSource: canonical.idSource,
          sequence: existing.sequence,
          createTime: record.createTime || existing.createTime || "",
          likeCount: Math.max(Number(existing.likeCount) || 0, Number(record.likeCount) || 0),
          replyCount: Math.max(Number(existing.replyCount) || 0, Number(record.replyCount) || 0),
          ipLabel: record.ipLabel || existing.ipLabel || "",
          source: existing.source === record.source
            ? existing.source
            : "browser_response+visible_dom_fallback"
        };
        if (merged.key !== existing.key) {
          store.delete(existing.key);
          existingByKey.delete(existing.key);
        }
        store.put(merged);
        existingByKey.set(merged.key, merged);
        if (merged.fingerprint) existingByFingerprint.set(merged.fingerprint, merged);
        if (aliasTextKey(merged)) existingByAliasText.set(aliasTextKey(merged), merged);
        continue;
      }
      const insertedRecord = { ...record, sequence: task.nextSequence };
      store.put(insertedRecord);
      existingByKey.set(record.key, insertedRecord);
      if (record.fingerprint) existingByFingerprint.set(record.fingerprint, insertedRecord);
      if (aliasTextKey(record)) existingByAliasText.set(aliasTextKey(record), insertedRecord);
      task.nextSequence += 1;
      inserted += 1;
      if (sourceKind === "dom") task.domFallbackCount += 1;
    }
  }, epoch);
  task.commentCount += inserted;
  return task;
}

function serializeCapture(operation, { requireConsent = true } = {}) {
  const queued = captureWriteQueue.catch(() => {}).then(async () => {
    if (requireConsent) await requireCurrentDisclosureConsent();
    return operation();
  });
  captureWriteQueue = queued.catch(() => {});
  return queued;
}

function pageContextStorageKey(tabId) {
  return `brandbai_page_context_${tabId}`;
}

function contextKeyForPage(page) {
  if (/^https:\/\/www\.douyin\.com\//i.test(WorkModel.asText(page?.url))) {
    return DouyinPageModel.contextKey({
      surface: page?.surface,
      shell: page?.shell,
      searchOrigin: page?.searchOrigin,
      creatorId: page?.creatorId,
      keyword: page?.keyword,
      resultType: page?.resultType,
      searchMode: page?.searchMode,
      workId: page?.awemeId,
      surfaceInstance: page?.surfaceInstance
    });
  }
  return `${WorkModel.asText(page?.contextType || page?.pageType)}|${WorkModel.asText(page?.contextUrl || page?.url)}`;
}

function workDocumentMeta(page, sender) {
  return {
    documentId: WorkModel.asText(sender?.documentId),
    documentToken: WorkModel.asText(page?.documentToken),
    documentStartedAt: Math.max(0, Number(page?.documentStartedAt) || 0)
  };
}

function sameWorkDocument(previous, incoming) {
  if (!previous || !incoming) return false;
  if (previous.documentId && incoming.documentId) return previous.documentId === incoming.documentId;
  if (previous.documentToken && incoming.documentToken) return previous.documentToken === incoming.documentToken;
  return false;
}

function staleWorkDocument(previous, incoming) {
  if (!previous || !incoming || sameWorkDocument(previous, incoming)) return false;
  return Boolean(previous.documentStartedAt && incoming.documentStartedAt
    && incoming.documentStartedAt < previous.documentStartedAt);
}

function pageContextRecord(tabId, page, contextKey, documentMeta, previous = null, resetAppliedAt = null, generation = "") {
  const sameDocument = sameWorkDocument(previous, documentMeta);
  return {
    tabId,
    contextKey,
    contextType: WorkModel.asText(page.contextType || page.pageType),
    contextUrl: WorkModel.asText(page.contextUrl || page.url),
    pageUrl: WorkModel.asText(page.url),
    keyword: WorkModel.asText(page.keyword),
    generation: WorkModel.asText(generation || previous?.generation),
    ...documentMeta,
    resetAppliedAt: resetAppliedAt === null
      ? (sameDocument ? WorkModel.asText(previous?.resetAppliedAt) : "")
      : resetAppliedAt,
    updatedAt: new Date().toISOString()
  };
}

async function validateWorkCaptureContext(message, sender) {
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) return { ok: false, tabId, reason: "missing_tab" };
  const page = message.page || {};
  const expectedContextKey = contextKeyForPage(page);
  const suppliedContextKey = WorkModel.asText(message.contextKey);
  if (suppliedContextKey && suppliedContextKey !== expectedContextKey) {
    return { ok: false, tabId, expectedContextKey, suppliedContextKey, reason: "page_context_mismatch" };
  }
  if (!suppliedContextKey) return { ok: true, tabId, expectedContextKey, suppliedContextKey };
  const storageKey = pageContextStorageKey(tabId);
  const stored = await chrome.storage.local.get(storageKey);
  const activeContext = stored[storageKey];
  const activeContextKey = WorkModel.asText(activeContext?.contextKey);
  const suppliedGeneration = WorkModel.asText(message.generation);
  const activeGeneration = WorkModel.asText(activeContext?.generation);
  const documentMeta = workDocumentMeta(page, sender);
  if (staleWorkDocument(activeContext, documentMeta)) {
    return { ok: false, tabId, expectedContextKey, suppliedContextKey, activeContextKey, reason: "stale_document" };
  }
  if (activeContextKey && activeContextKey !== suppliedContextKey) {
    return { ok: false, tabId, expectedContextKey, suppliedContextKey, activeContextKey, reason: "stale_context" };
  }
  if (suppliedGeneration && activeGeneration && suppliedGeneration !== activeGeneration) {
    return { ok: false, tabId, expectedContextKey, suppliedContextKey, activeContextKey, reason: "stale_generation" };
  }
  return { ok: true, tabId, expectedContextKey, suppliedContextKey, activeContextKey, documentMeta };
}

async function deleteWorksForTab(tabId, expectedEpoch = null) {
  const remove = async (store) => {
    const index = store.index("tabId");
    await new Promise((resolve, reject) => {
      const request = index.openKeyCursor(IDBKeyRange.only(tabId));
      request.onsuccess = () => {
        const cursor = request.result;
        if (!cursor) return resolve();
        if (Number.isInteger(expectedEpoch)) assertConsentEpoch(expectedEpoch);
        store.delete(cursor.primaryKey);
        cursor.continue();
      };
      request.onerror = () => reject(request.error);
    });
  };
  if (Number.isInteger(expectedEpoch)) {
    await consentTransaction([WORK_STORE], ({ works }) => remove(works), expectedEpoch);
  } else {
    await transaction([WORK_STORE], "readwrite", ({ works }) => remove(works));
  }
}

async function syncPageContext(message, sender) {
  const epoch = await beginConsentOperation();
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) throw new Error("没有找到当前内容标签页");
  const page = message.page || {};
  const contextKey = contextKeyForPage(page);
  const suppliedContextKey = WorkModel.asText(message.contextKey);
  if (suppliedContextKey && suppliedContextKey !== contextKey) {
    return { tabId, contextKey, ignored: true, staleContext: true };
  }
  const storageKey = pageContextStorageKey(tabId);
  const stored = await chrome.storage.local.get(storageKey);
  const previous = stored[storageKey];
  const suppliedGeneration = WorkModel.asText(message.generation);
  const documentMeta = workDocumentMeta(page, sender);
  if (staleWorkDocument(previous, documentMeta)) {
    return { tabId, contextKey, ignored: true, staleContext: true, staleDocument: true };
  }
  const sameDocument = sameWorkDocument(previous, documentMeta);
  const contextChanged = Boolean(previous?.contextKey && previous.contextKey !== contextKey);
  const generationChanged = Boolean(suppliedGeneration && previous?.generation
    && previous.generation !== suppliedGeneration);
  const documentChanged = Boolean(previous && !sameDocument
    && (previous.documentId || previous.documentToken)
    && (documentMeta.documentId || documentMeta.documentToken));
  const clearedForNewScope = contextChanged || documentChanged || generationChanged;
  if (clearedForNewScope) {
    // A new document or search generation owns a new candidate catalog. Never
    // carry the prior generation's rendered membership into it, even when the
    // keyword is identical after a refresh.
    await deleteWorksForTab(tabId, epoch);
  }
  const context = pageContextRecord(
    tabId,
    page,
    contextKey,
    documentMeta,
    previous,
    clearedForNewScope ? new Date().toISOString() : null,
    suppliedGeneration
  );
  await consentStorageSet({ [storageKey]: context }, epoch);
  // Bind this extension's tab-specific side panel before the user clicks the
  // page launcher. The later open() call can then use the original click
  // gesture only for opening, even when another extension previously owned
  // the browser's visible side panel.
  await chrome.sidePanel.setOptions({
    tabId,
    path: "sidepanel.html",
    enabled: true
  }).catch(() => {});
  return context;
}

async function resetWorksForTab(message, sender) {
  const epoch = await beginConsentOperation();
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) throw new Error("没有找到当前内容标签页");
  const page = message.page || {};
  const contextKey = contextKeyForPage(page);
  const suppliedContextKey = WorkModel.asText(message.contextKey);
  if (suppliedContextKey && suppliedContextKey !== contextKey) {
    return { tabId, cleared: 0, ignored: true, staleContext: true };
  }
  const storageKey = pageContextStorageKey(tabId);
  const stored = await chrome.storage.local.get(storageKey);
  const previous = stored[storageKey];
  const suppliedGeneration = WorkModel.asText(message.generation);
  const documentMeta = workDocumentMeta(page, sender);
  if (staleWorkDocument(previous, documentMeta)) {
    return { tabId, cleared: 0, ignored: true, staleContext: true, staleDocument: true };
  }
  const manualReset = message.reason === "manual_refresh";
  const sameStoredContext = previous?.contextKey === contextKey
    && sameWorkDocument(previous, documentMeta)
    && (!suppliedGeneration || previous?.generation === suppliedGeneration)
    && previous.resetAppliedAt;
  if (sameStoredContext) {
    // Search refresh is a visual recalibration, not a destructive scope reset.
    // Keep the last complete candidate set until the newly rendered cards can
    // be matched to stable work ids. A weak/early DOM snapshot must never turn
    // a valid search list into zero rows.
    if (manualReset && WorkModel.asText(page.contextType || page.pageType) === "search") {
      return {
        tabId,
        cleared: 0,
        preserved: true,
        refreshMode: "recalibrate",
        context: previous
      };
    }
    if (!manualReset) return { tabId, cleared: 0, reused: true, context: previous };
  }
  const previousCount = (await readWorksForTab(tabId)).length;
  await assertConsentOperation(epoch);
  await deleteWorksForTab(tabId, epoch);
  const context = pageContextRecord(
    tabId,
    page,
    contextKey,
    documentMeta,
    previous,
    new Date().toISOString(),
    suppliedGeneration
  );
  await consentStorageSet({ [storageKey]: context }, epoch);
  chrome.runtime.sendMessage({ type: "WORKS_RESET", tabId }).catch(() => {});
  return { tabId, cleared: previousCount, hardReset: true, context };
}

async function readWorksForTab(tabId) {
  if (!Number.isInteger(tabId)) return [];
  const db = await openDatabase();
  try {
    const tx = db.transaction(WORK_STORE, "readonly");
    return await requestValue(tx.objectStore(WORK_STORE).index("tabId").getAll(tabId));
  } finally {
    db.close();
  }
}

async function listWorks(tabId, requestedAwemeId = "") {
  const allWorks = await readWorksForTab(tabId);
  const reliable = WorkModel.orderByPagePosition(WorkModel.reliableWorks(allWorks));
  const requestedId = WorkModel.asText(requestedAwemeId);
  if (!/^\d{8,}$/.test(requestedId)) return reliable;
  const current = allWorks.find((work) => WorkModel.workIdentityIds(work).includes(requestedId));
  if (!current || reliable.some((work) => WorkModel.workIdentityIds(work).includes(requestedId))) return reliable;
  return [current, ...reliable];
}

function workIdentityIndex(works) {
  const index = new Map();
  for (const work of works || []) {
    for (const id of WorkModel.workIdentityIds(work)) if (!index.has(id)) index.set(id, work);
  }
  return index;
}

async function upsertWorks(tabId, context, works, options = {}) {
  if (!works.length) return { inserted: 0, total: (await listWorks(tabId)).length };
  const epoch = await beginConsentOperation();
  const storedExistingRows = await readWorksForTab(tabId);
  await assertConsentOperation(epoch);
  const resetSearchRenderedEvidence = options.resetSearchVisualOrder === true
    && context.contextType === "search";
  const existingRows = resetSearchRenderedEvidence
    ? WorkModel.clearSearchRenderedEvidence(storedExistingRows, context.contextType)
    : storedExistingRows;
  const existing = new Map(existingRows.map((work) => [work.awemeId, work]));
  const existingByIdentity = workIdentityIndex(existingRows);
  const stabilizedWorks = WorkModel.stabilizeSearchVisualRanks(
    existingRows,
    works,
    context.contextType,
    { reset: resetSearchRenderedEvidence }
  );
  let inserted = 0;
  await consentTransaction([WORK_STORE], ({ works: store }) => {
    if (resetSearchRenderedEvidence) {
      for (const row of existingRows) store.put({ ...row, updatedAt: new Date().toISOString() });
    }
    for (const work of stabilizedWorks) {
      assertConsentEpoch(epoch);
      if (!work?.awemeId) continue;
      const previous = WorkModel.workIdentityIds(work)
        .map((id) => existingByIdentity.get(id))
        .find(Boolean) || existing.get(work.awemeId);
      const merged = WorkModel.mergeWork(previous, work);
      const stableId = previous?.awemeId || work.awemeId;
      merged.awemeId = stableId;
      merged.tabId = tabId;
      merged.contextKey = context.contextKey;
      merged.key = `${tabId}:${stableId}`;
      merged.updatedAt = new Date().toISOString();
      store.put(merged);
      existing.set(stableId, merged);
      for (const id of WorkModel.workIdentityIds(merged)) existingByIdentity.set(id, merged);
      if (!previous) inserted += 1;
    }
  }, epoch);
  chrome.runtime.sendMessage({ type: "WORKS_UPDATED", tabId, count: existing.size }).catch(() => {});
  return { inserted, total: existing.size };
}

function serializeWorkCapture(operation) {
  const queued = workWriteQueue.catch(() => {}).then(async () => {
    await requireCurrentDisclosureConsent();
    let timeoutId = 0;
    const work = Promise.resolve().then(operation);
    const timeout = new Promise((_, reject) => {
      timeoutId = setTimeout(() => reject(new Error("作品识别保存超时，请稍后重试")), WORK_WRITE_TIMEOUT_MS);
    });
    try {
      return await Promise.race([work, timeout]);
    } finally {
      clearTimeout(timeoutId);
    }
  });
  workWriteQueue = queued.catch(() => {});
  return queued;
}

async function handleWorkPayload(message, sender) {
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) return { ignored: true };
  const page = message.page || {};
  const contextGuard = await validateWorkCaptureContext(message, sender);
  if (!contextGuard.ok) return { ignored: true, staleContext: true, reason: contextGuard.reason };
  const context = await syncPageContext({ page, tabId, contextKey: message.contextKey, generation: message.generation }, sender);
  if (context?.ignored) return { ignored: true, staleContext: true };
  const model = page.platform === "tiktok" ? TiktokModel : WorkModel;
  const isVisibleGridPayload = page.platform !== "tiktok"
    && String(message.url || "").includes("/brandbai/visible-react-discovery");
  let resetSearchVisualOrder = false;
  if (isVisibleGridPayload) {
    try {
      const visiblePayloadUrl = new URL(String(message.url || ""));
      const embeddedContextKey = WorkModel.asText(visiblePayloadUrl.searchParams.get("context_key"));
      if (embeddedContextKey && embeddedContextKey !== WorkModel.asText(message.contextKey)) {
        return { ignored: true, staleContext: true, reason: "embedded_context_mismatch" };
      }
      // The MAIN-world bridge is an early visible-card hint. It may race with a
      // later content-script measurement after the side panel changes the grid
      // width, so it may establish an initial order but must never reset an
      // already calibrated visual order. CAPTURE_SEARCH_VISUALS is the only
      // authoritative reset path.
      resetSearchVisualOrder = false;
    } catch (_error) {
      resetSearchVisualOrder = false;
    }
  }
  let isOrderedSearchPayload = false;
  let orderedSearchItems = [];
  if (page.platform !== "tiktok" && (page.contextType || page.pageType) === "search" && !page.isOverlayWork) {
    try {
      const payloadUrl = new URL(String(message.url || ""));
      const requestKeyword = WorkModel.asText(payloadUrl.searchParams.get("keyword")).normalize("NFKC");
      const pageKeyword = WorkModel.asText(page.keyword).normalize("NFKC");
      const isFirstPartySearchPayload = payloadUrl.protocol === "https:"
        && payloadUrl.hostname === "www.douyin.com"
        && ["/aweme/v1/web/general/search/stream/", "/aweme/v1/web/general/search/single/", "/aweme/v1/web/search/item/"].includes(payloadUrl.pathname);
      if (isFirstPartySearchPayload && (!requestKeyword || !pageKeyword || requestKeyword !== pageKeyword)) {
        return { ignored: true, staleContext: true, reason: "search_keyword_mismatch" };
      }
      isOrderedSearchPayload = isFirstPartySearchPayload;
      if (isOrderedSearchPayload) {
        orderedSearchItems = WorkModel.findSearchResultWorkItems(message.payload, { maxItems: 500 });
        isOrderedSearchPayload = orderedSearchItems.length > 0;
      }
    } catch (_error) {
      isOrderedSearchPayload = false;
    }
  }
  const nestedSearchItems = isOrderedSearchPayload
    ? model.findWorkItems(message.payload, { maxItems: 500 })
    : [];
  const orderedIds = new Set(orderedSearchItems.flatMap((item) => WorkModel.workIdentityIds(item)));
  const rawItems = isOrderedSearchPayload
    ? [...orderedSearchItems, ...nestedSearchItems.filter((item) => !WorkModel.workIdentityIds(item).some((id) => orderedIds.has(id)))]
    : model.findWorkItems(message.payload, { maxItems: 500 });
  let works = rawItems.map((item, index) => model.normalizeWork(item, {
    pageUrl: page.url,
    pageType: page.contextType || page.pageType,
    keyword: page.keyword,
    searchTab: page.searchTab,
    rank: Number(page.sourceRank) || (isOrderedSearchPayload && index >= orderedSearchItems.length ? 0 : index + 1),
    searchSourceRank: isOrderedSearchPayload && index < orderedSearchItems.length ? index + 1 : 0,
    // Search membership and order have one commit path: CAPTURE_SEARCH_VISUALS.
    // Network, DOM and MAIN-world bridge rows are candidate metadata only.
    visualGridRank: isVisibleGridPayload && (page.contextType || page.pageType) !== "search" ? index + 1 : 0,
    // Visible-card hints establish current membership and order, but may expose
    // only transient duration/like text. They must not outrank an already saved
    // first-party response for title, author, publish time or media metadata.
    // The same synthetic card hint can arrive through either internal discovery
    // endpoint. Its own marker is authoritative; coupling the downgrade to one
    // URL lets /brandbai/react-discovery misclassify a placeholder as network
    // metadata and replace a previously complete title.
    visibleCardHint: item?.__brandbaiVisibleCardHint === true,
    capturedAt: message.capturedAt,
    creatorSnapshot: page.creatorSnapshot,
    surfaceInstance: page.surfaceInstance
  })).filter(Boolean);
  if (page.isOverlayWork && /^\d{8,}$/.test(WorkModel.asText(page.awemeId))) {
    works = works.filter((work) => WorkModel.workIdentityIds(work).includes(WorkModel.asText(page.awemeId)));
  }
  if ((page.contextType || page.pageType) === "search" && !page.isOverlayWork
      && !isVisibleGridPayload && !isOrderedSearchPayload) {
    works = WorkModel.filterSearchEnrichment(
      await readWorksForTab(tabId),
      works,
      "search"
    );
  }
  if (!works.length) return { ignored: true, found: 0 };
  return {
    ignored: false,
    found: works.length,
    ...(await upsertWorks(tabId, context, works, { resetSearchVisualOrder }))
  };
}

async function handleSearchVisuals(message, sender) {
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) return { ignored: true };
  const page = message.page || {};
  if ((page.contextType || page.pageType) !== "search" || page.isOverlayWork) return { ignored: true };
  const contextGuard = await validateWorkCaptureContext(message, sender);
  if (!contextGuard.ok) return { ignored: true, staleContext: true, reason: contextGuard.reason };
  const context = await syncPageContext({ page, tabId, contextKey: message.contextKey, generation: message.generation }, sender);
  if (context?.ignored) return { ignored: true, staleContext: true };
  const existing = await readWorksForTab(tabId);
  const visuals = (message.visuals || []).slice(0, 500);
  const calibrated = WorkModel.matchSearchVisualWorks(existing, visuals);
  const decision = WorkModel.searchVisualCommitDecision(existing, calibrated, visuals.length);
  if (!decision.commit) {
    return {
      ignored: true,
      preserved: decision.previousVisualCount > 0 || existing.length > 0,
      found: decision.matchedCount,
      candidates: existing.length,
      calibration: decision
    };
  }
  return {
    ignored: false,
    found: calibrated.length,
    candidates: existing.length,
    calibration: decision,
    ...(await upsertWorks(tabId, context, calibrated, {
      resetSearchVisualOrder: message.resetOrder === true
    }))
  };
}

async function handleDomWorks(message, sender) {
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) return { ignored: true };
  const page = message.page || {};
  const contextGuard = await validateWorkCaptureContext(message, sender);
  if (!contextGuard.ok) return { ignored: true, staleContext: true, reason: contextGuard.reason };
  const context = await syncPageContext({ page, tabId, contextKey: message.contextKey, generation: message.generation }, sender);
  if (context?.ignored) return { ignored: true, staleContext: true };
  const model = page.platform === "tiktok" ? TiktokModel : WorkModel;
  const isSearchCandidate = page.platform !== "tiktok"
    && (page.contextType || page.pageType) === "search"
    && !page.isOverlayWork;
  const rawWorks = (Array.isArray(message.works) ? message.works : []).slice(0, 500);
  const containsCommerceDetail = rawWorks.some((item) => item?.commerce?.status === "detail_observed"
    || item?.commerce?.products?.some?.((product) => product?.observationStatus === "detail_observed"));
  if (containsCommerceDetail && String(message.collectorBuild || "") !== EXTENSION_VERSION) {
    return {
      ignored: true,
      staleCollector: true,
      found: 0,
      error: `插件已更新到 v${EXTENSION_VERSION}，当前抖音页面仍运行旧采集脚本；请刷新当前页面后重试`
    };
  }
  const works = rawWorks
    .map((item, index) => model.normalizeDomWork(isSearchCandidate ? { ...item, rank: 0 } : item, {
      pageUrl: page.url,
      pageType: page.contextType || page.pageType,
      keyword: page.keyword,
      searchTab: page.searchTab,
      rank: page.isOverlayWork || isSearchCandidate ? 0 : (item.rank || index + 1),
      capturedAt: message.capturedAt,
      creatorSnapshot: page.creatorSnapshot,
      surfaceInstance: page.surfaceInstance
    })).filter(Boolean);
  return { ignored: !works.length, found: works.length, ...(await upsertWorks(tabId, context, works)) };
}

function commentMessageMatchesTask(task, message) {
  if (!task) return false;
  // Douyin collection runs are explicit sessions. A delayed page response from
  // a cleared run must never be assigned to whichever task now owns the tab.
  if (task.platform === "douyin") {
    return Model.asText(message.taskId) === task.id
      && Model.asText(message.awemeId) === task.awemeId;
  }
  return (!message.taskId || Model.asText(message.taskId) === task.id)
    && (!message.awemeId || Model.asText(message.awemeId) === task.awemeId);
}

function douyinCommentCompletion(task, reason) {
  const saved = Math.max(0, Number(task.commentCount) || 0);
  const positiveEvidence = [task.pageCommentCount, task.panelCommentCount, task.loadedFirstLevelCount]
    .some((count) => Number(count) > 0);
  const terminal = (task.terminalKnown && task.hasMore === false)
    || ["source_exhausted", "source_empty"].includes(reason);
  if (saved === 0 && positiveEvidence) {
    return { complete: false, reason: "no_comments_captured", completeness: "failed_visible_surface" };
  }
  // A stationary scrollbar alone cannot establish an empty source.
  const explicitZero = [task.pageCommentCount, task.panelCommentCount]
    .some((count) => count !== null && count !== undefined && count !== "" && Number(count) === 0);
  const confirmedEmptyResponse = task.terminalKnown && task.hasMore === false && task.responseCount > 0;
  if (saved === 0 && terminal && !explicitZero && !confirmedEmptyResponse && reason !== "source_empty") {
    return { complete: false, reason: "no_comments_captured", completeness: "failed_visible_surface" };
  }
  return { complete: Boolean(terminal), reason: terminal ? "source_exhausted" : reason, completeness: "complete_source_visible" };
}

async function handleNetworkCapture(message, sender) {
  const tabId = sender.tab && sender.tab.id;
  const task = await activeTaskForTab(tabId);
  if (!task || task.status !== "running" || !commentMessageMatchesTask(task, message)) return { ignored: true };
  const url = Model.asText(message.url);
  if (!url || url.length > 4096 || !RuntimePolicy.isPageUrlForPlatform(url, task.platform)) return { ignored: true };
  const payload = message.payload;
  if (!payload || typeof payload !== "object") return { ignored: true };
  if (Model.classifyPayload(url, payload) !== "comment") return { ignored: true };
  const awemeId = Model.awemeIdForPayload(url, task.awemeId);
  if (!awemeId || awemeId !== task.awemeId) return { ignored: true };
  const items = Model.findCommentList(payload).slice(0, 100);
  const records = [];
  for (const item of items) {
    const record = await Model.normalizeNetworkComment(item, { taskId: task.id, awemeId });
    if (record) records.push(record);
  }
  await upsertComments(task, records, "network");
  const terminal = Model.terminalState(payload);
  task.responseCount += 1;
  task.terminalKnown = task.terminalKnown || terminal.terminalKnown;
  if (terminal.terminalKnown) task.hasMore = terminal.hasMore;
  task.cursor = Model.cursorValue(payload) || task.cursor;
  task.updatedAt = new Date().toISOString();
  await putTask(task);
  notifyTaskUpdated(task);
  return { ignored: false, task };
}

async function handleDomCapture(message, sender) {
  const tabId = sender.tab && sender.tab.id;
  const task = await activeTaskForTab(tabId);
  if (!task || task.status !== "running" || !commentMessageMatchesTask(task, message)) return { ignored: true };
  const values = Array.isArray(message.comments) ? message.comments.slice(0, 1000) : [];
  const records = [];
  for (const item of values) {
    const record = await Model.normalizeDomComment(item, { taskId: task.id, awemeId: task.awemeId });
    if (record) records.push(record);
  }
  await upsertComments(task, records, "dom");
  task.updatedAt = new Date().toISOString();
  await putTask(task);
  notifyTaskUpdated(task);
  return { ignored: false, task };
}

async function updateCommentTaskMetrics(message, sender) {
  const tabId = Number(message.tabId || (sender.tab && sender.tab.id));
  const task = await activeTaskForTab(tabId);
  if (!task || task.status !== "running" || !commentMessageMatchesTask(task, message)) return { ignored: true };
  const metrics = TiktokModel.commentMetricSnapshot(message.metrics || {});
  for (const key of ["pageCommentCount", "panelCommentCount"]) {
    if (metrics[key] !== null) task[key] = metrics[key];
  }
  for (const key of ["loadedFirstLevelCount", "unexpandedReplyCount", "scrollRounds", "idleRounds"]) {
    task[key] = Math.max(Number(task[key]) || 0, Number(metrics[key]) || 0);
  }
  task.surfaceAvailable = Boolean(task.surfaceAvailable || metrics.surfaceAvailable);
  task.pageState = metrics.pageState !== "unknown" ? metrics.pageState : (task.pageState || "unknown");
  task.reachedVisibleEnd = Boolean(task.reachedVisibleEnd || metrics.reachedVisibleEnd);
  task.updatedAt = new Date().toISOString();
  await putTask(task);
  notifyTaskUpdated(task);
  return { ignored: false, task };
}

async function finishTask(message, sender) {
  const tabId = Number(message.tabId || (sender.tab && sender.tab.id));
  const task = await activeTaskForTab(tabId);
  if (!task) throw new Error("没有正在运行的评论任务");
  if (!commentMessageMatchesTask(task, message) || task.status !== "running") return null;
  let reason = Model.asText(message.reason || "browser_idle");
  const tiktokCompletion = task.platform === "tiktok"
    ? TiktokModel.commentCompletion(task, { terminalKnown: task.terminalKnown, hasMore: task.hasMore })
    : null;
  const userPaused = reason === "user_stopped" || reason === "user_paused";
  const douyinCompletion = task.platform === "douyin" ? douyinCommentCompletion(task, reason) : null;
  if (!userPaused && douyinCompletion && !douyinCompletion.complete) reason = douyinCompletion.reason;
  const explicitFailure = ["comment_surface_unavailable", "dom_capture_unavailable", "no_comments_captured", "page_blank", "page_unavailable", "collector_error"].includes(reason);
  const terminalComplete = task.platform === "douyin"
    ? !userPaused && !explicitFailure && douyinCompletion.complete
    : Boolean(tiktokCompletion?.complete);
  task.status = terminalComplete ? "finished" : userPaused ? "paused" : explicitFailure ? "failed" : "interrupted";
  task.doneReason = terminalComplete ? (tiktokCompletion?.reason || "source_exhausted") : reason;
  task.completeness = terminalComplete
    ? (tiktokCompletion?.completeness || "complete_source_visible")
    : userPaused
      ? "partial_user_paused"
      : explicitFailure
        ? (tiktokCompletion?.completeness || "failed_visible_surface")
        : "partial_interrupted";
  task.updatedAt = new Date().toISOString();
  task.finishedAt = terminalComplete ? task.updatedAt : "";
  if (userPaused) task.pausedAt = task.updatedAt;
  await putTask(task);
  notifyTaskUpdated(task);
  return task;
}

async function listComments(taskId) {
  const db = await openDatabase();
  try {
    const tx = db.transaction(COMMENT_STORE, "readonly");
    const index = tx.objectStore(COMMENT_STORE).index("taskId");
    const rows = await requestValue(index.getAll(taskId));
    return rows.sort((left, right) => (left.sequence || 0) - (right.sequence || 0));
  } finally {
    db.close();
  }
}

function dateStamp() {
  const now = new Date();
  return `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}`;
}

function bytesToBase64(bytes) {
  let binary = "";
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return btoa(binary);
}

function tmallActiveTaskStorageKey(tabId) {
  return `brandbai_active_tmall_task_${tabId}`;
}

async function getTmallProduct(itemId) {
  const db = await openDatabase();
  try {
    return await requestValue(db.transaction(TMALL_PRODUCT_STORE, "readonly").objectStore(TMALL_PRODUCT_STORE).get(`tmall:${TmallModel.asText(itemId)}`));
  } finally {
    db.close();
  }
}

async function putTmallProduct(product, moduleName = "") {
  const epoch = await beginConsentOperation();
  const existing = await getTmallProduct(product.itemId);
  await assertConsentOperation(epoch);
  const merged = moduleName ? TmallModel.mergeProductModule(existing, product, moduleName) : product;
  const normalized = {
    ...(existing || {}),
    ...merged,
    qaData: merged.qaData || existing?.qaData || null,
    key: `tmall:${TmallModel.asText(merged.itemId)}`,
    updatedAt: new Date().toISOString()
  };
  await consentTransaction([TMALL_PRODUCT_STORE], ({ tmallProducts }) => tmallProducts.put(normalized), epoch);
  return normalized;
}

async function saveTmallQa(message) {
  const product = await getTmallProduct(message.itemId);
  if (!product) throw new Error("请先重新识别当前商品");
  const qaData = TmallModel.normalizeQaData(message.qa, product.itemId);
  return putTmallProduct({ ...product, qaData });
}

function mergeTmallQaData(existing, incoming, detail = {}) {
  const questions = new Map((existing?.questions || []).map((row) => [row.questionId, row]));
  for (const row of incoming?.questions || []) {
    const previous = questions.get(row.questionId);
    if (!previous) {
      questions.set(row.questionId, row);
      continue;
    }
    questions.set(row.questionId, {
      ...previous,
      ...row,
      answers: previous.answers?.length ? previous.answers.slice(0, 1) : (row.answers || []).slice(0, 1)
    });
  }
  const mergedQuestions = [...questions.values()];
  const totalHint = Math.max(Number(existing?.totalHint || 0), Number(incoming?.totalHint || 0), Number(detail.totalHint || 0));
  const exhausted = Boolean(detail.exhausted);
  return {
    ...(existing || {}),
    ...(incoming || {}),
    questions: mergedQuestions,
    questionCount: mergedQuestions.length,
    answerCount: mergedQuestions.reduce((sum, row) => sum + Math.min(1, row.answers?.length || 0), 0),
    totalHint,
    answerPolicy: "visible_first_answer_only",
    completeness: TmallModel.asText(detail.completeness)
      || (exhausted && (!totalHint || mergedQuestions.length >= totalHint)
        ? "complete_visible_qa_exhausted"
        : "partial_visible_qa"),
    collectedAt: new Date().toISOString()
  };
}

// Independent product-review lifecycle. Never route these records through work
// comments or Tmall's product-wide review history/deletion semantics.
function serializeDouyinCommerceReviews(operation, { requireConsent = true } = {}) {
  const admission = requireConsent ? beginConsentOperation() : Promise.resolve(null);
  admission.catch(() => {});
  const run = async () => {
    const epoch = await admission;
    if (requireConsent) await assertConsentOperation(epoch);
    return operation(epoch);
  };
  const queued = douyinCommerceReviewQueue.then(run, run);
  douyinCommerceReviewQueue = queued.catch(() => {});
  return queued;
}

function douyinCommerceReviewTab(message, sender = {}) {
  const tabId = Number(message.tabId ?? sender.tab?.id);
  if (!Number.isInteger(tabId) || tabId < 0 || (sender.tab && sender.tab.id !== tabId)) throw new Error("商品评价标签页不匹配，请重新识别");
  return tabId;
}

async function readDouyinCommerceReviewTask(taskId) {
  const db = await openDatabase();
  try {
    return await requestValue(db.transaction(DOUYIN_COMMERCE_REVIEW_TASK_STORE, "readonly")
      .objectStore(DOUYIN_COMMERCE_REVIEW_TASK_STORE).get(String(taskId || ""))) || null;
  } finally { db.close(); }
}

async function listDouyinCommerceReviewTasks(tabId) {
  const db = await openDatabase();
  try {
    return await requestValue(db.transaction(DOUYIN_COMMERCE_REVIEW_TASK_STORE, "readonly")
      .objectStore(DOUYIN_COMMERCE_REVIEW_TASK_STORE).index("tabId").getAll(tabId));
  } finally { db.close(); }
}

async function listDouyinCommerceReviewRows(taskId) {
  const db = await openDatabase();
  try {
    const rows = await requestValue(db.transaction(DOUYIN_COMMERCE_REVIEW_STORE, "readonly")
      .objectStore(DOUYIN_COMMERCE_REVIEW_STORE).index("taskId").getAll(taskId));
    return rows.sort((a, b) => String(a.collectedAt).localeCompare(String(b.collectedAt)) || String(a.key).localeCompare(String(b.key)));
  } finally { db.close(); }
}

function decorateDouyinCommerceReviewTask(task) {
  return {
    ...task, savedReviewCount: task.reviewCount || 0,
    updateRevision: (Number.isSafeInteger(task.updateRevision) && task.updateRevision >= 0 ? task.updateRevision : 0) + 1,
    pageHint: DouyinCommerceReviewModel.pageHint(task), updatedAt: new Date().toISOString()
  };
}

async function putDouyinCommerceReviewTask(task, epoch) {
  const updated = decorateDouyinCommerceReviewTask(task);
  await consentTransaction([DOUYIN_COMMERCE_REVIEW_TASK_STORE], (stores) => {
    stores[DOUYIN_COMMERCE_REVIEW_TASK_STORE].put(updated);
  }, epoch);
  return updated;
}

async function openDouyinCommerceReviewIntent(message, sender = {}) {
  const tabId = sender.tab?.id;
  if (sender.id !== chrome.runtime.id || !Number.isInteger(tabId) || (sender.frameId !== undefined && sender.frameId !== 0)
      || !RuntimePolicy.isPageUrlForPlatform(sender.url || sender.tab?.url, "douyin")
      || (message.tabId !== undefined && message.tabId !== tabId)) throw new Error("请在当前抖音商品评价区操作");
  if (message.expectedBuild !== EXTENSION_VERSION) throw new Error("插件已更新，请刷新当前抖音页面后重试");
  const action = String(message.action || "");
  const intentId = String(message.intentId || "");
  if (!["start", "pause", "resume", "export"].includes(action) || !/^[\w:-]{1,120}$/.test(intentId)) throw new Error("商品评价操作无效，请重新点击");
  const lease = DouyinCommerceReviewModel.normalizeLease(message.lease);
  const panelIdentity = {};
  for (const field of ["documentToken", "contextKey", "generation", "productPanelInstanceId"]) {
    if (message.panelIdentity?.[field] !== lease[field]) throw new Error("商品评价页面身份已变化，请重新识别");
    panelIdentity[field] = lease[field];
  }
  const taskId = String(message.taskId || "").slice(0, 120), runId = String(message.runId || "").slice(0, 120);
  if (action !== "start" && (!taskId || !runId)) throw new Error("评价任务身份缺失，请在侧栏重新读取");
  const now = Date.now();
  for (const [id, value] of douyinCommerceReviewIntents) if (value.expiresAt <= now) douyinCommerceReviewIntents.delete(id);
  for (const [id, until] of douyinCommerceReviewIntentReceipts) if (until <= now) douyinCommerceReviewIntentReceipts.delete(id);
  const receipt = `${tabId}:${intentId}`;
  if (douyinCommerceReviewIntentReceipts.has(receipt)) return { ok: true, duplicate: true, intentId };
  if (douyinCommerceReviewIntents.has(tabId)) throw new Error("正在处理当前评价操作，请稍候");
  if (douyinCommerceReviewIntents.size >= 100) throw new Error("待处理操作过多，请稍后重试");
  const intent = { intentId, tabId, action, panelIdentity, lease, taskId, runId,
    expectedBuild: EXTENSION_VERSION, createdAt: now, expiresAt: now + 30_000 };
  const pending = { ...intent, ready: false };
  douyinCommerceReviewIntents.set(tabId, pending);
  douyinCommerceReviewIntentReceipts.set(receipt, now + 60_000);
  try {
    // Start open while this route still carries the originating page click.
    const configure = chrome.sidePanel.setOptions({ tabId, path: "sidepanel.html", enabled: true });
    const opening = chrome.sidePanel.open({ tabId });
    await Promise.all([configure, opening]);
    const panel = await chrome.sidePanel.getOptions({ tabId });
    if (panel.enabled === false || panel.path !== "sidepanel.html") throw new Error("侧栏未能打开，请重试");
    if (douyinCommerceReviewIntents.get(tabId) !== pending || intent.expiresAt <= Date.now()) throw new Error("评价操作已过期，请重新点击");
    pending.ready = true;
    chrome.runtime.sendMessage({ type: "DOUYIN_COMMERCE_REVIEW_INTENT", intent }).catch(() => {});
    return { ok: true, queued: true, intentId, tabId };
  } catch (error) {
    if (douyinCommerceReviewIntents.get(tabId) === pending) douyinCommerceReviewIntents.delete(tabId);
    throw error;
  }
}

function claimDouyinCommerceReviewIntent(message, sender = {}) {
  if (!isTrustedSidePanelSender(sender)) throw new Error("评价操作只能由扩展侧栏接收");
  const pending = douyinCommerceReviewIntents.get(message.tabId);
  if (!pending || !pending.ready || (message.intentId && message.intentId !== pending.intentId)) return { ok: true, intent: null };
  douyinCommerceReviewIntents.delete(message.tabId);
  if (pending.expiresAt <= Date.now()) return { ok: true, intent: null };
  const { ready: _ready, ...intent } = pending;
  return { ok: true, intent };
}

function notifyDouyinCommerceReviews(task) {
  chrome.runtime.sendMessage({ type: "DOUYIN_COMMERCE_REVIEWS_UPDATED", task }).catch(() => {});
  if (Number.isInteger(task.tabId)) chrome.tabs.sendMessage(task.tabId, { type: "DOUYIN_COMMERCE_REVIEWS_UPDATED", task }).catch(() => {});
}

async function recoverDouyinCommerceReviewTask(task, epoch) {
  if (!task || !["running", "pausing"].includes(task.status)) return task;
  if (task.workerToken === DOUYIN_COMMERCE_REVIEW_WORKER && task.consentRevision === consentRevision) return task;
  const recovered = await putDouyinCommerceReviewTask({
    ...task, status: "interrupted", completeness: "partial_interrupted",
    doneReason: task.consentRevision === consentRevision ? "worker_restarted" : "consent_changed",
    finishedAt: new Date().toISOString()
  }, epoch);
  notifyDouyinCommerceReviews(recovered);
  return recovered;
}

async function getDouyinCommerceReviews(message, sender = {}, epoch) {
  const tabId = douyinCommerceReviewTab(message, sender);
  const lease = message.lease ? DouyinCommerceReviewModel.normalizeLease(message.lease) : null;
  let task = message.taskId ? await readDouyinCommerceReviewTask(message.taskId) : null;
  if (message.taskId && (!task || task.tabId !== tabId || (lease && !DouyinCommerceReviewModel.sameLease(task.lease, lease)))) return null;
  if (!message.taskId) {
    // A missing lease is not evidence that any historical product is current.
    if (!lease) return null;
    const pointerKey = `brandbai_douyin_commerce_reviews_${tabId}_${await DouyinCommerceReviewModel.leaseKey(lease)}`;
    const stored = await chrome.storage.local.get(pointerKey);
    task = stored[pointerKey] ? await readDouyinCommerceReviewTask(stored[pointerKey]) : null;
    if (!task || task.tabId !== tabId || !DouyinCommerceReviewModel.sameLease(task.lease, lease)) {
      task = (await listDouyinCommerceReviewTasks(tabId))
        .filter((candidate) => DouyinCommerceReviewModel.sameLease(candidate.lease, lease))
        .sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)))[0] || null;
    }
  }
  return recoverDouyinCommerceReviewTask(task, epoch);
}

async function startDouyinCommerceReviews(message, sender = {}, epoch) {
  if (!DOUYIN_COMMERCE_REVIEW_WORKER) DOUYIN_COMMERCE_REVIEW_WORKER = crypto.randomUUID();
  const tabId = douyinCommerceReviewTab(message, sender);
  const lease = DouyinCommerceReviewModel.normalizeLease(message.lease);
  const product = DouyinCommerceReviewModel.productSnapshot(message.product, lease);
  if (!product.title) throw new Error("当前商品标题未确认，请先重新识别商品资料");
  const previous = message.taskId ? await recoverDouyinCommerceReviewTask(await readDouyinCommerceReviewTask(message.taskId), epoch) : null;
  if (message.taskId && (!previous || previous.tabId !== tabId || !DouyinCommerceReviewModel.sameLease(previous.lease, lease))) throw new Error("原商品评价页面已变化，不能继续旧任务；请开始新读取");
  if (previous && !["paused", "interrupted", "failed"].includes(previous.status)) throw new Error("该商品评价任务不能继续，请先停止正在进行的读取");
  if (previous && previous.product.productId !== product.productId) throw new Error("商品身份已经变化，请开始新读取");
  for (let other of await listDouyinCommerceReviewTasks(tabId)) {
    if (other.id === previous?.id) continue;
    other = await recoverDouyinCommerceReviewTask(other, epoch);
    if (!["running", "pausing"].includes(other.status)) continue;
    if (DouyinCommerceReviewModel.sameLease(other.lease, lease)) throw new Error("当前商品评价正在读取，请先暂停或等待完成");
    const stopped = await putDouyinCommerceReviewTask({ ...other, status: "interrupted", completeness: "partial_page_changed", doneReason: "page_changed", finishedAt: new Date().toISOString() }, epoch);
    notifyDouyinCommerceReviews(stopped);
  }
  const now = new Date().toISOString();
  const runInitialReviewCount = previous ? (await listDouyinCommerceReviewRows(previous.id)).length : 0;
  const task = await putDouyinCommerceReviewTask({
    ...(previous || {}), id: previous?.id || crypto.randomUUID(), runId: crypto.randomUUID(),
    kind: "douyin_commerce_reviews", platform: "douyin", tabId, lease,
    product: previous?.product || product,
    filterLabel: DouyinCommerceReviewModel.text(previous ? previous.filterLabel : message.filterLabel, 600),
    workerToken: DOUYIN_COMMERCE_REVIEW_WORKER, consentRevision,
    pointerKey: `brandbai_douyin_commerce_reviews_${tabId}_${await DouyinCommerceReviewModel.leaseKey(lease)}`,
    status: "running", completeness: "partial_reading", doneReason: "",
    reviewCount: runInitialReviewCount, runInitialReviewCount,
    progress: DouyinCommerceReviewModel.initialProgress(),
    visibleReviewCount: previous?.visibleReviewCount ?? null, declaredReviewCount: previous?.declaredReviewCount ?? null,
    scrollActions: previous?.scrollActions || 0, startedAt: previous?.startedAt || now,
    runStartedAt: now, finishedAt: "", exhausted: false, emptyConfirmed: false
  }, epoch);
  await consentStorageSet({ [task.pointerKey]: task.id }, epoch);
  notifyDouyinCommerceReviews(task);
  return task;
}

async function matchingDouyinCommerceReviewRun(message, sender, epoch) {
  const stored = await readDouyinCommerceReviewTask(message.taskId);
  const task = await recoverDouyinCommerceReviewTask(stored, epoch);
  if (!task || !sender?.tab || sender.tab.id !== task.tabId
      || (message.tabId !== undefined && Number(message.tabId) !== task.tabId)
      || !message.runId || message.runId !== task.runId
      || !DouyinCommerceReviewModel.sameLease(task.lease, message.lease)
      || !["running", "pausing"].includes(task.status)) {
    throw new Error("商品评价读取上下文已失效，旧任务数据已拒收；请重新识别后继续");
  }
  return task;
}

function douyinCommerceReviewMetrics(task, message) {
  return {
    visibleReviewCount: DouyinCommerceReviewModel.count(message.visibleReviewCount) ?? task.visibleReviewCount,
    declaredReviewCount: DouyinCommerceReviewModel.count(message.declaredReviewCount) ?? task.declaredReviewCount,
    scrollActions: Math.max(task.scrollActions || 0, DouyinCommerceReviewModel.count(message.scrollActions) || 0)
  };
}

async function progressDouyinCommerceReviews(message, sender, epoch) {
  const task = await matchingDouyinCommerceReviewRun(message, sender, epoch);
  const incoming = DouyinCommerceReviewModel.normalizeProgress(message.progress);
  if (!incoming) throw new Error("商品评价进度格式无效，本次进度未更新");
  if (incoming.sequence <= (DouyinCommerceReviewModel.normalizeProgress(task.progress)?.sequence ?? -1)) return task;
  // Progress is display-only. It cannot advance saved rows, alter task state
  // or completion, or replace the existing cumulative metrics contract.
  // Freeze a conservative baseline when an older persisted task first gains
  // telemetry, so later heartbeats cannot recount or erase its new savings.
  const progressTask = { ...task, runInitialReviewCount: DouyinCommerceReviewModel.count(task.runInitialReviewCount) ?? task.reviewCount ?? 0 };
  const updated = await putDouyinCommerceReviewTask({
    ...progressTask, progress: DouyinCommerceReviewModel.mergeProgress(progressTask, incoming)
  }, epoch);
  notifyDouyinCommerceReviews(updated);
  return updated;
}

async function captureDouyinCommerceReviews(message, sender, epoch) {
  const task = await matchingDouyinCommerceReviewRun(message, sender, epoch);
  if (!Array.isArray(message.rows) || message.rows.length > 2000) throw new Error("商品评价批次异常，本批次未保存；请停止后重新读取");
  const now = new Date().toISOString();
  const incoming = (await Promise.all(message.rows.map((row) => DouyinCommerceReviewModel.normalizeReview(row, task, now)))).filter(Boolean);
  await assertConsentOperation(epoch);
  if (incoming.length !== message.rows.length) throw new Error("本批次有商品评价未通过校验，整批未保存；请暂停后重新识别，不会按成功批次跳过");
  const existing = await listDouyinCommerceReviewRows(task.id);
  const merged = new Map(existing.map((row) => [row.key, row]));
  for (const row of incoming) merged.set(row.key, { ...row, collectedAt: merged.get(row.key)?.collectedAt || row.collectedAt });
  const progressTask = { ...task, runInitialReviewCount: DouyinCommerceReviewModel.count(task.runInitialReviewCount) ?? existing.length };
  const updated = decorateDouyinCommerceReviewTask({
    ...progressTask, ...douyinCommerceReviewMetrics(task, message), reviewCount: merged.size,
    progress: DouyinCommerceReviewModel.mergeProgress(progressTask, message.progress, {
      captureCommitted: true, savedCount: merged.size, previousSavedCount: existing.length
    }),
    hasUnparsedFollowup: task.hasUnparsedFollowup || incoming.some((row) => row.hasUnparsedFollowup)
  });
  await consentTransaction([DOUYIN_COMMERCE_REVIEW_TASK_STORE, DOUYIN_COMMERCE_REVIEW_STORE], (stores) => {
    for (const row of incoming) stores[DOUYIN_COMMERCE_REVIEW_STORE].put(merged.get(row.key));
    stores[DOUYIN_COMMERCE_REVIEW_TASK_STORE].put(updated);
  }, epoch);
  notifyDouyinCommerceReviews(updated);
  return updated;
}

async function finishDouyinCommerceReviews(message, sender, epoch) {
  const task = await matchingDouyinCommerceReviewRun(message, sender, epoch);
  const savedTask = { ...task, reviewCount: (await listDouyinCommerceReviewRows(task.id)).length };
  const updated = await putDouyinCommerceReviewTask({
    ...savedTask, ...douyinCommerceReviewMetrics(savedTask, message),
    progress: DouyinCommerceReviewModel.mergeProgress(savedTask, message.progress),
    ...DouyinCommerceReviewModel.finishState(savedTask, message), finishedAt: new Date().toISOString()
  }, epoch);
  notifyDouyinCommerceReviews(updated);
  return updated;
}

async function pauseDouyinCommerceReviews(message, sender = {}, epoch) {
  const task = await recoverDouyinCommerceReviewTask(await readDouyinCommerceReviewTask(message.taskId), epoch);
  if (!task) throw new Error("没有找到商品评价读取记录");
  if (sender.tab && sender.tab.id !== task.tabId) throw new Error("商品评价任务不属于当前标签页");
  if (message.runId && message.runId !== task.runId) throw new Error("原读取进程已经结束，请更新状态");
  if (message.lease && !DouyinCommerceReviewModel.sameLease(task.lease, message.lease)) throw new Error("商品评价页面已变化");
  if (message.collectorUnavailable === true) {
    if (!isTrustedSidePanelSender(sender) || message.runId !== task.runId || !DouyinCommerceReviewModel.sameLease(task.lease, message.lease)) {
      throw new Error("页面读取进程尚未确认停止，请更新商品评价状态");
    }
    if (!["running", "pausing"].includes(task.status)) return task;
    const interrupted = await putDouyinCommerceReviewTask({ ...task, status: "interrupted", completeness: "partial_interrupted", doneReason: "collector_not_running", finishedAt: new Date().toISOString() }, epoch);
    notifyDouyinCommerceReviews(interrupted);
    return interrupted;
  }
  if (task.status !== "running") return task;
  const updated = await putDouyinCommerceReviewTask({ ...task, status: "pausing" }, epoch);
  notifyDouyinCommerceReviews(updated);
  return updated;
}

async function interruptDouyinCommerceReviewTab(tabId, doneReason) {
  for (const task of await listDouyinCommerceReviewTasks(tabId)) {
    if (!["running", "pausing"].includes(task.status)) continue;
    const stopped = decorateDouyinCommerceReviewTask({ ...task, status: "interrupted", completeness: "partial_page_changed", doneReason, finishedAt: new Date().toISOString() });
    // Lifecycle-only state revocation must also work after consent withdrawal;
    // it does not collect or add any user content.
    await transaction([DOUYIN_COMMERCE_REVIEW_TASK_STORE], "readwrite", (stores) => stores[DOUYIN_COMMERCE_REVIEW_TASK_STORE].put(stopped));
    notifyDouyinCommerceReviews(stopped);
  }
}

async function clearDouyinCommerceReviews(message) {
  let task = await readDouyinCommerceReviewTask(message.taskId);
  if (!task) return false;
  // A worker restart revokes its old collector. Active collectors in this worker
  // must finish their final flush before deletion; deletion never flushes data.
  if (["running", "pausing"].includes(task.status) && task.workerToken === DOUYIN_COMMERCE_REVIEW_WORKER
      && task.consentRevision === consentRevision && await hasCurrentDisclosureConsent()) {
    throw new Error("请先暂停商品评价读取，等待进度保存后再删除记录");
  }
  await transaction([DOUYIN_COMMERCE_REVIEW_TASK_STORE, DOUYIN_COMMERCE_REVIEW_STORE], "readwrite", (stores) => {
    stores[DOUYIN_COMMERCE_REVIEW_TASK_STORE].delete(task.id);
    const cursor = stores[DOUYIN_COMMERCE_REVIEW_STORE].index("taskId").openKeyCursor(IDBKeyRange.only(task.id));
    cursor.onsuccess = () => {
      const current = cursor.result;
      if (!current) return;
      stores[DOUYIN_COMMERCE_REVIEW_STORE].delete(current.primaryKey);
      current.continue();
    };
  });
  if (task.pointerKey) {
    const stored = await chrome.storage.local.get(task.pointerKey);
    if (stored[task.pointerKey] === task.id) await chrome.storage.local.remove(task.pointerKey);
  }
  notifyDouyinCommerceReviews(decorateDouyinCommerceReviewTask({ ...task, status: "cleared", reviewCount: 0, savedReviewCount: 0 }));
  return true;
}

async function buildDouyinCommerceReviewWorkbook(task, reviews) {
  const rows = [["序号", "来源作品ID", "商品ID", "评价ID", "ID来源", "评价者化名", "页面评价日期", "该评价已购规格", "评价内容", "有用数", "原评价页面图片数", "可公开导出的原评价图片来源链接（未下载图片）", "原评价临时或不合规链接未导出数", "追评识别", "采集时间", "已分段追评日期与内容", "追评页面图片数", "追评公开图片来源链接（未下载图片）", "商家回复日期与内容", "商家回复页面图片数", "商家回复公开图片来源链接（未下载图片）", "全部可公开链接数", "全部未导出临时或不合规链接数", "原评价正文状态"]];
  for (const [index, row] of reviews.entries()) rows.push([
    index + 1, task.lease.sourceWorkId, task.product.productId || "", row.reviewId, row.reviewIdType,
    row.reviewerAlias, row.dateText, row.purchasedSku, row.content, row.helpfulCount ?? "页面未显示",
    row.imageCount, (row.images || []).join("\n"), row.omittedImageLinkCount || 0,
    row.hasUnparsedFollowup ? "发现未可靠分段的追评" : row.followups?.length ? "已读取页面明确分段追评" : "本次未观察到独立追评", row.collectedAt,
    (row.followups || []).map((part, i) => `${i + 1}. ${part.dateText || "日期未显示"}\n${part.content}`).join("\n\n"),
    (row.followups || []).reduce((sum, part) => sum + part.imageCount, 0),
    (row.followups || []).flatMap((part) => part.images || []).join("\n"),
    row.merchantReply ? `${row.merchantReply.dateText || "日期未显示"}\n${row.merchantReply.content}` : "本次未观察到独立商家回复",
    row.merchantReply?.imageCount || 0, (row.merchantReply?.images || []).join("\n"),
    (row.images || []).length + (row.followups || []).reduce((sum, part) => sum + (part.images || []).length, 0) + (row.merchantReply?.images || []).length,
    (row.omittedImageLinkCount || 0) + (row.followups || []).reduce((sum, part) => sum + part.omittedImageLinkCount, 0) + (row.merchantReply?.omittedImageLinkCount || 0),
    row.content ? "原评价有文字" : row.contentStatus === "media_only" || row.images?.length ? "原评价无文字（页面含媒体）" : "原评价未见正文（请核对追评、回复或图片说明）"
  ]);
  const notes = [["项目", "说明"], ["商品标题", task.product.title], ["店铺", task.product.shopName],
    ["商品ID", task.product.productId || "未获取；仅绑定本次可见商品浮层"],
    ["来源作品", `https://www.douyin.com/video/${task.lease.sourceWorkId}`],
    ["筛选条件", task.filterLabel || "页面未提供可读筛选名称"], ["筛选指纹", task.lease.filterKey], ["任务ID", task.id],
    ["页面评价总数提示", task.declaredReviewCount ?? "未读取到"], ["最后读取的可见评价数", task.visibleReviewCount ?? "未读取到"],
    ["已保存评价", reviews.length], ["任务状态", task.status], ["完整性", task.completeness], ["结束原因", task.doneReason],
    ["完成情况", DouyinCommerceReviewModel.pageHint(task)],
    ["范围", "仅当前商品评价面板实际读取且成功保存的评价；不是作品评论，不保证覆盖平台全部评价。"],
    ["隐私", "评价者使用本任务内稳定化名；不导出原用户名、个人主页、地址、Cookie、请求头或临时访问参数。化名不等于不可逆匿名。"],
    ["图片", "本次只导出公开图片来源链接及页面图片数，没有下载图片文件；带临时参数或未通过校验的链接不导出。"],
    ["无文字评价", "原评价正文为空但页面存在经来源校验的图片时保留该条评价，正文留空，不补写评价文字；签名图片仅统计数量，临时签名地址不保存或导出，图片来源链接不代表已下载图片或视频。"],
    ["评价身份", "缺少平台评价ID时用本任务内内容指纹去重，并标记derived；展开或变化后的内容可能产生新指纹。"],
    ["日期与规格", "保留每条评价页面原始日期和已购规格文字，不推断精确时间或使用商品当前所选规格填充。"],
    ["导出时间", new Date().toISOString()]];
  return XlsxExporter.buildWorkbook([
    { name: "商品评价", rows, widths: [8, 26, 26, 32, 14, 22, 25, 45, 80, 12, 18, 65, 26, 30, 26, 75, 20, 65, 65, 20, 65, 18, 26, 48], textColumns: [1, 2, 3, 5, 6, 7, 8, 11, 15, 17, 18, 20, 23] },
    { name: "来源与完整性", rows: notes, widths: [26, 100], autoFilter: false, textColumns: [0, 1] }
  ], { title: `BrandBAI 抖音商品评价 ${task.product.productId || task.lease.sourceWorkId}` });
}

async function exportDouyinCommerceReviews(message, epoch) {
  const task = await recoverDouyinCommerceReviewTask(await readDouyinCommerceReviewTask(message.taskId), epoch);
  if (!task) throw new Error("没有找到商品评价读取记录");
  const reviews = await listDouyinCommerceReviewRows(task.id);
  if (!reviews.length && !(task.status === "finished" && task.emptyConfirmed === true)) throw new Error("本次尚未成功保存商品评价，请先读取评价");
  const workbook = await buildDouyinCommerceReviewWorkbook(task, reviews);
  await assertConsentOperation(epoch);
  const suffix = task.status === "finished" && task.completeness === DouyinCommerceReviewModel.COMPLETE ? "" : "_当前进度";
  const filename = `BrandBAI/BrandBAI_抖音商品评价_${DownloadNaming.sanitizeComponent(task.product.title, "当前商品", 36)}_${task.product.productId || task.lease.sourceWorkId}${suffix}_${reviews.length}条_${dateStamp()}.xlsx`;
  return { ...(await downloadWorkbook(workbook, filename)), reviewCount: reviews.length, completeness: task.completeness };
}

async function listTmallReviews(itemId) {
  const db = await openDatabase();
  try {
    const index = db.transaction(TMALL_REVIEW_STORE, "readonly").objectStore(TMALL_REVIEW_STORE).index("itemId");
    const rows = await requestValue(index.getAll(TmallModel.asText(itemId)));
    return rows.sort((left, right) => String(left.collectedAt || "").localeCompare(String(right.collectedAt || "")));
  } finally {
    db.close();
  }
}

async function getTmallTask(taskId) {
  const db = await openDatabase();
  try {
    return await requestValue(db.transaction(TMALL_TASK_STORE, "readonly").objectStore(TMALL_TASK_STORE).get(TmallModel.asText(taskId)));
  } finally {
    db.close();
  }
}

async function putTmallTask(task) {
  const epoch = await beginConsentOperation();
  const normalized = { ...task, updatedAt: new Date().toISOString() };
  await consentTransaction([TMALL_TASK_STORE], ({ tmallTasks }) => tmallTasks.put(normalized), epoch);
  return normalized;
}

async function latestTmallTaskForItem(itemId, includeDismissed = true) {
  const normalizedItemId = TmallModel.asText(itemId);
  if (!normalizedItemId) return null;
  const db = await openDatabase();
  try {
    const candidates = await requestValue(db.transaction(TMALL_TASK_STORE, "readonly").objectStore(TMALL_TASK_STORE).index("itemId").getAll(normalizedItemId));
    return candidates
      .filter((candidate) => includeDismissed || !candidate.dismissedAt)
      .sort((left, right) => String(right.updatedAt || "").localeCompare(String(left.updatedAt || "")))[0] || null;
  } finally {
    db.close();
  }
}

async function activeTmallTask(tabId, itemId = "") {
  const key = tmallActiveTaskStorageKey(Number(tabId));
  const stored = await chrome.storage.local.get(key);
  const task = stored[key] ? await getTmallTask(stored[key]) : null;
  if (task && !task.dismissedAt && (!itemId || task.itemId === TmallModel.asText(itemId))) return task;
  if (!itemId) return null;
  const latest = await latestTmallTaskForItem(itemId, true);
  return latest?.dismissedAt ? null : latest;
}

function notifyTmallTaskUpdated(task) {
  chrome.runtime.sendMessage({ type: "TMALL_TASK_UPDATED", task }).catch(() => {});
  if (Number.isInteger(Number(task.tabId))) chrome.tabs.sendMessage(Number(task.tabId), { type: "TMALL_TASK_UPDATED", task }).catch(() => {});
}

async function startTmallTask(message, sender = {}) {
  const tabId = Number(message.tabId || sender.tab?.id);
  const itemId = TmallModel.asText(message.itemId);
  if (!Number.isInteger(tabId) || !itemId) throw new Error("没有找到当前天猫/淘宝商品页");
  const taskKind = message.taskKind === "qa" ? "qa" : "reviews";
  const existing = await activeTmallTask(tabId, itemId);
  const now = new Date().toISOString();
  const existingKind = existing?.taskKind === "qa" ? "qa" : "reviews";
  if (existing && existingKind === taskKind && ["paused", "interrupted"].includes(existing.status)) {
    const resumed = await putTmallTask({
      ...existing,
      tabId,
      status: "running",
      completeness: "collecting",
      doneReason: "",
      resumedAt: now,
      finishedAt: ""
    });
    await consentStorageSet({ [tmallActiveTaskStorageKey(tabId)]: resumed.id });
    notifyTmallTaskUpdated(resumed);
    return resumed;
  }
  const product = await getTmallProduct(itemId);
  const reviews = await listTmallReviews(itemId);
  const qaData = product?.qaData || null;
  const task = await putTmallTask({
    id: crypto.randomUUID(),
    tabId,
    itemId,
    sourceUrl: TmallModel.asText(message.sourceUrl || product?.sourceUrl),
    sourceTitle: TmallModel.asText(message.sourceTitle || product?.title),
    sourceShop: TmallModel.asText(product?.shopName),
    taskKind,
    status: "running",
    completeness: "collecting",
    doneReason: "",
    reviewCount: taskKind === "reviews" ? reviews.length : 0,
    questionCount: taskKind === "qa" ? Number(qaData?.questionCount || 0) : 0,
    answerCount: taskKind === "qa" ? Number(qaData?.answerCount || 0) : 0,
    totalHint: taskKind === "qa" ? Number(qaData?.totalHint || 0) : 0,
    scrollActions: 0,
    foldedCount: 0,
    startedAt: now,
    finishedAt: ""
  });
  await consentStorageSet({ [tmallActiveTaskStorageKey(tabId)]: task.id });
  notifyTmallTaskUpdated(task);
  return task;
}

async function pauseTmallTask(message, sender = {}) {
  const tabId = Number(message.tabId || sender.tab?.id);
  const task = message.taskId ? await getTmallTask(message.taskId) : await activeTmallTask(tabId, message.itemId);
  if (!task) throw new Error("没有找到正在下载的评价或问答任务");
  if (task.status !== "running") return task;
  const paused = await putTmallTask({
    ...task,
    status: "paused",
    completeness: "partial_user_paused",
    doneReason: "user_paused",
    pausedAt: new Date().toISOString(),
    finishedAt: ""
  });
  notifyTmallTaskUpdated(paused);
  return paused;
}

async function captureTmallReviews(message) {
  const task = await getTmallTask(message.taskId);
  if (!task) throw new Error("评价下载任务已失效，请重新开始");
  const collectedAt = new Date().toISOString();
  const rows = (message.rawCards || []).flatMap((raw) => TmallModel.rowsFromRawReview(raw, task.itemId, collectedAt));
  if (rows.length) {
    const epoch = await beginConsentOperation();
    await consentTransaction([TMALL_REVIEW_STORE], ({ tmallReviews }) => {
      rows.forEach((row) => tmallReviews.put(row));
    }, epoch);
  }
  const allRows = await listTmallReviews(task.itemId);
  const updated = await putTmallTask({
    ...task,
    status: "running",
    completeness: "collecting",
    reviewCount: allRows.length,
    scrollActions: Number(message.scrollActions || task.scrollActions || 0)
  });
  notifyTmallTaskUpdated(updated);
  return updated;
}

async function captureTmallQa(message) {
  const task = await getTmallTask(message.taskId);
  if (!task || task.taskKind !== "qa") throw new Error("问大家下载任务已失效，请重新开始");
  const product = await getTmallProduct(task.itemId);
  if (!product) throw new Error("请先重新识别当前商品");
  const incoming = TmallModel.normalizeQaData(message.qa, task.itemId);
  const qaData = mergeTmallQaData(product.qaData, incoming, {
    totalHint: message.qa?.total_hint,
    exhausted: false,
    completeness: "partial_visible_qa"
  });
  await putTmallProduct({ ...product, qaData });
  const updated = await putTmallTask({
    ...task,
    status: "running",
    completeness: "collecting",
    questionCount: qaData.questionCount,
    answerCount: qaData.answerCount,
    totalHint: qaData.totalHint,
    scrollActions: Number(message.scrollActions || task.scrollActions || 0)
  });
  notifyTmallTaskUpdated(updated);
  return updated;
}

async function finishTmallReviews(message) {
  const task = await getTmallTask(message.taskId);
  if (!task) throw new Error("评价下载任务已失效");
  const reviews = await listTmallReviews(task.itemId);
  const completeness = TmallModel.asText(message.completeness) || "partial_browser_visibility";
  const complete = completeness === "complete_visible_panel_exhausted";
  const paused = completeness === "partial_user_paused";
  const updated = await putTmallTask({
    ...task,
    status: complete ? "finished" : paused ? "paused" : "interrupted",
    completeness,
    doneReason: TmallModel.asText(message.doneReason),
    reviewCount: reviews.length,
    exhausted: Boolean(message.exhausted),
    foldedCount: Number(message.foldedCount || 0),
    scrollActions: Number(message.scrollActions || task.scrollActions || 0),
    finishedAt: complete ? new Date().toISOString() : "",
    pausedAt: paused ? new Date().toISOString() : task.pausedAt || ""
  });
  notifyTmallTaskUpdated(updated);
  return updated;
}

async function finishTmallQa(message) {
  const task = await getTmallTask(message.taskId);
  if (!task || task.taskKind !== "qa") throw new Error("问大家下载任务已失效");
  const product = await getTmallProduct(task.itemId);
  const completeness = TmallModel.asText(message.completeness) || "partial_browser_visibility";
  const complete = completeness === "complete_visible_qa_exhausted";
  const paused = completeness === "partial_user_paused";
  const qaData = mergeTmallQaData(product?.qaData, null, {
    totalHint: message.totalHint,
    exhausted: Boolean(message.exhausted),
    completeness
  });
  if (product) await putTmallProduct({ ...product, qaData });
  const updated = await putTmallTask({
    ...task,
    status: complete ? "finished" : paused ? "paused" : "interrupted",
    completeness,
    doneReason: TmallModel.asText(message.doneReason),
    questionCount: qaData.questionCount,
    answerCount: qaData.answerCount,
    totalHint: qaData.totalHint,
    exhausted: Boolean(message.exhausted),
    scrollActions: Number(message.scrollActions || task.scrollActions || 0),
    finishedAt: complete ? new Date().toISOString() : "",
    pausedAt: paused ? new Date().toISOString() : task.pausedAt || ""
  });
  notifyTmallTaskUpdated(updated);
  return updated;
}

async function clearTmallTask(taskId) {
  const task = await getTmallTask(taskId);
  if (!task) return false;
  const db = await openDatabase();
  if (task.taskKind === "qa") {
    const tx = db.transaction([TMALL_TASK_STORE, TMALL_PRODUCT_STORE], "readwrite");
    const completion = transactionCompletion(tx);
    tx.objectStore(TMALL_TASK_STORE).delete(task.id);
    const products = tx.objectStore(TMALL_PRODUCT_STORE);
    const request = products.get(`tmall:${task.itemId}`);
    request.onsuccess = () => {
      if (request.result) products.put({ ...request.result, qaData: null, updatedAt: new Date().toISOString() });
    };
    await completion;
    db.close();
    await chrome.storage.local.remove(tmallActiveTaskStorageKey(task.tabId));
    return true;
  }
  const tx = db.transaction([TMALL_TASK_STORE, TMALL_REVIEW_STORE], "readwrite");
  const completion = transactionCompletion(tx);
  tx.objectStore(TMALL_TASK_STORE).delete(task.id);
  const index = tx.objectStore(TMALL_REVIEW_STORE).index("itemId");
  await new Promise((resolve, reject) => {
    const request = index.openKeyCursor(IDBKeyRange.only(task.itemId));
    request.onsuccess = () => {
      const cursor = request.result;
      if (!cursor) return resolve();
      tx.objectStore(TMALL_REVIEW_STORE).delete(cursor.primaryKey);
      cursor.continue();
    };
    request.onerror = () => reject(request.error);
  });
  await completion;
  db.close();
  await chrome.storage.local.remove(tmallActiveTaskStorageKey(task.tabId));
  return true;
}

async function dismissTmallTaskCard(taskId) {
  const task = await getTmallTask(taskId);
  if (!task) return false;
  if (task.status !== "finished") throw new Error("评价或问答下载完成后才能关闭本次记录");
  await putTmallTask({ ...task, dismissedAt: new Date().toISOString() });
  const key = tmallActiveTaskStorageKey(task.tabId);
  const stored = await chrome.storage.local.get(key);
  if (stored[key] === task.id) await chrome.storage.local.remove(key);
  return true;
}

function packageVerificationRows(options = {}, boundary = "") {
  const successes = Array.isArray(options.successes) ? options.successes : [];
  const allFailures = Array.isArray(options.failures) ? options.failures : [];
  const duplicates = Array.isArray(options.duplicates) ? options.duplicates : [];
  const optionalAbsences = Array.isArray(options.optionalAbsences) ? options.optionalAbsences : [];
  const qualityExcluded = allFailures.filter((row) => row?.qualityExcluded);
  const unavailable = allFailures.filter((row) => row?.unavailable && !row?.qualityExcluded);
  const failed = allFailures.filter((row) => !row?.unavailable && !row?.qualityExcluded);
  const pendingCount = Math.max(0, Number(options.pendingCount || 0));
  const partial = Boolean(options.partial);
  const hasGap = partial || pendingCount > 0 || unavailable.length > 0 || failed.length > 0;
  const preflightQualityExcludedCount = Math.max(0, Number(options.preflightQualityExcludedCount || 0));
  const totalQualityExcludedCount = qualityExcluded.length + preflightQualityExcludedCount;
  const successfulVideoWorkIds = new Set(successes
    .filter((row) => row?.kind === "video" && row?.workId)
    .map((row) => String(row.workId)));
  const audioUnavailableWithVideoCount = unavailable.filter((row) =>
    row?.kind === "audio" && row?.workId && successfulVideoWorkIds.has(String(row.workId))).length;
  const requestedVideoShortEdge = [720, 1080].includes(Number(options.requestedVideoShortEdge))
    ? Number(options.requestedVideoShortEdge)
    : 0;
  const taskStatus = partial
    ? "用户暂停后导出当前成果"
    : hasGap
      ? "处理完成，但存在资料缺口"
      : "处理完成";
  const duplicateCount = duplicates.length || Math.max(0, Number(options.duplicateExcludedCount || 0));
  const reusedDownloadCount = successes.filter((row) => row?.reusedDownload).length;
  const networkDownloadCount = Math.max(0, successes.length - reusedDownloadCount);
  const rows = [
    ["类别", "项目", "数量/状态", "说明", "关联ID"],
    ["任务摘要", "任务状态", taskStatus, partial ? "本资料包是暂停时的阶段成果，不代表全部所选素材均已处理。" : "以本表记录的最终写入结果为准。", ""],
    ["任务摘要", "生成时间", new Date().toISOString(), "资料表在媒体任务结束后生成。", ""],
    ...(options.packageStructure ? [["任务摘要", "包内结构", options.packageStructure, "媒体不嵌入 Excel；评论、评价和问大家按各自独立任务导出。", ""]] : []),
    ...(requestedVideoShortEdge ? [["任务摘要", "优先视频画质", `${requestedVideoShortEdge}p`, `用户本次选择优先 ${requestedVideoShortEdge}p；页面没有目标档时使用最接近的可用候选，最终实际清晰度以素材清单为准。`, ""]] : []),
    ["任务摘要", "成功写入", successes.length, "已实际写入本 ZIP 的媒体文件。", ""],
    ...(reusedDownloadCount ? [
      ["任务摘要", "实际获取", networkDownloadCount, "本次从公开来源实际获取并写入 ZIP 的媒体文件。", ""],
      ["任务摘要", "跨规格复用", reusedDownloadCount, "相同商品主图只获取一次；为保持每个规格文件夹完整，复用已取得的文件内容写入对应目录。", ""]
    ] : []),
    ["任务摘要", "页面未提供", unavailable.length, "页面未提供可保存地址或当前可见范围未识别到。", ""],
    ["任务摘要", "下载失败", failed.length, "作品资料读取、素材地址补全或文件下载失败；具体原因见逐项明细。", ""],
    ["任务摘要", "质量过滤", totalQualityExcludedCount, "平台图标、提示图、分隔条或低质量素材不计为资料缺口。", ""],
    ...(preflightQualityExcludedCount ? [["任务摘要", "下载前质量过滤", preflightQualityExcludedCount, "已按页面标注尺寸、真实来源尺寸或素材质量规则在下载前排除。", ""]] : []),
    ...(duplicateCount ? [["任务摘要", "内容去重", duplicateCount, "同一作品内重复素材不重复保存，也不计为资料缺口。", ""]] : []),
    ["任务摘要", "可选内容未展示", optionalAbsences.length, "页面本身未展示的可选内容不计为资料缺口。", ""],
    ["任务摘要", "尚未处理", pendingCount, "仅暂停导出时可能大于 0。", ""],
    ...(audioUnavailableWithVideoCount ? [["任务摘要", "成片音频说明", audioUnavailableWithVideoCount, "未能从成片视频提取完整音频；对应作品视频已正常保存，可直接播放检查声音。", ""]] : []),
    ...(!hasGap && totalQualityExcludedCount ? [["任务摘要", "结果说明", "全部可用资料已保存", `${totalQualityExcludedCount} 项无效素材已自动过滤，不计为资料缺口，也不影响已收录资料的后续使用。`, ""]] : []),
    ...((unavailable.length || failed.length) ? [["处理建议", "失败项重试", "保持原页面打开", "可在原页面保持内容可见后单独重试；本表不会把未成功写入的文件记为已完成。", ""]] : []),
    ["数据边界", "结果范围", "当前页面可见范围", boundary || "仅记录当前登录账号在页面实际加载、可访问并成功获取的内容；未加载或不可访问内容不推测补全。", ""]
  ];
  const appendDetails = (items, label, fallback) => {
    items.forEach((row) => rows.push([
      "问题明细", label, row?.name || fallback,
      row?.error || row?.reason || fallback,
      row?.workId || row?.noteId || row?.postId || row?.itemId || ""
    ]));
  };
  appendDetails(unavailable, "页面未提供", "当前页面未提供可保存内容");
  appendDetails(failed, "下载失败", "本次下载失败");
  appendDetails(qualityExcluded, "质量过滤", "未通过素材质量规则");
  optionalAbsences.forEach((row) => rows.push([
    "正常缺席", "可选内容未展示", row?.name || row?.kind || "可选内容",
    row?.reason || "页面未展示该可选内容，不计为资料缺口", row?.itemId || ""
  ]));
  duplicates.forEach((row) => rows.push([
    "去重明细", "同内容重复", row?.name || "重复素材",
    row?.duplicateOf ? `与 ${row.duplicateOf} 内容相同` : "同一作品内重复素材已排除", row?.workId || ""
  ]));
  return rows;
}

function packageVerificationSheet(options = {}, boundary = "") {
  return {
    name: "下载核验",
    rows: packageVerificationRows(options, boundary),
    widths: [16, 22, 58, 88, 28],
    textColumns: [0, 1, 2, 3, 4]
  };
}

async function buildCompactPackageWorkbook(title, identityRows, options = {}, boundary = "") {
  const rows = [["字段", "内容"],
    ["产品", "电商采集大师 · BrandBAI"],
    ["版本", EXTENSION_VERSION],
    ...(Array.isArray(identityRows) ? identityRows : []),
    ["导出时间", new Date().toISOString()]
  ];
  return XlsxExporter.buildWorkbook([
    { name: "下载信息", rows, widths: [24, 96], autoFilter: false, textColumns: [0, 1] },
    packageVerificationSheet({ ...options, finalized: true }, boundary)
  ], { title });
}

function tmallSkuCollectionLabel(value) {
  return ({
    complete_all_visible_skus: "已读取全部可成交规格",
    complete_single_sku: "当前页面仅有一个可成交规格，已读取完成",
    partial_all_visible_skus: "已读取当前可访问规格，部分规格未完成",
    current_selection_only: "仅读取当前选中规格"
  })[TmallModel.asText(value)] || "读取范围待确认";
}

function tmallPackageTypeLabel(value) {
  return ({
    all_sku_main_images: "全部规格与对应主图",
    current_sku_full_package: "当前规格商品资料包",
    product_data_only: "商品信息清单（不含素材文件）"
  })[TmallModel.asText(value)] || "商品资料包";
}

function tmallDisplayLabel(value, fallback = "") {
  const labels = {
    selected_sku_mapped: "当前规格已匹配",
    sku_id_unmapped: "已取得 SKU ID，页面规格文字待确认",
    visible_selection_without_sku_id: "已识别当前规格，平台未返回 SKU ID",
    visible_options_no_selection: "页面有规格选项，当前选择待确认",
    no_visible_sku_groups: "页面未显示规格选项",
    observed_structured: "已读取页面价格",
    not_reliably_observed: "页面未读取到可靠价格",
    detail_module_observed: "图文详情已读取",
    detail_stable: "图文详情内容已稳定",
    stopped_before_recommendations: "已在推荐商品区前完成读取",
    direct_candidate_found: "已识别商品视频",
    no_direct_candidate: "页面未提供可下载的视频地址",
    no_player_observed: "页面未显示商品视频",
    not_requested: "本次未读取",
    observed: "已读取",
    current_selection: "当前选中规格",
    fallback_current_selection: "当前选中规格（回退确认）",
    complete_observed_product: "当前可见商品资料已读取完成",
    partial_product_identity: "商品与规格信息需补充确认",
    partial_detail_images_not_observed: "图文详情未完整显示",
    partial_product_modules: "部分商品模块未读取完成",
    partial_all_sku_snapshots: "部分可成交规格未读取完成",
    partial_asset_failure: "部分素材下载失败",
    partial_asset_pending: "部分素材仍在处理中",
    partial_user_paused: "任务已暂停，当前结果为部分完成",
    complete_observed_material: "当前可见商品内容已读取完成",
    partial_observed_material: "当前可见商品内容部分读取",
    observed_partial_snapshot: "已读取页面当前经营快照",
    not_observed: "本次未读取到",
    product_data: "商品参数与规格",
    transaction_area: "交易区",
    main_images: "商品主图",
    detail_images: "图文详情",
    video: "商品视频",
    main_image: "商品主图",
    detail_image: "商品详情图",
    content_image: "有效商品内容",
    detail_spacer_or_strip: "装饰条或分隔图",
    platform_notice_not_product_content: "平台提示图（非商品内容）",
    excluded_quality: "已自动排除",
    optional_absence: "页面未提供（不影响完整性）",
    width_below_300: "宽度低于 300 像素",
    observed_price: "页面显示价格",
    promotion_price: "优惠价",
    conditional_price: "附条件优惠价（以页面条件为准）",
    original_price: "优惠前价格",
    asset: "其他素材",
    unknown: "状态待确认"
  };
  const normalized = TmallModel.asText(value);
  return labels[normalized] || fallback || normalized;
}

function tmallGalleryDisplayLabel(value) {
  const normalized = TmallModel.asText(value);
  const match = normalized.match(/^SKU图库_(\d+)$/);
  return match ? `主图库 ${Number(match[1])}` : (normalized || "未观察到");
}

function tmallModuleStatesLabel(states = {}, product = {}) {
  const images = Array.isArray(product.media?.images) ? product.media.images : [];
  const usableCounts = {
    main_images: images.filter((row) => row.kind === "main_image").length,
    detail_images: images.filter((row) => row.kind === "detail_image").length,
    video: Array.isArray(product.media?.videos) ? product.media.videos.length : 0
  };
  const units = { main_images: "张", detail_images: "张", video: "个" };
  const rows = Object.entries(states || {}).map(([name, state]) => {
    const status = tmallDisplayLabel(state?.status, "状态待确认");
    if (name === "product_data") return `${tmallDisplayLabel(name)}：${status}`;
    const count = Object.prototype.hasOwnProperty.call(usableCounts, name)
      ? usableCounts[name]
      : Math.max(0, Number(state?.count || 0));
    const unit = units[name] || "项";
    return `${tmallDisplayLabel(name)}：${status}${count ? `（可用 ${count} ${unit}）` : ""}`;
  });
  return rows.length ? rows.join("；") : "本次未读取商品模块";
}

async function buildTmallProductWorkbook(product, packageSummary = {}) {
  const finalized = packageSummary.finalized === true;
  const observedVideoCount = product.media?.videos?.length || 0;
  const downloadableVideoCount = Number.isFinite(Number(packageSummary.videoCount))
    ? Number(packageSummary.videoCount)
    : observedVideoCount;
  const transientVideoCount = Math.max(0, Number(packageSummary.transientVideoCount || 0));
  const optionalAbsences = Array.isArray(packageSummary.optionalAbsences) ? packageSummary.optionalAbsences : [];
  const packageKind = TmallModel.asText(packageSummary.packageKind) || "current_sku_full_package";
  const packageTypeLabel = tmallPackageTypeLabel(packageKind);
  const skuSnapshots = Array.isArray(product.skuSnapshots) ? product.skuSnapshots : [];
  const pageMainImages = (product.media?.images || []).filter((row) => row.kind === "main_image");
  const currentSkuId = TmallModel.asText(product.selectedSkuId);
  const currentSelectionLabel = TmallModel.skuSelectionLabel(product.selectedSkuSnapshot || []);
  const skuMainImageCount = (row) => {
    const snapshotCount = Array.isArray(row.mainImages) ? row.mainImages.length : 0;
    if (snapshotCount || packageKind !== "product_data_only") return snapshotCount;
    const snapshotSkuId = TmallModel.asText(row.skuId);
    const snapshotSelectionLabel = TmallModel.skuSelectionLabel(row.selectedSkuSnapshot || []);
    const isCurrentSku = Boolean(currentSkuId && snapshotSkuId && currentSkuId === snapshotSkuId)
      || Boolean(currentSelectionLabel && snapshotSelectionLabel && currentSelectionLabel === snapshotSelectionLabel);
    return isCurrentSku ? pageMainImages.length : 0;
  };
  const uniqueSkuGalleries = new Set(skuSnapshots.map((row) => TmallModel.asText(row.galleryId)).filter(Boolean));
  const skuOptionRows = (product.skuGroups || []).flatMap((group) => {
    const normalizedOptions = Array.isArray(group.options) && group.options.length
      ? group.options
      : (group.values || []).map((value) => ({ value, disabled: false, selected: value === group.selectedValue }));
    return normalizedOptions.map((option) => {
      const captured = skuSnapshots.some((snapshot) => (snapshot.selectedSkuSnapshot || [])
        .some((selected) => selected.name === group.name && selected.value === option.value));
      return {
        groupName: group.name,
        value: option.value,
        disabled: option.disabled === true,
        crossItem: option.crossItem === true,
        linkedItemId: TmallModel.asText(option.linkedItemId),
        selected: option.selected === true || option.value === group.selectedValue,
        captured
      };
    });
  });
  const disabledSkuOptionCount = skuOptionRows.filter((row) => row.disabled).length;
  const linkedProductOptionCount = skuOptionRows.filter((row) => row.crossItem).length;
  const skuCollectionSummary = product.skuCollectionSummary || {};
  const expectedSkuCombinationCount = Math.max(0, Number(skuCollectionSummary.expectedCombinationUpperBound || 0));
  const attemptedSkuCombinationCount = Math.max(0, Number(skuCollectionSummary.attemptedCount || 0));
  const unprocessedSkuCombinationCount = Math.max(0, Number(skuCollectionSummary.unprocessedCount || 0));
  const realPackageFailures = (packageSummary.failures || []).filter((row) => !row?.qualityExcluded && !row?.unavailable);
  const completionState = realPackageFailures.length && product.completionState === "complete_observed_product"
    ? "partial_asset_failure"
    : product.completionState;
  const mediaCountPrefix = finalized ? "包内成功" : "页面已识别";
  const successfulMainImages = (packageSummary.successes || []).filter((row) => row?.commerceImageKind === "main_image");
  const reusedMainImageCount = successfulMainImages.filter((row) => row?.reusedDownload).length;
  const fetchedMainImageCount = Math.max(0, successfulMainImages.length - reusedMainImageCount);
  const transaction = product.transaction || {};
  const transactionModules = Array.isArray(transaction.observedModules) ? transaction.observedModules : [];
  const summary = [["字段", "内容"],
    ["商品ID", TmallModel.asText(product.itemId)], ["平台", TmallModel.platformLabel(product)],
    ["商品标题", product.title], ["店铺", product.shopName], ["商品链接", product.canonicalUrl],
    ["下载类型", packageTypeLabel],
    ["当前平台 SKU ID", TmallModel.asText(product.selectedSkuId)],
    ["当前规格识别", tmallDisplayLabel(product.skuMappingStatus, "规格状态待确认")],
    ["当前选中规格", (product.selectedSkuSnapshot || []).map((row) => `${row.name}：${row.value}`).join("；") || "未可靠识别"],
    ["全部SKU读取状态", tmallSkuCollectionLabel(product.skuCollectionState)],
    ["页面可见规格选项", skuOptionRows.length],
    ["页面不可选规格选项", disabledSkuOptionCount],
    ["页面关联商品入口", linkedProductOptionCount],
    ["已保存可成交SKU快照", skuSnapshots.length],
    ["独立主图库", uniqueSkuGalleries.size],
    ...(expectedSkuCombinationCount ? [
      ["预计本商品可售规格组合", expectedSkuCombinationCount],
      ["已尝试规格组合", attemptedSkuCombinationCount],
      ["尚未读取规格组合", unprocessedSkuCombinationCount]
    ] : []),
    ["SKU读取失败", Number(skuCollectionSummary.failedCount || 0)],
    ["已恢复下载前选择", Object.keys(skuCollectionSummary).length
      ? skuCollectionSummary.restoredOriginalSelection === false ? "否，需人工复核" : "是"
      : "未执行规格切换"],
    ["页面参数适用范围", product.parameterScopeStatus === "page_level_not_confirmed_for_selected_sku" ? "页面通用参数；是否适用于当前SKU未确认" : "未观察到"],
    ["规格参数冲突提示", (product.parameterWarnings || []).length ? `${product.parameterWarnings.length} 项待人工确认` : "未触发明确冲突"],
    ["价格读取情况", tmallDisplayLabel(product.snapshot?.priceStatus, "价格状态待确认")],
    ["价格快照", (product.snapshot?.priceTexts || []).join("、") || "未可靠识别"],
    ["交易区读取", transactionModules.length ? `已读取 ${transactionModules.length} 类当前页面信息` : "未可靠识别"],
    ["销售状态", (transaction.statusTexts || []).join("、")],
    ["已享权益", (transaction.benefits?.applied || []).join("、")],
    ["可再享权益", (transaction.benefits?.available || []).join("、")],
    ["履约配送", (transaction.fulfillmentTexts || []).join("、")],
    ["配送地区", (transaction.deliveryRegionTexts || []).join("、")],
    ["售后保障", (transaction.serviceTexts || []).join("、")],
    ["支付方式", (transaction.paymentTexts || []).join("、")],
    ["购买数量", transaction.quantity?.selectedText || ""],
    ["限购信息", (transaction.limitTexts || []).join("、")],
    ["优惠权益", (product.snapshot?.benefitTexts || []).join("、")],
    ["销量快照", (product.snapshot?.salesTexts || []).join("、")],
    ["库存快照", (product.snapshot?.stockTexts || []).join("、")],
    ["经营亮点", (product.snapshot?.commerceHighlights || []).join("、")],
    ["促销信息", (product.snapshot?.promotionTexts || []).join("、")],
    ["服务承诺", (product.snapshot?.serviceTexts || []).join("、")],
    ["可见评价标签", (product.snapshot?.reviewTags || []).join("、")],
    ["快照采集时间", product.snapshot?.observedAt],
    [`${mediaCountPrefix}主图`, (product.media?.images || []).filter((row) => row.kind === "main_image").length],
    ...(finalized && packageKind === "all_sku_main_images" && reusedMainImageCount ? [
      ["实际获取主图", fetchedMainImageCount],
      ["跨规格复用主图", reusedMainImageCount]
    ] : []),
    [`${mediaCountPrefix}详情图`, (product.media?.images || []).filter((row) => row.kind === "detail_image").length],
    ["有效详情内容图", product.effectiveDetailImageCount ?? (product.media?.images || []).filter((row) => row.kind === "detail_image" && TmallModel.detailContentStatus(row) === "content_image").length],
    ["待复核低信息图", (product.media?.images || []).filter((row) => row.kind === "detail_image" && TmallModel.detailContentStatus(row) !== "content_image").length],
    ["质量排除图片", product.media?.ignoredImages?.length || 0],
    [`${mediaCountPrefix}视频`, downloadableVideoCount],
    ["可选内容未展示", optionalAbsences.length],
    ["图文详情读取", tmallDisplayLabel(product.detailLoadState || "not_requested")],
    ["商品视频读取", tmallDisplayLabel(product.videoProbe?.status || "no_player_observed")],
    ["页面视频播放器", product.videoProbe?.playerCount || 0],
    ["各模块读取情况", tmallModuleStatesLabel(product.moduleStates, product)],
    ["商品资料完成情况", tmallDisplayLabel(completionState, "完成情况待确认")]
    ,["商品内容完成情况", tmallDisplayLabel(product.materialStatus || "partial_observed_material")]
    ,["经营信息读取情况", tmallDisplayLabel(product.commerceSnapshotStatus || "not_observed")]
  ];
  const parameters = [["参数名称", "参数值"], ...(product.parameters || []).map((row) => [row.name, row.value])];
  const parameterWarnings = [["当前规格项", "当前规格值", "页面参数项", "页面参数值", "提示原因", "处理状态"],
    ...(product.parameterWarnings || []).map((row) => [row.selectedName, row.selectedValue, row.parameterName, row.parameterValue, row.reason, "需人工确认"])
  ];
  const skus = [["规格组", "可见选项", "页面状态", "当前选择", "本次处理"], ...skuOptionRows.map((row) => [
    row.groupName,
    row.value,
    row.crossItem ? "关联商品" : row.disabled ? "不可选" : "可成交",
    row.selected ? "是" : "",
    row.crossItem
      ? `跳转至商品 ${row.linkedItemId || "待识别"}，未纳入本商品规格下载`
      : row.disabled ? "页面不可选，未纳入下载" : row.captured ? "已采集" : "页面可见，未形成可成交快照"
  ])];
  const skuGalleryRows = [["规格序号", "平台 SKU ID", "页面规格", "读取状态", "主图库", packageKind === "product_data_only" ? "页面已识别主图" : "主图数量", "价格快照", "优惠权益", "库存快照", "采集时间"],
    ...skuSnapshots.map((row, index) => [
      index + 1,
      TmallModel.asText(row.skuId),
      row.selectionLabel || TmallModel.skuSelectionLabel(row.selectedSkuSnapshot || []),
      row.status === "observed" || (!row.status && !row.availability) ? "已读取" : tmallDisplayLabel(row.status || row.availability, "状态待确认"),
      tmallGalleryDisplayLabel(row.galleryId),
      skuMainImageCount(row),
      (row.snapshot?.priceTexts || []).join("、"),
      (row.snapshot?.benefitTexts || []).join("、"),
      (row.snapshot?.stockTexts || []).join("、"),
      row.observedAt || row.snapshot?.observedAt || ""
    ])
  ];
  const prices = [["价格类型", "金额", "页面原文", "局部上下文"], ...(product.snapshot?.priceCandidates || []).map((row) => [tmallDisplayLabel(row.role), row.amount, row.text, row.context])];
  const transactionRows = [["交易模块", "页面可见内容", "读取说明"]];
  const appendTransactionRows = (label, values, note = "读取时点快照") => {
    for (const value of values || []) transactionRows.push([label, value, note]);
  };
  appendTransactionRows("销售状态", transaction.statusTexts);
  appendTransactionRows("已享权益", transaction.benefits?.applied);
  appendTransactionRows("可再享权益", transaction.benefits?.available);
  appendTransactionRows("促销与赠品", transaction.promotionTexts);
  appendTransactionRows("履约与配送", transaction.fulfillmentTexts);
  appendTransactionRows("配送地区", transaction.deliveryRegionTexts);
  appendTransactionRows("售后保障", transaction.serviceTexts);
  appendTransactionRows("支付方式", transaction.paymentTexts);
  appendTransactionRows("库存状态", transaction.stockTexts);
  appendTransactionRows("限购信息", transaction.limitTexts);
  if (transaction.quantity?.selectedText) transactionRows.push(["当前购买数量", transaction.quantity.selectedText, "页面当前选择"]);
  appendTransactionRows("购买入口", transaction.callToActionTexts, "页面当前可见按钮");
  const completedStatus = finalized ? "已下载" : "页面已识别（未下载）";
  const videoStatus = finalized ? "已下载" : "页面已识别（未下载）";
  const media = [["素材类型", "页面原序", "下载序", "宽", "高", "内容判定", "处理状态", "排除原因", "主图库", "对应规格", "公开来源URL"],
    ...(product.media?.images || []).map((row) => [tmallDisplayLabel(row.kind), row.order, row.downloadOrder || "", row.width, row.height, tmallDisplayLabel(TmallModel.detailContentStatus(row)), completedStatus, "", tmallGalleryDisplayLabel(row.galleryId), row.skuSelectionLabel || "", row.url]),
    ...(product.media?.ignoredImages || []).map((row) => [tmallDisplayLabel(row.kind), row.order, row.downloadOrder || "", row.width, row.height, tmallDisplayLabel("excluded_quality"), "质量排除", tmallDisplayLabel(row.reason), "", "", row.url]),
    ...(product.media?.videos || []).map((row, index) => [tmallDisplayLabel("video"), index + 1, index + 1, "", "", "商品视频", videoStatus, "", "", "", typeof row === "string" ? row : row.url]),
    ...(packageSummary.assetFailures || []).map((row) => [tmallDisplayLabel(row.kind || "asset"), row.order || "", row.downloadOrder || "", row.width || "", row.height || "", tmallDisplayLabel("unknown"), row.unavailable ? "页面未提供" : "下载失败", row.reason || row.error || "", tmallGalleryDisplayLabel(row.galleryId), row.skuSelectionLabel || "", row.url || ""]),
    ...optionalAbsences.map((row) => [tmallDisplayLabel(row.kind || "asset"), row.order || "", "", "", "", tmallDisplayLabel("optional_absence"), "正常未提供", row.reason || "页面未展示该可选内容，不计为资料缺口", "", "", ""]),
    ...Array.from({ length: transientVideoCount }, (_unused, index) => [
      tmallDisplayLabel("video"), observedVideoCount + index + 1, observedVideoCount + index + 1, "", "", "商品视频", "当前下载已解析", "临时签名地址不写入资料", "", "", ""
    ])
  ];
  const signals = [["信息类型", "页面可见内容"],
    ...(product.snapshot?.commerceHighlights || []).map((value) => ["经营亮点", value]),
    ...(product.snapshot?.benefitTexts || []).map((value) => ["优惠权益", value]),
    ...(product.snapshot?.promotionTexts || []).map((value) => ["促销信息", value]),
    ...(product.snapshot?.serviceTexts || []).map((value) => ["服务承诺", value]),
    ...(product.snapshot?.reviewTags || []).map((value) => ["评价标签", value])
  ];
  const notes = [["项目", "说明"],
    ["产品", "电商采集大师 · BrandBAI"], ["版本", EXTENSION_VERSION],
    ["结果范围", "仅包含当前登录账号在天猫/淘宝网页端可访问并实际识别到的商品信息。"],
    ["价格等动态字段", "价格、销量、库存与当前SKU均为采集时点快照，不代表长期或全部规格状态。"],
    ["参数适用范围", "商品参数表按页面通用参数保存；除非页面明确绑定当前选中SKU，否则不宣称适用于当前SKU。"],
    ["价格识别", "仅保留价格区域或带明确价格标签/货币符号的页面原文；未可靠识别时保持为空。"],
    ["素材质量", "平台图标、提示图、分隔条或低质量图片会记录为自动过滤项，保留原因但不计为资料缺口，也不影响已收录资料的后续使用。"],
    ["页面读取方式", "商品参数、主图、图文详情和视频按各自页面模块独立读取；图文详情不依赖滚动整页或进入推荐商品区域。"],
    ["识别与下载", finalized
      ? "“页面已识别”表示网页上读取到的内容；“包内成功”与“已下载”才表示文件已经写入本资料包。"
      : "本 Excel 是页面信息清单；“页面已识别”不等于图片或视频已经下载，文件中只保留识别结果与公开来源地址。"],
    ["SKU主图范围", packageKind === "all_sku_main_images"
      ? product.skuCollectionState === "complete_all_visible_skus"
        ? `本包已读取当前商品 ${skuSnapshots.length} 个可成交规格快照；关联商品入口不混入本商品资料。每个规格文件夹的第 1 张为切换该规格后实际显示的成交主图，其余为该规格可见轮播图。`
        : `本包只包含已成功读取的 ${skuSnapshots.length} 个本商品规格快照，仍有 ${unprocessedSkuCombinationCount} 个规格组合尚未读取；关联商品入口不混入本商品资料。`
      : packageKind === "product_data_only"
        ? "本文件不包含主图文件；“规格与主图”记录的是页面识别结果。需要素材文件时，请下载商品资料包或“全部规格与对应主图”。"
        : "本包仅保存下载时当前所选规格的主图，不自动切换其他规格；如需全部规格，请在“更多下载方式”中选择“全部规格与对应主图”。"],
    ["视频隐私边界", "主图播放器临时签名地址只用于本次下载，不写入 Excel、日志或资料包。"],
    ["可选素材缺席", "商品页本身未展示主图视频时记录为“正常未提供”，不计为资料缺口；若已识别视频地址但实际下载失败，仍记录为下载失败。"],
    ["完整性边界", "平台未展示、未加载或不可访问的字段保持为空，不推测补全。"],
    ["导出时间", new Date().toISOString()]
  ];
  const sheets = [
    { name: "商品概览", rows: summary, widths: [24, 90], autoFilter: false, textColumns: [0, 1] },
    { name: "页面通用参数", rows: parameters, widths: [28, 88], textColumns: [0, 1] },
    { name: "规格参数待确认", rows: parameterWarnings, widths: [22, 34, 22, 50, 28, 18], textColumns: [0, 1, 2, 3, 4, 5] },
    { name: "可见规格", rows: skus, widths: [24, 52, 18, 16, 38], textColumns: [0, 1, 2, 3, 4] },
    { name: "规格与主图", rows: skuGalleryRows, widths: [10, 24, 44, 18, 18, 12, 32, 32, 28, 24], textColumns: [1, 2, 3, 4, 6, 7, 8, 9] },
    { name: "价格与权益", rows: prices, widths: [20, 16, 44, 88], textColumns: [0, 1, 2, 3] },
    { name: "交易区快照", rows: transactionRows, widths: [22, 90, 24], textColumns: [0, 1, 2] },
    { name: "素材清单", rows: media, widths: [18, 12, 12, 10, 10, 24, 16, 28, 18, 44, 90], textColumns: [0, 5, 6, 7, 8, 9, 10] },
    { name: "页面经营信息", rows: signals, widths: [22, 90], textColumns: [0, 1] },
    { name: "采集说明", rows: notes, widths: [24, 90], autoFilter: false, textColumns: [0, 1] }
  ];
  if (finalized) {
    sheets.push(packageVerificationSheet(packageSummary,
      "价格、销量、库存和当前 SKU 均为采集时点快照；评价和问大家不进入商品资料包，需作为独立任务下载。"));
  }
  return XlsxExporter.buildWorkbook(sheets, { title: `BrandBAI 商品资料 ${product.itemId}` });
}

async function buildTmallReviewWorkbook(product, reviews, task) {
  const rows = [["序号", "商品ID", "评价ID", "类型", "评价者化名", "评价时间", "已购规格", "评价内容", "ID来源", "采集时间"]];
  reviews.forEach((row, index) => rows.push([
    index + 1, TmallModel.asText(row.itemId), TmallModel.asText(row.reviewId), row.role === "followup" ? "追评" : "评价", row.authorId,
    row.dateText, row.purchasedSkuText, row.content, row.reviewIdType, row.collectedAt
  ]));
  const notes = [["项目", "说明"], ["商品标题", product.title], ["商品链接", product.canonicalUrl],
    ["已保存评价", reviews.length],
    ["完成情况", task?.completeness === "complete_visible_panel_exhausted"
      ? "当前可见评价面板已加载到底。" : "本文件为当前已保存结果，评价下载尚未确认完整。"],
    ["平台折叠", task?.foldedCount ? `页面提示已折叠 ${task.foldedCount} 条，未将当前结果表述为全部评价。` : "当前未读取到平台折叠提示。"],
    ["数据边界", "仅包含当前登录账号在商品页可访问、页面实际返回并成功保存的评价与追评。"],
    ["隐私处理", "评价者名称默认转换为稳定化名；不导出登录凭据、Cookie 或请求头。"],
    ["导出时间", new Date().toISOString()]
  ];
  return XlsxExporter.buildWorkbook([
    { name: "评价明细", rows, widths: [8, 24, 24, 10, 20, 24, 40, 70, 16, 24], textColumns: [1, 2] },
    { name: "采集说明", rows: notes, widths: [24, 90], autoFilter: false, textColumns: [0, 1] }
  ], { title: `BrandBAI 商品评价 ${product.itemId}` });
}

async function buildTmallQaWorkbook(product) {
  const qa = product.qaData || { questions: [], questionCount: 0, answerCount: 0, totalHint: 0, completeness: "not_collected" };
  const questionRows = [["序号", "问题ID", "商品ID", "问题", "回答数量", "采集时间"]];
  const answerRows = [["序号", "问题ID", "商品ID", "问题", "回答者化名", "回答内容", "购买/身份标签", "回答时间与规格", "采集时间"]];
  let answerIndex = 0;
  (qa.questions || []).forEach((question, questionIndex) => {
    questionRows.push([questionIndex + 1, TmallModel.asText(question.questionId), TmallModel.asText(product.itemId), question.questionText, question.answers.length, qa.collectedAt || ""]);
    question.answers.forEach((answer) => {
      answerIndex += 1;
      answerRows.push([
        answerIndex, TmallModel.asText(question.questionId), TmallModel.asText(product.itemId), question.questionText, answer.authorId, answer.content,
        answer.buyerTag, answer.metaText, qa.collectedAt || ""
      ]);
    });
  });
  const notes = [["项目", "说明"], ["商品标题", product.title], ["商品链接", product.canonicalUrl],
    ["页面问题总数提示", qa.totalHint || "未读取到"], ["已保存问题", qa.questionCount || 0], ["已保存回答", qa.answerCount || 0],
    ["完成情况", qa.completeness === "complete_visible_qa_exhausted"
      ? "当前可见问答列表已加载到底。" : "本文件为当前页面已成功读取的问答，尚未确认覆盖页面提示的全部问题。"],
    ["回答范围", "每个问题只保存问答列表当前展示的一条回答；不会点击“查看全部回答”。"],
    ["数据边界", "只包含当前登录账号在商品页可访问并实际返回的问题，以及每题当前展示的一条回答；隐藏、折叠或不可访问回答不进入导出。"],
    ["隐私处理", "回答者名称转换为稳定化名；不导出登录凭据、Cookie 或请求头。"],
    ["导出时间", new Date().toISOString()]
  ];
  return XlsxExporter.buildWorkbook([
    { name: "问题清单", rows: questionRows, widths: [8, 22, 24, 70, 12, 24], textColumns: [1, 2] },
    { name: "回答明细", rows: answerRows, widths: [8, 22, 24, 60, 20, 70, 24, 50, 24], textColumns: [1, 2] },
    { name: "采集说明", rows: notes, widths: [24, 90], autoFilter: false, textColumns: [0, 1] }
  ], { title: `BrandBAI 商品问答 ${product.itemId}` });
}

async function downloadWorkbook(blob, filename) {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const url = `data:${blob.type || "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"};base64,${bytesToBase64(bytes)}`;
  const downloadId = await startConsentBoundDownload({ url, filename, saveAs: false, conflictAction: "uniquify" });
  return { filename, downloadId };
}

async function exportTmallProduct(message) {
  const product = await getTmallProduct(message.itemId);
  if (!product) throw new Error("请先重新识别当前商品");
  const exportProduct = message.scope === "product_data_only" ? {
    ...product,
    media: { images: [], videos: [], ignoredImages: [] },
    detailLoadState: "not_requested",
    videoProbe: { status: "not_requested", playerCount: 0 },
    moduleStates: product.moduleStates?.product_data
      ? { product_data: product.moduleStates.product_data }
      : {}
  } : product;
  const blob = await buildTmallProductWorkbook(exportProduct, {
    packageKind: "product_data_only",
    finalized: false
  });
  const title = TmallModel.safeFilename(product.title, `商品_${product.itemId}`, 32);
  return downloadWorkbook(blob, `BrandBAI/商品资料/BrandBAI_商品资料_${title}_${product.itemId}_${dateStamp()}.xlsx`);
}

async function exportTmallReviews(message) {
  const task = message.taskId ? await getTmallTask(message.taskId) : await activeTmallTask(Number(message.tabId), message.itemId);
  const itemId = TmallModel.asText(message.itemId || task?.itemId);
  const product = await getTmallProduct(itemId);
  const reviews = await listTmallReviews(itemId);
  if (!product || !reviews.length) throw new Error("当前没有可导出的评价");
  const blob = await buildTmallReviewWorkbook(product, reviews, task);
  const partial = task?.completeness === "complete_visible_panel_exhausted" ? "" : `_当前进度_${reviews.length}条`;
  const title = TmallModel.safeFilename(product.title, `商品_${itemId}`, 28);
  return { ...(await downloadWorkbook(blob, `BrandBAI/评价明细/BrandBAI_评价明细_${title}_${itemId}${partial}_${dateStamp()}.xlsx`)), reviewCount: reviews.length, task };
}

async function exportTmallQa(message) {
  const product = await getTmallProduct(message.itemId);
  if (!product?.qaData?.questionCount) throw new Error("当前没有可导出的问大家数据");
  const blob = await buildTmallQaWorkbook(product);
  const qa = product.qaData;
  const partial = qa.completeness === "complete_visible_qa_exhausted" ? "" : `_当前进度_${qa.questionCount}问`;
  const title = TmallModel.safeFilename(product.title, `商品_${product.itemId}`, 28);
  return {
    ...(await downloadWorkbook(blob, `BrandBAI/问大家/BrandBAI_问大家_${title}_${product.itemId}${partial}_${dateStamp()}.xlsx`)),
    questionCount: qa.questionCount,
    answerCount: qa.answerCount,
    qaData: qa
  };
}

function tmallAssetJobs(product, options, rootFolder, resolvedVideoGroups = [], assetFolder = "02_商品素材") {
  const base = `${rootFolder}/${assetFolder}`;
  const assets = [];
  const failures = [];
  const optionalAbsences = [];
  const addImageRows = (rows, kind, folder, metadata = {}) => {
    if (!rows.length) {
      failures.push({ name: `${folder}`, error: "当前页面未识别到可用素材地址", unavailable: true, ...metadata });
      return;
    }
    rows.forEach((row, index) => {
      const extension = mediaExtension(row.url, "jpg");
      const candidates = RuntimePolicy.filterAllowedMediaUrls(
        TmallModel.imageDownloadCandidates([...(row.candidates || []), row.url]),
        "commerce"
      );
      if (!candidates.length) {
        failures.push({ name: `${folder} ${index + 1}`, error: "素材地址不属于当前平台允许的媒体域名", unavailable: false });
        return;
      }
      const fileLabel = kind === "main_image" ? "主图" : kind === "detail_image" ? "详情图" : "素材";
      assets.push({
        // Every commerce asset is owned by the current product. Never reuse a
        // creator/note/post loop variable from another platform's planner.
        kind: "image", workId: product.itemId,
        name: `${base}/${folder}/${String(index + 1).padStart(3, "0")}_${fileLabel}.${extension}`,
        candidates,
        credentialModes: ["omit", "include"],
        commerceImageKind: kind,
        commerceMediaKind: kind,
        sourceOrder: Number(row.order || index + 1),
        downloadOrder: index + 1,
        sourceUrl: row.url,
        commerceReuseKey: kind === "main_image"
          ? `tmall-main:${TmallModel.canonicalImageAssetKey(row.url)}`
          : "",
        ...metadata
      });
    });
  };
  if (options.mainImages) {
    const currentMainImages = TmallModel.skuMainImagesForSnapshot(product.media?.images || []);
    const currentSnapshot = {
      snapshotKey: TmallModel.skuSnapshotKey(product),
      skuId: product.selectedSkuId || "",
      selectionLabel: TmallModel.skuSelectionLabel(product.selectedSkuSnapshot || []),
      galleryId: "SKU图库_001",
      galleryFingerprint: TmallModel.mainGalleryFingerprint(currentMainImages),
      mainImages: currentMainImages
    };
    const snapshots = options.allSkuMainImages === true && (product.skuSnapshots || []).length
      ? product.skuSnapshots
      : [currentSnapshot];
    const galleries = new Map();
    for (const snapshot of snapshots) {
      const galleryId = TmallModel.asText(snapshot.galleryId) || `SKU图库_${String(galleries.size + 1).padStart(3, "0")}`;
      if (!galleries.has(galleryId)) galleries.set(galleryId, snapshot);
    }
    for (const [galleryId, snapshot] of galleries.entries()) {
      const label = TmallModel.safeFilename(snapshot.selectionLabel || snapshot.skuId || galleryId, "SKU", 38);
      addImageRows(snapshot.mainImages || [], "main_image", `主图/${galleryId}_${label}`, {
        skuGalleryId: galleryId,
        skuSnapshotKey: snapshot.snapshotKey || TmallModel.skuSnapshotKey(snapshot),
        skuSelectionLabel: snapshot.selectionLabel || ""
      });
    }
  }
  if (options.detailImages) {
    addImageRows((product.media?.images || []).filter((row) => row.kind === "detail_image"), "detail_image", "详情图");
  }
  let videoCount = 0;
  let transientVideoCount = 0;
  if (options.video) {
    const videos = product.media?.videos || [];
    const transientGroups = (resolvedVideoGroups || []).filter((row) => Array.isArray(row?.candidates) && row.candidates.length);
    const effectiveVideos = videos.length
      ? videos.map((video, index) => ({ video, index, transientOnly: false }))
      : transientGroups.map((row, index) => ({ video: { candidates: row.candidates }, index, transientOnly: true }));
    const optionalVideoAbsence = BatchOutcome.optionalCommerceVideoAbsence({
      requested: true,
      observedCount: videos.length,
      resolvedCount: transientGroups.length
    });
    if (optionalVideoAbsence) optionalAbsences.push(optionalVideoAbsence);
    effectiveVideos.forEach(({ video, index, transientOnly }) => {
      const originalCandidates = transientOnly ? [] : (typeof video === "string" ? [video] : (video.candidates || [video.url]));
      const resolvedCandidates = transientOnly ? video.candidates : (resolvedVideoGroups.find((row) => Number(row?.index) === index)?.candidates || []);
      const candidates = RuntimePolicy.filterAllowedMediaUrls(
        TmallModel.unique([...resolvedCandidates, ...originalCandidates]),
        "commerce"
      );
      if (!candidates.length) {
        failures.push({ name: `商品视频 ${index + 1}`, error: "素材地址不属于当前平台允许的媒体域名", unavailable: false });
        return;
      }
      assets.push({
        kind: "video", workId: product.itemId,
        name: `${base}/视频/${String(index + 1).padStart(3, "0")}_商品视频.mp4`,
        candidates,
        credentialModes: ["omit", "include"],
        commerceMediaKind: "video",
        sourceOrder: index + 1,
        sourceUrl: candidates[0] || ""
      });
      videoCount += 1;
      if (transientOnly) transientVideoCount += 1;
    });
  }
  return { assets, failures, optionalAbsences, videoCount, transientVideoCount };
}

function finalizedTmallProduct(product, successes = [], failures = [], state = {}) {
  const successfulImages = successes.filter((row) => row?.commerceImageKind).map((row) => ({
    kind: row.commerceImageKind,
    order: Number(row.sourceOrder || 0),
    downloadOrder: Number(row.downloadOrder || 0),
    width: Number(row.actualWidth || 0),
    height: Number(row.actualHeight || 0),
    url: TmallModel.safeMediaUrl(row.sourceUrl, "image"),
    downloadedName: TmallModel.asText(row.name),
    downloadedBytes: Number(row.size || 0),
    contentStatus: TmallModel.detailContentStatus({
      kind: row.commerceImageKind,
      width: Number(row.actualWidth || 0),
      height: Number(row.actualHeight || 0),
      downloadedBytes: Number(row.size || 0),
      url: row.sourceUrl
    }),
    galleryId: TmallModel.asText(row.skuGalleryId),
    skuSnapshotKey: TmallModel.asText(row.skuSnapshotKey),
    skuSelectionLabel: TmallModel.asText(row.skuSelectionLabel)
  })).filter((row) => row.url && row.width && row.height);
  const qualityExcluded = failures.filter((row) => row?.qualityExcluded && row?.commerceImageKind).map((row) => ({
    kind: row.commerceImageKind,
    order: Number(row.sourceOrder || 0),
    downloadOrder: Number(row.downloadOrder || 0),
    width: Number(row.actualWidth || 0),
    height: Number(row.actualHeight || 0),
    url: TmallModel.safeMediaUrl(row.sourceUrl, "image"),
    reason: TmallModel.asText(row.qualityReason || row.error || "downloaded_image_quality_excluded")
  })).filter((row) => row.url);
  const successfulVideos = successes.filter((row) => row?.commerceMediaKind === "video").map(() => ({
    url: "",
    candidates: []
  }));
  const moduleStates = { ...(product.moduleStates || {}) };
  for (const [moduleName, kind] of [["main_images", "main_image"], ["detail_images", "detail_image"]]) {
    if (!moduleStates[moduleName]) continue;
    const count = successfulImages.filter((row) => row.kind === kind).length;
    moduleStates[moduleName] = { status: count ? "observed" : "not_observed", count };
  }
  if (moduleStates.video) moduleStates.video = { status: successfulVideos.length ? "observed" : "not_observed", count: successfulVideos.length };
  const unavailableCount = failures.filter((row) => row?.unavailable && !row?.qualityExcluded).length;
  const failureCount = failures.filter((row) => !row?.unavailable && !row?.qualityExcluded).length;
  const effectiveDetailImageCount = successfulImages.filter((row) => row.kind === "detail_image" && row.contentStatus === "content_image").length;
  const requiredMaterialPartial = Object.entries(moduleStates).some(([name, stateRow]) => name !== "video" && stateRow?.status !== "observed");
  return {
    ...product,
    media: {
      images: successfulImages,
      ignoredImages: [...(product.media?.ignoredImages || []), ...qualityExcluded],
      videos: successfulVideos
    },
    moduleStates,
    effectiveDetailImageCount,
    materialStatus: requiredMaterialPartial || failureCount || unavailableCount ? "partial_observed_material" : "complete_observed_material",
    commerceSnapshotStatus: product.commerceSnapshotStatus || "not_observed",
    completionState: BatchOutcome.commerceCompletionState(product.completionState, {
      partial: Boolean(state.partial),
      pendingCount: Number(state.pendingCount || 0),
      unavailableCount,
      failureCount,
      qualityExcludedCount: failures.filter((row) => row?.qualityExcluded).length
    })
  };
}

async function finalizeTmallPackageFiles(message) {
  const product = message.product;
  if (!product?.itemId) throw new Error("商品资料缺少商品ID，无法生成最终清单");
  const successes = Array.isArray(message.successes) ? message.successes : [];
  const failures = Array.isArray(message.failures) ? message.failures : [];
  const optionalAbsences = Array.isArray(message.optionalAbsences) ? message.optionalAbsences : [];
  const finalProduct = finalizedTmallProduct(product, successes, failures, {
    partial: Boolean(message.partial),
    pendingCount: Number(message.pendingCount || 0)
  });
  const assetFailures = failures.filter((row) => !row?.qualityExcluded).map((row) => ({
    kind: row.commerceImageKind || row.commerceMediaKind || "asset",
    order: Number(row.sourceOrder || 0),
    downloadOrder: Number(row.downloadOrder || 0),
    width: Number(row.actualWidth || 0),
    height: Number(row.actualHeight || 0),
    unavailable: Boolean(row.unavailable),
    reason: TmallModel.asText(row.qualityReason || row.error),
    url: TmallModel.safeMediaUrl(row.sourceUrl, row.commerceMediaKind === "video" ? "video" : "image"),
    galleryId: TmallModel.asText(row.skuGalleryId),
    skuSnapshotKey: TmallModel.asText(row.skuSnapshotKey),
    skuSelectionLabel: TmallModel.asText(row.skuSelectionLabel)
  }));
  const packageOptions = {
    videoCount: successes.filter((row) => row?.commerceMediaKind === "video").length,
    transientVideoCount: Number(message.transientVideoCount || 0),
    failures,
    successes,
    assetFailures,
    optionalAbsences,
    partial: Boolean(message.partial),
    pendingCount: Number(message.pendingCount || 0),
    preflightQualityExcludedCount: Number(message.preflightQualityExcludedCount || 0),
    packageStructure: "01_商品资料.xlsx；02_商品素材/",
    packageKind: TmallModel.asText(message.packageKind) || "current_sku_full_package",
    finalized: true
  };
  const workbook = message.moduleOnly
    ? await buildCompactPackageWorkbook(`BrandBAI ${message.moduleLabel || "商品素材"} ${product.itemId}`, [
      ["平台", TmallModel.platformLabel(product)],
      ["商品ID", TmallModel.asText(product.itemId)],
      ["商品标题", product.title],
      ["店铺", product.shopName],
      ["商品链接", product.canonicalUrl],
      ["本次下载范围", message.moduleLabel || "商品素材"],
      ["当前选择SKU ID", TmallModel.asText(product.selectedSkuId)],
      ["当前选中规格", (product.selectedSkuSnapshot || []).map((row) => `${row.name}：${row.value}`).join("；") || "未可靠识别"],
      ["全部SKU读取状态", tmallSkuCollectionLabel(product.skuCollectionState)],
      ["已保存可成交SKU快照", (product.skuSnapshots || []).length],
      ["独立主图库", new Set((product.skuSnapshots || []).map((row) => row.galleryId).filter(Boolean)).size],
      ["快照采集时间", product.snapshot?.observedAt || ""]
    ], packageOptions,
    "本工作簿对应本次按钮选择的商品素材模块；其他商品模块、用户评价和问大家不会进入本资料包，主图视频临时签名地址也不会写入文件。")
    : await buildTmallProductWorkbook(finalProduct, packageOptions);
  const bytes = new Uint8Array(await workbook.arrayBuffer());
  return {
    staticFiles: [{
      name: `${message.rootFolder}/01_商品资料.xlsx`,
      base64: bytesToBase64(bytes)
    }]
  };
}

async function startTmallPackage(message, sender = {}) {
  const tabId = Number(message.tabId || sender.tab?.id);
  const product = await getTmallProduct(message.itemId);
  if (!product) throw new Error("请先重新识别当前商品");
  const options = { mainImages: true, detailImages: true, video: true, ...(message.options || {}) };
  const moduleOnly = message.mode === "module";
  const selectedModuleLabels = [
    options.mainImages ? "主图" : "",
    options.detailImages ? "详情图" : "",
    options.video ? "视频" : ""
  ].filter(Boolean);
  const moduleLabel = selectedModuleLabels.length ? `商品${selectedModuleLabels.join("与")}` : "商品素材";
  const packageKind = moduleOnly
    ? "module"
    : options.allSkuMainImages === true ? "all_sku_main_images" : "current_sku_full_package";
  const title = TmallModel.safeFilename(product.title, `商品_${product.itemId}`, 34);
  const packageLabel = packageKind === "all_sku_main_images" ? "全部规格与主图" : "商品资料包";
  const rootFolder = moduleOnly
    ? `BrandBAI_${moduleLabel}_${title}_${product.itemId}_${dateStamp()}`
    : `BrandBAI_${packageLabel}_${title}_${product.itemId}_${dateStamp()}`;
  const filename = `${rootFolder}.zip`;
  const assetFolder = "02_商品素材";
  const plan = tmallAssetJobs(product, options, rootFolder, message.videoCandidates || [], assetFolder);
  for (const failure of message.collectionFailures || []) {
    plan.failures.push({ name: TmallModel.asText(failure?.name) || "商品模块", error: TmallModel.asText(failure?.error) || "模块读取失败", unavailable: false });
  }
  if (options.allSkuMainImages === true) {
    const summary = product.skuCollectionSummary || {};
    const failedCount = Number(summary.failedCount || 0);
    const unprocessedCount = Number(summary.unprocessedCount || 0);
    if (failedCount || unprocessedCount) {
      const details = [
        failedCount ? `${failedCount} 个规格读取失败` : "",
        unprocessedCount ? `${unprocessedCount} 个规格尚未处理` : ""
      ].filter(Boolean).join("；");
      plan.failures.push({
        name: "全部规格读取",
        error: `${details}；已保存的规格与主图仍会保留在资料包中`,
        unavailable: false,
        kind: "sku_snapshot"
      });
    }
  }
  if (moduleOnly && !plan.assets.length) {
    throw new Error(plan.failures[0]?.error || plan.optionalAbsences[0]?.reason || `当前页面未识别到可下载的${moduleLabel}`);
  }
  const staticFiles = [];
  const jobId = `commerce-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  const preflightQualityExcludedCount = (product.media?.ignoredImages || []).filter((row) => {
    if (row.kind === "main_image") return options.mainImages;
    if (row.kind === "detail_image") return options.detailImages;
    return false;
  }).length;
  const initialUnavailableCount = plan.failures.filter((row) => row?.unavailable !== false && !row?.qualityExcluded).length;
  const initialFailureCount = plan.failures.filter((row) => row?.unavailable === false && !row?.qualityExcluded).length;
  const jobState = await registerBatchJob({
    jobId, tabId, platform: "commerce", status: "running", resumable: true,
    contextScope: "product", contextId: String(message.context?.contextId || product.itemId || ""), contextUrl: String(message.context?.contextUrl || product.canonicalUrl || ""),
    completed: 0, total: plan.assets.length, expectedCount: plan.assets.length + plan.failures.length + preflightQualityExcludedCount,
    processedCount: plan.failures.length + preflightQualityExcludedCount, successCount: 0, unavailableCount: initialUnavailableCount, failureCount: initialFailureCount,
    qualityExcludedCount: preflightQualityExcludedCount,
    optionalAbsentCount: plan.optionalAbsences.length,
    currentName: "正在准备商品资料", currentBytes: 0, currentTotalBytes: 0,
    workCount: 1, filename, startedAt: new Date().toISOString()
  });
  const startedJob = await startRegisteredZipJob(jobState, {
      jobId, tabId, platform: "commerce", rootFolder, filename, workCount: 1,
      staticFiles,
      includeReportFile: false,
      assets: plan.assets,
      initialFailures: plan.failures,
      optionalAbsences: plan.optionalAbsences,
      preflightQualityExcludedCount,
      commerceFinalization: {
        product,
        transientVideoCount: plan.transientVideoCount,
        moduleOnly,
        moduleLabel,
        packageKind
      }
  });
  return { ...startedJob, packaging: true, works: 1, assetsPlanned: plan.assets.length, filename };
}

function douyinCommerceAssetJobs(work, rootFolder) {
  const commerce = workCommerce(work);
  const products = (commerce?.products || []).filter((product) => product.observationStatus === "detail_observed");
  const assets = [];
  const failures = [];
  const seenMedia = new Set();
  let downloadOrder = 0;
  products.forEach((product, productIndex) => {
    const productTitle = DownloadNaming.sanitizeComponent(
      product.title || product.shortTitle,
      `商品_${productIndex + 1}`,
      34
    );
    const folder = `${rootFolder}/02_商品素材/商品_${String(productIndex + 1).padStart(2, "0")}_${productTitle}`;
    for (const image of product.images || []) {
      const mediaKey = CommerceModel.mediaKey(image.url);
      if (!mediaKey || seenMedia.has(mediaKey)) continue;
      seenMedia.add(mediaKey);
      const candidates = RuntimePolicy.filterAllowedMediaUrls([image.url], "douyin");
      if (!candidates.length) {
        failures.push({
          name: `${productTitle}｜第 ${Number(image.order || 0) || "?"} 张商品图`,
          kind: "image",
          workId: work.awemeId,
          sourceUrl: image.url,
          sourceOrder: Number(image.order || 0),
          commerceImageKind: "product_image",
          commerceMediaKind: "image",
          unavailable: true,
          error: "商品图片地址不在受支持的抖音公开媒体域名内"
        });
        continue;
      }
      downloadOrder += 1;
      assets.push({
        kind: "image",
        workId: work.awemeId,
        name: `${folder}/${String(Number(image.order || downloadOrder)).padStart(3, "0")}_商品图.${mediaExtension(image.url, "jpg")}`,
        candidates,
        credentialModes: ["omit", "include"],
        sourceUrl: image.url,
        sourceOrder: Number(image.order || downloadOrder),
        downloadOrder,
        commerceImageKind: "product_image",
        commerceMediaKind: "image",
        assetIndex: downloadOrder
      });
    }
  });
  if (!assets.length && !failures.length) {
    failures.push({
      name: "商品图片",
      kind: "image",
      workId: work.awemeId,
      commerceImageKind: "product_image",
      commerceMediaKind: "image",
      unavailable: true,
      error: "当前已读取商品卡未识别到可下载的公开商品图片"
    });
  }
  return { assets, failures, products };
}

async function refreshDouyinCommerceForPackage(tabId, awemeId) {
  let response;
  try {
    response = await chrome.tabs.sendMessage(tabId, {
      type: "COLLECT_DOUYIN_COMMERCE_PRODUCTS",
      expectedCollectorBuild: EXTENSION_VERSION
    });
  } catch (_error) {
    throw new Error("当前抖音页面未连接到最新版采集脚本，请刷新页面后重试");
  }
  if (!response?.ok) throw new Error(response?.error || "当前商品资料重新读取失败，请保持商品卡打开后重试");
  const collectorBuild = WorkModel.asText(response.collectorBuild);
  if (collectorBuild !== EXTENSION_VERSION) {
    throw new Error(`插件已更新到 v${EXTENSION_VERSION}，当前抖音页面仍运行 v${collectorBuild || "未知"} 采集脚本；请刷新当前页面后重试`);
  }
  if (WorkModel.asText(response.workId) !== awemeId) {
    throw new Error("读取商品资料期间当前作品已经切换，请回到目标作品后重试");
  }
  const freshCommerce = CommerceModel.normalizeObservation(response.commerce || {});
  const freshProducts = (freshCommerce?.products || []).filter((product) => product.observationStatus === "detail_observed");
  if (freshCommerce?.sourceWorkId !== awemeId || !freshProducts.length) {
    throw new Error("当前商品详情未能重新绑定到目标作品，请保持商品卡打开后重试");
  }
  const works = await readWorksForTab(tabId);
  const work = works.find((row) => WorkModel.workIdentityIds(row).includes(awemeId));
  const persistedCommerce = workCommerce(work);
  if (!work || persistedCommerce?.sourceWorkId !== awemeId
      || persistedCommerce.collectorBuild !== EXTENSION_VERSION
      || persistedCommerce.observedAt !== freshCommerce.observedAt
      || !(persistedCommerce.products || []).some((product) => product.observationStatus === "detail_observed")) {
    throw new Error("最新商品资料未能写入当前作品，请重新识别后再试");
  }
  return work;
}

async function startDouyinCommercePackage(message, sender = {}) {
  const tabId = Number(message.tabId || sender.tab?.id);
  const awemeId = WorkModel.asText(message.awemeId);
  if (!Number.isInteger(tabId) || !/^\d{8,}$/.test(awemeId)) throw new Error("当前作品编号尚未稳定识别，请重新识别后再试");
  // Product packages are generated from a just-in-time page capture, never
  // from whichever commerce snapshot happened to be stored previously. This
  // mirrors the Tmall task boundary and makes a purchase-panel selection that
  // became visible after the first read part of the same package transaction.
  const work = await refreshDouyinCommerceForPackage(tabId, awemeId);
  const commerce = workCommerce(work);
  const products = (commerce?.products || []).filter((product) => product.observationStatus === "detail_observed");
  if (!products.length) throw new Error("请先读取当前作品的商品资料，再下载商品资料包");
  const primaryProduct = products[0];
  const title = DownloadNaming.sanitizeComponent(
    primaryProduct.title || primaryProduct.shortTitle,
    `商品_${awemeId}`,
    38
  );
  const rootFolder = `BrandBAI_抖音商品资料_${title}_${awemeId}_${dateStamp()}`;
  const filename = `${rootFolder}.zip`;
  const plan = douyinCommerceAssetJobs(work, rootFolder);
  const jobId = `douyin-commerce-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  const jobState = await registerBatchJob({
    jobId,
    tabId,
    platform: "douyin",
    packageKind: "douyin_commerce",
    singlePackage: false,
    contextScope: "work",
    contextId: awemeId,
    contextUrl: String(message.context?.contextUrl || work.sourceUrl || ""),
    status: "running",
    resumable: true,
    completed: 0,
    total: plan.assets.length,
    expectedCount: plan.assets.length + plan.failures.length,
    processedCount: plan.failures.length,
    successCount: 0,
    unavailableCount: plan.failures.length,
    failureCount: 0,
    qualityExcludedCount: 0,
    duplicateExcludedCount: 0,
    currentName: "正在准备商品资料",
    currentBytes: 0,
    currentTotalBytes: 0,
    workCount: 1,
    filename,
    startedAt: new Date().toISOString()
  });
  const startedJob = await startRegisteredZipJob(jobState, {
    jobId,
    tabId,
    platform: "douyin",
    packageKind: "douyin_commerce",
    rootFolder,
    filename,
    workCount: 1,
    includeReportFile: false,
    assets: plan.assets,
    initialFailures: plan.failures,
    contentFinalization: { douyinCommerce: workbookWorkSnapshot(work) }
  });
  return {
    ...startedJob,
    packageKind: "douyin_commerce",
    packaging: true,
    works: 1,
    assetsPlanned: plan.assets.length,
    initialUnavailable: plan.failures.length,
    filename
  };
}

function normalizedXhsPayload(message) {
  const scope = XiaohongshuModel.asText(message.scope || message.page?.pageType || (message.note ? "note" : "list"));
  const note = message.note ? XiaohongshuModel.normalizeNote(message.note, message.page?.url || "") : null;
  const records = (message.records || []).map((row, index) => XiaohongshuModel.normalizeListRecord(row, index)).filter(Boolean);
  const notes = (message.notes || []).map((row) => XiaohongshuModel.normalizeNote(row, row?.canonicalUrl || "")).filter(Boolean);
  const comments = note ? XiaohongshuModel.normalizeComments(message.comments || [], note.noteId, false) : [];
  const options = {
    includeData: message.options?.includeData !== false,
    includeAssets: message.options?.includeAssets !== false,
    includeComments: Boolean(message.options?.includeComments),
    fullDetails: Boolean(message.options?.fullDetails)
  };
  const detailFailures = (message.detailFailures || []).map((row) => ({
    name: XiaohongshuModel.asText(row?.name || row?.noteId || "笔记详情"),
    noteId: XiaohongshuModel.asText(row?.noteId),
    error: XiaohongshuModel.asText(row?.error || "当前笔记详情未能打开")
  }));
  if (scope === "note" && !note) throw new Error("请先重新识别当前小红书笔记");
  if (["profile", "search"].includes(scope) && !records.length) throw new Error("当前页面还没有识别到可整理的笔记");
  if (["profile", "search"].includes(scope) && options.fullDetails && !notes.length) throw new Error("所选笔记详情均未能完整读取");
  const search = {
    ...(message.search || {}),
    keyword: XiaohongshuModel.decodeTextComponent(message.search?.keyword || message.page?.keyword)
  };
  if (scope === "search") {
    search.filterDimensions = XiaohongshuModel.normalizeSearchFilterDimensions(search);
    search.filters = XiaohongshuModel.searchFilterTags(search);
  }
  return { scope, note, notes, records, comments, options, detailFailures, page: message.page || {}, profile: message.profile || {}, search, completeness: XiaohongshuModel.asText(message.completeness) };
}

function publicUrlWithoutAccessParameters(value) {
  try {
    const url = new URL(String(value || ""));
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

function xhsDisplayValue(value, fallback = "页面未显示") {
  const text = XiaohongshuModel.asText(value);
  const labels = {
    not_visible: "页面未显示",
    not_requested: "本次未请求",
    not_available: "公开页面未提供",
    failed: "采集失败"
  };
  return labels[text] || text || fallback;
}

function xhsSearchFilterValue(value, key) {
  return XiaohongshuModel.normalizeSearchFilterDimensions(value || {})[key] || "";
}

function xhsSearchFilterTagsText(value) {
  return XiaohongshuModel.searchFilterTags(value || {}).join("｜");
}

function xhsProjectSourceSignature(row) {
  return [
    XiaohongshuModel.asText(row?.scope),
    XiaohongshuModel.asText(row?.keyword),
    XiaohongshuModel.asText(row?.profileId),
    XiaohongshuModel.asText(row?.tab),
    XiaohongshuModel.unique(row?.filters).sort().join("｜"),
    publicUrlWithoutAccessParameters(row?.pageUrl)
  ].join("||");
}

function xhsProjectBatchMetadata(snapshots) {
  const seen = new Map();
  const metadata = new Map();
  (snapshots || []).forEach((row, index) => {
    const signature = xhsProjectSourceSignature(row);
    const occurrence = (seen.get(signature) || 0) + 1;
    seen.set(signature, occurrence);
    metadata.set(row.snapshotId, {
      label: `批次 ${String(index + 1).padStart(3, "0")}`,
      repeated: occurrence > 1 ? `是（第 ${occurrence} 次）` : "否"
    });
  });
  return metadata;
}

async function buildXhsNoteWorkbook(note, options = {}) {
  const successfulAssets = new Map();
  for (const row of Array.isArray(options.successes) ? options.successes : []) {
    if (!row?.kind || !Number(row?.assetIndex)) continue;
    successfulAssets.set(`${row.kind}:${Number(row.assetIndex)}`, row);
  }
  const failedAssets = new Map();
  for (const row of Array.isArray(options.failures) ? options.failures : []) {
    if (!row?.kind || !Number(row?.assetIndex)) continue;
    failedAssets.set(`${row.kind}:${Number(row.assetIndex)}`, row);
  }
  const rows = [["字段", "内容"],
    ["笔记ID", note.noteId], ["笔记类型", note.noteType], ["标题", note.title], ["正文", note.body],
    ["作者", note.authorName], ["发布时间", note.publishedAtText], ["IP属地", note.regionText],
    ["话题", note.topics.join("、")], ["提及", note.mentions.join("、")],
    ["点赞", note.metrics.likes], ["收藏", note.metrics.collects], ["评论", note.metrics.comments], ["分享", note.metrics.shares],
    ["图片数量", note.images.length], ["可保存视频数量", note.videos.length], ["笔记链接", publicUrlWithoutAccessParameters(note.canonicalUrl)],
    ["素材完整性", XiaohongshuModel.completionLabel(note.completionState)], ["采集时间", note.collectedAt]
  ];
  const creatorRows = [["字段", "内容"],
    ["平台", "小红书"], ["昵称", note.authorName], ["稳定作者ID", note.authorPlatformId],
    ["主页链接", publicUrlWithoutAccessParameters(note.authorProfileUrl)], ["简介", ""],
    ["当前粉丝数", ""], ["当前累计获赞", ""], ["快照时间", note.collectedAt],
    ["来源笔记ID", note.noteId], ["来源笔记链接", publicUrlWithoutAccessParameters(note.canonicalUrl)],
    ["采集边界", "只记录当前单篇笔记页已经展示或加载的公开作者信息；未进入作者主页。"],
    ["空值规则", "当前单篇页未展示的简介、粉丝数和累计获赞保持为空，不写成 0。"],
    ["分析边界", "不下载作者头像，不自动生成达人结论、互动率或商业判断。"]
  ];
  const allAssets = [...note.images, ...note.videos];
  const assets = [["序号", "素材类型", "页面标注宽", "页面标注高", "实际宽", "实际高", "下载状态", "ZIP内文件名", "源地址"]];
  allAssets.forEach((asset, index) => {
    const key = `${asset.kind}:${Number(asset.order || 0)}`;
    const success = successfulAssets.get(key);
    const failure = failedAssets.get(key);
    assets.push([
      index + 1,
      asset.kind === "image" ? "图片" : "视频",
      xhsDisplayValue(asset.width),
      xhsDisplayValue(asset.height),
      success?.actualWidth || "",
      success?.actualHeight || "",
      options.finalized ? success ? "已写入 ZIP" : failure ? "未写入 ZIP" : "尚未处理" : "未执行素材下载",
      success?.name ? String(success.name).split("/").at(-1) : "",
      publicUrlWithoutAccessParameters(asset.url)
    ]);
  });
  const notes = [["项目", "说明"], ["产品", "电商采集大师 · BrandBAI"], ["版本", EXTENSION_VERSION],
    ["结果范围", "仅包含当前登录账号在小红书网页端可访问、页面实际展示并成功识别的公开内容。"],
    ["视频边界", note.hasBlobVideo && !note.videos.length ? "页面只提供了 blob 播放地址，本次未把视频标为下载成功。" : "当前已记录页面提供的可保存素材地址。"],
    ["分辨率规则", options.finalized ? "实际宽高来自最终成功写入 ZIP 的媒体文件；页面标注仅保留作对照，下载失败或尚未处理时不填实际宽高。" : "本文件未执行素材下载，实际宽高留空；页面标注宽高不代表最终下载文件分辨率。"],
    ["隐私与凭据", "不导出登录凭据、Cookie、请求头或临时访问参数。"], ["导出时间", new Date().toISOString()]
  ];
  const sheets = [
    { name: "笔记资料", rows, widths: [24, 96], autoFilter: false, textColumns: [0, 1] },
    { name: "达人快照", rows: creatorRows, widths: [24, 96], autoFilter: false, textColumns: [0, 1] },
    { name: "素材清单", rows: assets, widths: [8, 14, 14, 14, 12, 12, 16, 58, 82], textColumns: [7, 8] },
    { name: "采集说明", rows: notes, widths: [24, 96], autoFilter: false, textColumns: [0, 1] }
  ];
  if (options.finalized) {
    sheets.push(packageVerificationSheet(options,
      "只包含当前单篇笔记页公开可见并成功识别的资料与素材；评论是独立任务，不进入笔记资料包。"));
  }
  return XlsxExporter.buildWorkbook(sheets, { title: `BrandBAI 小红书笔记 ${note.noteId}` });
}

async function buildXhsCommentWorkbook(note, comments, completeness, options = {}) {
  const rows = [["序号", "笔记ID", "评论ID", "层级", "评论者化名", "评论内容", "评论时间", "IP属地", "点赞", "页面提示回复数", "已保存回复数", "采集时间"]];
  comments.forEach((row, index) => rows.push([
    index + 1, row.noteId, row.commentId, row.level === 1 ? "一级评论" : "回复", row.author, row.content,
    row.timeText, row.regionText, row.likeCountText, row.declaredReplyCount, row.savedReplyCount, row.collectedAt
  ]));
  const limit = XhsCommentTaskModel.normalizeLimit(options.limit);
  const notes = [["项目", "说明"], ["产品", "电商采集大师 · BrandBAI"], ["版本", EXTENSION_VERSION],
    ["笔记标题", note.title], ["笔记链接", publicUrlWithoutAccessParameters(note.canonicalUrl)], ["已保存评论", comments.length],
    ["页面显示评论", XhsCommentTaskModel.visibleCount(options.declaredCommentText || note.metrics?.comments) || "页面未明确显示"],
    ["下载范围", XhsCommentTaskModel.limitLabel(limit)],
    ["完成情况", XiaohongshuModel.completionLabel(completeness || "partial_selector_drift")],
    ["采集范围", "当前版本默认保存公开一级评论；回复数量仅作页面提示记录，不把未展开回复计为已保存。"],
    ["隐私处理", "评论者名称默认转换为稳定化名；不导出登录凭据、Cookie 或请求头。"], ["导出时间", new Date().toISOString()]
  ];
  return XlsxExporter.buildWorkbook([
    { name: "评论明细", rows, widths: [8, 26, 30, 12, 20, 76, 24, 16, 10, 16, 16, 24], textColumns: [1, 2] },
    { name: "采集说明", rows: notes, widths: [24, 96], autoFilter: false, textColumns: [0, 1] }
  ], { title: `BrandBAI 小红书评论 ${note.noteId}` });
}

async function buildXhsListWorkbook(payload, options = {}) {
  const rows = [["序号", "笔记ID", "是否置顶", "选择原因", "类型", "标题", "标题状态", "作者", "发布时间", "点赞", "笔记链接"]];
  payload.records.forEach((row, index) => rows.push([
    index + 1, row.noteId, row.isPinned ? "是" : "否", row.selectionReason || "手动选择", xhsDisplayValue(row.noteType), row.title,
    row.title === `笔记 ${row.noteId}` ? "标题未识别" : "已识别", xhsDisplayValue(row.authorName),
    xhsDisplayValue(row.publishedAtText), xhsDisplayValue(row.likeCountText), publicUrlWithoutAccessParameters(row.canonicalUrl)
  ]));
  const assetRows = [["序号", "笔记ID", "素材类型", "封面地址"]];
  payload.records.forEach((row, index) => assetRows.push([index + 1, row.noteId, "列表页封面", publicUrlWithoutAccessParameters(row.coverUrl)]));
  const missingTitleCount = payload.records.filter((row) => row.title === `笔记 ${row.noteId}`).length;
  const profileMetrics = Object.entries(payload.profile?.metrics || {}).map(([label, value]) => [`主页${XiaohongshuModel.asText(label)}`, XiaohongshuModel.asText(value)]);
  const searchFilterContext = payload.scope === "search" ? [
    ["排序依据", xhsSearchFilterValue(payload.search, "sortBy")],
    ["笔记类型筛选", xhsSearchFilterValue(payload.search, "noteType")],
    ["发布时间筛选", xhsSearchFilterValue(payload.search, "publishTime")],
    ["搜索范围", xhsSearchFilterValue(payload.search, "searchScope")],
    ["位置距离", xhsSearchFilterValue(payload.search, "locationDistance")],
    ["筛选组合", xhsSearchFilterTagsText(payload.search)]
  ] : [];
  const context = [["字段", "内容"], ["页面类型", payload.scope === "profile" ? "账号主页" : "搜索结果"],
    ["页面标题", XiaohongshuModel.asText(payload.page?.title)], ["页面链接", publicUrlWithoutAccessParameters(payload.page?.url)],
    ["达人名称", XiaohongshuModel.asText(payload.profile?.displayName)], ["小红书号", XiaohongshuModel.asText(payload.profile?.xiaohongshuId)],
    ["账号ID", XiaohongshuModel.asText(payload.profile?.profileId)], ["IP属地", XiaohongshuModel.asText(payload.profile?.regionText)],
    ["账号简介", XiaohongshuModel.asText(payload.profile?.description)], ...profileMetrics,
    ["搜索关键词", XiaohongshuModel.asText(payload.search?.keyword)], ["搜索页签", XiaohongshuModel.asText(payload.search?.tab)], ...searchFilterContext,
    ["已选择笔记", payload.records.length], ["可下载封面", payload.records.filter((row) => row.coverUrl).length],
    ["标题识别", missingTitleCount ? `${payload.records.length - missingTitleCount} 条已识别；${missingTitleCount} 条标题未识别` : `${payload.records.length} 条均已识别`],
    ["完整性", `${XiaohongshuModel.completionLabel(payload.completeness || "complete_currently_loaded_records")}${missingTitleCount ? `；${missingTitleCount} 条标题未识别` : ""}`],
    ["数据边界", "仅整理当前页面已经加载并实际识别到的笔记卡片与封面；批量模式不会进入单篇详情，不包含正文、全部图片或评论。"],
    ["导出时间", new Date().toISOString()]
  ];
  const sheets = [
    { name: "笔记清单", rows, widths: [8, 26, 12, 14, 12, 58, 16, 24, 20, 12, 70], textColumns: [1, 10] },
    { name: "素材索引", rows: assetRows, widths: [8, 26, 16, 88], textColumns: [1, 3] },
    { name: "采集说明", rows: context, widths: [24, 96], autoFilter: false, textColumns: [0, 1] }
  ];
  if (options.finalized) {
    sheets.push(packageVerificationSheet(options,
      "批量模式只整理当前列表页已加载的笔记卡片与封面，不进入单篇详情，不包含正文、全部图片、视频或评论。"));
  }
  return XlsxExporter.buildWorkbook(sheets, { title: "BrandBAI 小红书笔记清单" });
}

async function buildXhsProjectWorkbook(rawProject, options = {}) {
  const project = XiaohongshuModel.normalizeBusinessProject(rawProject);
  const batchMetadata = xhsProjectBatchMetadata(project.snapshots);
  const searchSources = (sources) => (sources || []).filter((source) => source.scope !== "profile");
  const sourceDimensionValues = (sources, key) => XiaohongshuModel.unique(searchSources(sources).map((source) => xhsSearchFilterValue(source, key))).join("、");
  const sourceFilterTags = (sources) => XiaohongshuModel.unique(searchSources(sources).flatMap((source) => XiaohongshuModel.searchFilterTags(source))).join("、");
  const overview = [["字段", "内容"],
    ["研究主题", project.name], ["命名方式", project.nameCustomized ? "用户自定义" : "按来源自动生成"], ["研究ID", project.projectId], ["页面快照次数", project.snapshots.length],
    ["去重笔记数", project.notes.length], ["作者汇总", project.creators.length],
    ["来源主题", XiaohongshuModel.unique(project.snapshots.map((row) => row.sourceLabel || XiaohongshuModel.projectSourceLabel(row))).join("、")],
    ["创建时间", project.createdAt], ["最近更新时间", project.updatedAt],
    ["重复采集说明", "同一关键词、页签、五维筛选组合或达人主页再次加入时，会保留为新的采集批次；笔记仍按笔记 ID 去重，来源证据与多重筛选标签不会丢失。"],
    ["数据边界", "只汇总用户主动加入项目的搜索结果或达人主页列表卡片，不进入单篇详情，不包含正文、全部图片、视频或评论。"],
    ["使用建议", "可按关键词、笔记和作者三个视角查看采集结果，并从代表性样本继续做后续研究。"]
  ];
  const snapshots = [["序号", "采集批次", "同来源重复采集", "页面类型", "来源主题", "关键词", "达人名称", "页签", "排序依据", "笔记类型筛选", "发布时间筛选", "搜索范围", "位置距离", "筛选组合", "页面已加载", "本次加入", "页面标题", "页面链接", "采集时间"]];
  project.snapshots.forEach((row, index) => {
    const batch = batchMetadata.get(row.snapshotId) || { label: `批次 ${String(index + 1).padStart(3, "0")}`, repeated: "未标记" };
    const isSearch = row.scope !== "profile";
    snapshots.push([
    index + 1, batch.label, batch.repeated, row.scope === "profile" ? "达人主页" : "搜索结果", row.sourceLabel || XiaohongshuModel.projectSourceLabel(row), row.keyword,
    row.profileName, row.tab,
    isSearch ? xhsSearchFilterValue(row, "sortBy") : "", isSearch ? xhsSearchFilterValue(row, "noteType") : "",
    isSearch ? xhsSearchFilterValue(row, "publishTime") : "", isSearch ? xhsSearchFilterValue(row, "searchScope") : "",
    isSearch ? xhsSearchFilterValue(row, "locationDistance") : "", isSearch ? xhsSearchFilterTagsText(row) : "",
    row.loadedCount, row.selectedCount, row.pageTitle, publicUrlWithoutAccessParameters(row.pageUrl), row.capturedAt
    ]);
  });
  const notes = [["序号", "笔记ID", "标题", "标题状态", "类型", "作者", "达人ID", "达人主页", "发布时间", "点赞", "来源主题", "出现关键词", "出现页签", "命中排序依据", "命中类型筛选", "命中时间筛选", "命中搜索范围", "命中位置距离", "多重筛选标签", "首次列表排名", "笔记链接", "首次采集", "最近采集"]];
  project.notes.forEach((row, index) => notes.push([
    index + 1, row.noteId, row.title, row.title === `笔记 ${row.noteId}` ? "标题未识别" : "已识别", xhsDisplayValue(row.noteType),
    xhsDisplayValue(row.authorName), row.authorProfileId, publicUrlWithoutAccessParameters(row.authorProfileUrl),
    xhsDisplayValue(row.publishedAtText), xhsDisplayValue(row.likeCountText),
    XiaohongshuModel.unique(row.sources.map((source) => source.sourceLabel || XiaohongshuModel.projectSourceLabel(source))).join("、"),
    row.sourceKeywords.join("、"), row.sourceTabs.join("、"),
    sourceDimensionValues(row.sources, "sortBy"), sourceDimensionValues(row.sources, "noteType"), sourceDimensionValues(row.sources, "publishTime"),
    sourceDimensionValues(row.sources, "searchScope"), sourceDimensionValues(row.sources, "locationDistance"), sourceFilterTags(row.sources),
    row.sources.find((source) => source.rank > 0)?.rank || row.rank, publicUrlWithoutAccessParameters(row.canonicalUrl),
    row.firstCapturedAt, row.lastCapturedAt
  ]));
  const creators = [["序号", "达人名称", "达人ID", "达人主页", "来源主题", "来源关键词", "关联笔记数", "代表笔记ID", "代表笔记标题", "首次采集", "最近采集"]];
  project.creators.forEach((row, index) => {
    const creatorNotes = row.noteIds.map((noteId) => project.notes.find((note) => note.noteId === noteId)).filter(Boolean);
    const sourceLabels = XiaohongshuModel.unique(creatorNotes.flatMap((note) => note.sources.map((source) => source.sourceLabel || XiaohongshuModel.projectSourceLabel(source))));
    creators.push([
      index + 1, row.authorName, row.authorProfileId, publicUrlWithoutAccessParameters(row.authorProfileUrl), sourceLabels.join("、"), row.sourceKeywords.join("、"), row.noteIds.length,
      row.noteIds.slice(0, 5).join("、"), creatorNotes.slice(0, 5).map((note) => note.title).join("｜"),
      row.firstCapturedAt, row.lastCapturedAt
    ]);
  });
  const evidence = [["序号", "采集批次", "同来源重复采集", "页面类型", "来源主题", "关键词", "页签", "排序依据", "笔记类型筛选", "发布时间筛选", "搜索范围", "位置距离", "筛选组合", "原始排名", "笔记ID", "标题", "作者", "来源页面", "采集时间"]];
  let evidenceIndex = 0;
  project.notes.forEach((note) => note.sources.forEach((source) => {
    evidenceIndex += 1;
    const batch = batchMetadata.get(source.snapshotId) || { label: "历史批次", repeated: "未标记" };
    const isSearch = source.scope !== "profile";
    evidence.push([evidenceIndex, batch.label, batch.repeated, source.scope === "profile" ? "达人主页" : "搜索结果", source.sourceLabel || XiaohongshuModel.projectSourceLabel(source),
      source.keyword, source.tab,
      isSearch ? xhsSearchFilterValue(source, "sortBy") : "", isSearch ? xhsSearchFilterValue(source, "noteType") : "",
      isSearch ? xhsSearchFilterValue(source, "publishTime") : "", isSearch ? xhsSearchFilterValue(source, "searchScope") : "",
      isSearch ? xhsSearchFilterValue(source, "locationDistance") : "", isSearch ? xhsSearchFilterTagsText(source) : "",
      source.rank, note.noteId, note.title, xhsDisplayValue(note.authorName), publicUrlWithoutAccessParameters(source.pageUrl), source.capturedAt]);
  }));
  const assets = [["序号", "笔记ID", "素材类型", "封面地址"]];
  project.notes.forEach((row, index) => assets.push([index + 1, row.noteId, "列表页封面", publicUrlWithoutAccessParameters(row.coverUrl)]));
  const sheets = [
    { name: "研究概览", rows: overview, widths: [24, 96], autoFilter: false, textColumns: [0, 1] },
    { name: "来源快照", rows: snapshots, widths: [8, 14, 18, 14, 30, 22, 22, 14, 14, 16, 16, 14, 14, 72, 12, 12, 36, 70, 24], textColumns: [17] },
    { name: "笔记清单", rows: notes, widths: [8, 26, 58, 16, 12, 22, 28, 60, 20, 12, 34, 28, 24, 16, 16, 16, 16, 16, 82, 14, 62, 24, 24], textColumns: [1, 6, 7, 20] },
    { name: "作者汇总", rows: creators, widths: [8, 24, 28, 60, 34, 30, 14, 54, 72, 24, 24], textColumns: [2, 3, 7] },
    { name: "来源证据", rows: evidence, widths: [8, 14, 18, 14, 30, 22, 14, 14, 16, 16, 14, 14, 72, 12, 26, 56, 22, 70, 24], textColumns: [14, 17] },
    { name: "素材索引", rows: assets, widths: [8, 26, 16, 88], textColumns: [1, 3] }
  ];
  if (options.finalized) {
    sheets.push(packageVerificationSheet(options,
      "只汇总用户主动加入的搜索结果或账号主页列表卡片；不逐篇进入详情，筛选标签也不等同于平台官方内容标签。"));
  }
  return XlsxExporter.buildWorkbook(sheets, { title: `BrandBAI 小红书多关键词研究 ${project.name}` });
}

function xhsProjectAssetPlan(project, rootFolder) {
  const assets = [];
  const failures = [];
  project.notes.forEach((record, index) => {
    const title = XiaohongshuModel.safeFilename(record.title, `笔记_${record.noteId}`, 36);
    if (record.coverUrl) {
      assets.push({
        kind: "image", workId: record.noteId,
        name: `${rootFolder}/02_列表页封面/${String(index + 1).padStart(3, "0")}_${title}_${record.noteId}.${mediaExtension(record.coverUrl, "jpg")}`,
        candidates: RuntimePolicy.filterAllowedMediaUrls([record.coverUrl], "xiaohongshu")
      });
    } else {
      failures.push({ name: `${record.title} · 列表页封面`, noteId: record.noteId, error: "加入项目时的列表卡片未提供可保存的封面地址" });
    }
  });
  return { assets, failures };
}

function xhsAssetPlan(payload, rootFolder) {
  const assets = [];
  const failures = [...(payload.detailFailures || [])];
  const appendNoteAssets = (note, base) => {
    note.images.forEach((asset, index) => assets.push({
      kind: "image", workId: note.noteId, assetIndex: index + 1,
      name: `${base}/图片/${String(index + 1).padStart(3, "0")}_图片.${mediaExtension(asset.url, "jpg")}`,
      candidates: RuntimePolicy.filterAllowedMediaUrls([asset.url], "xiaohongshu")
    }));
    note.videos.forEach((asset, index) => assets.push({
      kind: "video", workId: note.noteId, assetIndex: index + 1,
      name: `${base}/视频/${String(index + 1).padStart(3, "0")}_视频_待核验.${mediaExtension(asset.url, "mp4")}`,
      candidates: RuntimePolicy.filterAllowedMediaUrls(asset.candidates?.length ? asset.candidates : [asset.url], "xiaohongshu")
    }));
    if (note.hasBlobVideo && !note.videos.length) failures.push({ name: `${note.title} · 笔记视频`, error: "页面只提供临时播放地址，本次未能保存视频源文件" });
    if (!note.images.length && !note.videos.length) failures.push({ name: `${note.title} · 笔记素材`, error: "当前详情页未识别到可保存的图片或视频" });
  };
  if (!payload.options.includeAssets) return { assets, failures };
  if (payload.scope === "note") {
    const note = payload.note;
    const folder = "02_笔记素材";
    const base = `${rootFolder}/${folder}`;
    appendNoteAssets(note, base);
  } else {
    payload.records.forEach((record, index) => {
      const title = XiaohongshuModel.safeFilename(record.title, `笔记_${record.noteId}`, 36);
      if (record.coverUrl) {
        assets.push({
          kind: "image", workId: record.noteId,
          name: `${rootFolder}/02_列表页封面/${String(index + 1).padStart(3, "0")}_${title}_${record.noteId}.${mediaExtension(record.coverUrl, "jpg")}`,
          candidates: RuntimePolicy.filterAllowedMediaUrls([record.coverUrl], "xiaohongshu")
        });
      } else {
        failures.push({ name: `${record.title} · 列表页封面`, noteId: record.noteId, error: "当前列表卡片未提供可保存的封面地址" });
      }
    });
  }
  return { assets, failures };
}

async function exportXhsData(message) {
  const payload = normalizedXhsPayload(message);
  const blob = payload.scope === "note" ? await buildXhsNoteWorkbook(payload.note) : await buildXhsListWorkbook(payload);
  const subject = payload.scope === "note"
    ? payload.note.title
    : payload.scope === "profile"
      ? payload.profile?.displayName || payload.page?.title || "达人主页"
      : payload.search?.keyword || payload.page?.title || "搜索结果";
  const filename = DownloadNaming.xiaohongshuWorkbookFilename({ scope: payload.scope, subject, noteId: payload.note?.noteId }, new Date());
  return downloadWorkbook(blob, `BrandBAI/小红书/${filename}`);
}

async function exportXhsComments(message) {
  const payload = normalizedXhsPayload({ ...message, scope: "note" });
  if (!payload.comments.length) throw new Error("当前没有可导出的小红书评论");
  const limit = XhsCommentTaskModel.normalizeLimit(message.limit);
  const blob = await buildXhsCommentWorkbook(payload.note, payload.comments, payload.completeness, {
    limit,
    declaredCommentText: message.declaredCommentText || message.declared
  });
  const range = payload.completeness === "complete_visible_panel_exhausted"
    ? ""
    : payload.completeness === "partial_limit_sample" && limit
      ? `前${limit}条`
      : `当前进度_${payload.comments.length}条`;
  const filename = DownloadNaming.xiaohongshuCommentFilename({ subject: payload.note.title, noteId: payload.note.noteId, range }, new Date());
  return { ...(await downloadWorkbook(blob, `BrandBAI/小红书评论/${filename}`)), commentCount: payload.comments.length };
}

async function exportStoredXhsComments(message) {
  const tasks = await loadXhsCommentTasks();
  const task = xhsCommentTaskByIdentity(tasks, message);
  if (!task?.comments?.length) throw new Error("当前没有可导出的小红书评论");
  return exportXhsComments({
    scope: "note",
    note: task.note,
    comments: task.comments,
    completeness: task.completeness,
    limit: task.limit,
    declaredCommentText: task.declaredCommentText
  });
}

async function startXhsPackage(message, sender = {}) {
  const payload = normalizedXhsPayload(message);
  payload.options.includeComments = false;
  payload.comments = [];
  const tabId = Number(message.tabId || sender.tab?.id);
  const subject = payload.scope === "note" ? XiaohongshuModel.safeFilename(payload.note.title, payload.note.noteId, 34) : payload.scope === "profile" ? XiaohongshuModel.safeFilename(payload.profile?.displayName, "达人主页", 34) : XiaohongshuModel.safeFilename(payload.search?.keyword, "搜索结果", 34);
  const rootFolder = DownloadNaming.xiaohongshuArchiveBase({
    scope: payload.scope,
    subject,
    noteId: payload.note?.noteId,
    includeData: payload.options.includeData
  }, new Date());
  const filename = `${rootFolder}.zip`;
  const plan = xhsAssetPlan(payload, rootFolder);
  const staticFiles = [];
  if (!payload.options.includeData && !plan.assets.length) {
    throw new Error(plan.failures[0]?.error || "当前页面未识别到可下载的小红书素材");
  }
  const jobId = `xiaohongshu-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  const workCount = payload.scope === "note" ? 1 : payload.records.length;
  const jobState = await registerBatchJob({
    jobId, tabId, platform: "xiaohongshu", status: "running", resumable: true,
    contextScope: String(message.context?.contextScope || payload.scope || ""),
    contextId: String(message.context?.contextId || (payload.scope === "note" ? payload.note?.noteId : payload.scope === "profile" ? payload.profile?.profileId : payload.search?.keyword) || ""),
    contextUrl: String(message.context?.contextUrl || payload.page?.url || ""),
    completed: 0, total: plan.assets.length, expectedCount: plan.assets.length + plan.failures.length,
    processedCount: plan.failures.length, successCount: 0, unavailableCount: plan.failures.length, failureCount: 0,
    currentName: "正在准备小红书资料", currentBytes: 0, currentTotalBytes: 0,
    workCount, filename, startedAt: new Date().toISOString()
  });
  const startedJob = await startRegisteredZipJob(jobState, { jobId, tabId, platform: "xiaohongshu", rootFolder, filename, workCount,
      staticFiles, includeReportFile: false, assets: plan.assets, initialFailures: plan.failures,
      contentFinalization: !payload.options.includeData
        ? { xhsMediaOnly: payload }
        : payload.scope === "note"
          ? { xhsNote: payload.note }
          : { xhsList: payload } });
  return { ...startedJob, packaging: true, works: workCount, assetsPlanned: plan.assets.length, filename };
}

async function startXhsProjectPackage(message, sender = {}) {
  const project = XiaohongshuModel.normalizeBusinessProject(message.project || {});
  if (!project.notes.length) throw new Error("当前多关键词研究中还没有笔记");
  const tabId = Number(message.tabId || sender.tab?.id);
  const subject = XiaohongshuModel.safeFilename(project.name, "多关键词研究", 38);
  const rootFolder = DownloadNaming.xiaohongshuArchiveBase({ scope: "project", subject }, new Date());
  const filename = `${rootFolder}.zip`;
  const plan = xhsProjectAssetPlan(project, rootFolder);
  const jobId = `xiaohongshu-project-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  const jobState = await registerBatchJob({
    jobId, tabId, platform: "xiaohongshu", status: "running", resumable: true,
    contextScope: String(message.context?.contextScope || "project"), contextId: String(message.context?.contextId || ""), contextUrl: String(message.context?.contextUrl || ""),
    completed: 0, total: plan.assets.length, expectedCount: plan.assets.length + plan.failures.length,
    processedCount: plan.failures.length, successCount: 0, unavailableCount: plan.failures.length, failureCount: 0,
    currentName: "正在准备多关键词研究资料包", currentBytes: 0, currentTotalBytes: 0,
    workCount: project.notes.length, filename, startedAt: new Date().toISOString()
  });
  const startedJob = await startRegisteredZipJob(jobState, {
      jobId, tabId, platform: "xiaohongshu", rootFolder, filename, workCount: project.notes.length,
      staticFiles: [], includeReportFile: false, assets: plan.assets, initialFailures: plan.failures,
      contentFinalization: { xhsProject: project }
  }, "多关键词研究资料包生成程序未能启动");
  return { ...startedJob, packaging: true, works: project.notes.length, assetsPlanned: plan.assets.length, filename };
}

function normalizedWeiboPayload(message) {
  const scope = WeiboModel.asText(message.scope || message.page?.pageType || (message.post ? "post" : "profile"));
  const post = message.post ? WeiboModel.normalizePost(message.post, message.page?.url || "") : null;
  const records = (message.records || []).map((row, index) => WeiboModel.normalizeListRecord(row, index)).filter(Boolean);
  const comments = post ? WeiboModel.normalizeComments(message.comments || [], post.postId, false).filter((row) => row.level === 1) : [];
  const profile = WeiboModel.normalizeProfile(message.profile || {});
  const search = message.search && typeof message.search === "object" ? { ...message.search } : {};
  const options = {
    includeData: message.options?.includeData !== false,
    includeAssets: message.options?.includeAssets !== false,
    includeComments: Boolean(message.options?.includeComments)
  };
  if (scope === "post" && !post) throw new Error("请先重新识别当前微博详情");
  if (scope !== "post" && !records.length) throw new Error("当前页面还没有识别到可整理的微博");
  return {
    scope, post, records, comments, profile, search, options,
    page: message.page || {}, completeness: WeiboModel.asText(message.completeness)
  };
}

async function buildWeiboPostWorkbook(post, options = {}) {
  const rows = [["字段", "内容"],
    ["微博ID", post.postId], ["内容类型", post.postType], ["正文", post.body],
    ["作者", post.authorName], ["作者UID", post.authorUid], ["发布时间", post.publishedAtText],
    ["发布地区", post.regionText], ["来源设备", post.sourceText], ["可见范围", post.visibilityText],
    ["话题", post.topics.join("、")], ["提及", post.mentions.join("、")],
    ["观看", post.metrics.views], ["转发", post.metrics.reposts], ["评论", post.metrics.comments], ["赞", post.metrics.likes],
    ["图片数量", post.images.length], ["可保存视频数量", post.videos.length],
    ["原微博ID", post.originalPostId], ["原作者UID", post.originalAuthorUid],
    ["微博链接", WeiboModel.publicUrl(post.canonicalUrl)],
    ["素材完整性", WeiboModel.completionLabel(post.completionState)], ["采集时间", post.collectedAt]
  ];
  const creatorRows = [["字段", "内容"],
    ["平台", "微博"], ["昵称", post.authorName], ["UID", post.authorUid],
    ["主页链接", WeiboModel.publicUrl(post.authorProfileUrl)], ["页面可见认证/会员标识", post.authorVerificationText],
    ["简介", ""], ["当前粉丝数", ""], ["当前关注数", ""], ["当前微博数", ""],
    ["快照时间", post.collectedAt], ["来源微博ID", post.postId],
    ["来源微博链接", WeiboModel.publicUrl(post.canonicalUrl)],
    ["采集边界", "只记录当前单条微博页已经展示或加载的公开作者信息；未进入作者主页。"],
    ["空值规则", "当前单条页未展示的简介、粉丝数、关注数和微博数保持为空，不写成 0。"],
    ["分析边界", "不下载作者头像，不自动生成达人结论、互动率或商业判断。"]
  ];
  const assets = [["序号", "素材类型", "宽", "高", "源地址"]];
  [...post.images, ...post.videos, ...(post.cover ? [post.cover] : [])].forEach((asset, index) => assets.push([
    index + 1, asset.kind === "image" ? "图片" : asset.kind === "video" ? "视频" : "视频封面",
    asset.width, asset.height, WeiboModel.publicUrl(asset.url)
  ]));
  const notes = [["项目", "说明"], ["产品", "电商采集大师 · BrandBAI"], ["版本", EXTENSION_VERSION],
    ["结果范围", "仅包含当前登录账号在微博网页端可访问、页面实际展示并成功识别的公开内容。"],
    ["评论边界", "评论需由用户单独点击下载；默认只保存当前可见一级评论，不把未展开回复计为已保存。"],
    ["视频边界", post.hasBlobVideo && !post.videos.length ? "页面只提供了 blob 播放地址，本次未把视频标为下载成功。" : "当前已记录页面提供的可保存素材地址。"],
    ["隐私与凭据", "不导出登录凭据、Cookie、请求头或临时访问参数。"], ["导出时间", new Date().toISOString()]
  ];
  const sheets = [
    { name: "微博资料", rows, widths: [24, 96], autoFilter: false, textColumns: [0, 1] },
    { name: "达人快照", rows: creatorRows, widths: [24, 96], autoFilter: false, textColumns: [0, 1] },
    { name: "素材清单", rows: assets, widths: [8, 14, 10, 10, 96], textColumns: [4] },
    { name: "采集说明", rows: notes, widths: [24, 96], autoFilter: false, textColumns: [0, 1] }
  ];
  if (options.finalized) {
    sheets.push(packageVerificationSheet(options,
      "只包含当前单条微博页公开可见并成功识别的资料与素材；一级评论和回复是独立任务，不进入微博资料包。"));
  }
  return XlsxExporter.buildWorkbook(sheets, { title: `BrandBAI 微博 ${post.postId}` });
}

async function buildWeiboCommentWorkbook(post, comments, completeness) {
  const rows = [["序号", "微博ID", "评论ID", "评论者化名", "评论内容", "评论时间", "发布地区", "点赞", "页面提示回复数", "已保存回复数", "采集时间"]];
  comments.forEach((row, index) => rows.push([
    index + 1, row.postId, row.commentId, row.authorId, row.content, row.timeText, row.regionText,
    row.likeCountText, row.declaredReplyCount, row.savedReplyCount, row.collectedAt
  ]));
  const notes = [["项目", "说明"], ["微博正文", post.body.slice(0, 200)], ["微博链接", WeiboModel.publicUrl(post.canonicalUrl)],
    ["已保存一级评论", comments.length], ["完成情况", WeiboModel.completionLabel(completeness || "partial_selector_drift")],
    ["采集范围", "当前插件首版默认保存公开一级评论；回复数量仅作页面提示记录，未展开回复不计入已保存。"],
    ["隐私处理", "评论者名称默认转换为稳定化名；不导出登录凭据、Cookie、请求头或临时访问参数。"],
    ["导出时间", new Date().toISOString()]
  ];
  return XlsxExporter.buildWorkbook([
    { name: "评论明细", rows, widths: [8, 26, 30, 20, 76, 24, 16, 10, 16, 16, 24], textColumns: [1, 2] },
    { name: "采集说明", rows: notes, widths: [24, 96], autoFilter: false, textColumns: [0, 1] }
  ], { title: `BrandBAI 微博评论 ${post.postId}` });
}

function weiboListScene(payload) {
  if (payload.scope === "profile") return {
    pageType: "微博账号主页", sheetName: "主页微博清单", title: "微博主页",
    subject: payload.profile.displayName || payload.profile.uid || "账号主页",
    boundary: "仅整理当前主页已经加载并实际识别到的微博卡片与封面"
  };
  if (payload.scope === "search") return {
    pageType: "微博搜索结果", sheetName: "搜索微博清单", title: "微博搜索",
    subject: WeiboModel.asText(payload.page?.keyword || payload.search?.keyword) || "搜索结果",
    boundary: "仅整理当前搜索结果页已经加载并实际识别到的微博卡片与封面"
  };
  return {
    pageType: "微博首页信息流", sheetName: "首页微博清单", title: "微博首页",
    subject: "首页信息流",
    boundary: "仅整理当前首页信息流已经加载并实际识别到的微博卡片与封面"
  };
}

async function buildWeiboListWorkbook(payload, options = {}) {
  const rows = [["序号", "微博ID", "是否置顶", "选择原因", "类型", "正文预览", "作者", "作者UID", "发布时间", "微博链接", "封面地址"]];
  payload.records.forEach((row, index) => rows.push([
    index + 1, row.postId, row.isPinned ? "是" : "否", row.selectionReason, row.postType, row.bodyPreview,
    row.authorName, row.authorUid, row.publishedAtText, WeiboModel.publicUrl(row.canonicalUrl), WeiboModel.publicUrl(row.coverUrl)
  ]));
  const profile = payload.profile;
  const scene = weiboListScene(payload);
  const context = [["字段", "内容"], ["页面类型", scene.pageType], ["页面标题", WeiboModel.asText(payload.page?.title)],
    ["页面链接", WeiboModel.publicUrl(payload.page?.url)]];
  if (payload.scope === "profile") context.push(
    ["账号名称", profile.displayName], ["账号UID", profile.uid], ["认证信息", profile.verificationText],
    ["账号简介", profile.description], ["关注", profile.followingText], ["粉丝", profile.followersText], ["微博", profile.postsText]
  );
  if (payload.scope === "search") context.push(["搜索词", WeiboModel.asText(payload.page?.keyword || payload.search?.keyword)]);
  context.push(["已选择微博", payload.records.length],
    ["可下载列表页封面", payload.records.filter((row) => row.coverUrl).length],
    ["完整性", WeiboModel.completionLabel(payload.completeness)],
    ["数据边界", `${scene.boundary}；批量模式不会逐条进入详情，不包含完整素材或评论。`],
    ["导出时间", new Date().toISOString()]
  );
  const sheets = [
    { name: scene.sheetName, rows, widths: [8, 26, 12, 14, 12, 76, 24, 24, 20, 70, 70], textColumns: [1, 7] },
    { name: "采集说明", rows: context, widths: [24, 96], autoFilter: false, textColumns: [0, 1] }
  ];
  if (options.finalized) {
    sheets.push(packageVerificationSheet(options,
      `${scene.pageType}批量模式只整理当前已加载的微博卡片与封面，不逐条进入详情，不包含完整正文、全部素材或评论。`));
  }
  return XlsxExporter.buildWorkbook(sheets, { title: `BrandBAI ${scene.title} ${scene.subject}` });
}

function weiboAssetPlan(payload, rootFolder) {
  const assets = [];
  const failures = [];
  if (!payload.options.includeAssets) return { assets, failures };
  if (payload.scope === "post") {
    const post = payload.post;
    const base = `${rootFolder}/02_微博素材`;
    post.images.forEach((asset, index) => assets.push({
      kind: "image", workId: post.postId, name: `${base}/图片/${String(index + 1).padStart(3, "0")}_图片.${mediaExtension(asset.url, "jpg")}`,
      candidates: RuntimePolicy.filterAllowedMediaUrls(WeiboModel.mediaDownloadCandidates(asset.url, "image"), "weibo")
    }));
    post.videos.forEach((asset, index) => assets.push({
      kind: "video", workId: post.postId, name: `${base}/视频/${String(index + 1).padStart(3, "0")}_视频.${mediaExtension(asset.url, "mp4")}`,
      candidates: RuntimePolicy.filterAllowedMediaUrls([asset.url], "weibo")
    }));
    const coverPublicUrl = WeiboModel.publicUrl(post.cover?.url);
    const duplicateCover = post.images.some((asset) => WeiboModel.publicUrl(asset.url) === coverPublicUrl);
    if (post.cover?.url && !duplicateCover) assets.push({
      kind: "image", workId: post.postId, name: `${base}/封面/001_视频封面.${mediaExtension(post.cover.url, "jpg")}`,
      candidates: RuntimePolicy.filterAllowedMediaUrls(WeiboModel.mediaDownloadCandidates(post.cover.url, "image"), "weibo")
    });
    if (post.hasBlobVideo && !post.videos.length) failures.push({ name: `${post.title} · 微博视频`, error: "页面只提供临时播放地址，本次未能保存视频源文件" });
  } else {
    payload.records.forEach((record, index) => {
      if (!record.coverUrl) return;
      const title = WeiboModel.safeFilename(record.bodyPreview, `微博_${record.postId}`, 36);
      assets.push({
        kind: "image", workId: record.postId,
        name: `${rootFolder}/02_列表页封面/${String(index + 1).padStart(3, "0")}_${title}_${record.postId}.${mediaExtension(record.coverUrl, "jpg")}`,
        candidates: RuntimePolicy.filterAllowedMediaUrls(WeiboModel.mediaDownloadCandidates(record.coverUrl, "image"), "weibo")
      });
    });
  }
  return { assets, failures };
}

async function exportWeiboData(message) {
  const payload = normalizedWeiboPayload(message);
  const blob = payload.scope === "post" ? await buildWeiboPostWorkbook(payload.post) : await buildWeiboListWorkbook(payload);
  const scene = payload.scope === "post" ? null : weiboListScene(payload);
  const subject = payload.scope === "post"
    ? WeiboModel.safeFilename(payload.post.title, payload.post.postId, 30)
    : WeiboModel.safeFilename(scene.subject, scene.title, 30);
  const download = await downloadWorkbook(blob, `BrandBAI/微博/BrandBAI_微博_${subject}_${dateStamp()}.xlsx`);
  const outcome = await awaitDownloadResult(download.downloadId);
  return { ...download, downloadState: outcome.state, downloadError: outcome.error };
}

async function exportWeiboComments(message) {
  const payload = normalizedWeiboPayload({ ...message, scope: "post" });
  if (!payload.comments.length) throw new Error("当前没有可导出的微博评论");
  const blob = await buildWeiboCommentWorkbook(payload.post, payload.comments, payload.completeness);
  const complete = payload.completeness === "complete_visible_comments_exhausted";
  const partial = complete ? "" : `_当前进度_${payload.comments.length}条`;
  const title = WeiboModel.safeFilename(payload.post.title, payload.post.postId, 28);
  const download = await downloadWorkbook(blob, `BrandBAI/微博评论/BrandBAI_微博评论_${title}_${payload.post.postId}${partial}_${dateStamp()}.xlsx`);
  const outcome = await awaitDownloadResult(download.downloadId);
  return { ...download, downloadState: outcome.state, downloadError: outcome.error, commentCount: payload.comments.length };
}

async function fetchWeiboAssetViaPage(message) {
  const job = await getBatchJob(String(message.jobId || ""));
  const tabId = Number(message.tabId);
  if (!job || job.platform !== "weibo" || Number(job.tabId) !== tabId) {
    throw new Error("微博素材传输任务与已登记任务不一致");
  }
  if (!ACTIVE_BATCH_JOB_STATUSES.has(job.status)) throw new Error("微博素材传输任务当前不可用");
  const url = WeiboModel.safeMediaUrl(message.url);
  const kind = String(message.kind || "");
  const operation = kind === "image" ? "full" : String(message.operation || "");
  if (!url || !new Set(["image", "video"]).has(kind)) throw new Error("微博素材传输参数无效");
  if (kind === "video" && !new Set(["probe", "range"]).has(operation)) throw new Error("微博视频传输操作无效");
  const response = await chrome.tabs.sendMessage(tabId, {
    type: "FETCH_WEIBO_PAGE_ASSET", url, kind, operation,
    rangeStart: Number(message.rangeStart || 0),
    rangeSize: Number(message.rangeSize || 0)
  });
  if (!response?.ok) throw new Error(response?.error || "当前微博页面未能读取素材");
  const base64 = String(response.base64 || "");
  const maxBytes = kind === "image" ? 16 * 1024 * 1024 : 4 * 1024 * 1024;
  const maxBase64Length = Math.ceil(maxBytes / 3) * 4 + 4;
  if (!base64 || base64.length > maxBase64Length || !/^[A-Za-z0-9+/]+={0,2}$/.test(base64)) {
    throw new Error("微博素材传输结果无效或超过安全上限");
  }
  const finalUrl = WeiboModel.safeMediaUrl(response.finalUrl || url);
  const contentType = WeiboModel.asText(response.contentType).toLowerCase().split(";", 1)[0];
  if (!finalUrl || !contentType.startsWith(`${kind}/`)) throw new Error("微博素材传输结果不是允许的媒体文件");
  return {
    ok: true, operation, base64, contentType,
    declaredSize: Number(response.declaredSize || 0), finalUrl,
    rangeStart: Number(response.rangeStart || 0),
    rangeEnd: Number(response.rangeEnd ?? -1)
  };
}

async function compressWeiboPreviewBlob(blob) {
  const maxBytes = 768 * 1024;
  if (!(blob instanceof Blob) || !blob.size) throw new Error("微博缩略图返回了空文件");
  if (blob.size <= maxBytes) return blob;
  if (typeof createImageBitmap !== "function" || typeof OffscreenCanvas !== "function") {
    throw new Error("当前浏览器无法压缩过大的微博缩略图");
  }
  let bitmap;
  try {
    bitmap = await createImageBitmap(blob, { imageOrientation: "from-image" });
  } catch (_error) {
    bitmap = await createImageBitmap(blob);
  }
  try {
    if (!bitmap.width || !bitmap.height) throw new Error("微博缩略图尺寸无效");
    let maxEdge = Math.min(720, Math.max(bitmap.width, bitmap.height));
    for (let round = 0; round < 5; round += 1) {
      const scale = Math.min(1, maxEdge / Math.max(bitmap.width, bitmap.height));
      const width = Math.max(1, Math.round(bitmap.width * scale));
      const height = Math.max(1, Math.round(bitmap.height * scale));
      const canvas = new OffscreenCanvas(width, height);
      const context = canvas.getContext("2d", { alpha: false });
      if (!context) throw new Error("微博缩略图画布不可用");
      context.drawImage(bitmap, 0, 0, width, height);
      for (const quality of [0.82, 0.7, 0.58, 0.46]) {
        const preview = await canvas.convertToBlob({ type: "image/webp", quality });
        if (preview.size && preview.size <= maxBytes) return preview;
      }
      maxEdge = Math.max(180, Math.floor(maxEdge * 0.72));
    }
    throw new Error("微博缩略图压缩后仍超过安全上限");
  } finally {
    bitmap.close?.();
  }
}

async function fetchWeiboPreview(message, sender) {
  // Chrome may associate a tab with a side-panel document or append document
  // state to its sender URL. For this read-only, consent-bound preview route,
  // trust any page owned by this extension while still rejecting content
  // scripts, normal web pages and other extensions.
  if (!isTrustedExtensionPageSender(sender)) throw new Error("微博缩略图只能由 BrandBAI 扩展内部页面读取");
  const url = WeiboModel.safeMediaUrl(message.url);
  if (!url) throw new Error("微博缩略图地址不属于允许的媒体域名");
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20_000);
  try {
    const response = await fetch(url, {
      method: "GET",
      // Do not reuse the opaque no-CORS cache entry that the Weibo page may
      // already have created for the same <img>. The extension needs a fresh,
      // readable response so it can hand the preview to the side panel.
      cache: "no-store",
      credentials: "omit",
      redirect: "follow",
      // This is only the secondary fallback. Some Sina image hosts require a
      // Weibo origin referrer even for public timeline thumbnails.
      referrer: "https://weibo.com/",
      referrerPolicy: "strict-origin-when-cross-origin",
      signal: controller.signal
    });
    if (!response.ok) throw new Error(`微博缩略图返回 HTTP ${response.status}`);
    const finalUrl = WeiboModel.safeMediaUrl(response.url || url);
    const contentType = WeiboModel.asText(response.headers.get("content-type")).toLowerCase().split(";", 1)[0];
    if (!finalUrl || !contentType.startsWith("image/")) throw new Error("微博缩略图没有返回允许的图片内容");
    const declaredSize = Number(response.headers.get("content-length") || 0);
    if (declaredSize > 16 * 1024 * 1024) throw new Error("微博缩略图超过 16MB 安全上限");
    const original = await response.blob();
    if (!original.size || original.size > 16 * 1024 * 1024) throw new Error("微博缩略图为空或超过 16MB 安全上限");
    const preview = await compressWeiboPreviewBlob(original);
    const bytes = new Uint8Array(await preview.arrayBuffer());
    if (!bytes.length || bytes.length > 768 * 1024) throw new Error("微博缩略图压缩结果无效");
    const base64 = bytesToBase64(bytes);
    return {
      ok: true, base64,
      contentType: WeiboModel.asText(preview.type || contentType).toLowerCase(),
      declaredSize: original.size, previewSize: bytes.length, finalUrl
    };
  } finally {
    clearTimeout(timeout);
  }
}

async function startWeiboPackage(message, sender = {}) {
  const payload = normalizedWeiboPayload(message);
  payload.options.includeComments = false;
  payload.comments = [];
  const tabId = Number(message.tabId || sender.tab?.id);
  const scene = payload.scope === "post" ? null : weiboListScene(payload);
  const subject = payload.scope === "post"
    ? WeiboModel.safeFilename(payload.post.title, payload.post.postId, 34)
    : WeiboModel.safeFilename(scene.subject, scene.title, 34);
  const packageName = payload.scope === "post" && !payload.options.includeData ? "微博素材" : payload.scope === "post" ? "微博下载" : `${scene.title}下载`;
  const rootFolder = `BrandBAI_${packageName}_${subject}_${dateStamp()}`;
  const filename = `${rootFolder}.zip`;
  const plan = weiboAssetPlan(payload, rootFolder);
  const staticFiles = [];
  if (!payload.options.includeData && !plan.assets.length) {
    throw new Error(plan.failures[0]?.error || "当前页面未识别到可下载的微博素材");
  }
  const jobId = `weibo-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  const workCount = payload.scope === "post" ? 1 : payload.records.length;
  const jobState = await registerBatchJob({
    jobId, tabId, platform: "weibo", status: "running", resumable: true,
    contextScope: String(message.context?.contextScope || payload.scope || ""),
    contextId: String(message.context?.contextId || (payload.scope === "post" ? payload.post?.postId : payload.scope === "profile" ? payload.profile?.uid : payload.page?.keyword || payload.scope) || ""),
    contextUrl: String(message.context?.contextUrl || payload.page?.url || ""),
    completed: 0, total: plan.assets.length, expectedCount: plan.assets.length + plan.failures.length,
    processedCount: plan.failures.length, successCount: 0, unavailableCount: plan.failures.length, failureCount: 0,
    currentName: "正在准备微博资料", currentBytes: 0, currentTotalBytes: 0,
    workCount, filename, startedAt: new Date().toISOString()
  });
  const startedJob = await startRegisteredZipJob(jobState, {
    jobId, tabId, platform: "weibo", rootFolder, filename, workCount,
    staticFiles, includeReportFile: false, assets: plan.assets, initialFailures: plan.failures,
    contentFinalization: !payload.options.includeData
      ? { weiboMediaOnly: payload }
      : payload.scope === "post"
        ? { weiboPost: payload.post }
        : { weiboList: payload }
  });
  return { ...startedJob, packaging: true, works: workCount, assetsPlanned: plan.assets.length, filename };
}

async function translationRecordMap(texts, enabled) {
  if (!enabled) return new Map();
  const stored = await chrome.storage.local.get(BrandbaiTranslationModel.CACHE_KEY);
  const cache = stored[BrandbaiTranslationModel.CACHE_KEY] || {};
  return new Map((texts || []).map((text) => {
    const key = BrandbaiTranslationModel.recordCacheKey(text);
    const record = cache[key];
    const matches = record && record.sourceText === BrandbaiTranslationModel.asText(text)
      && record.translationEngine === BrandbaiTranslationModel.ENGINE;
    return [BrandbaiTranslationModel.asText(text), matches ? record : null];
  }));
}

function translationCells(record) {
  return record ? [
    record.detectedLanguage || "und",
    Number.isFinite(Number(record.languageConfidence)) ? Number(record.languageConfidence) : "",
    record.translationZh || "",
    record.translationEn || "",
    record.translationStatus || "",
    record.translationEngine || "",
    record.translationGeneratedAt || ""
  ] : ["und", "", "", "", "not_generated", "", ""];
}

function beijingDateTimeText(value = new Date()) {
  const date = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  const entries = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
  }).formatToParts(date).map((part) => [part.type, part.value]);
  const parts = Object.fromEntries(entries);
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}（北京时间）`;
}

function commentTimeLabel(value) {
  const text = Model.asText(value);
  if (!text) return "页面未显示";
  if (/^\d{4}-\d{2}-\d{2}T/i.test(text)) return beijingDateTimeText(text) || text;
  return text;
}

function commentSourceLabel(value) {
  const labels = {
    browser_response: "页面接口",
    visible_dom_fallback: "当前可见页面"
  };
  const parts = Model.asText(value).split("+").map((item) => labels[item] || "").filter(Boolean);
  return parts.length ? Array.from(new Set(parts)).join("＋") : "来源未标明";
}

function commentIdSourceLabel(value) {
  const source = Model.asText(value);
  if (/^platform/.test(source)) return "平台原始ID";
  if (/^generated/.test(source)) return "BrandBAI稳定记录ID";
  return "类型未标明";
}

function commentRecordDisplayId(comment, platform) {
  const raw = Model.asText(comment?.commentId);
  if (!raw) return "";
  if (!/^generated_/.test(raw)) return raw;
  const platformCode = platform === "tiktok" ? "TK" : "DY";
  return `BB-${platformCode}-C-${raw.replace(/^generated_/, "")}`;
}

function workRecordDisplayId(value, platform) {
  const raw = Model.asText(value).replace(/^(?:TKV|DYV)-/, "");
  if (!raw) return "";
  return `${platform === "tiktok" ? "TKV" : "DYV"}-${raw}`;
}

function pageStateLabel(value) {
  return ({
    available: "页面可访问",
    blank: "页面空白",
    unavailable: "页面不可用",
    unknown: "未确认"
  })[Model.asText(value)] || "未确认";
}

async function exportTask(taskId, options = {}) {
  const task = await getTask(Model.asText(taskId));
  if (!task) throw new Error("没有找到待导出的采集任务");
  const comments = await listComments(task.id);
  if (!comments.length) throw new Error("当前任务没有可导出的评论");
  const includeTranslations = options.translationMode === "bilingual";
  const translationMap = await translationRecordMap(comments.map((comment) => comment.text), includeTranslations);
  const commentRows = [[
    "序号", "作品ID", "评论ID", "评论内容", "评论者化名", "评论时间（页面显示）",
    "点赞数", "回复数", "IP属地", "采集来源", "记录ID类型",
    ...(includeTranslations ? ["识别语言", "语言置信度", "中文", "English", "翻译状态", "翻译引擎", "翻译生成时间"] : [])
  ]];
  comments.forEach((comment, index) => commentRows.push([
    index + 1,
    workRecordDisplayId(comment.awemeId, task.platform),
    commentRecordDisplayId(comment, task.platform),
    comment.text,
    comment.authorAlias,
    commentTimeLabel(comment.createTime),
    comment.likeCount,
    comment.replyCount,
    comment.ipLabel,
    commentSourceLabel(comment.source),
    commentIdSourceLabel(comment.idSource),
    ...(includeTranslations ? translationCells(translationMap.get(BrandbaiTranslationModel.asText(comment.text))) : [])
  ]));
  const platformName = task.platform === "tiktok" ? "TikTok" : "抖音";
  const visibleComplete = ["complete_source_visible", "complete_visible_panel_exhausted"].includes(task.completeness);
  const countLabel = (value) => TiktokModel.countOrNull(value) === null ? "未知" : TiktokModel.countOrNull(value);
  const notes = [
    ["项目", "说明"],
    ["产品", "电商采集大师 · BrandBAI"],
    ["采集平台", platformName],
    ["版本", EXTENSION_VERSION],
    ["作品标题", task.sourceTitle],
    ["作品链接", task.sourceUrl],
    ["导出评论数", comments.length],
    ...(task.platform === "tiktok" ? [
      ["页面评论数", countLabel(task.pageCommentCount)],
      ["评论面板计数", countLabel(task.panelCommentCount)],
      ["已加载一级评论", Number(task.loadedFirstLevelCount || comments.length)],
      ["未展开回复", Number(task.unexpandedReplyCount || 0)],
      ["页面状态", pageStateLabel(task.pageState)]
    ] : []),
    ["结果说明", visibleComplete
      ? "当前登录会话中可见评论面板已加载到底；这不是平台绝对全量承诺。"
      : "本文件为当前已获取结果，本次评论下载尚未完成。"],
    ["数据边界", `仅包含当前登录账号在 ${platformName} 网页端可访问并实际采集到的一级评论。`],
    ...(includeTranslations ? [
      ["翻译模式", "Chrome 本机中英双语；原文始终保留，未生成或失败的译文保持为空并写明状态。"],
      ["翻译边界", "译文用于跨语言检索和初步理解，不替代原文证据；短文本语言识别可能不确定。"]
    ] : []),
    ["隐私处理", "普通评论者名称默认转换为稳定化名；未导出 Cookie、请求头或登录凭据。"],
    ["使用限制", "仅限合法合规及已获授权的范围使用；不得将部分结果表述为平台绝对全量。"],
    ["导出时间", beijingDateTimeText()]
  ];
  const blob = await XlsxExporter.buildWorkbook([
    { name: "评论明细", rows: commentRows, widths: [8, 22, 36, 56, 22, 28, 12, 12, 16, 24, 24, ...(includeTranslations ? [14, 14, 56, 56, 22, 20, 26] : [])], noWrapTextColumns: [1, 2] },
    { name: "采集说明", rows: notes, widths: [22, 88], autoFilter: false, textColumns: [1] }
  ], { title: `BrandBAI ${platformName} 评论 ${task.awemeId}` });
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const url = `data:${blob.type || "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"};base64,${bytesToBase64(bytes)}`;
  const author = DownloadNaming.sanitizeComponent(task.sourceAuthor, "作者未知", 24);
  const title = DownloadNaming.sanitizeComponent(task.sourceTitle, `作品_${task.awemeId}`, 38);
  const partial = visibleComplete ? "" : `_当前进度_${comments.length}条`;
  const bilingual = includeTranslations ? "_中英双语" : "";
  const filename = `BrandBAI/评论明细/BrandBAI_${platformName}评论明细${bilingual}_${author}_${title}${partial}_${dateStamp()}.xlsx`;
  const downloadId = await startConsentBoundDownload({ url, filename, saveAs: false, conflictAction: "uniquify" });
  const downloadOutcome = await awaitDownloadResult(downloadId);
  task.commentCount = comments.length;
  task.autoExport = false;
  task.exportedAt = new Date().toISOString();
  task.exportFilename = filename;
  task.updatedAt = task.exportedAt;
  await putTask(task);
  notifyTaskUpdated(task);
  return { task, filename, downloadId, downloadState: downloadOutcome.state, downloadError: downloadOutcome.error, commentCount: comments.length };
}

function mediaExtension(url, fallback) {
  try {
    const match = new URL(url).pathname.toLowerCase().match(/\.(mp4|mp3|m4a|aac|jpg|jpeg|png|webp)(?:$|\/)/);
    if (match) return match[1] === "jpeg" ? "jpg" : match[1];
  } catch (_error) {
    // Use the asset-specific fallback.
  }
  return fallback;
}

function ensureHttpsUrl(value) {
  const url = WorkModel.asText(value);
  if (!/^https:\/\//i.test(url)) throw new Error("作品没有可用的 HTTPS 下载地址");
  return url;
}

function uniqueHttps(values, platform = "") {
  const unique = Array.from(new Set((values || []).map(WorkModel.asText).filter((value) => /^https:\/\//i.test(value))));
  return platform ? RuntimePolicy.filterAllowedMediaUrls(unique, platform) : unique;
}

function douyinVideoFallback(uri) {
  const value = WorkModel.asText(uri);
  if (!value) return "";
  return `https://www.douyin.com/aweme/v1/play/?video_id=${encodeURIComponent(value)}&line=0&is_play_url=1&source=PackSourceEnum_AWEME_DETAIL`;
}

function videoCandidatePlan(work, targetShortEdge = 1080) {
  const values = [];
  for (const variant of WorkModel.preferredVideoVariants(work.videoVariants, targetShortEdge)) {
    const label = WorkModel.asText(variant.label) || "原始清晰度";
    for (const url of variant.urls || []) values.push({ url, label });
    const fallback = work.platform === "tiktok" ? "" : douyinVideoFallback(variant.uri);
    if (fallback) values.push({ url: fallback, label });
  }
  const allowedUrls = uniqueHttps(values.map((row) => row.url), work.platform === "tiktok" ? "tiktok" : "douyin");
  return allowedUrls.map((url) => values.find((row) => row.url === url)).filter(Boolean);
}

function videoCandidates(work, targetShortEdge = 1080) {
  return videoCandidatePlan(work, targetShortEdge).map((row) => row.url);
}

function awaitDownloadResult(downloadId, timeoutMs = 20_000) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      chrome.downloads.onChanged.removeListener(onChanged);
      resolve(result);
    };
    const onChanged = (delta) => {
      if (delta.id !== downloadId) return;
      if (delta.state?.current === "complete") finish({ state: "complete", error: "" });
      if (delta.state?.current === "interrupted") finish({ state: "interrupted", error: delta.error?.current || "DOWNLOAD_INTERRUPTED" });
    };
    const timer = setTimeout(() => finish({ state: "in_progress", error: "" }), Math.max(1000, Number(timeoutMs || 0)));
    chrome.downloads.onChanged.addListener(onChanged);
    chrome.downloads.search({ id: downloadId }).then(([item]) => {
      if (item?.state === "complete") finish({ state: "complete", error: "" });
      if (item?.state === "interrupted") finish({ state: "interrupted", error: item.error || "DOWNLOAD_INTERRUPTED" });
    }).catch(() => {});
  });
}

async function downloadRemote(candidates, filename, platform, tabId, kind, candidateNames = [], extractAudio = false) {
  const urls = uniqueHttps(Array.isArray(candidates) ? candidates : [candidates], platform);
  if (!urls.length) throw new Error("作品没有可用的 HTTPS 下载地址");
  const mediaKind = new Set(["video", "audio", "image", "cover"]).has(kind) ? kind : "";
  if (!mediaKind) throw new Error("下载任务缺少有效的素材类型");
  await requireCurrentDisclosureConsent();
  const jobId = `single-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  await ensureOffscreenReady();
  const response = await sendOffscreenMessage("OFFSCREEN_DOWNLOAD_REMOTE", {
    payload: { jobId, tabId: Number(tabId), platform, kind: mediaKind, filename, candidates: urls, extractAudio: Boolean(extractAudio) }
  });
  if (!response?.accepted) throw offscreenRejectedError(response, "素材下载程序未能启动");
  let blobUrl;
  try { blobUrl = new URL(String(response.blobUrl || "")); } catch (_error) { throw new Error("素材临时地址无效"); }
  const extensionOrigin = new URL(chrome.runtime.getURL("/")).origin;
  if (blobUrl.protocol !== "blob:" || blobUrl.origin !== extensionOrigin) {
    await sendOffscreenMessage("OFFSCREEN_CLEANUP_REMOTE", { jobId }).catch(() => {});
    throw new Error("素材临时地址不属于本扩展");
  }
  const detectedExtension = String(response.detectedExtension || "").toLowerCase();
  if (!/^[a-z0-9]{2,5}$/.test(detectedExtension)) {
    await sendOffscreenMessage("OFFSCREEN_CLEANUP_REMOTE", { jobId }).catch(() => {});
    throw new Error("素材实际格式无法确认");
  }
  try {
    const selectedFilename = Array.isArray(candidateNames) && candidateNames[Number(response.candidateIndex)]
      ? candidateNames[Number(response.candidateIndex)]
      : filename;
    const downloadId = await startConsentBoundDownload({
      url: blobUrl.href,
      filename: DownloadNaming.replaceFileExtension(selectedFilename, detectedExtension),
      saveAs: false,
      conflictAction: "uniquify"
    });
    preparedRemoteDownloadJobs.set(downloadId, jobId);
    const [current] = await chrome.downloads.search({ id: downloadId }).catch(() => []);
    if (current && ["complete", "interrupted"].includes(current.state)) {
      preparedRemoteDownloadJobs.delete(downloadId);
      await sendOffscreenMessage("OFFSCREEN_CLEANUP_REMOTE", { jobId }).catch(() => {});
    }
    return { downloadId, state: "queued", candidateIndex: response.candidateIndex };
  } catch (error) {
    await sendOffscreenMessage("OFFSCREEN_CLEANUP_REMOTE", { jobId }).catch(() => {});
    throw error;
  }
}

async function downloadText(text, filename, mime = "text/plain;charset=utf-8") {
  const bytes = new TextEncoder().encode(String(text || ""));
  const url = `data:${mime};base64,${bytesToBase64(bytes)}`;
  return startConsentBoundDownload({ url, filename, saveAs: false, conflictAction: "uniquify" });
}

async function resolveWorks(tabId, awemeIds) {
  const ids = Array.from(new Set((awemeIds || []).map(WorkModel.asText).filter(Boolean)));
  if (!ids.length) return listWorks(tabId);
  const byId = workIdentityIndex(await readWorksForTab(tabId));
  return ids.map((id) => byId.get(id)).filter(Boolean);
}

function workNeedsPrimaryHydration(work, options) {
  if (work?.type === "图文" && options.images
      && (!work.imageCandidates?.length || work.imageCompleteness === "visible_preview_only")) return true;
  if (work?.type !== "图文" && options.video && !work.videoVariants?.length) return true;
  if (options.cover && !work?.coverCandidates?.length) return true;
  if (options.audio && work?.type !== "图文" && !work?.videoVariants?.length) return true;
  return false;
}

async function hydrateTiktokWorksBeforeDownload(tabId, works, options) {
  const missing = works.filter((work) => work?.platform === "tiktok" && workNeedsPrimaryHydration(work, options));
  if (!missing.length) return works;
  await chrome.tabs.sendMessage(tabId, {
    type: "HYDRATE_TIKTOK_WORKS_FOR_DOWNLOAD",
    works: missing.map((work) => ({
      awemeId: work.awemeId,
      authorHandle: work.authorHandle,
      type: work.type,
      sourceRank: work.sourceRank
    })),
    options: { video: options.video, images: options.images, cover: options.cover, audio: options.audio }
  }).catch(() => null);
  const refreshed = await resolveWorks(tabId, works.map((work) => work.awemeId));
  const refreshedById = workIdentityIndex(refreshed);
  return works.map((work) => {
    const hydrated = WorkModel.workIdentityIds(work).map((id) => refreshedById.get(id)).find(Boolean);
    return WorkModel.mergeWork(work, hydrated);
  });
}

async function hydrateDouyinWorksBeforeDownload(tabId, works, options) {
  const missing = works.filter((work) => work?.platform !== "tiktok" && (
    !WorkModel.workPackageReadiness(work, {
      requireNetwork: true,
      video: options.video,
      images: options.images
    }).ready
    || workNeedsPrimaryHydration(work, options)
  ));
  if (!missing.length) return works;
  const hydration = await chrome.tabs.sendMessage(tabId, {
    type: "HYDRATE_DOUYIN_WORKS_FOR_DOWNLOAD",
    awemeIds: missing.map((work) => work.awemeId),
    options: { video: options.video, images: options.images, cover: options.cover, audio: options.audio }
  }).catch(() => null);
  if (hydration?.errorCode === "hydration_busy") {
    throw new Error("当前页面正在补全另一批作品资料，请等待完成后再下载");
  }
  if (hydration?.errorCode === "stale_context") {
    throw new Error("补全作品资料时页面已切换，本次未开始打包；请在目标列表重新选择后下载");
  }
  const refreshed = await resolveWorks(tabId, works.map((work) => work.awemeId));
  const refreshedById = workIdentityIndex(refreshed);
  return works.map((work) => {
    const hydrated = WorkModel.workIdentityIds(work).map((id) => refreshedById.get(id)).find(Boolean);
    const merged = WorkModel.mergeWork(work, hydrated);
    if (merged?.platform !== "tiktok" && workNeedsPrimaryHydration(merged, options)) {
      const code = WorkModel.workIdentityIds(work).map((id) => hydration?.detailErrors?.[id]).find(Boolean)
        || hydration?.errorCode || (!hydration?.ok ? "bridge_unavailable" : "no_media_address");
      const labels = {
        work_discovery_failed: "作品资料识别异常，未能补全素材地址",
        hydration_timeout: "作品资料补全超时，未能确认素材地址",
        detail_timeout: "该作品详情响应超时，未能确认素材地址",
        access_restricted: "平台要求登录、验证或限制访问，已停止自动补全；请在页面手动确认，不要连续重试",
        detail_identity_mismatch: "返回的详情未能匹配所选作品，已丢弃，避免下载错作品",
        detail_request_failed: "该作品详情读取失败，未能确认素材地址",
        detail_invalid_response: "页面未返回有效作品资料，已停止继续补全；请核对原页面是否有登录、验证或异常提示",
        detail_http_error: "该作品详情请求未成功，未能确认素材地址",
        detail_too_large: "该作品详情响应超出读取上限，已停止处理",
        hydration_cancelled: "作品资料补全已停止，本次未继续请求",
        bridge_unavailable: "作品资料补全未成功连接，请刷新当前页面后重试",
        no_media_address: "已尝试补全，但尚未识别到可下载素材地址"
      };
      return { ...merged, hydrationError: labels[code] || labels.no_media_address };
    }
    return merged;
  });
}

function workAssetJobs(work, options, index, folder, useWorkFolder = false) {
  const assetFolder = useWorkFolder ? `${folder}/${DownloadNaming.workFolder(work, index)}` : folder;
  const jobs = [];
  const unavailable = [];
  if (options.video && work.type === "视频") {
    const targetShortEdge = Number(options.targetShortEdge) === 720 ? 720 : 1080;
    const candidatePlan = videoCandidatePlan(work, targetShortEdge);
    const candidates = candidatePlan.map((row) => row.url);
    const candidateLabels = candidatePlan.map((row) => row.label);
    const candidateNames = candidatePlan.map((row) => `${assetFolder}/${DownloadNaming.assetFilename(work, index, "video", { label: row.label, extension: "mp4" })}`);
    if (candidates.length) jobs.push({
      kind: "video",
      candidates,
      candidateLabels,
      candidateNames,
      filename: candidateNames[0]
    });
    else unavailable.push("视频");
  }
  if (options.images && work.type === "图文") {
    if (work.imageCandidates?.length) {
      work.imageCandidates.forEach((candidates, imageIndex) => {
        const urls = uniqueHttps(candidates, work.platform === "tiktok" ? "tiktok" : "douyin");
        if (!urls.length) return;
        const ext = mediaExtension(urls[0], "jpg");
        jobs.push({
          kind: "image",
          workId: work.awemeId,
          candidates: urls,
          filename: `${assetFolder}/${DownloadNaming.assetFilename(work, index, "image", { imageIndex: imageIndex + 1, extension: ext })}`
        });
      });
      if (work.imageCompleteness === "visible_preview_only") {
        unavailable.push("完整图集（仅保存列表页可见预览图）");
      }
    } else unavailable.push("图文图片");
  }
  if (options.cover) {
    const candidates = uniqueHttps(work.coverCandidates, work.platform === "tiktok" ? "tiktok" : "douyin");
    if (candidates.length) {
      const ext = mediaExtension(candidates[0], "jpg");
      jobs.push({ kind: "cover", candidates, filename: `${assetFolder}/${DownloadNaming.assetFilename(work, index, "cover", { extension: ext })}` });
    } else unavailable.push("封面");
  }
  if (options.audio && work.type === "视频") {
    const candidatePlan = videoCandidatePlan(work, 1080);
    const candidates = candidatePlan.map((row) => row.url);
    if (candidates.length) {
      jobs.push({
        kind: "audio",
        workId: work.awemeId,
        candidates,
        extractAudio: true,
        filename: `${assetFolder}/${DownloadNaming.assetFilename(work, index, "audio", { extension: "aac" })}`
      });
    } else unavailable.push("作品音频");
  }
  if (options.caption) {
    const caption = [work.title, "", `作品ID：${work.awemeId}`, `作品链接：${work.sourceUrl}`,
      ...commerceAnchorTextLines(work)].join("\n");
    jobs.push({ kind: "caption", text: caption, filename: `${assetFolder}/${DownloadNaming.assetFilename(work, index, "caption")}` });
  }
  return { jobs, unavailable };
}

async function downloadWorkAssets(work, options, index, folder, tabId, useWorkFolder = false) {
  const { jobs, unavailable } = workAssetJobs(work, options, index, folder, useWorkFolder);
  const queued = [];
  const failed = [];
  for (const job of jobs) {
    try {
      await requireCurrentDisclosureConsent();
      if (job.text !== undefined) {
        const downloadId = await downloadText(job.text, job.filename);
        const outcome = await awaitDownloadResult(downloadId);
        if (outcome.state === "interrupted") throw new Error(outcome.error || "DOWNLOAD_INTERRUPTED");
        queued.push({ kind: job.kind, filename: job.filename, downloadId, ...outcome });
      } else {
        const outcome = await downloadRemote(
          job.candidates,
          job.filename,
          work.platform === "tiktok" ? "tiktok" : "douyin",
          tabId,
          job.kind,
          job.candidateNames,
          job.extractAudio
        );
        await requireCurrentDisclosureConsent();
        queued.push({ kind: job.kind, filename: job.filename, ...outcome });
      }
    } catch (error) {
      failed.push({ kind: job.kind, error: error?.message || String(error) });
    }
  }
  return { awemeId: work.awemeId, queued, failed, unavailable };
}

function creatorMetricSourceLabel(value) {
  if (value === "visible_detail") return "当前作品页可见";
  if (value === "detail_response") return "当前作品详情数据";
  return "";
}

function commerceAnchorStatusLabel(anchor) {
  if (anchor?.status === "visible_direct_link") return "页面可见，已留存直接链接";
  if (anchor?.status === "visible_name_only") return "页面可见，页面未直接提供链接";
  if (anchor?.status === "not_observed") return "本次单作品页未观察到公开可见小黄车";
  return "未执行单作品小黄车观察";
}

function workCommerce(work) {
  return CommerceModel.normalizeObservation(work?.commerce || {}) || null;
}

function commerceObservationStatusLabel(commerce) {
  if (commerce?.status === "detail_observed") return "已读取当前商品卡公开资料";
  if (commerce?.status === "anchor_observed") return "已观察到商品入口，尚未读取详情";
  if (commerce?.status === "not_observed") return "本次未观察到公开商品入口";
  return "未执行商品观察";
}

function commerceAnchorTextLines(work) {
  const anchor = work?.commerceAnchor;
  const commerce = workCommerce(work);
  const product = commerce?.products?.[0] || null;
  if (!anchor?.status && !commerce?.status) return [];
  return ["", `小黄车观察状态：${commerceAnchorStatusLabel(anchor)}`,
    `商品资料状态：${commerceObservationStatusLabel(commerce)}`,
    ...(product?.title || anchor?.displayName ? [`商品标题：${product?.title || anchor?.displayName}`] : []),
    ...(product?.shopName ? [`店铺：${product.shopName}`] : []),
    ...(product?.priceTexts?.length ? [`页面可见价格：${product.priceTexts.join("、")}`] : []),
    ...(product?.detailUrl || anchor?.url ? [`页面直接链接：${product?.detailUrl || anchor?.url}`] : []),
    ...(commerce?.observedAt || anchor?.observedAt ? [`观察时间：${commerce?.observedAt || anchor?.observedAt}`] : []),
    "商品采集边界：只记录当前作品及用户主动打开的商品卡中公开可见的信息；动态价格、销量、物流和评价是观察时点快照，不使用作品文案或画面 OCR 推断商品，不猜测隐藏商品ID、佣金或成交数据。"];
}

function singleWorkCommerceRows(work) {
  const anchor = work?.commerceAnchor || {};
  const commerce = workCommerce(work);
  const product = commerce?.products?.[0] || null;
  return [["字段", "内容"],
    ["平台", "抖音"], ["商品入口状态", commerceAnchorStatusLabel(anchor)],
    ["商品资料状态", commerceObservationStatusLabel(commerce)],
    ["商品数量", commerce?.productCount || commerce?.products?.length || 0],
    ["页面展示名", anchor.displayName || product?.shortTitle || ""],
    ["商品标题", product?.title || ""], ["店铺", product?.shopName || ""],
    ["页面可见价格", product?.priceTexts?.join("、") || ""],
    ["页面可见销量", product?.salesTexts?.join("、") || ""],
    ["页面可见评价", product?.reviewCountText || ""],
    ["页面直接链接", product?.detailUrl || anchor.url || ""],
    ["观察时间", commerce?.observedAt || anchor.observedAt || ""], ["观察页面", commerce?.source || anchor.source || ""],
    ["来源作品ID", work.awemeId], ["来源作品链接", work.sourceUrl],
    ["采集边界", "只记录当前作品及用户主动打开的商品卡中公开可见的信息；动态字段是观察时点快照。"],
    ["未知边界", "未观察到只表示本次页面可见范围内未发现；不从文案或画面推断商品，不猜测隐藏商品ID、佣金或成交数据。"]
  ];
}

function singleWorkCommerceProductRows(work) {
  const commerce = workCommerce(work);
  const products = commerce?.products?.length ? commerce.products : [];
  return [["序号", "商品键", "商品ID", "推广ID", "SKU ID", "商品标题", "商品卡短标题", "店铺", "页面可见价格", "页面可见销量", "页面可见评价", "商品链接", "观察状态", "完整性", "观察时间", "来源作品ID"],
    ...products.map((product, index) => [
      index + 1, product.productKey, product.productId, product.promotionId, product.skuId,
      product.title, product.shortTitle, product.shopName, product.priceTexts.join("、"),
      product.salesTexts.join("、"), product.reviewCountText, product.detailUrl,
      product.observationStatus, product.completeness, product.observedAt || commerce.observedAt, work.awemeId
    ])];
}

function singleWorkCommerceSkuRows(work) {
  const products = workCommerce(work)?.products || [];
  const rows = [["商品序号", "商品标题", "规格组", "当前选择", "规格选项", "是否选中", "是否缺货"]];
  products.forEach((product, productIndex) => (product.skuGroups || []).forEach((group) => {
    (group.options || []).forEach((option) => rows.push([
      productIndex + 1, product.title, group.name, group.selectedValue,
      option.value, option.selected ? "是" : "否", option.disabled ? "是" : "否"
    ]));
  }));
  return rows;
}

function singleWorkCommerceParameterRows(work) {
  const products = workCommerce(work)?.products || [];
  const rows = [["商品序号", "商品标题", "参数名", "参数值", "可见范围"]];
  products.forEach((product, productIndex) => (product.parameters || []).forEach((parameter) => rows.push([
    productIndex + 1, product.title, parameter.name, parameter.value, parameter.scope
  ])));
  return rows;
}

function singleWorkCommerceMediaRows(work) {
  const products = workCommerce(work)?.products || [];
  const rows = [["商品序号", "商品标题", "顺序", "素材类型", "宽", "高", "素材链接"]];
  products.forEach((product, productIndex) => (product.images || []).forEach((image) => rows.push([
    productIndex + 1, product.title, image.order, image.kind, image.width, image.height, image.url
  ])));
  return rows;
}

function singleWorkCommercePackageMediaRows(work, options = {}) {
  const products = workCommerce(work)?.products || [];
  const resultKey = (row) => CommerceModel.mediaKey(row?.sourceUrl || "");
  const successes = new Map((options.successes || [])
    .filter((row) => row?.commerceImageKind === "product_image" && resultKey(row))
    .map((row) => [resultKey(row), row]));
  const failures = new Map((options.failures || [])
    .filter((row) => row?.commerceImageKind === "product_image" && resultKey(row))
    .map((row) => [resultKey(row), row]));
  const rootPrefix = options.rootFolder ? `${options.rootFolder}/` : "";
  const rows = [[
    "商品序号", "商品标题", "页面顺序", "素材类型", "页面宽", "页面高", "公开素材链接",
    "包内文件", "实际宽", "实际高", "下载状态", "文件大小(bytes)", "说明"
  ]];
  products.forEach((product, productIndex) => (product.images || []).forEach((image) => {
    const key = CommerceModel.mediaKey(image.url);
    const success = successes.get(key);
    const failure = failures.get(key);
    const packageName = success?.name && rootPrefix && success.name.startsWith(rootPrefix)
      ? success.name.slice(rootPrefix.length)
      : success?.name || "";
    const status = success ? "已写入 ZIP"
      : failure?.qualityExcluded ? "质量过滤"
        : failure?.unavailable ? "页面地址不可下载"
          : failure ? "下载失败" : "尚未处理";
    rows.push([
      productIndex + 1,
      product.title,
      image.order,
      image.kind,
      image.width,
      image.height,
      image.url,
      packageName,
      Number(success?.actualWidth || 0),
      Number(success?.actualHeight || 0),
      status,
      Number(success?.size || 0),
      failure?.error || failure?.qualityReason || ""
    ]);
  }));
  return rows;
}

async function buildDouyinCommercePackageWorkbook(work, options = {}) {
  const commerce = workCommerce(work);
  const products = (commerce?.products || []).filter((product) => product.observationStatus === "detail_observed");
  if (!products.length) throw new Error("商品资料缺少已读取的商品详情，无法生成商品清单");
  const productRows = singleWorkCommerceProductRows(work);
  const skuRows = singleWorkCommerceSkuRows(work);
  const parameterRows = singleWorkCommerceParameterRows(work);
  const mediaRows = singleWorkCommercePackageMediaRows(work, options);
  const notes = [["项目", "说明"],
    ["产品", "BrandBAI 抖音商品资料下载"],
    ["版本", EXTENSION_VERSION],
    ["页面采集脚本版本", commerce?.collectorBuild || "未记录"],
    ["来源作品ID", work.awemeId],
    ["来源作品链接", work.sourceUrl],
    ["商品数量", products.length],
    ["本次下载范围", "当前作品已主动读取的公开商品信息，以及这些商品卡中已识别并成功下载的公开商品图片。"],
    ["规格边界", "只记录读取时当前商品卡页面可见的规格选项；不会自动切换规格，也不代表店铺全部在售规格。"],
    ["动态字段边界", "价格、销量、评价、物流等是读取时点的页面快照，后续可能变化。"],
    ["未知边界", "不从文案或画面推断商品，不猜测佣金、成交、库存或页面未直接提供的隐藏字段。"],
    ["分析边界", "本资料包只做下载与核验，不自动生成商品分析、卖点或商业结论。"],
    ["导出时间", new Date().toISOString()]
  ];
  const sheets = [
    { name: "商品入口", rows: singleWorkCommerceRows(work), widths: [24, 96], autoFilter: false, textColumns: [0, 1] },
    { name: "商品概览", rows: productRows, widths: [8, 28, 24, 24, 24, 50, 34, 24, 24, 24, 20, 48, 20, 24, 26, 24], textColumns: [1, 2, 3, 4, 15] }
  ];
  if (skuRows.length > 1) sheets.push({ name: "商品规格", rows: skuRows, widths: [10, 46, 22, 32, 48, 12, 12], textColumns: [0] });
  if (parameterRows.length > 1) sheets.push({ name: "商品参数", rows: parameterRows, widths: [10, 46, 24, 58, 18], textColumns: [0] });
  sheets.push({
    name: "商品素材",
    rows: mediaRows,
    widths: [10, 46, 10, 18, 10, 10, 78, 62, 10, 10, 20, 18, 56],
    textColumns: [0, 6, 7, 10, 12]
  });
  sheets.push({ name: "采集说明", rows: notes, widths: [22, 88], autoFilter: false, textColumns: [1] });
  sheets.push(packageVerificationSheet({ ...options, finalized: true },
    "仅包含当前作品已主动读取的公开商品资料与本 ZIP 实际成功写入的商品图片；作品视频、封面、音频和评论不进入本商品资料包。"));
  return XlsxExporter.buildWorkbook(sheets, { title: `BrandBAI 抖音商品资料 ${work.awemeId}` });
}

function singleWorkCreatorRows(work) {
  const isTiktok = work.platform === "tiktok";
  if (isTiktok) {
    return [["字段", "内容"],
      ["平台", "TikTok"], ["昵称", work.author], ["TikTok账号", work.authorHandle ? `@${work.authorHandle}` : ""],
      ["稳定secUid", work.authorSecUid], ["作者数字ID", work.authorNumericId], ["主页链接", work.authorProfileUrl],
      ["简介", work.authorSignature], ["当前粉丝数", work.authorFollowerCount],
      ["当前累计获赞", work.authorHeartCount], ["当前关注数", work.authorFollowingCount],
      ["当前作品数", work.authorVideoCount],
      ["认证状态", work.authorVerified === true ? "已认证" : work.authorVerified === false ? "未认证" : ""],
      ["快照时间", work.authorSnapshotAt || work.capturedAt], ["来源作品ID", work.awemeId], ["来源作品链接", work.sourceUrl],
      ["采集边界", "只记录当前单作品页已经展示或加载的公开作者信息；未进入作者主页。"],
      ["空值规则", "当前单作品页未展示或平台未返回的字段保持为空，不写成 0。"],
      ["分析边界", "不下载作者头像，不记录作者主动点赞数，不自动生成达人结论、互动率或商业判断。"]
    ];
  }
  return [["字段", "内容"],
    ["平台", "抖音"], ["昵称", work.author], ["抖音号", work.authorUniqueId], ["稳定达人ID", work.authorId],
    ["主页链接", work.authorProfileUrl], ["简介", work.authorSignature],
    ["当前粉丝数", work.authorFollowerCount], ["粉丝数来源", creatorMetricSourceLabel(work.authorFollowerSource)],
    ["当前累计获赞", work.authorTotalFavorited], ["累计获赞来源", creatorMetricSourceLabel(work.authorTotalFavoritedSource)],
    ["快照时间", work.authorSnapshotAt || work.capturedAt], ["来源作品ID", work.awemeId], ["来源作品链接", work.sourceUrl],
    ["采集边界", "只记录当前单作品页已经展示或加载的公开作者信息；未进入作者主页。"],
    ["空值规则", "当前单作品页未展示或平台未返回的字段保持为空，不写成 0。"],
    ["分析边界", "不下载作者头像，不自动生成达人结论、互动率或商业判断。"]
  ];
}

async function buildWorksWorkbook(works, options = {}) {
  const isTiktok = works.some((work) => work.platform === "tiktok");
  const platformName = isTiktok ? "TikTok" : "抖音";
  const includeTranslations = options.translationMode === "bilingual";
  const includeCommerceAnchor = !isTiktok && works.some((work) => workCommerce(work)?.status || work?.commerceAnchor?.status);
  const translationMap = await translationRecordMap(works.map((work) => work.title), includeTranslations);
  const rows = [[
    "序号", "作品ID", "类型", "作者", "标题/发布文案",
    ...(includeTranslations ? ["识别语言", "语言置信度", "中文", "English", "翻译状态", "翻译引擎", "翻译生成时间"] : []),
    "发布时间", "时长(ms)",
    "点赞数", "分享数", "评论数", "收藏数", isTiktok ? "播放数" : "推荐数", "是否置顶", "作品链接",
    "来源页面类型", "来源关键词", "来源排序", "视频清晰度", options.actualImageCounts ? "ZIP实际写入图文张数" : "图文张数", "素材可用性",
    ...(includeCommerceAnchor ? ["小黄车观察状态", "小黄车展示名", "小黄车页面直接链接", "小黄车观察时间", "商品数量", "商品资料状态"] : []),
    "采集时间"
  ]];
  const actualImageCounts = options.actualImageCounts instanceof Map
    ? options.actualImageCounts
    : new Map(Object.entries(options.actualImageCounts || {}));
  const actualVideoLabels = options.actualVideoLabels instanceof Map
    ? options.actualVideoLabels
    : new Map(Object.entries(options.actualVideoLabels || {}));
  works.forEach((work, index) => {
    const actualImageCount = options.actualImageCounts
      ? Number(actualImageCounts.get(WorkModel.asText(work.awemeId)) || 0)
      : Number(work.imageCandidateCount ?? (work.imageCandidates || []).length);
    const actualVideoLabel = WorkModel.asText(actualVideoLabels.get(WorkModel.asText(work.awemeId)));
    const materialAvailability = options.actualImageCounts && work.type === "图文" && actualImageCount > 0
      ? "已写入 ZIP"
      : options.actualVideoLabels && work.type === "视频" && actualVideoLabel
        ? "已写入 ZIP"
      : work.availability === "network" ? "已获取素材地址" : "仅页面可见信息";
    rows.push([
      index + 1,
      work.awemeId,
      work.type,
      work.author,
      work.title,
      ...(includeTranslations ? translationCells(translationMap.get(BrandbaiTranslationModel.asText(work.title))) : []),
      work.createTime || work.publishTimeText,
      work.durationMs,
      work.diggCount,
      work.shareCount,
      work.commentCount,
      work.collectCount,
      isTiktok ? work.playCount : work.recommendCount,
      work.isPinned ? "是" : "否",
      work.sourceUrl,
      work.sourcePageType,
      work.sourceKeyword,
      work.sourceRank,
      actualVideoLabel || Array.from(new Set((work.videoVariants || []).map((variant) => variant.label).filter(Boolean))).join("、"),
      actualImageCount,
      materialAvailability,
      ...(includeCommerceAnchor ? [
        commerceAnchorStatusLabel(work.commerceAnchor),
        work.commerceAnchor?.displayName || "",
        work.commerceAnchor?.url || "",
        work.commerceAnchor?.observedAt || "",
        workCommerce(work)?.productCount || 0,
        commerceObservationStatusLabel(workCommerce(work))
      ] : []),
      work.capturedAt
    ]);
  });
  const notes = [
    ["项目", "说明"],
    ["产品", "电商采集大师 · BrandBAI"],
    ["采集平台", platformName],
    ["版本", EXTENSION_VERSION],
    ["作品数", works.length],
    ["来源范围", `当前登录账号在 ${platformName} 网页端实际加载并可访问的作品。`],
    ["完整性边界", "列表仅代表当前页面已加载内容；未加载、不可见或平台未返回的字段保持为空。"],
    ["ID规则", "作品 ID 按文本保存，不缩写、不转换为科学计数法。"],
    ...(options.actualImageCounts ? [["图文计数规则", `图文张数按本 ZIP 实际写入的去重图片统计；自动排除 ${Number(options.duplicateExcludedCount || 0)} 个同作品重复文件。`]] : []),
    ...(options.actualVideoLabels ? [["视频清晰度规则", "视频清晰度按最终成功下载文件的真实媒体轨道尺寸记录；无法读取时标为“尺寸未核验”，不沿用候选地址的标注。"]] : []),
    ["分析边界", "本文件只包含采集结果，不自动生成达人结论、语义标签或商业判断。"],
    ...(includeCommerceAnchor ? [["商品卡边界", "商品入口自动观察；商品详情只在用户点击“读取商品资料”后，从当前作品打开的公开商品卡读取。动态价格、销量、物流和评价是观察时点快照；不从文案或画面推断商品，不推断佣金、成交或隐藏ID。"]] : []),
    ...(includeTranslations ? [
      ["翻译模式", "Chrome 本机中英双语；原文始终保留，未生成或失败的译文保持为空并写明状态。"],
      ["翻译边界", "译文用于跨语言检索和初步理解，不替代原文证据；短文本语言识别可能不确定。"]
    ] : []),
    ["导出时间", new Date().toISOString()]
  ];
  const sheets = [
    { name: "作品清单", rows, widths: [8, 24, 10, 18, 58, ...(includeTranslations ? [14, 14, 58, 58, 22, 20, 26] : []), 24, 12, 12, 12, 12, 12, 12, 10, 42, 16, 20, 12, 28, 12, 18, ...(includeCommerceAnchor ? [34, 42, 58, 26, 12, 32] : []), 24], textColumns: [1] }
  ];
  if (options.singlePackage && works.length === 1) {
    sheets.push({ name: "达人快照", rows: singleWorkCreatorRows(works[0]), widths: [24, 96], autoFilter: false, textColumns: [0, 1] });
  }
  if (works.length === 1 && includeCommerceAnchor) {
    sheets.push({ name: "可见小黄车", rows: singleWorkCommerceRows(works[0]), widths: [24, 96], autoFilter: false, textColumns: [0, 1] });
    const productRows = singleWorkCommerceProductRows(works[0]);
    const skuRows = singleWorkCommerceSkuRows(works[0]);
    const parameterRows = singleWorkCommerceParameterRows(works[0]);
    const mediaRows = singleWorkCommerceMediaRows(works[0]);
    if (productRows.length > 1) sheets.push({ name: "商品概览", rows: productRows, widths: [8, 28, 24, 24, 24, 50, 34, 24, 24, 24, 20, 48, 20, 24, 26, 24], textColumns: [1, 2, 3, 4, 15] });
    if (skuRows.length > 1) sheets.push({ name: "商品规格", rows: skuRows, widths: [10, 46, 22, 32, 48, 12, 12], textColumns: [0] });
    if (parameterRows.length > 1) sheets.push({ name: "商品参数", rows: parameterRows, widths: [10, 46, 24, 58, 18], textColumns: [0] });
    if (mediaRows.length > 1) sheets.push({ name: "商品素材", rows: mediaRows, widths: [10, 46, 10, 18, 10, 10, 90], textColumns: [0] });
  }
  sheets.push({ name: "采集说明", rows: notes, widths: [22, 88], autoFilter: false, textColumns: [1] });
  if (options.finalized) {
    sheets.push(packageVerificationSheet(options,
      `仅包含当前登录账号在 ${platformName} 网页端已加载、可访问并成功获取的作品资料；评论保持为独立下载任务。`));
  }
  return XlsxExporter.buildWorkbook(sheets, { title: `BrandBAI ${platformName} 作品 ${dateStamp()}` });
}

function workbookWorkSnapshot(work) {
  return {
    awemeId: work.awemeId,
    platform: work.platform,
    type: work.type,
    author: work.author,
    authorId: work.authorId,
    authorUniqueId: work.authorUniqueId,
    authorHandle: work.authorHandle,
    authorSecUid: work.authorSecUid,
    authorNumericId: work.authorNumericId,
    authorProfileUrl: work.authorProfileUrl,
    authorSignature: work.authorSignature,
    authorFollowerCount: work.authorFollowerCount,
    authorFollowerSource: work.authorFollowerSource,
    authorTotalFavorited: work.authorTotalFavorited,
    authorTotalFavoritedSource: work.authorTotalFavoritedSource,
    authorHeartCount: work.authorHeartCount,
    authorFollowingCount: work.authorFollowingCount,
    authorVideoCount: work.authorVideoCount,
    authorVerified: work.authorVerified,
    authorSnapshotAt: work.authorSnapshotAt,
    commerce: CommerceModel.normalizeObservation(work.commerce || {}),
    commerceAnchor: WorkModel.normalizeCommerceAnchor(work.commerceAnchor),
    title: work.title,
    createTime: work.createTime,
    publishTimeText: work.publishTimeText,
    durationMs: work.durationMs,
    diggCount: work.diggCount,
    shareCount: work.shareCount,
    commentCount: work.commentCount,
    collectCount: work.collectCount,
    playCount: work.playCount,
    recommendCount: work.recommendCount,
    isPinned: work.isPinned,
    sourceUrl: work.sourceUrl,
    sourcePageType: work.sourcePageType,
    sourceKeyword: work.sourceKeyword,
    sourceRank: work.sourceRank,
    videoVariants: (work.videoVariants || []).map((variant) => ({ label: variant.label })),
    imageCandidateCount: (work.imageCandidates || []).length,
    availability: work.availability,
    capturedAt: work.capturedAt
  };
}

async function finalizeContentPackageFiles(message) {
  const packageOptions = {
    finalized: true,
    successes: Array.isArray(message.successes) ? message.successes : [],
    failures: Array.isArray(message.failures) ? message.failures : [],
    duplicates: Array.isArray(message.duplicates) ? message.duplicates : [],
    duplicateExcludedCount: Number(message.duplicateExcludedCount || 0),
    requestedVideoShortEdge: Number(message.requestedVideoShortEdge || 0),
    videoAssetCount: Number(message.videoAssetCount || 0),
    partial: Boolean(message.partial),
    pendingCount: Number(message.pendingCount || 0),
    rootFolder: WorkModel.asText(message.rootFolder)
  };
  if (message.douyinCommerce) {
    const work = workbookWorkSnapshot(message.douyinCommerce);
    const workbook = await buildDouyinCommercePackageWorkbook(work, {
      ...packageOptions,
      packageStructure: "01_商品资料.xlsx；02_商品素材/（按商品分目录）"
    });
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return {
      staticFiles: [{
        name: `${message.rootFolder}/01_商品资料.xlsx`,
        base64: bytesToBase64(bytes)
      }]
    };
  }
  if (message.xhsMediaOnly) {
    const payload = normalizedXhsPayload(message.xhsMediaOnly);
    const note = payload.note;
    if (!note) throw new Error("小红书素材资料缺少笔记ID，无法生成下载核验表");
    const workbook = await buildCompactPackageWorkbook(`BrandBAI 小红书素材 ${note.noteId}`, [
      ["平台", "小红书"],
      ["页面类型", "笔记详情"],
      ["笔记ID", note.noteId],
      ["标题", note.title],
      ["作者", note.authorName || "页面未显示"],
      ["笔记链接", publicUrlWithoutAccessParameters(note.canonicalUrl)],
      ["本次下载范围", "笔记媒体素材"],
      ["页面可见图片", note.images.length],
      ["页面可保存视频", note.videos.length],
      ["素材完整性", XiaohongshuModel.completionLabel(note.completionState)]
    ], {
      ...packageOptions,
      packageStructure: "01_下载信息.xlsx；02_笔记素材/"
    }, "本工作簿对应本次仅素材下载；不包含笔记正文数据和评论，媒体清单以 ZIP 内实际写入结果及下载核验表为准。");
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return { staticFiles: [{ name: `${message.rootFolder}/01_下载信息.xlsx`, base64: bytesToBase64(bytes) }] };
  }
  if (message.xhsNote) {
    const note = XiaohongshuModel.normalizeNote(message.xhsNote, message.xhsNote?.canonicalUrl);
    if (!note) throw new Error("小红书笔记资料缺少笔记ID，无法生成最终清单");
    const workbook = await buildXhsNoteWorkbook(note, {
      ...packageOptions,
      packageStructure: "01_笔记资料.xlsx；02_笔记素材/"
    });
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return {
      staticFiles: [{
        name: `${message.rootFolder}/01_笔记资料.xlsx`,
        base64: bytesToBase64(bytes)
      }]
    };
  }
  if (message.xhsList) {
    const payload = normalizedXhsPayload(message.xhsList);
    const name = payload.scope === "profile" ? "01_账号与笔记清单.xlsx" : "01_搜索与笔记清单.xlsx";
    const workbook = await buildXhsListWorkbook(payload, {
      ...packageOptions,
      packageStructure: `${name}；02_列表页封面/`
    });
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return { staticFiles: [{ name: `${message.rootFolder}/${name}`, base64: bytesToBase64(bytes) }] };
  }
  if (message.xhsProject) {
    const workbook = await buildXhsProjectWorkbook(message.xhsProject, {
      ...packageOptions,
      packageStructure: "01_多关键词研究数据.xlsx；02_列表页封面/"
    });
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return { staticFiles: [{ name: `${message.rootFolder}/01_多关键词研究数据.xlsx`, base64: bytesToBase64(bytes) }] };
  }
  if (message.weiboMediaOnly) {
    const payload = normalizedWeiboPayload(message.weiboMediaOnly);
    const post = payload.post;
    if (!post) throw new Error("微博素材资料缺少微博ID，无法生成下载核验表");
    const workbook = await buildCompactPackageWorkbook(`BrandBAI 微博素材 ${post.postId}`, [
      ["平台", "微博"],
      ["页面类型", "单条微博详情"],
      ["微博ID", post.postId],
      ["标题", post.title],
      ["作者", post.authorName || "页面未显示"],
      ["微博链接", WeiboModel.publicUrl(post.canonicalUrl)],
      ["本次下载范围", "微博媒体素材"],
      ["页面可见图片", post.images.length],
      ["页面可保存视频", post.videos.length],
      ["素材完整性", WeiboModel.completionLabel(post.completionState)]
    ], {
      ...packageOptions,
      packageStructure: "01_下载信息.xlsx；02_微博素材/"
    }, "本工作簿对应本次仅素材下载；不包含微博正文数据和评论，媒体清单以 ZIP 内实际写入结果及下载核验表为准。");
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return { staticFiles: [{ name: `${message.rootFolder}/01_下载信息.xlsx`, base64: bytesToBase64(bytes) }] };
  }
  if (message.weiboPost) {
    const post = WeiboModel.normalizePost(message.weiboPost, message.weiboPost?.canonicalUrl);
    if (!post) throw new Error("微博资料缺少微博ID，无法生成最终清单");
    const workbook = await buildWeiboPostWorkbook(post, {
      ...packageOptions,
      packageStructure: "01_微博资料.xlsx；02_微博素材/"
    });
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return { staticFiles: [{ name: `${message.rootFolder}/01_微博资料.xlsx`, base64: bytesToBase64(bytes) }] };
  }
  if (message.weiboList) {
    const payload = normalizedWeiboPayload(message.weiboList);
    const workbook = await buildWeiboListWorkbook(payload, {
      ...packageOptions,
      packageStructure: "01_账号与微博清单.xlsx；02_列表页封面/"
    });
    const bytes = new Uint8Array(await workbook.arrayBuffer());
    return { staticFiles: [{ name: `${message.rootFolder}/01_账号与微博清单.xlsx`, base64: bytesToBase64(bytes) }] };
  }
  const works = Array.isArray(message.works) ? message.works : [];
  if (!works.length) throw new Error("作品资料缺少作品清单，无法生成最终清单");
  const actualImageCounts = new Map(works.map((work) => [WorkModel.asText(work.awemeId), 0]));
  const actualVideoLabels = new Map();
  for (const item of Array.isArray(message.successes) ? message.successes : []) {
    const workId = WorkModel.asText(item.workId);
    if (item?.kind === "image" && actualImageCounts.has(workId)) {
      actualImageCounts.set(workId, actualImageCounts.get(workId) + 1);
    }
    if (item?.kind === "video" && workId && WorkModel.asText(item.candidateLabel)) {
      actualVideoLabels.set(workId, WorkModel.asText(item.candidateLabel));
    }
  }
  const workbook = await buildWorksWorkbook(works, {
    ...packageOptions,
    packageStructure: message.singlePackage
      ? "01_作品资料.xlsx；02_作品素材/"
      : "01_作品清单.xlsx；02_作品素材/（按作品分目录）",
    actualImageCounts,
    actualVideoLabels,
    singlePackage: Boolean(message.singlePackage)
  });
  const bytes = new Uint8Array(await workbook.arrayBuffer());
  return {
    staticFiles: [{
      name: `${message.rootFolder}/${message.singlePackage ? "01_作品资料.xlsx" : "01_作品清单.xlsx"}`,
      base64: bytesToBase64(bytes)
    }]
  };
}

async function ensureOffscreenDocument() {
  const offscreenUrl = chrome.runtime.getURL("offscreen.html");
  const contexts = await chrome.runtime.getContexts({
    contextTypes: ["OFFSCREEN_DOCUMENT"],
    documentUrls: [offscreenUrl]
  });
  if (contexts.length) return;
  if (!offscreenCreation) {
    offscreenCreation = chrome.offscreen.createDocument({
      url: "offscreen.html",
      reasons: ["BLOBS"],
      justification: "将用户所选的公开内容或商品素材流式整理为单个 ZIP 文件"
    }).finally(() => { offscreenCreation = null; });
  }
  await offscreenCreation;
}

async function sendOffscreenMessage(type, detail = {}) {
  return chrome.runtime.sendMessage({ type, target: OFFSCREEN_MESSAGE_TARGET, ...detail });
}

async function ensureOffscreenReady() {
  await ensureOffscreenDocument();
  const delays = [0, 80, 160, 320, 640, 1280, 2000];
  let lastError = null;
  for (const delay of delays) {
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    try {
      const response = await sendOffscreenMessage("OFFSCREEN_PING");
      if (response?.accepted && response?.ready) return true;
      lastError = new Error(response?.error || "压缩模块仍在初始化");
    } catch (error) {
      lastError = error;
    }
  }
  const detail = String(lastError?.message || "").trim();
  throw new Error(detail ? `压缩模块初始化失败：${detail}` : "压缩模块初始化失败");
}

function offscreenRejectedError(response, fallback = "压缩包生成程序未能启动") {
  const detail = String(response?.error || "").trim();
  return new Error(detail ? `${fallback}：${detail}` : `${fallback}：压缩模块未返回任务确认`);
}

async function failRegisteredBatchJob(jobState, error, currentName = "ZIP 启动失败") {
  const errorText = String(error?.message || error || "ZIP 任务失败");
  const currentConsent = await hasCurrentDisclosureConsent().catch(() => false);
  if (!currentConsent) return { ...jobState, status: "failed", resumable: false, currentName, error: errorText };
  const failed = await updateBatchJob(jobState?.jobId, {
    status: "failed",
    resumable: false,
    currentName,
    error: errorText
  }).catch(() => null);
  const detail = failed || {
    ...jobState,
    status: "failed",
    resumable: false,
    currentName,
    error: errorText
  };
  publicBatchMessage("BATCH_ZIP_FAILED", detail);
  return detail;
}

async function startRegisteredZipJob(jobState, payload, fallback = "压缩包生成程序未能启动") {
  try {
    await ensureOffscreenReady();
    const response = await sendOffscreenMessage("OFFSCREEN_BUILD_ZIP", { payload });
    if (!response?.accepted) throw offscreenRejectedError(response, fallback);
    const started = (await transitionBatchJob(jobState.jobId, new Set(["starting"]), {
      status: "running",
      resumable: true,
      currentName: jobState.currentName || "正在创建资料包"
    })) || { ...jobState, status: "running", resumable: true };
    if (["failed", "interrupted"].includes(started.status)) {
      const error = new Error(started.error || "ZIP 任务未能继续");
      error.batchFailureAlreadyPublished = true;
      throw error;
    }
    return started;
  } catch (error) {
    if (!error?.batchFailureAlreadyPublished) await failRegisteredBatchJob(jobState, error);
    throw error;
  }
}

function publicBatchMessage(type, detail) {
  const message = { type, ...detail };
  chrome.runtime.sendMessage(message).catch(() => {});
  if (Number.isInteger(Number(detail.tabId))) {
    chrome.tabs.sendMessage(Number(detail.tabId), { ...message, pageTargeted: true }).catch(() => {});
  }
}

async function startBatchZip(tabId, works, options, pageType, mode = "batch", context = {}) {
  const now = new Date();
  const singlePackage = mode === "single_bundle" && works.length === 1;
  const rootFolder = singlePackage
    ? DownloadNaming.singleArchiveBase(works[0])
    : DownloadNaming.batchArchiveBase(works, pageType, now);
  const filename = `${rootFolder}.zip`;
  const assets = [];
  const platform = works.some((work) => work.platform === "tiktok") ? "tiktok" : "douyin";
  const initialFailures = [];
  for (let index = 0; index < works.length; index += 1) {
    const work = works[index];
    const assetRoot = `${rootFolder}/02_作品素材`;
    const folder = singlePackage
      ? assetRoot
      : `${assetRoot}/${DownloadNaming.workFolder(work, index + 1)}`;
    const plan = workAssetJobs(work, options, index + 1, folder, false);
    plan.jobs.forEach((job) => assets.push({
      kind: job.kind,
      workId: job.workId || work.awemeId,
      dedupeGroup: platform === "tiktok" && job.kind === "image" ? WorkModel.asText(work.awemeId) : "",
      name: job.filename,
      candidates: job.candidates,
      ...(Array.isArray(job.candidateNames) ? { candidateNames: job.candidateNames } : {}),
      ...(Array.isArray(job.candidateLabels) ? { candidateLabels: job.candidateLabels } : {}),
      ...(job.extractAudio ? { extractAudio: true } : {}),
      ...(job.text !== undefined ? { text: job.text } : {})
    }));
    plan.unavailable.forEach((kind) => initialFailures.push({
      name: `${DownloadNaming.workFolder(work, index + 1)}｜${kind}`,
      kind: ({ "视频": "video", "图文图片": "image", "封面": "cover", "作品音频": "audio" })[kind] || kind,
      workId: work.awemeId,
      error: work.hydrationError || (kind === "作品音频" ? "当前成片没有可提取的完整音轨" : "当前页面未返回可用地址"),
      unavailable: !work.hydrationError
    }));
  }
  if (!assets.length && !initialFailures.length) throw new Error("所选作品没有可打包的内容");
  const requiredMediaKinds = works.some((work) => work.type === "图文" ? options.images : options.video) ? ["video", "image"] : [];
  if (requiredMediaKinds.length
      && !assets.some((asset) => ["video", "image"].includes(asset.kind))) {
    throw new Error(`所选 ${works.length} 条作品的主要素材地址均未补全，本次未生成 ZIP。${works.find((work) => work.hydrationError)?.hydrationError || "请保持目标列表打开后重试"}；仅需要清单可使用“导出作品数据”。`);
  }
  const initialFailureCount = initialFailures.filter((item) => item.unavailable === false).length;
  const jobId = `batch-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  const jobState = await registerBatchJob({
    jobId,
    tabId,
    platform,
    singlePackage,
    contextScope: String(context.contextScope || (singlePackage ? "work" : pageType) || ""),
    contextId: String(context.contextId || (singlePackage ? works[0]?.awemeId : "") || ""),
    contextUrl: String(context.contextUrl || ""),
    status: "running",
    resumable: true,
    completed: 0,
    total: assets.length,
    expectedCount: assets.length + initialFailures.length,
    processedCount: initialFailures.length,
    successCount: 0,
    unavailableCount: initialFailures.length - initialFailureCount,
    failureCount: initialFailureCount,
    duplicateExcludedCount: 0,
    currentName: "正在准备作品清单",
    currentBytes: 0,
    currentTotalBytes: 0,
    workCount: works.length,
    videoTargetShortEdge: options.targetShortEdge,
    filename,
    startedAt: new Date().toISOString()
  });
  const startedJob = await startRegisteredZipJob(jobState, {
      jobId,
      tabId,
      platform,
      singlePackage,
      rootFolder,
      filename,
      workCount: works.length,
      videoTargetShortEdge: options.targetShortEdge,
      videoAssetCount: assets.filter((asset) => asset.kind === "video").length,
      commerce: singlePackage && platform === "douyin" ? CommerceModel.normalizeObservation(works[0]?.commerce || {}) : null,
      commerceAnchor: singlePackage && platform === "douyin" ? WorkModel.normalizeCommerceAnchor(works[0]?.commerceAnchor) : null,
      contentFinalization: { works: works.map(workbookWorkSnapshot), singlePackage },
      requiredMediaKinds,
      includeReportFile: false,
      assets,
      initialFailures
  });
  return {
    ...startedJob,
    works: works.length,
    assetsPlanned: assets.length,
    initialUnavailable: initialFailures.length - initialFailureCount,
    initialFailureCount,
    singlePackage,
    filename,
    packaging: true
  };
}

async function beginBatchZipDownload(message) {
  await requireCurrentDisclosureConsent();
  const storedJob = await getBatchJob(String(message.jobId || ""));
  if (!storedJob || Number(storedJob.tabId) !== Number(message.tabId)) throw new Error("压缩包任务与已登记任务不一致");
  if (!["starting", "running", "paused", "exporting"].includes(storedJob.status)) throw new Error("压缩包任务当前不可保存");
  let blobUrl;
  try { blobUrl = new URL(String(message.blobUrl || "")); } catch (_error) { throw new Error("压缩包临时地址无效"); }
  const extensionOrigin = new URL(chrome.runtime.getURL("/")).origin;
  if (blobUrl.protocol !== "blob:" || blobUrl.origin !== extensionOrigin) throw new Error("压缩包临时地址不属于本扩展");
  const baseFilename = String(storedJob.filename || "").replace(/\.zip$/i, "");
  const expectedFilename = message.partial
    ? `${baseFilename}_部分完成_${Number(message.successCount || 0)}项.zip`
    : `${baseFilename}.zip`;
  if (!baseFilename || String(message.filename || "") !== expectedFilename) throw new Error("压缩包文件名与已登记任务不一致");
  let downloadId = null;
  try {
    downloadId = await startConsentBoundDownload({
      url: blobUrl.href,
      filename: expectedFilename,
      saveAs: false,
      conflictAction: "uniquify"
    });
    const state = {
      jobId: message.jobId,
      tabId: Number(message.tabId),
      filename: message.filename,
      successCount: message.successCount,
      networkDownloadCount: Number(message.networkDownloadCount || 0),
      reusedDownloadCount: Number(message.reusedDownloadCount || 0),
      unavailableCount: Number(message.unavailableCount || 0),
      failureCount: message.failureCount,
      qualityExcludedCount: Number(message.qualityExcludedCount || 0),
      duplicateExcludedCount: Number(message.duplicateExcludedCount || 0),
      optionalAbsentCount: Number(message.optionalAbsentCount || 0),
      audioUnavailableWithVideoCount: Number(message.audioUnavailableWithVideoCount || 0),
      expectedCount: Number(message.expectedCount || 0),
      processedCount: Number(message.processedCount || 0),
      zipSize: message.zipSize,
      downloadId,
      partial: Boolean(message.partial),
      pendingCount: Number(message.pendingCount || 0)
    };
    await consentStorageSet({ [batchDownloadStorageKey(downloadId)]: state });
    const job = await updateBatchJob(message.jobId, {
      ...state,
      status: "saving",
      resumable: false,
      completed: Number(message.completed || message.total || 0),
      total: Number(message.total || message.completed || 0),
      currentName: message.partial ? "正在保存当前已下载内容" : "正在保存完整 ZIP"
    });
    if (!job) throw new Error("压缩包任务登记已经失效");
    publicBatchMessage("BATCH_ZIP_DOWNLOAD_STARTED", job);
    const current = (await chrome.downloads.search({ id: downloadId }))[0];
    if (current?.state === "complete" || current?.state === "interrupted") {
      handleBatchDownloadChanged({
        id: downloadId,
        state: { current: current.state },
        error: current.error ? { current: current.error } : undefined
      }).catch(() => {});
    }
    return state;
  } catch (error) {
    if (Number.isInteger(downloadId)) {
      await chrome.downloads.cancel(downloadId).catch(() => {});
      await chrome.downloads.removeFile(downloadId).catch(() => {});
      await chrome.downloads.erase({ id: downloadId }).catch(() => {});
      consentBoundDownloadIds.delete(downloadId);
      await chrome.storage.local.remove(batchDownloadStorageKey(downloadId)).catch(() => {});
    }
    throw error;
  }
}

async function handleBatchDownloadChanged(delta) {
  if (!delta?.state?.current || !["complete", "interrupted"].includes(delta.state.current)) return;
  const key = batchDownloadStorageKey(delta.id);
  const stored = await chrome.storage.local.get(key);
  const state = stored[key];
  if (!state) return;
  if (!(await hasCurrentDisclosureConsent())) {
    await chrome.storage.local.remove(key).catch(() => {});
    await sendOffscreenMessage("OFFSCREEN_CLEANUP_ZIP", { jobId: state.jobId }).catch(() => {});
    return;
  }
  if (delta.state.current === "complete") {
    const outcome = BatchOutcome.classify(state);
    const completedStatus = outcome.status;
    const job = await updateBatchJob(state.jobId, {
      ...state,
      status: completedStatus,
      resumable: false,
      currentName: outcome.partial
        ? "当前成果已导出"
        : outcome.hasRealGap
          ? "批量下载部分完成"
          : outcome.qualityOnly
            ? "批量下载已完成（已过滤无效素材）"
            : "批量下载已完成"
    });
    if (!job) throw new Error("下载完成，但任务终态尚未登记，请稍后重试");
    publicBatchMessage("BATCH_ZIP_DONE", job);
  } else {
    const failed = await updateBatchJob(state.jobId, {
      ...state,
      status: "failed",
      resumable: false,
      error: delta.error?.current === "USER_CANCELED" ? "下载已取消" : `压缩包下载中断（${delta.error?.current || "原因未知"}）`
    });
    if (!failed) throw new Error("下载中断，但任务终态尚未登记，请稍后重试");
    publicBatchMessage("BATCH_ZIP_FAILED", failed);
  }
  await chrome.storage.local.remove(key);
  await sendOffscreenMessage("OFFSCREEN_CLEANUP_ZIP", { jobId: state.jobId }).catch(() => {});
}

async function replayStoredBatchDownloadReceipts() {
  const stored = await chrome.storage.local.get(null).catch(() => ({}));
  for (const [key, state] of Object.entries(stored || {})) {
    if (!key.startsWith("brandbai_batch_download_") || !state?.jobId) continue;
    const downloadId = Number(key.slice("brandbai_batch_download_".length));
    if (!Number.isInteger(downloadId)) continue;
    const current = (await chrome.downloads.search({ id: downloadId }).catch(() => []))[0];
    if (!current || !["complete", "interrupted"].includes(current.state)) continue;
    await handleBatchDownloadChanged({
      id: downloadId,
      state: { current: current.state },
      error: current.error ? { current: current.error } : undefined
    }).catch(() => {});
  }
}

async function downloadWorks(message, sender) {
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) throw new Error("没有找到当前内容标签页");
  let works = await resolveWorks(tabId, message.awemeIds);
  if (!works.length) throw new Error("当前没有已识别的作品");
  const isSinglePackage = message.mode === "single_bundle" && works.length === 1;
  const isBatchMode = message.mode === "batch" || works.length > 1;
  const options = {
    video: message.options?.video !== false,
    images: message.options?.images !== false,
    cover: Boolean(message.options?.cover),
    audio: Boolean(message.options?.audio),
    caption: isSinglePackage ? false : Boolean(message.options?.caption),
    targetShortEdge: isBatchMode && Number(message.options?.targetShortEdge) !== 1080 ? 720 : 1080
  };
  if (![options.video, options.images, options.cover, options.audio, options.caption].some(Boolean)) throw new Error("请至少选择一种要下载的素材");
  works = await hydrateTiktokWorksBeforeDownload(tabId, works, options);
  works = await hydrateDouyinWorksBeforeDownload(tabId, works, options);
  if (isSinglePackage && works[0]?.platform !== "tiktok") {
    const readiness = WorkModel.workPackageReadiness(works[0], {
      requireNetwork: true,
      video: options.video,
      images: options.images
    });
    if (!readiness.ready) {
      const labels = {
        work: "作品身份",
        network_metadata: "作品详情数据",
        author: "作者",
        publish_time: "发布时间",
        video: "视频地址",
        images: "完整图集"
      };
      const missingText = readiness.missing.map((key) => labels[key] || key).join("、");
      throw new Error(`当前作品尚未补全：${missingText}。请保持作品浮层打开，点击“重新识别”后再试；本次未生成不完整 ZIP。`);
    }
  }
  if (isBatchMode || isSinglePackage) {
    return startBatchZip(tabId, works, options, message.pageType, isSinglePackage ? "single_bundle" : "batch", message.context || {});
  }
  const jobId = `single-${Date.now()}-${crypto.randomUUID().slice(0, 8)}`;
  const folder = DownloadNaming.downloadFolder(works, message.pageType, new Date());
  const results = [];
  for (let index = 0; index < works.length; index += 1) {
    const progress = {
      type: "DOWNLOAD_PROGRESS",
      tabId,
      current: index + 1,
      total: works.length,
      awemeId: works[index].awemeId
    };
    chrome.runtime.sendMessage(progress).catch(() => {});
    chrome.tabs.sendMessage(tabId, progress).catch(() => {});
    results.push(await downloadWorkAssets(works[index], options, index + 1, folder, tabId, works.length > 1));
  }
  const firstDownloadId = results.flatMap((result) => result.queued).find((item) => Number.isInteger(item.downloadId))?.downloadId || null;
  const issueCount = results.reduce((sum, result) => sum + result.failed.length + result.unavailable.length, 0);
  const filesQueued = results.reduce((sum, result) => sum + result.queued.length, 0);
  const completedFiles = results.reduce((sum, result) => sum + result.queued.filter((item) => item.state === "complete").length, 0);
  const pendingFiles = results.reduce((sum, result) => sum + result.queued.filter((item) => item.state !== "complete").length, 0);
  return {
    jobId,
    works: works.length,
    filesQueued,
    completedFiles,
    pendingFiles,
    failures: results.flatMap((result) => result.failed),
    unavailable: results.flatMap((result) => result.unavailable.map((kind) => ({ awemeId: result.awemeId, kind }))),
    completionStatus: !filesQueued ? "failed" : issueCount ? "partial" : pendingFiles ? "pending" : "complete",
    results,
    folder,
    firstDownloadId
  };
}

async function exportWorks(message, sender) {
  const tabId = Number(message.tabId || sender.tab?.id);
  if (!Number.isInteger(tabId)) throw new Error("没有找到当前抖音标签页");
  const works = await resolveWorks(tabId, message.awemeIds);
  if (!works.length) throw new Error("当前没有可导出的作品数据");
  const blob = await buildWorksWorkbook(works, message);
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const url = `data:${blob.type};base64,${bytesToBase64(bytes)}`;
  const platformName = works.some((work) => work.platform === "tiktok") ? "TikTok" : "抖音";
  const bilingual = message.translationMode === "bilingual" ? "_中英双语" : "";
  const filename = `BrandBAI/BrandBAI_${platformName}作品清单${bilingual}_${dateStamp()}.xlsx`;
  const downloadId = await startConsentBoundDownload({ url, filename, saveAs: false, conflictAction: "uniquify" });
  const downloadOutcome = await awaitDownloadResult(downloadId);
  return { works: works.length, filename, downloadId, downloadState: downloadOutcome.state, downloadError: downloadOutcome.error };
}

async function clearTask(taskId) {
  const task = await getTask(taskId);
  if (!task) return false;
  const db = await openDatabase();
  const tx = db.transaction([TASK_STORE, COMMENT_STORE], "readwrite");
  const completion = transactionCompletion(tx);
  tx.objectStore(TASK_STORE).delete(taskId);
  const comments = tx.objectStore(COMMENT_STORE).index("taskId");
  const range = IDBKeyRange.only(taskId);
  await new Promise((resolve, reject) => {
    const cursorRequest = comments.openKeyCursor(range);
    cursorRequest.onsuccess = () => {
      const cursor = cursorRequest.result;
      if (!cursor) {
        resolve();
        return;
      }
      tx.objectStore(COMMENT_STORE).delete(cursor.primaryKey);
      cursor.continue();
    };
    cursorRequest.onerror = () => reject(cursorRequest.error);
  });
  await completion;
  db.close();
  const activeKey = activeTaskStorageKey(task.tabId);
  const active = await chrome.storage.local.get(activeKey);
  if (active[activeKey] === taskId) await chrome.storage.local.remove(activeKey);
  return true;
}

async function dismissTaskCard(taskId) {
  const task = await getTask(taskId);
  if (!task) return false;
  if (task.status !== "finished") throw new Error("评论下载完成后才能关闭本次记录");
  const dismissed = { ...task, dismissedAt: new Date().toISOString(), updatedAt: new Date().toISOString() };
  await putTask(dismissed);
  const key = activeTaskStorageKey(task.tabId);
  const stored = await chrome.storage.local.get(key);
  if (stored[key] === task.id) await chrome.storage.local.remove(key);
  return true;
}

async function showDownloadLocation(downloadId) {
  if (Number.isInteger(Number(downloadId))) {
    try {
      await chrome.downloads.show(Number(downloadId));
      return { method: "download" };
    } catch (_error) {
      // Fall through to the browser's default download folder.
    }
  }
  await chrome.downloads.showDefaultFolder();
  return { method: "default_folder" };
}

function notifyTaskUpdated(task) {
  chrome.runtime.sendMessage({ type: "TASK_UPDATED", task }).catch(() => {});
  if (Number.isInteger(task.tabId)) {
    chrome.tabs.sendMessage(task.tabId, { type: "TASK_UPDATED", task }).catch(() => {});
  }
}

async function batchJobForUi(tabId) {
  let stored = await activeBatchJobForTab(tabId);
  if (!stored || !["starting", "running", "pausing", "paused", "exporting"].includes(stored.status)) return stored;
  if (stored.status === "starting") {
    const ageMs = Date.now() - Date.parse(stored.updatedAt || stored.startedAt || 0);
    if (Number.isFinite(ageMs) && ageMs >= 0 && ageMs < 30000) return stored;
  }
  await ensureOffscreenReady();
  const response = await sendOffscreenMessage("OFFSCREEN_GET_ZIP_JOB", { jobId: stored.jobId });
  if (response?.job) {
    stored = await transitionBatchJob(
      stored.jobId,
      new Set(["starting", "running", "pausing", "paused", "exporting"]),
      { ...response.job }
    );
    return stored;
  }
  stored = await transitionBatchJob(
    stored.jobId,
    new Set(["starting", "running", "pausing", "paused", "exporting"]),
    {
      status: "interrupted",
      resumable: false,
      error: "浏览器已结束上一次打包进程，请重新创建批量任务"
    }
  );
  return stored;
}

async function runBatchCommand(message, sender, commandType) {
  const tabId = Number(message.tabId || sender.tab?.id);
  const current = message.jobId ? await getBatchJob(message.jobId) : await activeBatchJobForTab(tabId);
  if (!current) throw new Error("没有找到可操作的批量下载任务");
  await ensureOffscreenReady();
  const response = await sendOffscreenMessage(commandType, { jobId: current.jobId });
  if (!response?.ok) throw new Error(response?.error || "批量任务暂时无法操作");
  const job = await updateBatchJob(current.jobId, { ...(response.job || {}) });
  return job;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const type = message && message.type;
  if (OFFSCREEN_CONTROL_MESSAGE_TYPES.has(type)) return false;
  if (OFFSCREEN_ONLY_MESSAGE_TYPES.has(type) && !isTrustedOffscreenSender(sender)) {
    sendResponse({ ok: false, error: "该消息只能由扩展离屏任务发出" });
    return false;
  }
  if (type === "SET_DISCLOSURE_CONSENT") {
    if (!isTrustedSidePanelSender(sender) || typeof message.accepted !== "boolean") {
      sendResponse({ ok: false, error: "授权状态只能由扩展侧边栏中的真实操作修改" });
      return false;
    }
    const accepted = message.accepted;
    const update = RuntimePolicy.consentStorageUpdate(accepted);
    // This must stay synchronous and before the first await/storage commit.
    // storage.onChanged may arrive later, so it cannot be the authority that
    // seals the old epoch or aborts an already-open IndexedDB transaction.
    pendingConsentMutations += 1;
    invalidateConsentOperations();
    const applyDisclosureChange = async () => {
      try {
        await chrome.storage.local.set(update);
        adoptConsentRevision(update);
        await syncDouyinEarlyBridgeRegistration(accepted).catch(() => false);
        if (!accepted) await cleanupActiveDownloadsAfterConsentWithdrawal();
        return { ok: true, accepted };
      } finally {
        pendingConsentMutations = Math.max(0, pendingConsentMutations - 1);
      }
    };
    applyDisclosureChange()
      .then((result) => sendResponse(result))
      .catch((error) => sendResponse({ ok: false, error: error && error.message ? error.message : String(error) }));
    return true;
  }
  const run = async () => {
    if (CONSENT_REQUIRED_MESSAGE_TYPES.has(type)) await requireCurrentDisclosureConsent();
    if (["START_DOUYIN_COMMERCE_REVIEWS", "PAUSE_DOUYIN_COMMERCE_REVIEWS", "EXPORT_DOUYIN_COMMERCE_REVIEWS", "CLEAR_DOUYIN_COMMERCE_REVIEWS"].includes(type)
        && !isTrustedSidePanelSender(sender)) throw new Error("请在扩展侧边栏操作商品评价读取");
    switch (type) {
      case "OPEN_DOUYIN_COMMERCE_REVIEW_INTENT":
        return openDouyinCommerceReviewIntent(message, sender);
      case "CLAIM_DOUYIN_COMMERCE_REVIEW_INTENT":
        return claimDouyinCommerceReviewIntent(message, sender);
      case "GET_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, task: await serializeDouyinCommerceReviews((epoch) => getDouyinCommerceReviews(message, sender, epoch)) };
      case "START_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, task: await serializeDouyinCommerceReviews((epoch) => startDouyinCommerceReviews(message, sender, epoch)) };
      case "CAPTURE_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, task: await serializeDouyinCommerceReviews((epoch) => captureDouyinCommerceReviews(message, sender, epoch)) };
      case "PROGRESS_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, task: await serializeDouyinCommerceReviews((epoch) => progressDouyinCommerceReviews(message, sender, epoch)) };
      case "FINISH_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, task: await serializeDouyinCommerceReviews((epoch) => finishDouyinCommerceReviews(message, sender, epoch)) };
      case "PAUSE_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, task: await serializeDouyinCommerceReviews((epoch) => pauseDouyinCommerceReviews(message, sender, epoch)) };
      case "EXPORT_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, ...(await serializeDouyinCommerceReviews((epoch) => exportDouyinCommerceReviews(message, epoch))) };
      case "CLEAR_DOUYIN_COMMERCE_REVIEWS":
        return { ok: true, cleared: await serializeDouyinCommerceReviews(() => clearDouyinCommerceReviews(message), { requireConsent: false }) };
      case "OFFSCREEN_CHECK_CONSENT":
        return { ok: true, token: await offscreenConsentCheckpoint(String(message.expectedToken || "")) };
      case "OFFSCREEN_FETCH_WEIBO_ASSET":
        return fetchWeiboAssetViaPage(message);
      case "START_TASK":
        return { ok: true, task: await serializeCapture(() => startTask(message, sender)) };
      case "RESUME_TASK":
        return { ok: true, task: await serializeCapture(() => resumeTask(message, sender)) };
      case "PAUSE_TASK":
        return { ok: true, task: await serializeCapture(() => pauseTask(message, sender)) };
      case "CAPTURE_PAYLOAD":
        return { ok: true, ...(await serializeCapture(() => handleNetworkCapture(message, sender))) };
      case "CAPTURE_DOM":
        return { ok: true, ...(await serializeCapture(() => handleDomCapture(message, sender))) };
      case "UPDATE_COMMENT_TASK_METRICS":
        return { ok: true, ...(await serializeCapture(() => updateCommentTaskMetrics(message, sender))) };
      case "SYNC_PAGE_CONTEXT":
        return { ok: true, context: await serializeWorkCapture(() => syncPageContext(message, sender)) };
      case "RESET_WORKS_FOR_TAB":
        return { ok: true, ...(await serializeWorkCapture(() => resetWorksForTab(message, sender))) };
      case "CAPTURE_WORK_PAYLOAD":
        return { ok: true, ...(await serializeWorkCapture(() => handleWorkPayload(message, sender))) };
      case "CAPTURE_DOM_WORKS":
        return { ok: true, ...(await serializeWorkCapture(() => handleDomWorks(message, sender))) };
      case "CAPTURE_SEARCH_VISUALS":
        return { ok: true, ...(await serializeWorkCapture(() => handleSearchVisuals(message, sender))) };
      case "SAVE_TMALL_PRODUCT": {
        if (!/^\d{6,24}$/.test(String(message.product?.itemId || ""))) throw new Error("商品资料缺少有效的纯数字商品编号");
        return { ok: true, product: await putTmallProduct(message.product, message.module) };
      }
      case "SAVE_TMALL_QA":
        return { ok: true, product: await saveTmallQa(message) };
      case "GET_TMALL_STATE": {
        const tabId = Number(message.tabId || sender.tab?.id);
        const itemId = TmallModel.asText(message.itemId);
        return {
          ok: true,
          product: await getTmallProduct(itemId),
          task: await activeTmallTask(tabId, itemId),
          reviewCount: (await listTmallReviews(itemId)).length
        };
      }
      case "START_TMALL_TASK":
        return { ok: true, task: await startTmallTask(message, sender) };
      case "PAUSE_TMALL_TASK":
        return { ok: true, task: await pauseTmallTask(message, sender) };
      case "CAPTURE_TMALL_REVIEWS":
        return { ok: true, task: await captureTmallReviews(message) };
      case "FINISH_TMALL_REVIEWS":
        return { ok: true, task: await finishTmallReviews(message) };
      case "CAPTURE_TMALL_QA":
        return { ok: true, task: await captureTmallQa(message) };
      case "FINISH_TMALL_QA":
        return { ok: true, task: await finishTmallQa(message) };
      case "EXPORT_TMALL_PRODUCT":
        return { ok: true, ...(await exportTmallProduct(message)) };
      case "EXPORT_TMALL_REVIEWS":
        return { ok: true, ...(await exportTmallReviews(message)) };
      case "EXPORT_TMALL_QA":
        return { ok: true, ...(await exportTmallQa(message)) };
      case "DOWNLOAD_TMALL_PACKAGE":
        return { ok: true, ...(await startTmallPackage(message, sender)) };
      case "OFFSCREEN_FINALIZE_TMALL_PACKAGE":
        return { ok: true, ...(await finalizeTmallPackageFiles(message)) };
      case "OFFSCREEN_FINALIZE_CONTENT_PACKAGE":
        return { ok: true, ...(await finalizeContentPackageFiles(message)) };
      case "CLEAR_TMALL_TASK":
        return { ok: true, cleared: await clearTmallTask(TmallModel.asText(message.taskId)) };
      case "DISMISS_TASK_CARD":
        return message.platform === "commerce"
          ? { ok: true, dismissed: await dismissTmallTaskCard(TmallModel.asText(message.taskId)) }
          : { ok: true, dismissed: await dismissTaskCard(Model.asText(message.taskId)) };
      case "EXPORT_XHS_DATA":
        return { ok: true, ...(await exportXhsData(message)) };
      case "EXPORT_XHS_COMMENTS":
        return { ok: true, ...(await exportXhsComments(message)) };
      case "EXPORT_XHS_COMMENT_TASK":
        return { ok: true, ...(await exportStoredXhsComments(message)) };
      case "GET_XHS_COMMENT_TASK":
        return { ok: true, task: await getXhsCommentTask(message) };
      case "START_XHS_COMMENT_TASK":
        return { ok: true, task: await startXhsCommentTask(message, sender) };
      case "CAPTURE_XHS_COMMENTS":
        return { ok: true, task: await captureXhsComments(message, sender) };
      case "PAUSE_XHS_COMMENT_TASK":
        return { ok: true, task: await pauseXhsCommentTask(message, sender) };
      case "FINISH_XHS_COMMENT_TASK":
        return { ok: true, task: await finishXhsCommentTask(message, sender) };
      case "CLEAR_XHS_COMMENT_TASK":
        return { ok: true, cleared: await clearXhsCommentTask(message) };
      case "DISMISS_XHS_COMMENT_TASK":
        return { ok: true, dismissed: await dismissXhsCommentTask(message) };
      case "DOWNLOAD_XHS_PACKAGE":
        return { ok: true, ...(await startXhsPackage(message, sender)) };
      case "DOWNLOAD_XHS_PROJECT_PACKAGE":
        return { ok: true, ...(await startXhsProjectPackage(message, sender)) };
      case "EXPORT_WEIBO_DATA":
        return { ok: true, ...(await exportWeiboData(message)) };
      case "EXPORT_WEIBO_COMMENTS":
        return { ok: true, ...(await exportWeiboComments(message)) };
      case "DOWNLOAD_WEIBO_PACKAGE":
        return { ok: true, ...(await startWeiboPackage(message, sender)) };
      case "FETCH_WEIBO_PREVIEW":
        return fetchWeiboPreview(message, sender);
      case "SAVE_XHS_BUSINESS_PROJECT_LOCAL": {
        const project = XiaohongshuModel.normalizeBusinessProject(message.project || {});
        const storageUsage = await xhsProjectStorageCapacity(project);
        if (storageUsage.blocked || storageUsage.totalBlocked) {
          throw new Error(`当前多关键词研究约 ${storageUsage.mebibytes.toFixed(2)} MB，已达到本地安全上限。原有研究仍保留，请先导出资料包并清空后再继续加入。`);
        }
        await consentStorageSet({ [XHS_BUSINESS_PROJECT_KEY]: project });
        return { ok: true, storageUsage };
      }
      case "MERGE_XHS_BUSINESS_PROJECT_LOCAL":
        return queueXhsBusinessProjectMutation(async () => {
          const stored = await chrome.storage.local.get(XHS_BUSINESS_PROJECT_KEY);
          let project = XiaohongshuModel.mergeBusinessProject(stored[XHS_BUSINESS_PROJECT_KEY], message.intake || {});
          if (String(message.researchName || "").trim()) {
            project = XiaohongshuModel.customizeBusinessProjectName(project, message.researchName);
          }
          const storageUsage = await xhsProjectStorageCapacity(project);
          if (storageUsage.blocked || storageUsage.totalBlocked) {
            throw new Error(`当前多关键词研究约 ${storageUsage.mebibytes.toFixed(2)} MB，已达到本地安全上限。原有研究仍保留，请先导出资料包并清空后再继续加入。`);
          }
          await consentStorageSet({ [XHS_BUSINESS_PROJECT_KEY]: project });
          return { ok: true, project, storageUsage };
        });
      case "SAVE_TRANSLATION_CACHE_LOCAL":
        await consentStorageSet({ [BrandbaiTranslationModel.CACHE_KEY]: message.cache || {} });
        return { ok: true };
      case "LIST_WORKS": {
        const tabId = Number(message.tabId || sender.tab?.id);
        return { ok: true, works: await listWorks(tabId, message.awemeId) };
      }
      case "SELECT_PINNED_RECENT": {
        const tabId = Number(message.tabId || sender.tab?.id);
        const rows = await listWorks(tabId);
        const selected = ["feed", "search"].includes(WorkModel.asText(message.pageType))
          ? WorkModel.selectCurrentRange(rows, message.recentN)
          : WorkModel.selectPinnedAndRecent(rows, message.recentN);
        return { ok: true, works: selected };
      }
      case "DOWNLOAD_WORKS":
        return { ok: true, ...(await downloadWorks(message, sender)) };
      case "DOWNLOAD_DOUYIN_COMMERCE_PACKAGE":
        return { ok: true, ...(await startDouyinCommercePackage(message, sender)) };
      case "EXPORT_WORKS":
        return { ok: true, ...(await exportWorks(message, sender)) };
      case "SHOW_DOWNLOAD":
        return { ok: true, ...(await showDownloadLocation(message.downloadId)) };
      case "GET_ACTIVE_BATCH_JOB": {
        const tabId = Number(message.tabId || sender.tab?.id);
        return { ok: true, job: await batchJobForUi(tabId) };
      }
      case "PAUSE_BATCH_JOB":
        return { ok: true, job: await runBatchCommand(message, sender, "OFFSCREEN_PAUSE_ZIP") };
      case "RESUME_BATCH_JOB":
        return { ok: true, job: await runBatchCommand(message, sender, "OFFSCREEN_RESUME_ZIP") };
      case "EXPORT_PARTIAL_BATCH_JOB":
        return { ok: true, job: await runBatchCommand(message, sender, "OFFSCREEN_EXPORT_ZIP") };
      case "CLEAR_BATCH_JOB":
        return { ok: true, cleared: await clearPausedBatchJob(Number(message.tabId || sender.tab?.id), message.jobId) };
      case "DISMISS_BATCH_JOB":
        return { ok: true, dismissed: await dismissBatchJob(Number(message.tabId || sender.tab?.id), message.jobId) };
      case "OFFSCREEN_ZIP_PROGRESS": {
        const job = await updateBatchJob(message.jobId, {
          status: message.status || "running",
          resumable: true,
          completed: Number(message.completed || 0),
          total: Number(message.total || 0),
          expectedCount: Number(message.expectedCount || 0),
          processedCount: Number(message.processedCount || 0),
          currentName: message.currentName || "",
          currentBytes: Number(message.currentBytes || 0),
          currentTotalBytes: Number(message.currentTotalBytes || 0),
          successCount: Number(message.successCount || 0),
          networkDownloadCount: Number(message.networkDownloadCount || 0),
          reusedDownloadCount: Number(message.reusedDownloadCount || 0),
          unavailableCount: Number(message.unavailableCount || 0),
          failureCount: Number(message.failureCount ?? message.failures ?? 0),
          qualityExcludedCount: Number(message.qualityExcludedCount || 0),
          duplicateExcludedCount: Number(message.duplicateExcludedCount || 0),
          optionalAbsentCount: Number(message.optionalAbsentCount || 0),
          audioUnavailableWithVideoCount: Number(message.audioUnavailableWithVideoCount || 0)
        });
        publicBatchMessage("BATCH_ZIP_PROGRESS", job || {
          jobId: message.jobId,
          tabId: Number(message.tabId),
          completed: message.completed,
          total: message.total,
          expectedCount: message.expectedCount,
          processedCount: message.processedCount,
          currentName: message.currentName,
          networkDownloadCount: message.networkDownloadCount,
          reusedDownloadCount: message.reusedDownloadCount,
          unavailableCount: message.unavailableCount,
          failureCount: message.failureCount ?? message.failures,
          qualityExcludedCount: message.qualityExcludedCount,
          duplicateExcludedCount: message.duplicateExcludedCount,
          optionalAbsentCount: message.optionalAbsentCount,
          audioUnavailableWithVideoCount: message.audioUnavailableWithVideoCount
        });
        return { ok: true };
      }
      case "OFFSCREEN_ZIP_PAUSING": {
        const job = await updateBatchJob(message.jobId, { ...message, status: "pausing", resumable: true });
        publicBatchMessage("BATCH_ZIP_PAUSING", job || message);
        return { ok: true };
      }
      case "OFFSCREEN_ZIP_PAUSED": {
        const job = await updateBatchJob(message.jobId, { ...message, status: "paused", resumable: true });
        publicBatchMessage("BATCH_ZIP_PAUSED", job || message);
        return { ok: true };
      }
      case "OFFSCREEN_ZIP_RESUMED": {
        const job = await updateBatchJob(message.jobId, { ...message, status: "running", resumable: true });
        publicBatchMessage("BATCH_ZIP_RESUMED", job || message);
        return { ok: true };
      }
      case "OFFSCREEN_ZIP_READY":
        return { ok: true, ...(await beginBatchZipDownload(message)) };
      case "OFFSCREEN_ZIP_FAILED": {
        if (!(await hasCurrentDisclosureConsent())) {
          await sendOffscreenMessage("OFFSCREEN_CLEANUP_ZIP", { jobId: message.jobId }).catch(() => {});
          return { ok: true, cleaned: true };
        }
        const job = await updateBatchJob(message.jobId, {
          status: "failed",
          resumable: false,
          error: message.error || "压缩包生成失败"
        });
        publicBatchMessage("BATCH_ZIP_FAILED", job || message);
        return { ok: true };
      }
      case "FINISH_TASK":
        return { ok: true, task: await serializeCapture(() => finishTask(message, sender)) };
      case "GET_ACTIVE_TASK":
        return {
          ok: true,
          task: await taskForContext(
            Number(message.tabId || (sender.tab && sender.tab.id)),
            Model.asText(message.awemeId)
          )
        };
      case "LIST_COMMENTS":
        return { ok: true, comments: await listComments(Model.asText(message.taskId)) };
      case "EXPORT_TASK":
        return { ok: true, ...(await exportTask(message.taskId, message)) };
      case "CLEAR_TASK":
        return { ok: true, cleared: await serializeCapture(() => clearTask(Model.asText(message.taskId)), { requireConsent: false }) };
      case "OPEN_SIDE_PANEL": {
        const tabId = Number(message.tabId || (sender.tab && sender.tab.id));
        if (!Number.isInteger(tabId)) throw new Error("没有找到当前标签页");
        // Start both API calls while the originating click still carries a
        // valid user gesture. Calling open() only after awaiting setOptions()
        // can lose that gesture and leave another extension's panel active.
        // Chrome queues the configuration call first, so the tab-specific
        // path is still applied before the open request is handled.
        const configurePanel = chrome.sidePanel.setOptions({
          tabId,
          path: "sidepanel.html",
          enabled: true
        });
        const openPanel = chrome.sidePanel.open({ tabId });
        await Promise.all([configurePanel, openPanel]);
        const panel = await chrome.sidePanel.getOptions({ tabId });
        if (panel.enabled === false || panel.path !== "sidepanel.html") {
          throw new Error("BrandBAI 侧边栏未能绑定到当前标签页，请重试");
        }
        return { ok: true, panelPath: panel.path, tabId };
      }
      case "INSTALL_MAIN_BRIDGE":
        return installMainBridgeForTab(Number(message.tabId || sender.tab?.id), message.platform);
      default:
        return null;
    }
  };
  run()
    .then((result) => sendResponse(result))
    .catch((error) => sendResponse({ ok: false, error: error && error.message ? error.message : String(error) }));
  return true;
});

chrome.downloads.onChanged.addListener((delta) => {
  if (delta?.state?.current && ["complete", "interrupted"].includes(delta.state.current)) consentBoundDownloadIds.delete(delta.id);
  if (delta?.state?.current && ["complete", "interrupted"].includes(delta.state.current)) {
    const remoteJobId = preparedRemoteDownloadJobs.get(delta.id);
    if (remoteJobId) {
      preparedRemoteDownloadJobs.delete(delta.id);
      sendOffscreenMessage("OFFSCREEN_CLEANUP_REMOTE", { jobId: remoteJobId }).catch(() => {});
    }
  }
  handleBatchDownloadChanged(delta).catch(() => {});
});

// A service worker can be restarted after Chrome has already delivered a
// terminal download event. Reconcile persisted receipts on every cold start;
// the handler is idempotent because it removes a receipt only after the task
// terminal state is safely stored.
replayStoredBatchDownloadReceipts().catch(() => {});
syncDouyinEarlyBridgeRegistration().catch(() => {});

chrome.storage.onChanged.addListener((changes, areaName) => {
  if (areaName !== "local") return;
  const changedProtectedKeys = Array.from(PROTECTED_LOCAL_DATA_KEYS).filter((key) => Object.hasOwn(changes, key));
  if (changedProtectedKeys.length) {
    hasCurrentDisclosureConsent().then((accepted) => {
      if (!accepted) return chrome.storage.local.remove(changedProtectedKeys);
      return null;
    }).catch(() => {});
  }
  if (!RuntimePolicy.consentStorageKeys().some((key) => Object.hasOwn(changes, key))) return;
  const changedRecord = changes[RuntimePolicy.CONSENT_KEY];
  if (changedRecord) adoptConsentRevision({ [RuntimePolicy.CONSENT_KEY]: changedRecord.newValue });
  const eventAccepted = changedRecord
    ? RuntimePolicy.isCurrentConsent({ [RuntimePolicy.CONSENT_KEY]: changedRecord.newValue })
    : null;
  if (eventAccepted === false) {
    syncDouyinEarlyBridgeRegistration(false).catch(() => {});
    if (pendingConsentMutations === 0) cleanupActiveDownloadsAfterConsentWithdrawal().catch(() => {});
    return;
  }
  hasCurrentDisclosureConsent().then((accepted) => {
    syncDouyinEarlyBridgeRegistration(accepted).catch(() => {});
    if (!accepted && pendingConsentMutations === 0) return cleanupActiveDownloadsAfterConsentWithdrawal();
    return null;
  }).catch(() => {});
});

chrome.tabs.onRemoved.addListener((tabId) => {
  serializeDouyinCommerceReviews(() => interruptDouyinCommerceReviewTab(tabId, "tab_closed"), { requireConsent: false }).catch(() => {});
  deleteWorksForTab(tabId).catch(() => {});
  chrome.storage.local.remove(pageContextStorageKey(tabId)).catch(() => {});
  chrome.storage.local.remove(activeTaskStorageKey(tabId)).catch(() => {});
  chrome.storage.local.remove(activeBatchJobStorageKey(tabId)).catch(() => {});
  chrome.storage.local.remove(tmallActiveTaskStorageKey(tabId)).catch(() => {});
});

chrome.tabs.onUpdated?.addListener((tabId, changeInfo) => {
  if (changeInfo.status === "loading" || changeInfo.url) {
    serializeDouyinCommerceReviews(() => interruptDouyinCommerceReviewTab(tabId, "page_navigated"), { requireConsent: false }).catch(() => {});
  }
});
