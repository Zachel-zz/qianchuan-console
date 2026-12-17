"use strict";

const RuntimePolicy = globalThis.BrandbaiRuntimePolicy;
const BatchOutcome = globalThis.BrandbaiBatchOutcome;
const RecognitionState = globalThis.BrandbaiRecognitionState;
const WorkModel = globalThis.BrandbaiWorkModel;
const CommerceModel = globalThis.BrandbaiCommerceModel;
const DouyinPageModel = globalThis.BrandbaiDouyinPageModel;
const WeiboModel = globalThis.BrandbaiWeiboModel;
const TmallModel = globalThis.BrandbaiTmallModel;

async function hasCurrentDisclosureConsent() {
  const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
  const accepted = RuntimePolicy.isCurrentConsent(stored);
  ui.consent.checked = accepted;
  ui.disclosureCard.hidden = accepted;
  return accepted;
}

async function requireCurrentDisclosureConsent() {
  if (await hasCurrentDisclosureConsent()) return true;
  throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
}

async function currentConsentRevision() {
  const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
  if (!RuntimePolicy.isCurrentConsent(stored)) throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  return JSON.stringify(stored[RuntimePolicy.CONSENT_KEY] || null);
}

async function assertConsentRevision(revision) {
  const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
  if (!RuntimePolicy.isCurrentConsent(stored)
    || JSON.stringify(stored[RuntimePolicy.CONSENT_KEY] || null) !== revision) {
    throw new Error(RuntimePolicy.CONSENT_REQUIRED_ERROR);
  }
}

async function consentBoundLocalSet(values) {
  const revision = await currentConsentRevision();
  await chrome.storage.local.set(values);
  try {
    await assertConsentRevision(revision);
  } catch (error) {
    const keys = Object.keys(values || {});
    const stored = keys.length ? await chrome.storage.local.get(keys).catch(() => ({})) : {};
    const staleKeys = keys.filter((key) => {
      try { return JSON.stringify(stored?.[key]) === JSON.stringify(values[key]); }
      catch (_compareError) { return stored?.[key] === values[key]; }
    });
    if (staleKeys.length) await chrome.storage.local.remove(staleKeys).catch(() => {});
    throw error;
  }
}

function safePreviewUrl(value, platform = currentPlatform) {
  const url = String(value || "").trim();
  return RuntimePolicy.isAllowedMediaUrl(url, platform)
    ? url
    : chrome.runtime.getURL("assets/brandbai-logo.png");
}

function safePreviewCandidate(values, platform = currentPlatform) {
  for (const value of Array.isArray(values) ? values : [values]) {
    const url = String(value || "").trim();
    if (RuntimePolicy.isAllowedMediaUrl(url, platform)) return url;
  }
  return brandLogoUrl();
}

function brandLogoUrl() {
  return chrome.runtime.getURL("assets/brandbai-logo.png");
}

function setPageIcon(value, platform = currentPlatform) {
  if (!ui.pageIcon) return;
  const logoUrl = brandLogoUrl();
  const nextUrl = safePreviewCandidate(value, platform);
  ui.pageIcon.onerror = null;
  ui.pageIcon.referrerPolicy = "no-referrer";
  ui.pageIcon.src = nextUrl;
  if (nextUrl !== logoUrl) {
    ui.pageIcon.onerror = () => {
      ui.pageIcon.onerror = null;
      ui.pageIcon.src = logoUrl;
    };
  }
}

const ui = Object.fromEntries([
  "singleCommerceDiagnostic",
  "versionBadge", "disclosureCard", "pageCard", "pageTransition", "pageBadge", "pageTitle", "pageHint", "pageIcon", "pageIdentityDetails", "pageIdentityFullTitle", "pageIdentitySource", "refreshPage", "consent", "manageConsent", "singleSection", "singleSectionLabel", "singleSectionTitle", "singleAssetBadge", "singleCommerceAnchor", "singleCommerceName", "singleCommerceState", "singleCommerceCollect", "singleCommerceDownload", "singleCommerceLink",
  "singleWorkActions", "douyinProductReviewSection", "douyinProductReviewState", "douyinProductReviewCount", "douyinProductReviewScope", "douyinProductReviewHint", "douyinProductReviewPrevious", "douyinProductReviewGuide", "douyinProductReviewLocate", "douyinProductReviewLocateStatus", "douyinProductReviewStart", "douyinProductReviewPause", "douyinProductReviewExport", "douyinProductReviewClear",
  "douyinProductReviewProgress", "douyinProductReviewPhase", "douyinProductReviewElapsed", "douyinProductReviewTrack", "douyinProductReviewBar", "douyinProductReviewRunAdded", "douyinProductReviewLastAdded", "douyinProductReviewScrolls", "douyinProductReviewDetails",
  "singleBundle", "singleBundleHint", "singleMedia", "singleCover", "singleAudio", "singleCaption", "singleData", "batchSection", "foundCount",
  "selectedCount", "rangeModeLabel", "recentN", "selectPinnedRecent", "selectAll", "loadMoreWorks", "clearSelection", "workList", "optionPrimary",
  "optionCover", "optionAudio", "optionCaption", "batchQualityStandard", "batchQualityHd", "batchPlanSummary", "batchDownload", "batchExport", "downloadStatus",
  "downloadStatusText", "showDownloads", "statusDismiss", "commentSection", "commentStateTitle", "commentStateHint", "collectionDetails",
  "startButton", "stopButton", "exportButton", "clearButton", "taskStatus", "commentCount", "progressBar", "workId",
  "completeness", "responseCount", "domCount", "progressDetail", "batchTaskCard", "batchTaskState", "batchTaskTitle",
  "batchTaskPercent", "batchProgressBar", "batchTaskHint", "batchProcessedLabel", "batchProcessedCount", "batchSuccessLabel", "batchSuccessCount", "batchUnavailableLabel", "batchUnavailableCount", "batchFailureLabel", "batchFailureCount",
  "batchPause", "batchResume", "batchExportCurrent", "batchClear", "batchDismiss", "batchTaskToggle", "batchProgressTrack", "commentDismiss", "copyOfficialAccount", "copySupportEmail",
  "contactStatus", "tmallSection", "tmallAssetBadge", "tmallBundle", "tmallAllSkuMainImages", "tmallAllSkuHint", "tmallSkuTaskCard", "tmallSkuTaskState", "tmallSkuTaskTitle", "tmallSkuTaskPercent", "tmallSkuTaskTrack", "tmallSkuTaskBar", "tmallSkuTaskHint", "tmallSkuPause", "tmallSkuResume", "tmallSkuCancel", "tmallMainImages", "tmallDetailImages", "tmallVideo",
  "tmallData", "tmallQa", "tmallCurrentSku", "tmallSkuAvailability", "tmallTransactionSummary", "tmallMainCount", "tmallDetailCount", "tmallVideoCount", "sourceIdLabel", "responseLabel", "domLabel", "xhsSection", "xhsSectionTitle", "xhsAssetBadge",
  "xhsNoteActions", "xhsBundle", "xhsBundleHint", "xhsImages", "xhsData", "xhsNoteBoundary", "xhsListActions", "xhsCommentOptions", "xhsCommentLimit",
  "xhsFoundCount", "xhsSelectedCount", "xhsRecentSelector", "xhsRecentN", "xhsSelectPinnedRecent", "xhsSelectAll",
  "xhsLoadMore", "xhsClearSelection", "xhsRecordList", "xhsListSummary", "xhsListBundle", "xhsListData", "xhsProjectCard",
  "xhsProjectState", "xhsProjectName", "xhsProjectKeywordCount", "xhsProjectNoteCount", "xhsProjectCreatorCount",
  "xhsAddProject", "xhsExportProject", "xhsClearProject", "weiboSection", "weiboSectionTitle", "weiboAssetBadge",
  "weiboPostActions", "weiboBundle", "weiboBundleHint", "weiboAssets", "weiboData", "weiboComments", "weiboCommentsStop", "weiboPostBoundary",
  "weiboProfileActions", "weiboFoundCount", "weiboSelectedCount", "weiboRecentN", "weiboSelectPinnedRecent",
  "weiboSelectAll", "weiboLoadMore", "weiboClearSelection", "weiboRecordList", "weiboListSummary",
  "weiboListBundle", "weiboListData", "taskCenter"
].map((id) => [id, document.getElementById(id)]));

const currentExtensionVersion = chrome.runtime.getManifest().version;
ui.versionBadge.textContent = `v${currentExtensionVersion}`;
ui.versionBadge.title = `免费版 · v${currentExtensionVersion}`;
ui.versionBadge.setAttribute("aria-label", `免费版，版本 v${currentExtensionVersion}`);

function promoteTaskCenter(root = document) {
  const center = root.getElementById("taskCenter");
  if (!center) return;
  for (const id of ["downloadStatus"]) {
    const node = root.getElementById(id);
    if (node && node.parentElement !== center) center.appendChild(node);
  }
}

function placeCommentSection(commerce, workDetail, root = document) {
  const comments = root.getElementById("commentSection");
  const center = root.getElementById("taskCenter");
  const product = root.getElementById("tmallSection");
  const work = root.getElementById("singleSection");
  const xhs = root.getElementById("xhsSection");
  if (!comments || !center) return;
  if (commerce && product) {
    if (comments.previousElementSibling !== product) product.after(comments);
  } else if (isXhsPage() && pageScope() === "note" && xhs) {
    if (comments.previousElementSibling !== xhs) xhs.after(comments);
  } else if (workDetail && work) {
    if (comments.previousElementSibling !== work) work.after(comments);
  } else if (comments.parentElement !== center) {
    center.appendChild(comments);
  }
}

function syncTaskCenter(root = document) {
  const center = root.getElementById("taskCenter");
  if (!center) return;
  const skuTask = root.getElementById("tmallSkuTaskCard");
  const batch = root.getElementById("batchTaskCard");
  const status = root.getElementById("downloadStatus");
  const comments = root.getElementById("commentSection");
  const active = Boolean(
    (skuTask && !skuTask.hidden)
    || (batch && !batch.hidden && batch.dataset.collapsed !== "true")
    || (status && !status.hidden)
    || (comments && comments.parentElement === center && !comments.hidden && comments.dataset.status !== "idle")
  );
  center.dataset.active = String(active);
}

promoteTaskCenter();
syncTaskCenter();
if (ui.taskCenter) {
  new MutationObserver(() => syncTaskCenter()).observe(ui.taskCenter, {
    attributes: true,
    attributeFilter: ["hidden", "data-status", "data-collapsed"],
    childList: true,
    subtree: true
  });
}

let currentTab = null;
let currentPage = null;
let currentTask = null;
let currentPlatform = "unsupported";
// Product review tasks never share the work-comment task or its lifecycle.
let douyinProductSurface = null;
let douyinProductReviewTask = null;
let douyinProductSurfaceTabId = null;
let douyinProductSurfaceTimer = null;
let douyinProductSurfaceSequence = 0;
let douyinProductWatchGeneration = 0;
let douyinProductTaskRevision = 0;
let douyinProductReviewMutation = false;
let douyinProductReviewIntentClaiming = false;
let douyinProductReviewQueuedIntent = null;
const retiredDouyinProductReviewTaskIds = new Set();
let douyinCommentMutation = null;
const retiredDouyinCommentTaskIds = new Set();
let tmallProduct = null;
let tmallSkuProgress = null;
let tmallPackageRequestActive = false;
let tmallReviewReady = null;
let tmallQaReady = null;
let tmallReviewGuided = false;
let tmallQaGuided = false;
let commerceSurfaceTimer = null;
let xhsPageData = null;
const xhsSelectedIds = new Set();
const xhsSelectionReasons = new Map();
let xhsProjectNameDraft = "";
let weiboPageData = null;
let weiboCommentsData = null;
let weiboCommentRun = null;
const weiboSelectedIds = new Set();
let weiboPageIconSource = "";
let weiboPageIconLoadingSource = "";
let weiboPageIconObjectUrl = "";
let weiboPageIconGeneration = 0;
let weiboPageIconContextKey = "";
const weiboRecordCoverObjectUrls = new Map();
const weiboRecordCoverRequests = new Map();
const weiboRecordCoverFailures = new Map();
let weiboRecordCoverGeneration = 0;
const XHS_BUSINESS_PROJECT_KEY = "brandbai_xhs_business_project_v1";
let xhsBusinessProject = null;
let works = [];
const selectedIds = new Set();
let workListRenderSignature = "";
let worksRefreshTimer = null;
const busyButtons = new Set();
let lastDownloadId = null;
let activeBatchJobId = null;
let currentBatchJob = null;
let contactStatusTimer = null;
let statusDismissTimer = null;
let activePageDetectionTimer = null;
let pageDetectionSequence = 0;
let pageDetectionQueue = Promise.resolve();
let pageSwitchPending = false;
let lastPageSelectionSnapshot = null;

const COMPLETENESS_LABELS = {
  collecting: "下载中",
  complete_source_visible: "当前页面已加载到底",
  partial_browser_visibility: "当前结果尚未完整",
  partial_user_stopped: "当前结果尚未完整",
  partial_user_paused: "当前结果尚未完整",
  partial_storage_limit: "本地任务空间已达安全上限",
  partial_interrupted: "当前结果尚未完整",
  complete_visible_panel_exhausted: "当前可见评价已加载到底",
  partial_platform_folded: "平台仍有折叠评价",
  partial_limit_sample: "本次为限量样本",
  partial_selector_drift: "当前未找到评价面板",
  partial_preview_only: "仅保存了页面预览评价",
  partial_user_action_required: "请先打开全部评价",
  failed_visible_surface: "当前页面未生成可导出评论"
};

const STATUS_LABELS = {
  running: "正在下载",
  paused: "已暂停",
  interrupted: "暂时中断",
  finished: "已完成",
  stopped: "已暂停",
  failed: "未完成"
};

function setBadge(text, kind) {
  ui.pageBadge.textContent = text;
  ui.pageBadge.className = `badge ${kind}`;
}

function platformDisplayName(platform = currentPlatform) {
  return { douyin: "抖音", tiktok: "TikTok", xiaohongshu: "小红书", weibo: "微博", commerce: "天猫/淘宝" }[platform] || "当前";
}

function errorText(error, platform = currentPlatform) {
  const raw = error?.message || String(error || "未知错误");
  if (/网页或接口内容|content-type|类型未知/i.test(raw)) return "当前素材地址暂时不可用，已跳过并记录。";
  if (/failed to fetch|fetch failed|networkerror|网络请求失败/i.test(raw)) return `当前网络请求未成功，请检查网络并保持${platformDisplayName(platform)}页面打开后重试。`;
  if (/timeout|timed out|stalled|长时间没有新数据/i.test(raw)) return "下载长时间没有进展，任务已安全停止，请重试。";
  if (/offscreen|断点已失效|打包进程/i.test(raw)) return "上次批量下载已结束，请重新创建 ZIP。";
  if (/receiving end does not exist|could not establish connection|extension context invalidated/i.test(raw)) return `${platformDisplayName(platform)}页面与插件的连接已失效，请刷新当前页面后重新识别。`;
  return raw;
}

function publicPageUrl(value) {
  try {
    const url = new URL(value);
    if (!/^https?:$/.test(url.protocol) || !(/(^|\.)(douyin\.com|tiktok\.com|xiaohongshu\.com|weibo\.com|weibo\.cn|tmall\.com|taobao\.com)$/i.test(url.hostname) || TmallModel.isSupportedItemUrl(url.href))) return "";
    url.username = "";
    url.password = "";
    url.hash = "";
    for (const key of Array.from(url.searchParams.keys())) if (!["q", "keyword", "id", "modal_id", "type", "product_id", "promotion_id"].includes(key)) url.searchParams.delete(key);
    url.searchParams.sort();
    return url.href;
  } catch (_error) { return ""; }
}

function contextIdentityKey(context = {}) {
  const subject = String(context.contextId || "").trim();
  return [context.platform || "", context.contextScope || "", subject || publicPageUrl(context.contextUrl)].join("|");
}

function pageSearchKeyword(value) {
  try { return new URL(value).searchParams.get("q") || new URL(value).searchParams.get("keyword") || ""; }
  catch (_error) { return ""; }
}

function retainedSelection(snapshot, context, records, idField, defaults = [], tabId = null) {
  const sameContext = snapshot && Number(snapshot.tabId) === Number(tabId)
    && contextIdentityKey(snapshot.context) === contextIdentityKey(context);
  const previous = sameContext ? new Set(snapshot.ids || []) : new Set(defaults);
  return records.filter((row) => previous.has(row[idField])).map((row) => row[idField]);
}

function recognitionResult(state, count = 0, entity = "内容") {
  if (state?.identity?.status === "conflict") return { status: "failed", message: state.identity.reason || "页面内容已经变化，请重新识别。" };
  if (state?.download?.status === "ready") return { status: "success", message: count ? `已识别 ${count} 条${entity}，请核对当前选择后下载。` : `${entity}资料已重新识别。` };
  return { status: "partial", message: state?.download?.reason || (count ? `已读取 ${count} 条${entity}，部分资料仍待补充。` : `当前尚未读取到可用${entity}，请检查页面加载情况。`) };
}

function currentRecognitionResult() {
  const scope = pageScope();
  if (currentPlatform === "douyin" && isDouyinProductMode()) return {
    status: douyinProductSurface?.product?.title ? "success" : "partial",
    message: douyinProductSurface?.product?.title ? "已识别当前商品；商品资料和商品评价可分别保存。" : "商品面板已打开，正在确认商品信息。"
  };
  if (isCommercePage()) return recognitionResult(tmallProduct ? RecognitionState.tmallProduct(tmallProduct) : null, 0, "商品");
  if (isXhsPage() || isWeiboPage()) {
    const isXhs = isXhsPage();
    const data = isXhs ? xhsPageData : weiboPageData;
    const item = isXhs ? data?.note : data?.post;
    const entity = isXhs ? "笔记" : "微博";
    const detail = scope === (isXhs ? "note" : "post");
    const state = detail
      ? item ? RecognitionState.socialContent(currentPlatform, item, { currentSourceId: isXhs ? currentPage?.noteId : currentPage?.postId }) : null
      : RecognitionState.socialCollection(currentPlatform, data?.records || []);
    return recognitionResult(state, detail ? 0 : data?.records?.length || 0, entity);
  }
  const work = currentWork();
  if (currentPage?.awemeId) return recognitionResult(work ? currentPlatform === "tiktok"
    ? RecognitionState.tiktokWork(work, { currentSourceId: currentPage.awemeId })
    : RecognitionState.douyinWork(work, { requireNetwork: true }) : null, 0, "作品");
  return recognitionResult(works.length ? { download: { status: "ready" } } : null, works.length, "作品");
}

function reportRecognitionFailure(error) {
  if (error?.name === "SupersededRecognition") return { status: "superseded", message: "" };
  const message = errorText(error);
  if (currentPlatform === "douyin" && typeof douyinProductSurface !== "undefined" && douyinProductSurface?.mode === "product") {
    douyinProductSurface = { ...douyinProductSurface, ready: false, unavailable: true, reason: message };
  }
  currentPage = null;
  renderPage();
  renderTask(null);
  renderBatchJob(null);
  setBadge("识别未完成", "warn");
  ui.pageTitle.textContent = currentTab?.title || `${platformDisplayName()}页面`;
  ui.pageHint.textContent = message;
  return { status: "failed", message };
}

function assertRecognitionCurrent(options = {}) {
  if (typeof options.isCurrent === "function" && !options.isCurrent()) {
    const error = new Error("页面识别已被更新的页面替代");
    error.name = "SupersededRecognition";
    throw error;
  }
}

function renderPageIdentity() {
  if (!ui.pageIdentityDetails) return;
  const context = currentPlatform === "douyin" && isDouyinProductMode() ? douyinProductIdentity() : currentContextDescriptor();
  const source = publicPageUrl(context.contextUrl);
  const key = contextIdentityKey(context);
  if (ui.pageIdentityDetails.dataset.context !== key) ui.pageIdentityDetails.open = false;
  ui.pageIdentityDetails.dataset.context = key;
  ui.pageIdentityDetails.hidden = !currentPage;
  ui.pageTitle.title = ui.pageTitle.textContent || "";
  if (ui.pageIdentityFullTitle) ui.pageIdentityFullTitle.textContent = ui.pageTitle.textContent || "";
  if (ui.pageIdentitySource) {
    ui.pageIdentitySource.textContent = context.sourceLabel || (context.contextId ? `查看来源 · 编号/关键词：${context.contextId}` : "查看当前来源页面");
    ui.pageIdentitySource.hidden = !source;
    if (source) ui.pageIdentitySource.href = source;
    else ui.pageIdentitySource.removeAttribute("href");
  }
}

function bundleLabel(state, entity) {
  return state?.download?.status === "ready" ? `下载${entity}资料包`
    : state?.download?.status === "partial" ? "下载当前可用资料" : `等待识别${entity}`;
}

function explainUnavailable(button, reason, descriptionId = "") {
  if (!button) return;
  const text = button.disabled ? String(reason || (descriptionId ? "" : "当前页面暂未提供此内容")) : "";
  const reasonId = `${button.id}-reason`;
  let note = document.getElementById(reasonId);
  if (text && !note) {
    const wrapper = document.createElement("div");
    wrapper.className = `action-with-reason${button.classList.contains("tool-button-wide") ? " tool-button-wide" : ""}${button.classList.contains("bundle-button") ? " action-with-reason--bundle" : ""}`;
    button.before(wrapper);
    wrapper.appendChild(button);
    note = document.createElement("p");
    note.id = reasonId;
    note.className = "unavailable-reason";
    wrapper.appendChild(note);
  }
  if (note) {
    note.textContent = text;
    note.hidden = !text;
    note.parentElement.hidden = button.hidden;
  }
  if (text) {
    button.dataset.unavailableReason = text;
    button.title = text;
    button.setAttribute("aria-describedby", reasonId);
  } else {
    delete button.dataset.unavailableReason;
    button.removeAttribute("title");
    if (button.disabled && descriptionId) button.setAttribute("aria-describedby", descriptionId);
    else button.removeAttribute("aria-describedby");
  }
}

function batchRecoveryPresentation(job = {}) {
  const recoverable = ["failed", "interrupted"].includes(job.status) && job.resumable === true;
  return { recoverable, hint: recoverable ? "进度仍可恢复，可继续下载或导出已保存成果。"
    : ["failed", "interrupted"].includes(job.status) ? "本次临时资料包已不可续传。请核对当前页面，再点击下方资料包按钮重新创建；已下载到本机的文件不受影响。" : "" };
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"
  })[char]);
}

async function copyText(text, targetDocument = document) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
  } catch {
    // Fall back to a local, selection-based copy for environments where the
    // browser does not expose the Clipboard API to the extension surface.
  }
  const textarea = targetDocument.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0";
  targetDocument.body.appendChild(textarea);
  textarea.select();
  const copied = targetDocument.execCommand("copy");
  textarea.remove();
  if (!copied) throw new Error("复制失败，请手动选择并复制");
}

function showContactStatus(message) {
  if (!ui.contactStatus) return;
  clearTimeout(contactStatusTimer);
  ui.contactStatus.textContent = message;
  ui.contactStatus.hidden = false;
  contactStatusTimer = setTimeout(() => {
    ui.contactStatus.hidden = true;
    ui.contactStatus.textContent = "";
  }, 2200);
}

function showStatus(text, kind = "info", options = {}) {
  if (kind === true) kind = "error";
  clearTimeout(statusDismissTimer);
  const percent = Number(options.percent);
  const determinate = Number.isFinite(percent);
  ui.downloadStatus.hidden = !text;
  ui.downloadStatusText.textContent = text || "";
  ui.downloadStatusText.title = options.fullFilename || "";
  ui.downloadStatus.className = `status-message${kind && kind !== "info" ? ` ${kind}` : ""}${determinate ? " determinate" : ""}`;
  if (determinate) {
    const safePercent = Math.max(0, Math.min(100, Math.round(percent)));
    ui.downloadStatus.style.setProperty("--status-progress", `${safePercent}%`);
    ui.downloadStatus.setAttribute("aria-valuemin", "0");
    ui.downloadStatus.setAttribute("aria-valuemax", "100");
    ui.downloadStatus.setAttribute("aria-valuenow", String(safePercent));
  } else {
    ui.downloadStatus.style.removeProperty("--status-progress");
    ui.downloadStatus.removeAttribute("aria-valuemin");
    ui.downloadStatus.removeAttribute("aria-valuemax");
    ui.downloadStatus.removeAttribute("aria-valuenow");
  }
  ui.showDownloads.hidden = !text || !options.showDownloads;
  if (ui.statusDismiss) ui.statusDismiss.hidden = !text || options.dismissible === false;
  if (text && kind === "success" && options.persist !== true) {
    statusDismissTimer = setTimeout(() => showStatus(""), Number(options.dismissAfter || 4200));
  }
}

const TMALL_SKU_TERMINAL_PHASES = new Set(["complete", "partial", "error", "cancelled"]);

function tmallSkuTaskActive(progress = tmallSkuProgress) {
  return Boolean(progress) && !TMALL_SKU_TERMINAL_PHASES.has(String(progress.phase || ""));
}

function renderTmallSkuProgress() {
  const active = currentPlatform === "commerce" && tmallSkuTaskActive();
  if (ui.tmallSkuTaskCard) ui.tmallSkuTaskCard.hidden = !active;
  if (!ui.tmallAssetBadge || !active) {
    if (ui.tmallAllSkuMainImages && tmallProduct) {
      ui.tmallAllSkuMainImages.hidden = tmallVisibleSkuUpperBound(tmallProduct) <= 1;
    }
    syncTaskCenter();
    return false;
  }
  const progress = tmallSkuProgress;
  const phase = String(progress.phase || "collecting");
  const current = Math.max(0, Number(progress.current || 0));
  const total = Math.max(0, Number(progress.total || 0));
  const galleries = Math.max(0, Number(progress.uniqueGalleryCount || 0));
  const excluded = Math.max(0, Number(progress.excludedOptionCount || 0));
  const linkedProducts = Math.max(0, Number(progress.linkedProductOptionCount || 0));
  const percent = Math.max(0, Math.min(100, Number(progress.percent || 0)));
  const currentLabel = String(progress.currentLabel || "").trim();
  ui.tmallAssetBadge.textContent = total
    ? `读取 ${current}/${total}`
    : "正在读取规格";
  if (ui.tmallAllSkuHint) {
    ui.tmallAllSkuHint.textContent = currentLabel
      ? `正在读取：${currentLabel}${galleries ? ` · 已发现 ${galleries} 套主图` : ""}`
      : "正在依次整理规格清单与对应主图";
  }
  if (ui.tmallSkuTaskCard) ui.tmallSkuTaskCard.dataset.phase = phase;
  if (ui.tmallSkuTaskState) ui.tmallSkuTaskState.textContent = {
    preparing: "正在准备",
    collecting: "正在读取",
    resuming: "正在继续",
    pausing: "正在暂停",
    paused: "已暂停",
    restoring: "正在恢复",
    cancelling: "正在取消"
  }[phase] || "正在读取";
  if (ui.tmallSkuTaskTitle) ui.tmallSkuTaskTitle.textContent = "整理全部规格与对应主图";
  if (ui.tmallSkuTaskPercent) ui.tmallSkuTaskPercent.textContent = `${Math.round(percent)}%`;
  if (ui.tmallSkuTaskBar) ui.tmallSkuTaskBar.style.width = `${percent}%`;
  if (ui.tmallSkuTaskTrack) ui.tmallSkuTaskTrack.setAttribute("aria-valuenow", String(Math.round(percent)));
  if (ui.tmallSkuTaskHint) {
    const progressText = total ? `已完成 ${current}/${total}` : "正在确认规格数量";
    ui.tmallSkuTaskHint.textContent = phase === "paused"
      ? `${progressText}，进度已保留。你可以继续读取，或取消并恢复原规格。`
      : ["cancelling", "restoring"].includes(phase)
        ? "正在恢复开始任务前选择的规格，请稍候。"
        : phase === "pausing"
          ? "正在完成当前规格并安全暂停，请稍候。"
        : `${progressText}${currentLabel ? ` · 当前：${currentLabel}` : ""}${galleries ? ` · ${galleries} 组主图` : ""}${excluded ? ` · ${excluded} 个不可选规格未纳入` : ""}${linkedProducts ? ` · ${linkedProducts} 个关联商品入口未纳入` : ""}`;
  }
  if (ui.tmallSkuPause) {
    ui.tmallSkuPause.hidden = phase === "paused";
    ui.tmallSkuPause.disabled = !["preparing", "collecting", "resuming"].includes(phase);
  }
  if (ui.tmallSkuResume) {
    ui.tmallSkuResume.hidden = phase !== "paused";
    ui.tmallSkuResume.disabled = phase !== "paused";
  }
  if (ui.tmallSkuCancel) ui.tmallSkuCancel.disabled = ["cancelling", "restoring"].includes(phase);
  if (ui.tmallAllSkuMainImages) ui.tmallAllSkuMainImages.hidden = true;
  syncTaskCenter();
  return true;
}

function tmallVisibleSkuUpperBound(product = tmallProduct) {
  const groups = Array.isArray(product?.skuGroups) ? product.skuGroups : [];
  return TmallModel.availableSkuCombinationUpperBound(groups, 999);
}

function tmallUnavailableSkuOptionCount(product = tmallProduct) {
  return (Array.isArray(product?.skuGroups) ? product.skuGroups : []).reduce((total, group) => total + new Set(
    (Array.isArray(group?.options) ? group.options : [])
      .filter((option) => option?.disabled === true && String(option?.value || "").trim())
      .map((option) => String(option.value).trim())
  ).size, 0);
}

function tmallLinkedProductOptionCount(product = tmallProduct) {
  return (Array.isArray(product?.skuGroups) ? product.skuGroups : []).reduce((total, group) => total + new Set(
    (Array.isArray(group?.options) ? group.options : [])
      .filter((option) => option?.crossItem === true && String(option?.value || "").trim())
      .map((option) => String(option.value).trim())
  ).size, 0);
}

function currentTmallSkuLabel(product = tmallProduct) {
  const rows = Array.isArray(product?.selectedSkuSnapshot) ? product.selectedSkuSnapshot : [];
  const label = rows.map((row) => `${String(row?.name || "").trim()}：${String(row?.value || "").trim()}`)
    .filter((value) => !/[：:]$/.test(value)).join(" · ");
  return label || "当前页面所选规格";
}

function currentTmallTransactionSummary(product = tmallProduct) {
  const transaction = product?.transaction || {};
  const observed = Array.isArray(transaction.observedModules) ? transaction.observedModules.length : 0;
  if (!observed) return "交易区信息未可靠识别";
  const highlights = [
    transaction.statusTexts?.[0],
    transaction.fulfillmentTexts?.[0],
    transaction.serviceTexts?.[0]
  ].filter(Boolean).slice(0, 2);
  return `交易区已读取 ${observed} 类${highlights.length ? ` · ${highlights.join(" · ")}` : ""}`;
}

function tmallSharedGalleryCompletionNote(progress = tmallSkuProgress) {
  const phase = String(progress?.phase || "");
  const current = Math.max(0, Number(progress?.current || 0));
  const total = Math.max(0, Number(progress?.total || 0));
  const galleries = Math.max(0, Number(progress?.uniqueGalleryCount || 0));
  const failures = Math.max(0, Number(progress?.failureCount || 0));
  if (phase !== "complete" || total <= 1 || current < total || galleries !== 1 || failures) return "";
  return `${total} 个规格共用同一套主图，已保存 1 套，未遗漏`;
}

function renderTmallScopeSummary() {
  if (!tmallProduct) return;
  const mainCount = tmallProduct.media?.images?.filter((row) => row.kind === "main_image").length || 0;
  const detailCount = tmallProduct.media?.images?.filter((row) => row.kind === "detail_image").length || 0;
  const videoCount = tmallProduct.media?.videos?.length || 0;
  const skuUpperBound = tmallVisibleSkuUpperBound(tmallProduct);
  if (ui.tmallCurrentSku) ui.tmallCurrentSku.textContent = currentTmallSkuLabel(tmallProduct);
  if (ui.tmallTransactionSummary) ui.tmallTransactionSummary.textContent = currentTmallTransactionSummary(tmallProduct);
  if (ui.tmallMainCount) ui.tmallMainCount.textContent = String(mainCount);
  if (ui.tmallDetailCount) ui.tmallDetailCount.textContent = String(detailCount);
  if (ui.tmallVideoCount) ui.tmallVideoCount.textContent = String(videoCount);
  const unavailableCount = tmallUnavailableSkuOptionCount(tmallProduct);
  const linkedProductCount = tmallLinkedProductOptionCount(tmallProduct);
  if (ui.tmallSkuAvailability) ui.tmallSkuAvailability.textContent = skuUpperBound > 1
    ? `检测到约 ${skuUpperBound} 个本商品可售规格组合${unavailableCount ? `，另有 ${unavailableCount} 个不可选` : ""}${linkedProductCount ? `、${linkedProductCount} 个关联商品入口未纳入` : ""}`
    : "页面仅一个可售规格";
  const skuProgressActive = tmallSkuTaskActive();
  if (ui.tmallAllSkuMainImages) ui.tmallAllSkuMainImages.hidden = skuUpperBound <= 1 || skuProgressActive;
  if (ui.tmallAllSkuHint && !skuProgressActive) {
    const sharedGalleryNote = tmallSharedGalleryCompletionNote();
    ui.tmallAllSkuHint.textContent = sharedGalleryNote || (skuUpperBound > 1
      ? `逐个读取约 ${skuUpperBound} 个组合，生成规格清单及对应主图`
      : "当前页面只有一个可售规格");
  }
}

function clearPageSwitchPending() {
  pageSwitchPending = false;
  if (ui.pageCard) delete ui.pageCard.dataset.state;
  if (ui.pageTransition) ui.pageTransition.hidden = true;
}

function currentContextDescriptor() {
  const scope = pageScope();
  const pageUrl = String(currentPage?.contextUrl || currentPage?.url || currentTab?.url || "");
  let contextScope = scope;
  let contextId = "";
  if (currentPlatform === "commerce") {
    contextScope = "product";
    contextId = String(currentPage?.itemId || "");
  } else if (currentPlatform === "xiaohongshu") {
    contextId = scope === "note"
      ? String(xhsPageData?.note?.noteId || currentPage?.noteId || "")
      : scope === "profile"
        ? String(xhsPageData?.profile?.profileId || "")
        : String(currentPage?.keyword || xhsPageData?.search?.keyword || "");
  } else if (currentPlatform === "weibo") {
    contextId = scope === "post"
      ? String(weiboPageData?.post?.postId || currentPage?.postId || "")
      : scope === "search" ? String(currentPage?.keyword || weiboPageData?.search?.keyword || pageSearchKeyword(pageUrl))
        : String(weiboPageData?.profile?.uid || "");
  } else if (currentPlatform === "douyin" || currentPlatform === "tiktok") {
    if (currentPage?.awemeId) {
      contextScope = "work";
      contextId = String(currentPage.awemeId);
    } else if (scope === "creator") {
      const match = pageUrl.match(currentPlatform === "tiktok" ? /\/(@[^/?#]+)/i : /\/user\/([^/?#]+)/i);
      contextId = String(match?.[1] || "");
    } else if (scope === "search") {
      try { contextId = new URL(pageUrl).searchParams.get("q") || String(currentPage?.keyword || ""); }
      catch (_error) { contextId = String(currentPage?.keyword || ""); }
    }
  }
  return { platform: currentPlatform, contextScope, contextId, contextUrl: pageUrl };
}

function batchJobMatchesCurrentContext(job) {
  if (!job || !currentPage) return false;
  const descriptor = currentContextDescriptor();
  if (String(job.platform || "") !== descriptor.platform) return false;
  const activeStatuses = new Set(["starting", "collecting", "running", "pausing", "paused", "exporting", "saving"]);
  if (!job.contextScope) return activeStatuses.has(String(job.status || ""));
  if (String(job.contextScope) !== descriptor.contextScope) return false;
  return contextIdentityKey(job) === contextIdentityKey(descriptor);
}

function renderContextBatchJob(job) {
  renderBatchJob(batchJobMatchesCurrentContext(job) ? job : null);
}

function canRenderBatchMessage(message) {
  if (!currentTab || Number(message?.tabId) !== Number(currentTab.id)) return false;
  if (activeBatchJobId && activeBatchJobId !== message?.jobId) return false;
  return batchJobMatchesCurrentContext({ ...(currentBatchJob || {}), ...(message || {}) });
}

function applyPageMode(mode, scope = pageScope()) {
  document.body.dataset.pageMode = mode;
  document.body.dataset.pageScope = scope || "other";
  document.body.dataset.platform = currentPlatform || "unsupported";
}

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (!bytes) return "";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

function compactDownloadFilename(value, maxLength = 46) {
  const filename = String(value || "").trim();
  if (filename.length <= maxLength) return filename;
  const match = filename.match(/(\.[a-z0-9]{1,8})$/i);
  const extension = match?.[1] || "";
  const base = extension ? filename.slice(0, -extension.length) : filename;
  const tail = base.slice(-8);
  const headLength = Math.max(12, maxLength - extension.length - tail.length - 1);
  return `${base.slice(0, headLength)}…${tail}${extension}`;
}

function renderBatchJob(job) {
  const previousJobId = currentBatchJob?.jobId;
  const previousStatus = ui.batchTaskCard?.dataset.status;
  const previousCollapsed = ui.batchTaskCard?.dataset.collapsed;
  currentBatchJob = job || null;
  if (!ui.batchTaskCard) return;
  ui.batchTaskCard.hidden = !currentBatchJob;
  if (!currentBatchJob) {
    activeBatchJobId = null;
    return;
  }
  activeBatchJobId = currentBatchJob.jobId;
  const storedStatus = currentBatchJob.status || "running";
  const batchSubject = currentBatchJob.packageKind === "douyin_commerce" ? "商品资料包"
    : currentBatchJob.singlePackage ? "作品资料包"
    : currentBatchJob.platform === "commerce" ? "商品资料"
    : currentBatchJob.platform === "xiaohongshu" ? "小红书资料"
      : currentBatchJob.platform === "weibo" ? "微博资料" : "批量下载";
  const total = Number(currentBatchJob.total || 0);
  const completed = Math.min(total, Number(currentBatchJob.completed || 0));
  const unavailableCount = Number(currentBatchJob.unavailableCount || 0);
  const qualityExcludedCount = Number(currentBatchJob.qualityExcludedCount || 0);
  const failureCount = Number(currentBatchJob.failureCount || 0);
  const pendingCount = Number(currentBatchJob.pendingCount || 0);
  const optionalAbsentCount = Number(currentBatchJob.optionalAbsentCount || 0);
  const reusedDownloadCount = Math.max(0, Number(currentBatchJob.reusedDownloadCount || 0));
  const networkDownloadCount = Math.max(0, Number(
    currentBatchJob.networkDownloadCount ?? (Number(currentBatchJob.successCount || 0) - reusedDownloadCount)
  ));
  const outcome = BatchOutcome.classify({
    ...currentBatchJob,
    unavailableCount,
    qualityExcludedCount,
    failureCount,
    pendingCount,
    optionalAbsentCount
  });
  const outcomePresentation = BatchOutcome.presentation(outcome, {
    subject: batchSubject,
    successCount: currentBatchJob.successCount,
    optionalAbsenceText: currentBatchJob.platform === "commerce" && optionalAbsentCount
      ? "当前商品页未展示主图视频，属于可选内容正常缺席，不计为资料缺口。"
      : ""
  });
  const terminalStatuses = ["finished", "completed_with_gaps", "partial_exported"];
  const status = terminalStatuses.includes(storedStatus) ? outcome.status : storedStatus;
  currentBatchJob.status = status;
  const expectedCount = Number(currentBatchJob.expectedCount || (total + unavailableCount));
  const processedCount = Number(currentBatchJob.processedCount || (completed + unavailableCount));
  const currentBytes = Number(currentBatchJob.currentBytes || 0);
  const currentTotalBytes = Number(currentBatchJob.currentTotalBytes || 0);
  const currentFraction = currentTotalBytes > 0 ? Math.min(0.99, currentBytes / currentTotalBytes) : 0;
  const rawPercent = total ? ((completed + (status === "running" ? currentFraction : 0)) / total) * 100 : 0;
  const processedPercent = expectedCount ? Math.round((processedCount / expectedCount) * 100) : Math.round(rawPercent);
  const taskPercent = ["saving", "finished", "completed_with_gaps"].includes(status) && pendingCount === 0
    ? 100
    : status === "partial_exported"
      ? Math.max(0, Math.min(100, processedPercent))
      : Math.max(0, Math.min(100, Math.round(rawPercent)));
  const commerceTask = currentBatchJob.platform === "commerce";
  const percent = commerceTask
    ? (["finished", "completed_with_gaps"].includes(status) ? 100
      : status === "saving" ? 99
        : status === "exporting" ? 96
          : ["running", "paused", "pausing"].includes(status) ? Math.min(95, 55 + Math.round(taskPercent * 0.4))
            : Math.min(54, taskPercent))
    : taskPercent;
  const labels = {
    starting: ["正在启动", `正在准备${batchSubject} ZIP`],
    collecting: ["正在整理", `正在整理${batchSubject}${currentBatchJob.workCount ? ` · 本轮 ${currentBatchJob.workCount} 条` : ""}`],
    running: ["正在下载", commerceTask ? "步骤 3/4 · 正在下载商品素材" : `正在创建${batchSubject} ZIP`],
    pausing: ["正在暂停", "正在保存当前下载进度"],
    paused: ["已暂停", `${batchSubject}已暂停`],
    exporting: ["正在整理", commerceTask ? "步骤 4/4 · 正在整理商品资料包" : "正在生成当前成果 ZIP"],
    saving: ["正在保存", commerceTask ? "步骤 4/4 · 正在保存商品资料包" : currentBatchJob.partial ? "正在保存当前成果" : "正在保存完整 ZIP"],
    finished: [outcomePresentation.stateLabel, outcomePresentation.title],
    completed_with_gaps: [outcomePresentation.stateLabel, outcomePresentation.title],
    partial_exported: [outcomePresentation.stateLabel, outcomePresentation.title],
    interrupted: ["已中断", `${batchSubject}暂时中断`],
    failed: ["下载失败", `${batchSubject}未完成`]
  };
  const [stateLabel, title] = labels[status] || ["处理中", "正在处理批量任务"];
  ui.batchTaskCard.dataset.status = status;
  const terminal = ["finished", "completed_with_gaps", "partial_exported", "failed", "interrupted"].includes(status);
  const needsAttention = ["failed", "interrupted", "completed_with_gaps", "partial_exported"].includes(status);
  const preserveExpansion = previousJobId === currentBatchJob.jobId && previousStatus === status && previousCollapsed !== undefined;
  ui.batchTaskCard.dataset.collapsed = preserveExpansion ? previousCollapsed : String(!needsAttention);
  ui.batchTaskState.textContent = stateLabel;
  ui.batchTaskTitle.textContent = title;
  ui.batchTaskPercent.textContent = `${percent}%`;
  ui.batchProgressBar.style.width = `${percent}%`;
  ui.batchProgressTrack.setAttribute("aria-valuenow", String(percent));
  ui.batchTaskCard.setAttribute("aria-busy", String(["starting", "collecting", "running", "pausing", "exporting", "saving"].includes(status)));
  ui.batchProcessedLabel.textContent = commerceTask ? "素材进度" : "已处理／预计";
  ui.batchSuccessLabel.textContent = "已收录";
  ui.batchUnavailableLabel.textContent = outcomePresentation.metricLabel;
  ui.batchFailureLabel.textContent = "失败";
  ui.batchPause.textContent = "暂停下载";
  ui.batchResume.textContent = "继续下载";
  ui.batchExportCurrent.textContent = "导出当前成果";
  ui.batchClear.textContent = "清空任务";
  ui.batchProcessedCount.textContent = `${Math.min(expectedCount, processedCount)}/${expectedCount}`;
  ui.batchSuccessCount.textContent = String(currentBatchJob.successCount || 0);
  ui.batchUnavailableCount.textContent = String(outcomePresentation.metricCount);
  ui.batchFailureCount.textContent = String(failureCount);
  const transfer = currentBytes
    ? ` · ${formatBytes(currentBytes)}${currentTotalBytes ? ` / ${formatBytes(currentTotalBytes)}` : ""}`
    : "";
  const reuseSummary = commerceTask && reusedDownloadCount
    ? `实际获取 ${networkDownloadCount} 个素材，跨规格复用 ${reusedDownloadCount} 张主图`
    : "";
  const reuseProgress = reuseSummary ? ` · ${reuseSummary}` : "";
  ui.batchTaskHint.textContent = currentBatchJob.error
    ? errorText(currentBatchJob.error)
    : (status === "paused"
      ? `已保留 ${currentBatchJob.successCount || 0} 个文件，可继续下载、导出当前成果或清空本次任务。${reuseSummary ? ` ${reuseSummary}。` : ""}`
      : status === "partial_exported"
        ? `已导出阶段成果，尚有 ${currentBatchJob.pendingCount || 0} 个文件未处理。`
        : ["finished", "completed_with_gaps"].includes(status)
          ? `${outcomePresentation.hint}${reuseProgress}`
        : currentBatchJob.currentName
          ? `当前：${currentBatchJob.currentName}${transfer}${reuseProgress}`
          : "正在准备任务……");
  const running = status === "running";
  const collecting = status === "collecting";
  const recovery = batchRecoveryPresentation(currentBatchJob);
  if (recovery.hint) ui.batchTaskHint.textContent = [ui.batchTaskHint.textContent, recovery.hint].filter(Boolean).join(" ");
  const paused = status === "paused";
  const canRecover = paused || recovery.recoverable;
  ui.batchPause.hidden = !(running || collecting);
  ui.batchResume.hidden = !canRecover;
  ui.batchExportCurrent.hidden = !canRecover;
  ui.batchExportCurrent.disabled = !canRecover || !(Number(currentBatchJob.successCount || 0) > 0);
  ui.batchClear.hidden = !paused;
  const dismissible = ["finished", "completed_with_gaps", "partial_exported", "failed", "interrupted"].includes(status);
  if (ui.batchDismiss) ui.batchDismiss.hidden = !dismissible;
  if (ui.batchTaskToggle) {
    const collapsed = ui.batchTaskCard.dataset.collapsed === "true";
    ui.batchTaskToggle.hidden = false;
    ui.batchTaskToggle.textContent = collapsed ? "查看详情" : "收起详情";
    ui.batchTaskToggle.setAttribute("aria-expanded", String(!collapsed));
  }
  updateButtons();
}

function selectedDownloadOptions() {
  return {
    video: ui.optionPrimary.checked,
    images: ui.optionPrimary.checked,
    cover: ui.optionCover.checked,
    audio: ui.optionAudio.checked,
    caption: ui.optionCaption.checked,
    targetShortEdge: ui.batchQualityHd.checked ? 1080 : 720
  };
}

function renderBatchPlan() {
  if (!ui.batchPlanSummary) return;
  const options = selectedDownloadOptions();
  const selectedWorks = works.filter((work) => selectedIds.has(work.awemeId));
  let fileCount = 0;
  let unavailable = 0;
  for (const work of selectedWorks) {
    if (ui.optionPrimary.checked) {
      const primaryCount = work.type === "图文" ? work.imageCandidates?.length || 0 : work.videoVariants?.length ? 1 : 0;
      fileCount += primaryCount;
      if (!primaryCount) unavailable += 1;
    }
    if (options.cover) work.coverCandidates?.length ? fileCount += 1 : unavailable += 1;
    if (options.audio && work.type !== "图文") work.videoVariants?.length ? fileCount += 1 : unavailable += 1;
    if (options.caption) fileCount += 1;
  }
  const kindCount = [ui.optionPrimary.checked, options.cover, options.audio, options.caption].filter(Boolean).length;
  const hasSelectedVideo = options.video && selectedWorks.some((work) => work.type !== "图文");
  const qualityText = hasSelectedVideo ? ` · ${options.targetShortEdge === 1080 ? "高清 1080p" : "标准 720p"} 优先` : "";
  ui.batchDownload.textContent = selectedWorks.length ? `创建ZIP · ${selectedWorks.length} 条` : "创建ZIP";
  ui.batchExport.textContent = selectedWorks.length ? `导出作品数据 · ${selectedWorks.length} 条` : "导出作品数据";
  ui.batchPlanSummary.className = `plan-summary${kindCount ? "" : " warning"}`;
  ui.batchPlanSummary.textContent = !selectedWorks.length
    ? "请选择需要下载的作品。"
    : !kindCount
      ? "请至少选择一种素材类型。"
      : `将整理 ${selectedWorks.length} 条作品 · ZIP 内预计 ${fileCount} 个文件${qualityText}${unavailable ? ` · ${unavailable} 项暂未找到` : ""}`;
}

async function activeTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs[0] || null;
}

async function sendToTab(message) {
  if (!currentTab || !Number.isInteger(currentTab.id)) throw new Error("没有找到当前标签页");
  const requiresDouyinCollectorHandshake = currentPlatform === "douyin"
    && ["PING_PAGE", "COLLECT_DOUYIN_COMMERCE_PRODUCTS"].includes(String(message?.type || ""));
  const requiresWeiboCollectorHandshake = currentPlatform === "weibo"
    && String(message?.type || "") === "PING_WEIBO";
  const requiresCollectorHandshake = requiresDouyinCollectorHandshake || requiresWeiboCollectorHandshake;
  const expectedCollectorBuild = chrome.runtime.getManifest().version;
  const payload = requiresCollectorHandshake
    ? { ...message, expectedCollectorBuild }
    : message;
  const response = await chrome.tabs.sendMessage(currentTab.id, payload);
  if (requiresCollectorHandshake
      && String(response?.collectorBuild || "") !== expectedCollectorBuild) {
    const platformName = requiresWeiboCollectorHandshake ? "微博" : "抖音";
    throw new Error(`插件已更新到 v${expectedCollectorBuild}，当前${platformName}页面仍是旧采集脚本；请刷新当前页面后重试`);
  }
  return response;
}

function weiboAvatarDebugMedia(value) {
  const safe = WeiboModel.safeMediaUrl(value);
  if (!safe) return { hasUrl: false, host: "", path: "" };
  try {
    const parsed = new URL(safe);
    return { hasUrl: true, host: parsed.hostname, path: parsed.pathname };
  } catch (_error) {
    return { hasUrl: true, host: "invalid", path: "" };
  }
}

function reportWeiboAvatarDebug(stage, detail = {}) {
  sendToTab({
    type: "REPORT_WEIBO_AVATAR_DEBUG",
    stage: String(stage || "").slice(0, 64),
    detail: {
      hasUrl: detail.hasUrl === true,
      host: String(detail.host || "").slice(0, 120),
      path: String(detail.path || "").slice(0, 240),
      ok: detail.ok === true,
      contentType: String(detail.contentType || "").slice(0, 80),
      base64Chars: Math.max(0, Number(detail.base64Chars || 0)),
      bytes: Math.max(0, Number(detail.bytes || 0)),
      reason: String(detail.reason || "").slice(0, 160)
    }
  }).catch(() => {});
}

async function sendToTabWithTimeout(message, timeoutMs = 20_000) {
  let timeoutId = 0;
  try {
    return await Promise.race([
      sendToTab(message),
      new Promise((_, reject) => {
        timeoutId = setTimeout(() => reject(new Error("页面加载更多已超时，请保持页面打开后重试")), Math.max(500, timeoutMs));
      })
    ]);
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
  }
}

function clearWeiboPageIconPreview() {
  weiboPageIconGeneration += 1;
  weiboPageIconSource = "";
  weiboPageIconLoadingSource = "";
  if (weiboPageIconObjectUrl?.startsWith("blob:")) URL.revokeObjectURL(weiboPageIconObjectUrl);
  weiboPageIconObjectUrl = "";
  if (ui.pageIcon) {
    ui.pageIcon.onerror = null;
    ui.pageIcon.onload = null;
  }
}

function clearWeiboRecordCoverPreviews() {
  weiboRecordCoverGeneration += 1;
  weiboRecordCoverRequests.clear();
  weiboRecordCoverObjectUrls.clear();
  weiboRecordCoverFailures.clear();
}

function updateWeiboPreviewBadge() {
  if (!ui.weiboAssetBadge || pageScope() === "post") return;
  const records = weiboPageData?.records || [];
  const sources = Array.from(new Set(records
    .map((row) => WeiboModel.safeMediaUrl(row.coverUrl))
    .filter(Boolean)));
  if (!sources.length) {
    ui.weiboAssetBadge.textContent = records.length ? `${records.length}条微博已识别` : "正在识别";
    ui.weiboAssetBadge.title = "当前列表没有可用缩略图";
    return;
  }
  const ready = sources.filter((source) => weiboRecordCoverObjectUrls.has(source)).length;
  const failed = sources.filter((source) => weiboRecordCoverFailures.has(source)).length;
  const pending = Math.max(0, sources.length - ready - failed);
  ui.weiboAssetBadge.textContent = records.length ? `${records.length}条微博已识别` : "正在识别";
  ui.weiboAssetBadge.title = failed
    ? `缩略图 ${ready}/${sources.length}，${failed} 张暂不可用`
    : pending ? `正在读取缩略图 ${ready}/${sources.length}` : `缩略图已就绪 ${ready}/${sources.length}`;
}

async function weiboRecordCoverPreview(source) {
  const safe = WeiboModel.safeMediaUrl(source);
  if (!safe) return "";
  if (weiboRecordCoverObjectUrls.has(safe)) return weiboRecordCoverObjectUrls.get(safe);
  if (weiboRecordCoverRequests.has(safe)) return weiboRecordCoverRequests.get(safe);
  const generation = weiboRecordCoverGeneration;
  const request = (async () => {
    try {
      const failures = [];
      const candidates = Array.from(new Set([
        safe,
        ...WeiboModel.mediaDownloadCandidates(safe, "image")
      ])).filter(Boolean);
      let response = null;
      for (const candidate of candidates) {
        // Prefer the active Weibo page. Its request carries the public timeline
        // referrer and can reuse the image cache that already rendered the card.
        response = await sendToTab({ type: "FETCH_WEIBO_PAGE_ASSET", url: candidate, kind: "image", operation: "preview" }).catch((error) => {
          failures.push(`页面读取：${error?.message || String(error || "失败")}`);
          return null;
        });
        if (response?.ok) break;
        if (response?.error) failures.push(`页面读取：${String(response.error)}`);
        response = await chrome.runtime.sendMessage({ type: "FETCH_WEIBO_PREVIEW", url: candidate }).catch((error) => {
          failures.push(`后台读取：${error?.message || String(error || "失败")}`);
          return null;
        });
        if (response?.ok) break;
        if (response?.error) failures.push(`后台读取：${String(response.error)}`);
      }
      if (generation !== weiboRecordCoverGeneration) return "";
      const contentType = String(response?.contentType || "").toLowerCase();
      if (!response?.ok || !contentType.startsWith("image/") || !response.base64) {
        throw new Error(failures.filter(Boolean).join("；") || "未收到可显示的微博图片数据");
      }
      const base64 = String(response.base64 || "");
      if (!base64 || base64.length > Math.ceil(1024 * 1024 * 4 / 3) + 8) {
        throw new Error("微博缩略图压缩结果为空或超过 1MB 安全上限");
      }
      const dataUrl = `data:${contentType};base64,${base64}`;
      if (generation !== weiboRecordCoverGeneration) return "";
      weiboRecordCoverFailures.delete(safe);
      weiboRecordCoverObjectUrls.set(safe, dataUrl);
      return dataUrl;
    } catch (error) {
      if (generation === weiboRecordCoverGeneration) {
        weiboRecordCoverFailures.set(safe, error?.message || String(error || "微博缩略图读取失败"));
      }
      return "";
    } finally {
      weiboRecordCoverRequests.delete(safe);
    }
  })();
  weiboRecordCoverRequests.set(safe, request);
  return request;
}

async function hydrateWeiboRecordCover(image) {
  const source = image?.dataset?.weiboCoverSrc || "";
  if (!source) return;
  const objectUrl = await weiboRecordCoverPreview(source);
  if (!image.isConnected || image.dataset.weiboCoverSrc !== source) return;
  if (!objectUrl) {
    const safe = WeiboModel.safeMediaUrl(source);
    const reason = safe ? weiboRecordCoverFailures.get(safe) : "微博缩略图地址无效";
    image.title = reason ? `微博缩略图暂不可用：${reason}` : "微博缩略图暂不可用";
    updateWeiboPreviewBadge();
    return;
  }
  image.title = "微博内容缩略图";
  image.src = objectUrl;
  updateWeiboPreviewBadge();
}

async function weiboProfileAvatarPreview(source) {
  const safe = WeiboModel.safeMediaUrl(source);
  if (!safe) return "";
  if (weiboRecordCoverObjectUrls.has(safe)) return weiboRecordCoverObjectUrls.get(safe);
  const candidates = Array.from(new Set([
    safe,
    ...WeiboModel.mediaDownloadCandidates(safe, "image")
  ])).filter(Boolean);
  const failures = [];
  for (const candidate of candidates) {
    const response = await sendToTab({
      type: "FETCH_WEIBO_PAGE_ASSET",
      url: candidate,
      kind: "image",
      operation: "full"
    }).catch((error) => {
      failures.push(`头像原图：${error?.message || String(error || "失败")}`);
      return null;
    });
    const contentType = String(response?.contentType || "").toLowerCase();
    const base64 = String(response?.base64 || "");
    if (response?.ok && contentType.startsWith("image/") && base64
      && base64.length <= Math.ceil(4 * 1024 * 1024 * 4 / 3) + 8
      && /^[A-Za-z0-9+/]+={0,2}$/.test(base64)) {
      const dataUrl = `data:${contentType};base64,${base64}`;
      weiboRecordCoverFailures.delete(safe);
      weiboRecordCoverObjectUrls.set(safe, dataUrl);
      return dataUrl;
    }
    if (response?.error) failures.push(`头像原图：${String(response.error)}`);
  }
  const fallback = await weiboRecordCoverPreview(safe);
  if (fallback) return fallback;
  const previewFailure = weiboRecordCoverFailures.get(safe);
  if (failures.length || previewFailure) {
    weiboRecordCoverFailures.set(safe, [...failures, previewFailure].filter(Boolean).join("；"));
  }
  return "";
}

async function refreshWeiboPageIcon(value) {
  if (!ui.pageIcon) return;
  const logoUrl = chrome.runtime.getURL("assets/brandbai-logo.png");
  const candidates = Array.from(new Set((Array.isArray(value) ? value : [value])
    .map((row) => WeiboModel.safeMediaUrl(row)).filter(Boolean)));
  const signature = candidates.join("|");
  if (!candidates.length) {
    clearWeiboPageIconPreview();
    ui.pageIcon.src = logoUrl;
    return;
  }
  if (signature === weiboPageIconSource && (weiboPageIconObjectUrl || weiboPageIconLoadingSource === signature)) return;
  clearWeiboPageIconPreview();
  const generation = weiboPageIconGeneration;
  weiboPageIconSource = signature;
  weiboPageIconLoadingSource = signature;
  ui.pageIcon.src = logoUrl;
  try {
    let dataUrl = "";
    for (const candidate of candidates) {
      dataUrl = await weiboProfileAvatarPreview(candidate);
      if (generation !== weiboPageIconGeneration || weiboPageIconSource !== signature) return;
      if (dataUrl) break;
    }
    if (!dataUrl) return;
    if (generation !== weiboPageIconGeneration || weiboPageIconSource !== signature) return;
    weiboPageIconObjectUrl = dataUrl;
    ui.pageIcon.onerror = () => {
      if (weiboPageIconObjectUrl === dataUrl) {
        weiboPageIconObjectUrl = "";
      }
      ui.pageIcon.onerror = null;
      ui.pageIcon.src = logoUrl;
    };
    ui.pageIcon.src = dataUrl;
    if (isWeiboPage() && pageScope() !== "post") renderWeiboPage();
  } catch (_error) {
    // The preview is optional; the verified page-side ZIP transfer remains
    // available even when a cover is too large or temporarily unavailable.
  } finally {
    if (generation === weiboPageIconGeneration) weiboPageIconLoadingSource = "";
  }
}

// Weibo profile identity cards intentionally keep the v0.11.44 path that was
// verified on real profile pages. Content-cover previews use the newer retry
// and compression pipeline above, while the profile avatar remains a single
// header-selected URL fetched as the original image.
async function refreshWeiboProfilePageIcon(value) {
  if (!ui.pageIcon) return;
  const logoUrl = chrome.runtime.getURL("assets/brandbai-logo.png");
  const safe = WeiboModel.safeMediaUrl(value);
  if (!safe) {
    reportWeiboAvatarDebug("sidepanel-no-safe-url", { reason: "profile.avatarUrl 为空或不在允许媒体域名" });
    clearWeiboPageIconPreview();
    ui.pageIcon.src = logoUrl;
    return;
  }
  const previewAlreadyAssigned = Boolean(weiboPageIconObjectUrl) && ui.pageIcon.src === weiboPageIconObjectUrl;
  if (safe === weiboPageIconSource && previewAlreadyAssigned) {
    reportWeiboAvatarDebug("sidepanel-cache-hit", { ok: true, reason: "头像预览仍绑定在侧栏图片元素" });
    return;
  }
  if (safe === weiboPageIconSource && weiboPageIconLoadingSource === safe) {
    reportWeiboAvatarDebug("sidepanel-loading", { ok: true, reason: "头像预览仍在读取" });
    return;
  }
  // The previous implementation only checked whether an object URL existed.
  // If another render had already replaced the image with the BrandBAI logo,
  // that stale object URL prevented every later retry. Re-fetch whenever the
  // preview is no longer the image currently assigned to the header.
  clearWeiboPageIconPreview();
  const generation = weiboPageIconGeneration;
  weiboPageIconSource = safe;
  weiboPageIconLoadingSource = safe;
  ui.pageIcon.src = logoUrl;
  try {
    reportWeiboAvatarDebug("sidepanel-request", weiboAvatarDebugMedia(safe));
    const response = await sendToTab({
      type: "FETCH_WEIBO_PAGE_ASSET", url: safe, kind: "image", operation: "full", purpose: "profile-avatar"
    });
    if (generation !== weiboPageIconGeneration || weiboPageIconSource !== safe) return;
    const contentType = String(response?.contentType || "").toLowerCase();
    reportWeiboAvatarDebug("sidepanel-response", {
      ok: response?.ok === true,
      contentType,
      base64Chars: String(response?.base64 || "").length,
      reason: response?.error || ""
    });
    if (!response?.ok || !contentType.startsWith("image/") || !response.base64) {
      reportWeiboAvatarDebug("sidepanel-response-rejected", {
        ok: response?.ok === true,
        contentType,
        reason: response?.error || "响应不是可显示图片"
      });
      return;
    }
    const binary = atob(response.base64);
    if (!binary.length || binary.length > 4 * 1024 * 1024) {
      reportWeiboAvatarDebug("sidepanel-size-rejected", { bytes: binary.length, reason: "图片为空或超过 4MB 预览上限" });
      return;
    }
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    const objectUrl = URL.createObjectURL(new Blob([bytes], { type: contentType }));
    if (generation !== weiboPageIconGeneration || weiboPageIconSource !== safe) {
      URL.revokeObjectURL(objectUrl);
      return;
    }
    weiboPageIconObjectUrl = objectUrl;
    ui.pageIcon.onload = () => {
      if (ui.pageIcon.src === objectUrl) reportWeiboAvatarDebug("sidepanel-rendered", { ok: true, contentType, bytes: bytes.length });
      ui.pageIcon.onload = null;
    };
    ui.pageIcon.onerror = () => {
      reportWeiboAvatarDebug("sidepanel-decode-error", { contentType, bytes: bytes.length, reason: "侧栏图片元素无法解码" });
      if (weiboPageIconObjectUrl === objectUrl) {
        URL.revokeObjectURL(objectUrl);
        weiboPageIconObjectUrl = "";
      }
      ui.pageIcon.onerror = null;
      ui.pageIcon.src = logoUrl;
    };
    ui.pageIcon.src = objectUrl;
    reportWeiboAvatarDebug("sidepanel-object-url-assigned", { ok: true, contentType, bytes: bytes.length });
    if (isWeiboPage() && pageScope() !== "post") renderWeiboPage();
  } catch (error) {
    reportWeiboAvatarDebug("sidepanel-error", { reason: error?.message || String(error) });
  } finally {
    if (generation === weiboPageIconGeneration) weiboPageIconLoadingSource = "";
  }
}

function currentWork() {
  if (!currentPage?.awemeId) return null;
  return works.find((work) => work.awemeId === currentPage.awemeId) || null;
}

function pageScope() {
  if (currentPage?.pageType === "work") return "work";
  return currentPage?.contextType || currentPage?.pageType || "other";
}

function recognitionPill(state) {
  if (state?.download?.status === "ready") return "资料已就绪";
  if (state?.download?.status === "partial") return "部分资料可用";
  if (state?.phase === "idle") return "正在识别";
  return "资料待补";
}

function setRecognitionState(element, state) {
  if (!element) return;
  element.textContent = recognitionPill(state);
  element.dataset.state = state?.download?.status || "blocked";
}

function socialAssetHint(state, labels = {}) {
  const imageCount = Number(state?.modules?.images?.count || labels.imageCount || 0);
  const videoCount = Number(state?.modules?.videos?.count || labels.videoCount || 0);
  const mediaCount = Number(state?.modules?.media?.count || imageCount + videoCount || 0);
  const parts = [];
  if (Number(labels.imageCount || 0)) parts.push(`${Number(labels.imageCount)}张图片`);
  if (Number(labels.videoCount || 0)) parts.push(`${Number(labels.videoCount)}个视频`);
  if (!parts.length && mediaCount) parts.push(`${mediaCount}个素材`);
  if (labels.dataText) parts.push(state?.modules?.metadata?.status === "observed" ? labels.dataText : "部分文字资料");
  if (state?.download?.status === "partial" && state.download.reason) parts.push(state.download.reason);
  return parts.join(" · ") || labels.emptyText || "正文与公开数据已读取";
}

function douyinProductLeaseKey(lease) {
  if (!lease) return "";
  return JSON.stringify(["documentToken", "contextKey", "generation", "sourceWorkId", "sourceSurfaceInstance",
    "productPanelInstanceId", "reviewSurfaceInstanceId", "filterKey"].map((key) => String(lease[key] ?? "")));
}

function isDouyinProductMode() {
  return currentPlatform === "douyin" && douyinProductSurfaceTabId === currentTab?.id
    && douyinProductSurface?.mode === "product";
}

function douyinProductReviewRunning(task) {
  return Boolean(task && ["running", "pausing"].includes(task.status));
}

function douyinProductPackageBusy() {
  return Boolean(currentBatchJob && ["starting", "collecting", "running", "pausing", "paused", "exporting", "saving"].includes(currentBatchJob.status))
    || busyButtons.has(ui.singleCommerceCollect) || busyButtons.has(ui.singleCommerceDownload);
}

function assertDouyinProductDataAvailable() {
  if (douyinProductReviewRunning(douyinProductReviewTask) || douyinProductReviewMutation) {
    throw new Error("请先暂停商品评价读取并等待保存，再读取或下载商品资料");
  }
}

function douyinProductReviewTaskHint(task) {
  if (!task) return "";
  const saved = Math.max(0, Number(task.reviewCount ?? task.savedReviewCount) || 0);
  if (task.status === "running") return `正在自动滚动读取当前商品评价，已保存 ${saved} 条。可随时暂停；不会切换商品或筛选。`;
  if (task.status === "pausing") return `正在停止自动滚动并保存最后一批评价，已保存 ${saved} 条，请稍候。`;
  if (task.status === "paused") return `已暂停自动读取，已保存 ${saved} 条。原商品与评价筛选未变化时，可继续读取。`;
  if (task.status === "finished" && task.completeness === "complete_visible_panel_exhausted"
    && task.exhausted === true && (saved > 0 || task.emptyConfirmed === true)) {
    return `当前商品评价列表已读取到底，已保存 ${saved} 条；不代表平台全部历史评价。`;
  }
  const reasons = {
    selector_drift: "部分评价卡片的结构暂未可靠识别，未确认完整",
    no_growth: "多次滚动和等待后没有加载出新评价，尚未确认到底",
    scroll_container_unavailable: "未确认可安全滚动的商品评价区域，未继续滚动",
    scroll_container_changed: "商品评价的滚动区域已被页面替换，已停止原区域的读取",
    scroll_stalled: "商品评价区域连续无法继续滚动，但尚未确认列表到底",
    loading_stalled: "评价列表持续显示加载中，未继续加载出内容",
    product_panel_closed: "商品面板已关闭",
    surface_or_filter_changed: "商品评价面板或筛选条件已变化",
    product_or_work_changed: "商品或来源作品已变化",
    sourcechange: "评价来源已变化",
    source_changed: "评价来源已变化",
    page_changed: "商品页面已变化",
    page_navigated: "原商品页面已切换",
    tab_closed: "原商品页面已关闭",
    page_hidden: "原商品页面已转入后台",
    verification_required: "页面出现安全验证，请先手动处理",
    platform_warning: "平台提示登录、验证或访问限制，请先手动处理",
    consent_changed: "使用与数据说明的授权状态已变化",
    run_budget: "本次连续读取已达到限制，尚未确认当前列表到底",
    no_reviews_captured: "页面存在评价，但本次未成功保存",
    unparsed_followup: "部分追评暂未可靠区分，未确认完整",
    end_not_confirmed: "尚未取得当前评价列表到底的证据",
    collector_not_running: "未连接到页面评价读取进程",
    worker_restarted: "后台已重新启动，原读取过程已中断",
    collector_error: "页面评价读取过程发生错误"
  };
  if (reasons[task.doneReason]) return `已停止自动读取：${reasons[task.doneReason]}。已保存 ${saved} 条，可先导出评价表；核对当前商品评价后再继续。`;
  return task.pageHint || `本次已保存 ${saved} 条；读取结束原因未明确，不能据此判断已采集完整。`;
}

function douyinProductReviewView(surface, task) {
  const sameLease = Boolean(surface?.lease && task?.lease
    && douyinProductLeaseKey(surface.lease) === douyinProductLeaseKey(task.lease)
    && String(surface.product?.productId || "") === String(task.product?.productId || ""));
  const saved = Math.max(0, Number(task?.reviewCount ?? task?.savedReviewCount) || 0);
  const running = douyinProductReviewRunning(task);
  const status = task && sameLease ? ({ running: "读取中", pausing: "暂停中", paused: "已暂停",
    finished: "部分结果", completed: "部分结果", complete: "部分结果", interrupted: "部分结果", partial: "部分结果",
    failed: "部分结果", stopped: "部分结果", cancelled: "部分结果" }[task.status] || "部分结果")
    : surface?.ready ? "可开始" : "未打开";
  const exhausted = Boolean(sameLease && task?.status === "finished"
    && task.completeness === "complete_visible_panel_exhausted" && task.exhausted === true
    && (saved > 0 || task.emptyConfirmed === true));
  return {
    sameLease, saved, running,
    status: exhausted ? "当前列表到底" : status,
    startLabel: task && !sameLease ? "开始当前列表新任务"
      : sameLease && ["paused", "interrupted", "failed"].includes(task?.status) ? "继续读取当前列表"
        : task ? "重新读取当前列表" : "开始读取商品评价",
    canResume: sameLease && ["paused", "interrupted", "failed"].includes(task?.status),
    pageHint: surface?.reason || "",
    taskHint: douyinProductReviewTaskHint(task)
  };
}

function douyinProductReviewProgressView(surface, task) {
  const view = douyinProductReviewView(surface, task);
  const progress = task?.progress || {};
  const number = (value) => typeof value === "number" && Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
  const elapsed = number(progress.elapsedMs);
  const seconds = elapsed === null ? null : Math.floor(elapsed / 1000);
  const phaseLabels = { preparing: "正在准备", reading: "正在读取评价", saving: "正在保存评价",
    scrolling: "正在向下加载", waiting: "等待页面加载" };
  const finished = view.status === "当前列表到底";
  const active = view.sameLease && task?.status === "running";
  const state = active ? "running" : task?.status === "pausing" ? "pausing" : task?.status === "paused" ? "paused"
    : finished ? "finished" : "interrupted";
  return {
    visible: Boolean(task && view.sameLease), active, state,
    phase: active ? phaseLabels[progress.phase] || "正在自动滚动读取"
      : state === "pausing" ? "正在暂停并保存" : state === "paused" ? "已暂停"
        : finished ? "当前列表已读取到底" : task?.status === "failed" ? "读取失败，已有结果保留" : "读取已中断，已有结果保留",
    elapsed: seconds === null ? "用时 —" : `用时 ${seconds >= 3600 ? `${Math.floor(seconds / 3600)}:` : ""}${String(Math.floor(seconds / 60) % 60).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`,
    runAdded: number(progress.savedThisRun), lastAdded: number(progress.lastAddedCount),
    scrolls: number(progress.scrollActions) ?? number(task?.scrollActions)
  };
}

function renderDouyinProductReviewProgress(surface, task) {
  const progress = douyinProductReviewProgressView(surface, task);
  ui.douyinProductReviewProgress.hidden = !progress.visible;
  ui.douyinProductReviewProgress.dataset.state = progress.state;
  ui.douyinProductReviewPhase.textContent = progress.phase;
  ui.douyinProductReviewElapsed.textContent = progress.elapsed;
  ui.douyinProductReviewRunAdded.textContent = progress.runAdded === null ? "—" : `${progress.runAdded} 条`;
  ui.douyinProductReviewLastAdded.textContent = progress.lastAdded === null ? "—" : `+${progress.lastAdded} 条`;
  ui.douyinProductReviewScrolls.textContent = progress.scrolls === null ? "—" : `${progress.scrolls} 次`;
  ui.douyinProductReviewBar.className = `progress-bar product-review-bar ${progress.visible && progress.active ? "running" : progress.state}`;
  ui.douyinProductReviewBar.style.width = "";
  ui.douyinProductReviewTrack.removeAttribute("aria-valuenow");
  ui.douyinProductReviewTrack.removeAttribute("aria-valuemin");
  ui.douyinProductReviewTrack.removeAttribute("aria-valuemax");
  ui.douyinProductReviewTrack.setAttribute("aria-busy", String(progress.visible && (progress.active || progress.state === "pausing")));
  ui.douyinProductReviewTrack.setAttribute("aria-valuetext", `${progress.phase}；已保存 ${Math.max(0, Number(task?.reviewCount ?? task?.savedReviewCount) || 0)} 条；总量未确认，不显示百分比`);
  if (!progress.visible) ui.douyinProductReviewBar.className = "progress-bar product-review-bar";
  return progress;
}

function currentDouyinSurfaceProduct() {
  if (!isDouyinProductMode()) return null;
  const live = douyinProductSurface.product || {};
  const observed = CommerceModel?.normalizeObservation(currentWork()?.commerce || {})?.products || [];
  // Only enrich an observed panel with its exact product ID/key, never the first
  // cached product from the work, search results, or previous panel.
  const matched = observed.find((item) =>
    (live.productId && String(item.productId) === String(live.productId))
    || (live.productKey && String(item.productKey) === String(live.productKey)));
  return matched ? { ...matched, ...live, images: live.images?.length ? live.images : matched.images } : live;
}

function douyinProductPreviewCandidates(product = {}) {
  const mainKinds = new Set(["main", "main_image", "product_main", "product_main_image"]);
  const rows = Array.isArray(product?.images) ? product.images : [];
  const role = (image) => String(image?.kind || "").trim().toLowerCase();
  // Thumbnail identity comes from the live gallery contract, not arbitrary
  // downloaded images (which can include QR codes, details, shops or reviews).
  return [...new Set([
    product?.thumbnailUrl,
    ...rows.filter((image) => mainKinds.has(role(image))).map((image) => image.url),
    ...rows.filter((image) => role(image) === "main_video_poster").map((image) => image.url)
  ].filter((url) => typeof url === "string" && url.trim() && !/(?:aweme[-_]qrcode|qr_code)/i.test(url)).map((url) => url.trim()))];
}

function douyinProductIdentity() {
  const product = currentDouyinSurfaceProduct() || {};
  const sourceWorkId = douyinProductSurface?.lease?.sourceWorkId || product.sourceWorkId || "";
  const publicDetail = publicPageUrl(product.detailUrl);
  return {
    platform: "douyin", contextScope: "product",
    contextId: product.productId || product.productKey || douyinProductSurface?.lease?.productPanelInstanceId || "",
    contextUrl: publicDetail || (/^\d{8,}$/.test(sourceWorkId) ? `https://www.douyin.com/video/${sourceWorkId}` : ""),
    sourceLabel: publicDetail ? `商品来源${product.productId ? ` · 商品编号 ${product.productId}` : ""}`
      : sourceWorkId ? `商品所在作品 · ${sourceWorkId}${product.productId ? ` · 商品编号 ${product.productId}` : ""}` : "商品来源链接未提供"
  };
}

function douyinProductPanelKey(surface) {
  if (surface?.mode !== "product") return "";
  const product = surface.product || {};
  return JSON.stringify([surface.documentToken || surface.lease?.documentToken || "", surface.contextKey || surface.lease?.contextKey || "",
    surface.generation ?? surface.lease?.generation ?? "", surface.productPanelInstanceId || surface.lease?.productPanelInstanceId || "",
    product.sourceWorkId || surface.lease?.sourceWorkId || "", product.sourceSurfaceInstance || surface.lease?.sourceSurfaceInstance || "",
    product.productId || "", product.productKey || ""]);
}

function douyinProductPanelIdentity(surface) {
  if (surface?.mode !== "product" || !["documentToken", "contextKey", "generation", "productPanelInstanceId"]
    .every((key) => typeof surface[key] === "string" && surface[key].trim())) return null;
  return { documentToken: surface.documentToken, contextKey: surface.contextKey,
    generation: surface.generation, productPanelInstanceId: surface.productPanelInstanceId };
}

function douyinProductReviewsUnopened(surface) {
  return Boolean(surface?.mode === "product" && !surface.ready && !surface.unavailable
    && surface.reasonCode === "reviews_not_open");
}

async function locateDouyinProductReviewTab() {
  await requireCurrentDisclosureConsent();
  const tabId = currentTab?.id;
  const detection = pageDetectionSequence;
  const identity = douyinProductPanelIdentity(douyinProductSurface);
  if (!isDouyinProductMode() || !identity || !douyinProductReviewsUnopened(douyinProductSurface)) {
    throw new Error("请先确认当前商品面板；商品评价已打开时无需再次定位入口");
  }
  if (douyinProductPackageBusy() || douyinProductReviewRunning(douyinProductReviewTask)) {
    throw new Error("请先暂停商品评价或完成商品资料任务，再定位入口");
  }
  const key = JSON.stringify(identity);
  const stillCurrent = () => currentTab?.id === tabId && currentPlatform === "douyin"
    && detection === pageDetectionSequence && douyinProductReviewsUnopened(douyinProductSurface)
    && JSON.stringify(douyinProductPanelIdentity(douyinProductSurface)) === key;
  try {
    const live = await refreshDouyinProductSurface();
    if (!stillCurrent()) return { ok: false, superseded: true };
    if (!live) throw new Error("暂未确认商品面板状态，请核对当前商品后重试");
    if (!douyinProductReviewsUnopened(live) || JSON.stringify(douyinProductPanelIdentity(live)) !== key) {
      return { ok: false, superseded: true };
    }
    const response = await chrome.tabs.sendMessage(tabId, {
      type: "LOCATE_DOUYIN_COMMERCE_REVIEW_TAB", expectedBuild: currentExtensionVersion, panelIdentity: identity
    });
    if (!stillCurrent()) return { ok: false, superseded: true };
    ui.douyinProductReviewLocateStatus.hidden = false;
    ui.douyinProductReviewLocateStatus.textContent = response?.ok && response.found
      ? "已定位并高亮左侧入口，请亲自点击“商品评价”；加载后再开始读取。"
      : response?.reason || response?.error || "暂未找到入口，请在左侧商品主图下方查看“商品评价”。";
    return response;
  } catch (error) {
    if (!stillCurrent()) return { ok: false, superseded: true };
    throw error;
  }
}

function renderDouyinProductContext() {
  if (!ui.douyinProductReviewSection) return;
  const productMode = isDouyinProductMode();
  if (ui.singleCommerceDiagnostic) {
    ui.singleCommerceDiagnostic.hidden = !productMode;
    ui.singleCommerceDiagnostic.disabled = !ui.consent.checked || pageSwitchPending || busyButtons.has(ui.singleCommerceDiagnostic);
  }
  ui.douyinProductReviewSection.hidden = !productMode;
  if (ui.douyinProductReviewGuide) ui.douyinProductReviewGuide.hidden = !productMode;
  if (ui.douyinProductReviewLocate) ui.douyinProductReviewLocate.hidden = !productMode;
  if (ui.singleWorkActions) ui.singleWorkActions.hidden = productMode;
  if (!productMode) return;
  const product = currentDouyinSurfaceProduct() || {};
  ui.singleSection.hidden = false;
  ui.batchSection.hidden = true;
  ui.commentSection.hidden = true;
  ui.singleSectionLabel.textContent = "当前商品";
  ui.singleSectionTitle.textContent = "商品资料";
  ui.singleAssetBadge.textContent = product.observationStatus === "detail_observed" ? "商品资料已读取" : product.title ? "可读取商品资料" : "商品身份待确认";
  ui.singleAssetBadge.dataset.state = product.title ? "partial" : "blocked";
  setBadge("抖音商品", "ok");
  ui.pageTitle.textContent = product.title || "当前打开的商品";
  ui.pageHint.textContent = [product.shopName, product.priceText || (product.title ? "价格待补全" : ""), "商品资料与商品评价分开保存"].filter(Boolean).join(" · ");
  // Do not inherit a cached thumbnail when this live product has no main image.
  // An empty candidate list immediately resets the icon to a neutral placeholder.
  setPageIcon(douyinProductPreviewCandidates(douyinProductSurface?.product), "douyin");
  ui.singleCommerceAnchor.hidden = false;
  ui.singleCommerceName.textContent = product.title || "当前打开的商品";
  ui.singleCommerceState.textContent = !product.title ? "商品面板已打开，商品身份待确认；不会显示作品评论"
    : product.observationStatus === "detail_observed"
    ? `已读取商品资料${product.images?.length ? ` · ${product.images.length}张图片` : ""}`
    : "当前商品面板已打开，可读取公开商品资料";
  ui.singleCommerceCollect.textContent = "重新读取商品资料";
  ui.singleCommerceDownload.hidden = false;
  const downloadHint = ui.singleCommerceDownload.querySelector("small");
  if (downloadHint) downloadHint.textContent = "核对当前商品后，保存资料与商品图片";
  const detailUrl = publicPageUrl(product.detailUrl);
  ui.singleCommerceLink.hidden = !detailUrl;
  if (detailUrl) ui.singleCommerceLink.href = detailUrl;
  else ui.singleCommerceLink.removeAttribute("href");
  // A live product-detail panel is independent of the review surface lease.
  // Product download remains available before the user opens 商品评价.
  const bound = /^\d{8,}$/.test(product.sourceWorkId || douyinProductSurface?.lease?.sourceWorkId || "")
    && !douyinProductSurface?.unavailable;
  const locked = currentBatchJob && ["starting", "collecting", "running", "pausing", "paused", "exporting", "saving"].includes(currentBatchJob.status);
  const reviewLocked = douyinProductReviewRunning(douyinProductReviewTask) || douyinProductReviewMutation;
  for (const button of [ui.singleCommerceCollect, ui.singleCommerceDownload]) {
    button.disabled = !ui.consent.checked || !bound || Boolean(locked) || reviewLocked || pageSwitchPending || busyButtons.has(button);
    explainUnavailable(button, !ui.consent.checked ? "请先确认《使用与数据说明》"
      : reviewLocked ? "请先暂停商品评价读取并等待保存，再操作商品资料"
        : pageSwitchPending ? "页面已变化，正在核对当前商品" : locked ? "请先完成当前资料包任务"
        : !bound ? douyinProductSurface?.reason || "当前商品与来源作品尚未确认，请重新识别" : "");
  }
  renderPageIdentity();
  renderDouyinProductReviews();
}

function sanitizedDouyinDiagnostic(value) {
  if (value?.schema !== "brandbai.douyin.commerce-diagnostic.v1") throw new Error("诊断格式无效，请刷新页面后重试");
  const number = (v) => Number.isFinite(Number(v)) ? Math.max(0, Math.min(100000, Math.round(Number(v)))) : 0;
  const statuses = new Set(["recognized", "ambiguous", "incomplete", "none"]);
  const fields = new Set(["product_media", "product_title", "shop_or_price"]);
  return { schema: value.schema, status: statuses.has(value.status) ? value.status : "incomplete",
    viewport: { width: number(value.viewport?.width), height: number(value.viewport?.height) }, reviewTabCount: number(value.reviewTabCount),
    candidates: (Array.isArray(value.candidates) ? value.candidates : []).slice(0, 12).map((row) => ({
      width: number(row.width), height: number(row.height), productImageCount: number(row.productImageCount), headerFieldCount: number(row.headerFieldCount),
      titleConfirmed: row.titleConfirmed === true, shopConfirmed: row.shopConfirmed === true, priceCount: number(row.priceCount),
      missing: (Array.isArray(row.missing) ? row.missing : []).filter((name) => fields.has(name)).slice(0, 3)
    })) };
}

async function exportDouyinProductDiagnostic() {
  await requireCurrentDisclosureConsent();
  if (currentPlatform !== "douyin" || !currentTab?.id) throw new Error("请先打开要检查的抖音商品页面");
  const tabId = currentTab.id, detection = pageDetectionSequence;
  const response = await chrome.tabs.sendMessage(tabId, { type: "GET_DOUYIN_COMMERCE_DIAGNOSTIC", expectedBuild: currentExtensionVersion });
  if (currentTab?.id !== tabId || currentPlatform !== "douyin" || detection !== pageDetectionSequence || !ui.consent.checked) throw new Error("页面或授权已变化，本次诊断未导出");
  if (!response?.ok || response.collectorBuild !== currentExtensionVersion) throw new Error(response?.error || "请更新扩展并刷新当前页面后重试");
  const report = { collectorBuild: currentExtensionVersion, exportedAt: new Date().toISOString(), ...sanitizedDouyinDiagnostic(response.diagnostic) };
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  try {
    await chrome.downloads.download({ url, filename: `BrandBAI_抖音商品识别诊断_v${currentExtensionVersion}.json`, saveAs: true });
    showStatus("诊断文件已交给浏览器保存，可将它发来排查；不含账号、正文、图片地址或收货资料。", "success");
  } finally { setTimeout(() => URL.revokeObjectURL(url), 60000); }
}

function renderDouyinProductReviews() {
  if (!ui.douyinProductReviewSection || !isDouyinProductMode()) return;
  const surface = douyinProductSurface;
  const task = douyinProductReviewTask;
  const view = douyinProductReviewView(surface, task);
  const progress = renderDouyinProductReviewProgress(surface, task);
  const packageLocked = douyinProductPackageBusy();
  const unopened = douyinProductReviewsUnopened(surface);
  const panelIdentity = douyinProductPanelIdentity(surface);
  const panelIdentityKey = JSON.stringify(panelIdentity);
  ui.douyinProductReviewGuide.hidden = !unopened;
  ui.douyinProductReviewLocate.hidden = !unopened;
  ui.douyinProductReviewLocate.disabled = !ui.consent.checked || !panelIdentity || view.running || packageLocked
    || douyinProductReviewMutation || pageSwitchPending || busyButtons.has(ui.douyinProductReviewLocate);
  if (!unopened || ui.douyinProductReviewLocateStatus.dataset.panelIdentity !== panelIdentityKey) {
    ui.douyinProductReviewLocateStatus.hidden = true;
    ui.douyinProductReviewLocateStatus.textContent = "";
  }
  ui.douyinProductReviewLocateStatus.dataset.panelIdentity = panelIdentityKey;
  ui.douyinProductReviewHint.hidden = unopened;
  ui.douyinProductReviewState.textContent = view.status;
  ui.douyinProductReviewCount.textContent = `${task && !view.sameLease ? "上一任务" : ""}已保存 ${view.saved} 条评价`;
  const hints = [];
  if (surface.filterLabel) hints.push(`当前筛选：${surface.filterLabel}`);
  if (surface.visibleReviewCount != null) hints.push(`页面已加载 ${surface.visibleReviewCount} 条`);
  if (surface.parsedReviewCount != null) hints.push(`当前识别成功 ${surface.parsedReviewCount} 条`);
  if (Number(surface.unparsedReviewCount) > 0) hints.push(`另有 ${surface.unparsedReviewCount} 条暂未可靠识别`);
  if (surface.declaredReviewCountText || surface.declaredReviewCount != null) {
    hints.push(`页面标注 ${surface.declaredReviewCountText || surface.declaredReviewCount} 条（${surface.declaredReviewCountApproximate ? "约数，" : ""}非已保存数）`);
  }
  ui.douyinProductReviewScope.textContent = hints.join(" · ");
  ui.douyinProductReviewDetails.hidden = !hints.length;
  ui.douyinProductReviewHint.textContent = view.sameLease && view.taskHint ? view.taskHint
    : !surface.ready ? view.pageHint || "请在商品面板打开“商品评价”。"
      : "点击开始后，将读取并滚动当前商品评价列表。仅保存页面实际提供的评价。";
  if (progress.visible && task?.progress) {
    if (task.status === "running") ui.douyinProductReviewHint.textContent = "正在自动滚动读取当前商品评价，可随时暂停。";
    else if (task.status === "pausing") ui.douyinProductReviewHint.textContent = "正在保存最后一批评价，请稍候。";
    else if (task.status === "paused") ui.douyinProductReviewHint.textContent = "已有评价保留在本机；原商品与筛选未变化时可继续。";
    else if (progress.state === "finished") ui.douyinProductReviewHint.textContent = "已确认当前评价列表到底，不代表平台全部历史评价。";
  }
  ui.douyinProductReviewPrevious.hidden = !task || view.sameLease;
  ui.douyinProductReviewPrevious.textContent = task && !view.sameLease
    ? `商品身份、面板或筛选已变化。上一任务${task.product?.title ? `「${task.product.title}」` : ""}的 ${view.saved} 条已保存评价仍可导出；新任务不会混入旧结果。${view.running ? "请先暂停上一任务，再开始当前列表。" : view.taskHint}` : "";
  ui.douyinProductReviewStart.textContent = view.startLabel;
  ui.douyinProductReviewStart.hidden = view.running && view.sameLease;
  ui.douyinProductReviewStart.disabled = !ui.consent.checked || !surface.ready || !surface.lease || surface.unavailable
    || view.running || douyinProductReviewMutation || packageLocked || pageSwitchPending;
  ui.douyinProductReviewPause.hidden = !view.running;
  ui.douyinProductReviewPause.textContent = task?.status === "pausing" ? "正在暂停并保存…" : "暂停读取";
  ui.douyinProductReviewPause.disabled = !view.running || task?.status === "pausing" || douyinProductReviewMutation;
  ui.douyinProductReviewExport.disabled = !task || view.saved <= 0 || douyinProductReviewMutation || !ui.consent.checked;
  ui.douyinProductReviewClear.hidden = !task;
  ui.douyinProductReviewClear.disabled = view.running || douyinProductReviewMutation;
  for (const button of [ui.douyinProductReviewStart, ui.douyinProductReviewPause, ui.douyinProductReviewExport, ui.douyinProductReviewClear]) {
    if (busyButtons.has(button)) button.disabled = true;
  }
  const startGuideId = unopened && ui.consent.checked && !packageLocked && !view.running
    && !pageSwitchPending && !douyinProductReviewMutation && !busyButtons.has(ui.douyinProductReviewStart)
    ? "douyinProductReviewGuide" : "";
  explainUnavailable(ui.douyinProductReviewStart, !ui.consent.checked ? "请先确认《使用与数据说明》"
    : packageLocked ? "请先完成商品资料读取或资料包任务，再读取商品评价"
      : view.running ? "请先暂停上一评价任务" : pageSwitchPending ? "正在核对当前商品，请稍候"
      : douyinProductReviewMutation ? "正在处理评价任务，请稍候" : unopened ? ""
      : !surface.ready ? surface.reason || "请先在商品面板打开“商品评价”" : "", startGuideId);
  explainUnavailable(ui.douyinProductReviewPause, task?.status === "pausing" ? "正在保存最后一批已读取评价" : "");
  const exportCountId = unopened && view.saved <= 0 && ui.consent.checked && !douyinProductReviewMutation
    && !busyButtons.has(ui.douyinProductReviewExport) ? "douyinProductReviewCount" : "";
  explainUnavailable(ui.douyinProductReviewExport, !ui.consent.checked ? "请先确认《使用与数据说明》"
    : douyinProductReviewMutation ? "正在处理评价任务，请稍候"
      : view.saved <= 0 ? unopened ? "" : "尚未保存评价；开始读取后可导出评价表" : "正在处理评价任务，请稍候", exportCountId);
  explainUnavailable(ui.douyinProductReviewClear, view.running ? "请先暂停读取，再删除本次评价记录" : "");
  explainUnavailable(ui.douyinProductReviewLocate, !ui.consent.checked ? "请先确认《使用与数据说明》"
    : !panelIdentity ? "商品面板信息待确认，请重新识别"
      : packageLocked || view.running ? "请先暂停商品评价或完成商品资料任务" : "");
}

function acceptDouyinProductReviewTask(task, replace = false) {
  if (!task?.id || currentPlatform !== "douyin" || task.tabId !== currentTab?.id
    || retiredDouyinProductReviewTaskIds.has(task.id)) return false;
  const previous = douyinProductReviewTask;
  const revision = (value) => typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
  const previousRevision = revision(previous?.updateRevision);
  const incomingRevision = revision(task.updateRevision);
  const comparableRevisions = previous?.id === task.id && previousRevision !== null && incomingRevision !== null;
  if (comparableRevisions && incomingRevision < previousRevision) return false;
  if (comparableRevisions && incomingRevision === previousRevision) return Boolean(replace && previous.runId === task.runId);
  if (!replace && previous) {
    if (task.id !== previous.id || task.runId !== previous.runId) return false;
    if (!comparableRevisions && (Date.parse(task.updatedAt) || 0) < (Date.parse(previous.updatedAt) || 0)) return false;
    if (!douyinProductReviewRunning(previous) && douyinProductReviewRunning(task)) return false;
    if (Number(task.reviewCount || 0) < Number(previous.reviewCount || 0)) return false;
  }
  if (previous?.id === task.id && previous.runId === task.runId && revision(previous.progress?.sequence) !== null
    && (revision(task.progress?.sequence) === null || task.progress.sequence < previous.progress.sequence)) {
    task = { ...task, progress: previous.progress };
  }
  douyinProductReviewTask = task;
  renderDouyinProductContext();
  return true;
}

async function refreshDouyinProductSurface() {
  if (currentPlatform !== "douyin" || !currentTab?.id || !ui.consent.checked) return null;
  const tabId = currentTab.id;
  const sequence = ++douyinProductSurfaceSequence;
  const detection = pageDetectionSequence;
  const revision = douyinProductTaskRevision;
  const isCurrent = () => currentPlatform === "douyin" && currentTab?.id === tabId
    && sequence === douyinProductSurfaceSequence && detection === pageDetectionSequence;
  let response;
  let timeout;
  try {
    response = await Promise.race([
      chrome.tabs.sendMessage(tabId, { type: "GET_DOUYIN_COMMERCE_REVIEW_STATE", expectedBuild: currentExtensionVersion }),
      new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error("商品面板状态读取超时，请重新识别")), 4000); })
    ]);
    if (!response?.surface || response.ok === false) throw new Error(response?.error || "商品面板状态暂不可用，请刷新页面后重新识别");
  } catch (error) {
    if (isCurrent() && douyinProductSurface?.mode === "product") {
      douyinProductSurface = { ...douyinProductSurface, ready: false, unavailable: true, reason: error.message };
      renderDouyinProductContext();
    }
    return null;
  } finally { clearTimeout(timeout); }
  if (!isCurrent()) return null;
  const changed = JSON.stringify(douyinProductSurface) !== JSON.stringify(response.surface);
  douyinProductSurface = response.surface;
  douyinProductSurfaceTabId = tabId;
  if (changed) { renderPage(); renderWorks(); }
  const previousId = douyinProductReviewTask?.id;
  if (!previousId && !response.surface.lease) return response.surface;
  const stored = await chrome.runtime.sendMessage({ type: "GET_DOUYIN_COMMERCE_REVIEWS", tabId,
    ...(previousId ? { taskId: previousId } : { lease: response.surface.lease || undefined }) }).catch(() => null);
  if (!isCurrent() || revision !== douyinProductTaskRevision) return null;
  if (stored?.task) acceptDouyinProductReviewTask(stored.task);
  return response.surface;
}

function stopDouyinProductSurfaceWatch(reset = false) {
  clearTimeout(douyinProductSurfaceTimer);
  douyinProductSurfaceTimer = null;
  douyinProductSurfaceSequence += 1;
  douyinProductWatchGeneration += 1;
  if (reset) {
    douyinProductSurface = null;
    douyinProductSurfaceTabId = null;
    douyinProductReviewTask = null;
    douyinProductTaskRevision += 1;
  }
}

function startDouyinProductSurfaceWatch() {
  clearTimeout(douyinProductSurfaceTimer);
  const tabId = currentTab?.id;
  const generation = ++douyinProductWatchGeneration;
  const tick = async () => {
    if (generation !== douyinProductWatchGeneration || currentPlatform !== "douyin" || currentTab?.id !== tabId || !ui.consent.checked) return;
    if (!douyinProductReviewMutation && !busyButtons.has(ui.douyinProductReviewStart) && !busyButtons.has(ui.singleCommerceDownload)) {
      await refreshDouyinProductSurface();
    }
    if (generation === douyinProductWatchGeneration && currentPlatform === "douyin" && currentTab?.id === tabId) douyinProductSurfaceTimer = setTimeout(tick, 1200);
  };
  douyinProductSurfaceTimer = setTimeout(tick, 1200);
}

async function startDouyinProductReviews(expectedIntent = null) {
  await requireCurrentDisclosureConsent();
  if (expectedIntent) assertDouyinProductReviewIntentTarget(expectedIntent);
  if (douyinProductPackageBusy()) throw new Error("请先完成商品资料读取或资料包任务，再读取商品评价");
  const tabId = currentTab?.id;
  const expectedLease = douyinProductLeaseKey(douyinProductSurface?.lease);
  const surface = await refreshDouyinProductSurface();
  if (currentTab?.id !== tabId || !surface?.ready || surface.mode !== "product"
    || !expectedLease || douyinProductLeaseKey(surface.lease) !== expectedLease) {
    throw new Error(surface?.reason || "商品面板或筛选已变化，请核对当前评价列表后再次点击开始");
  }
  const view = douyinProductReviewView(surface, douyinProductReviewTask);
  if (expectedIntent) assertDouyinProductReviewIntentTarget(expectedIntent);
  if (douyinProductPackageBusy()) throw new Error("请先完成商品资料读取或资料包任务，再读取商品评价");
  if (view.running || douyinProductReviewMutation) throw new Error("请先暂停当前评价任务");
  douyinProductReviewMutation = true;
  const revision = ++douyinProductTaskRevision;
  let createdTask = null;
  renderDouyinProductReviews();
  try {
    const response = await chrome.runtime.sendMessage({ type: "START_DOUYIN_COMMERCE_REVIEWS", tabId,
      lease: surface.lease, product: surface.product, filterLabel: surface.filterLabel || "",
      ...(view.canResume ? { taskId: douyinProductReviewTask.id } : {}) });
    if (!response?.ok || !response.task) throw new Error(response?.error || "商品评价任务创建失败");
    createdTask = response.task;
    if (currentTab?.id !== tabId || revision !== douyinProductTaskRevision
      || douyinProductLeaseKey(douyinProductSurface?.lease) !== expectedLease) {
      throw new Error("页面已变化，本次评价任务未启动，请核对当前商品");
    }
    acceptDouyinProductReviewTask(response.task, true);
    const collected = await chrome.tabs.sendMessage(tabId, { type: "COLLECT_DOUYIN_COMMERCE_REVIEWS",
      task: response.task, expectedBuild: currentExtensionVersion });
    if (!collected?.ok) throw new Error(collected?.error || "页面评价采集未启动，请刷新后重试");
  } catch (error) {
    if (createdTask) {
      await interruptUnavailableDouyinProductCollector(createdTask).catch(() => {});
    }
    throw error;
  } finally { douyinProductReviewMutation = false; renderDouyinProductReviews(); }
}

async function pauseDouyinProductReviews(expectedIntent = null) {
  if (expectedIntent) assertDouyinProductReviewIntentTarget(expectedIntent);
  const task = douyinProductReviewTask;
  if (!task || !douyinProductReviewRunning(task)) return;
  const response = await chrome.runtime.sendMessage({ type: "PAUSE_DOUYIN_COMMERCE_REVIEWS", taskId: task.id });
  if (!response?.ok) throw new Error(response?.error || "暂停请求未成功，请重试");
  if (response.task) acceptDouyinProductReviewTask(response.task);
  try {
    const stopped = await chrome.tabs.sendMessage(task.tabId, { type: "PAUSE_DOUYIN_COMMERCE_REVIEWS", taskId: task.id, runId: task.runId });
    if (!stopped?.ok || stopped.active === false) throw new Error(stopped?.error || "页面已无活动的评价读取任务");
    if (stopped.task) acceptDouyinProductReviewTask(stopped.task);
  } catch (_error) {
    await interruptUnavailableDouyinProductCollector(task);
  }
}

async function interruptUnavailableDouyinProductCollector(task) {
  const response = await chrome.runtime.sendMessage({ type: "PAUSE_DOUYIN_COMMERCE_REVIEWS", taskId: task.id,
    runId: task.runId, lease: task.lease, collectorUnavailable: true });
  if (!response?.ok) throw new Error(response?.error || "评价任务尚未确认停止，请重新识别后检查任务状态");
  if (response.task) acceptDouyinProductReviewTask(response.task);
}

async function exportDouyinProductReviews(expectedIntent = null) {
  await requireCurrentDisclosureConsent();
  if (expectedIntent) assertDouyinProductReviewIntentTarget(expectedIntent);
  const task = douyinProductReviewTask;
  if (!task?.id || !(Number(task.reviewCount ?? task.savedReviewCount) > 0)) throw new Error("尚未保存可导出的商品评价");
  const response = await chrome.runtime.sendMessage({ type: "EXPORT_DOUYIN_COMMERCE_REVIEWS", taskId: task.id });
  if (!response?.ok) throw new Error(response?.error || "商品评价表导出失败");
  lastDownloadId = response.downloadId ?? lastDownloadId;
  showStatus(`已导出 ${response.reviewCount ?? task.reviewCount} 条已保存商品评价（评价表，不含图片 ZIP）`, "success");
}

async function clearDouyinProductReviews() {
  const task = douyinProductReviewTask;
  if (!task?.id) return;
  if (douyinProductReviewRunning(task)) throw new Error("请先暂停商品评价读取");
  const revision = ++douyinProductTaskRevision;
  const response = await chrome.runtime.sendMessage({ type: "CLEAR_DOUYIN_COMMERCE_REVIEWS", taskId: task.id });
  if (!response?.ok) throw new Error(response?.error || "本次商品评价记录删除失败");
  retiredDouyinProductReviewTaskIds.add(task.id);
  if (revision === douyinProductTaskRevision && douyinProductReviewTask?.id === task.id) douyinProductReviewTask = null;
  renderDouyinProductReviews();
}

function assertDouyinProductReviewIntentTarget(intent, checkTask = true) {
  const leaseKeys = ["documentToken", "contextKey", "generation", "sourceWorkId", "sourceSurfaceInstance",
    "productPanelInstanceId", "reviewSurfaceInstanceId", "filterKey"];
  const panel = douyinProductPanelIdentity({ mode: "product", ...intent?.panelIdentity });
  if (!intent || !["start", "resume", "pause", "export"].includes(intent.action)
    || typeof intent.intentId !== "string" || !intent.intentId.trim()
    || intent.expectedBuild !== currentExtensionVersion || intent.tabId !== currentTab?.id
    || !Number.isFinite(intent.expiresAt) || intent.expiresAt <= Date.now()
    || !panel || !leaseKeys.every((key) => typeof intent.lease?.[key] === "string" && intent.lease[key].trim())
    || !Object.keys(panel).every((key) => panel[key] === intent.lease[key])
    || !isDouyinProductMode() || douyinProductSurface?.unavailable || !douyinProductSurface?.ready
    || JSON.stringify(panel) !== JSON.stringify(douyinProductPanelIdentity(douyinProductSurface))
    || douyinProductLeaseKey(intent.lease) !== douyinProductLeaseKey(douyinProductSurface.lease)) {
    throw new Error("商品评价入口已失效或页面已变化，请在当前商品评价区域重新点击");
  }
  if (checkTask && ["pause", "resume", "export"].includes(intent.action)) {
    const task = douyinProductReviewTask;
    if (!intent.taskId || !intent.runId || task?.id !== intent.taskId || task?.runId !== intent.runId
      || task.tabId !== intent.tabId || douyinProductLeaseKey(task.lease) !== douyinProductLeaseKey(intent.lease)) {
      throw new Error("评价任务已变化，请核对侧栏中的当前任务后再操作");
    }
    if (intent.action === "resume" && !["paused", "interrupted", "failed"].includes(task.status)) {
      throw new Error("当前评价任务不是可继续状态，请核对侧栏中的任务");
    }
    if (intent.action === "pause" && !douyinProductReviewRunning(task)) throw new Error("当前评价任务已停止");
  }
  return true;
}

async function claimDouyinProductReviewIntent(intentId = "", requestedTabId = currentTab?.id) {
  if (douyinProductReviewIntentClaiming || !requestedTabId || requestedTabId !== currentTab?.id
    || currentPlatform !== "douyin") return { ok: false, ignored: true };
  douyinProductReviewIntentClaiming = true;
  const tabId = requestedTabId;
  const detection = pageDetectionSequence;
  const samePage = () => currentTab?.id === tabId && currentPlatform === "douyin" && pageDetectionSequence === detection;
  let intent = null;
  const sameIntentContext = () => samePage() && (!intent ||
    JSON.stringify(douyinProductPanelIdentity({ mode: "product", ...intent.panelIdentity })) === JSON.stringify(douyinProductPanelIdentity(douyinProductSurface))
      && douyinProductLeaseKey(intent.lease) === douyinProductLeaseKey(douyinProductSurface?.lease));
  let button = null;
  let result = { ok: false, ignored: true };
  try {
    const claimed = await chrome.runtime.sendMessage({ type: "CLAIM_DOUYIN_COMMERCE_REVIEW_INTENT", tabId,
      ...(intentId ? { intentId } : {}) });
    if (!claimed?.ok || !claimed.intent) return result;
    intent = claimed.intent;
    if (!samePage()) return result = { ok: false, error: "页面已变化，请在当前商品评价区域重新点击", superseded: true };
    // Claim is single-use even if consent has since been revoked. Never retain
    // an action and automatically execute it after the user later gives consent.
    await requireCurrentDisclosureConsent();
    if (!samePage()) return result = { ok: false, error: "页面已变化，请重新点击", superseded: true };
    const surface = await refreshDouyinProductSurface();
    if (!samePage()) return result = { ok: false, error: "页面已变化，请重新点击", superseded: true };
    if (!surface) throw new Error("商品评价面板状态暂未确认，请重新识别后再次点击");
    assertDouyinProductReviewIntentTarget(intent, false);
    if (["pause", "resume", "export"].includes(intent.action)) {
      const stored = await chrome.runtime.sendMessage({ type: "GET_DOUYIN_COMMERCE_REVIEWS", tabId, taskId: intent.taskId });
      if (!sameIntentContext()) return result = { ok: false, error: "商品评价已变化，请重新点击", superseded: true };
      const task = stored?.task;
      if (!task || task.id !== intent.taskId || task.runId !== intent.runId || task.tabId !== tabId
        || douyinProductLeaseKey(task.lease) !== douyinProductLeaseKey(intent.lease)) {
        throw new Error("原评价任务已变化，请核对侧栏中的当前任务");
      }
      if (!acceptDouyinProductReviewTask(task, true)) throw new Error("原评价任务已失效，请重新点击当前商品评价入口");
    }
    assertDouyinProductReviewIntentTarget(intent);
    if (douyinProductReviewMutation) throw new Error("正在处理评价任务，请稍候再操作");
    button = intent.action === "pause" ? ui.douyinProductReviewPause
      : intent.action === "export" ? ui.douyinProductReviewExport : ui.douyinProductReviewStart;
    if (busyButtons.has(button)) { button = null; throw new Error("该评价操作正在处理，请稍候"); }
    busyButtons.add(button);
    button.setAttribute("aria-busy", "true");
    renderDouyinProductReviews();
    ui.douyinProductReviewSection.scrollIntoView?.({ block: "nearest" });
    if (intent.action === "pause") await pauseDouyinProductReviews(intent);
    else if (intent.action === "export") await exportDouyinProductReviews(intent);
    else await startDouyinProductReviews(intent);
    return result = { ok: true };
  } catch (error) {
    const message = errorText(error);
    if (sameIntentContext()) showStatus(message, "error");
    return result = { ok: false, error: message, ...(!sameIntentContext() ? { superseded: true } : {}) };
  } finally {
    if (button) { busyButtons.delete(button); button.removeAttribute("aria-busy"); }
    if (intent?.intentId) {
      await chrome.tabs.sendMessage(tabId, { type: "DOUYIN_COMMERCE_REVIEW_INTENT_RESULT", intentId: intent.intentId,
        ok: result.ok, ...(result.error ? { error: result.error } : {}) }).catch(() => {});
    }
    if (samePage()) updateButtons();
    douyinProductReviewIntentClaiming = false;
    const queued = douyinProductReviewQueuedIntent;
    douyinProductReviewQueuedIntent = null;
    if (queued) claimDouyinProductReviewIntent(queued.intentId, queued.tabId).catch(() => {});
  }
}

async function receiveDouyinProductReviewIntent(message, sender) {
  if (message?.type !== "DOUYIN_COMMERCE_REVIEW_INTENT" || !sender?.id || sender.id !== chrome.runtime.id || sender.tab) return;
  const intent = message.intent;
  if (!intent?.intentId || !intent.tabId) return;
  await pageDetectionQueue.catch(() => {});
  if (intent.tabId !== currentTab?.id || currentPlatform !== "douyin") return { ok: false, ignored: true };
  if (douyinProductReviewIntentClaiming) {
    // A cold-start claim can return empty just before the background finishes
    // opening this side panel. Remember only that a fresh claim is needed.
    douyinProductReviewQueuedIntent = { intentId: intent.intentId, tabId: intent.tabId };
    return { ok: false, queued: true };
  }
  return claimDouyinProductReviewIntent(intent.intentId, intent.tabId);
}

function isCommercePage() {
  return currentPlatform === "commerce" && Boolean(currentPage?.itemId);
}

function isXhsPage() {
  return currentPlatform === "xiaohongshu" && Boolean(currentPage);
}

function isWeiboPage() {
  return currentPlatform === "weibo" && Boolean(currentPage);
}

function douyinSearchRecognitionHint() {
  const debug = currentPage?.recognitionDebug || {};
  const matchedMediaCount = Number(debug.matchedMediaCount || 0);
  const cachedSearchCount = Number(debug.cachedSearchCount || 0);
  if (works.length && pageScope() === "search" && cachedSearchCount > 0 && matchedMediaCount === 0) {
    return `已读取 ${works.length} 条搜索候选，正在按页面封面校准顺序`;
  }
  if (works.length || currentPlatform !== "douyin") {
    return `当前找到 ${works.length} 条作品 · 仅处理当前页面已加载内容`;
  }
  const cardCount = Number(debug.cardCount || 0);
  const mediaCount = Number(debug.mediaCount || 0);
  if (cachedSearchCount > 0 && matchedMediaCount === 0) {
    return `已读取 ${cachedSearchCount} 条搜索候选和 ${mediaCount} 个媒体元素，正在匹配页面封面`;
  }
  if (cardCount > 0) return `已检测到 ${cardCount} 张可见作品卡片，暂未读取到作品编号`;
  if (mediaCount > 0) return `已检测到 ${mediaCount} 个可见媒体元素，暂未定位作品卡片`;
  return "当前未检测到可识别的作品卡片，请刷新抖音页面后重试";
}

function renderPage() {
  clearPageSwitchPending();
  const scope = pageScope();
  const commerce = isCommercePage();
  const xhs = isXhsPage();
  const weibo = isWeiboPage();
  const nextWeiboIconContextKey = weibo ? `${scope}|${currentPage?.url || ""}` : "";
  if (nextWeiboIconContextKey !== weiboPageIconContextKey) {
    weiboPageIconContextKey = nextWeiboIconContextKey;
    clearWeiboPageIconPreview();
    clearWeiboRecordCoverPreviews();
  }
  const isContentPlatform = currentPlatform === "douyin" || currentPlatform === "tiktok";
  const isWork = isContentPlatform && Boolean(currentPage?.awemeId);
  const douyinSearchBatchEligible = currentPlatform !== "douyin" || scope !== "search"
    || DouyinPageModel.isBatchSearch(currentPage);
  const isBatch = isContentPlatform && !isWork && douyinSearchBatchEligible
    && (scope === "creator" || scope === "search" || scope === "feed");
  const isXhsNote = xhs && scope === "note";
  const isWeiboPost = weibo && scope === "post";
  const pageMode = commerce
    ? "commerce"
    : (isWork || isXhsNote || isWeiboPost)
      ? "single"
      : (isBatch || (xhs && !isXhsNote) || (weibo && !isWeiboPost))
        ? "batch"
        : "empty";
  applyPageMode(pageMode, scope);
  if (ui.rangeModeLabel) ui.rangeModeLabel.textContent = scope === "creator"
    ? "置顶＋最近"
    : scope === "search" ? "当前结果前" : "当前列表前";
  if (ui.recentN) ui.recentN.setAttribute("aria-label", scope === "creator"
    ? "最近作品数量"
    : scope === "search" ? "搜索结果作品数量" : "当前列表作品数量");
  const platformName = currentPlatform === "tiktok" ? "TikTok" : "抖音";
  const work = currentWork();
  ui.refreshPage.textContent = "重新识别";
  delete ui.refreshPage.dataset.navigateUrl;
  ui.singleSection.hidden = !isWork;
  ui.batchSection.hidden = !isBatch;
  ui.tmallSection.hidden = !commerce;
  ui.xhsSection.hidden = !xhs;
  ui.weiboSection.hidden = !weibo;
  ui.commentSection.hidden = !(isWork || commerce || isXhsNote);
  if (ui.xhsCommentOptions) ui.xhsCommentOptions.hidden = !isXhsNote;
  placeCommentSection(commerce, isWork);
  syncTaskCenter();
  if (weibo) {
    const post = weiboPageData?.post;
    const records = weiboPageData?.records || [];
    const isPost = scope === "post";
    const recognition = isPost && post ? RecognitionState?.weiboPost(post, {
      currentSourceId: currentPage?.postId
    }) : RecognitionState?.socialCollection("weibo", records, {
      selectedCount: weiboSelectedIds.size,
      contextId: currentPage?.profileId,
      keyword: currentPage?.keyword
    });
    const listBadge = scope === "profile" ? "微博主页" : scope === "search" ? "微博搜索" : "微博首页";
    setBadge(isPost ? post ? "当前微博" : "识别中" : listBadge, post || records.length ? "ok" : "neutral");
    ui.pageTitle.textContent = isPost ? post?.title || currentPage.title || "当前微博"
      : scope === "profile" ? weiboPageData?.profile?.displayName || currentPage.title || "当前微博主页"
        : scope === "search" ? currentPage.keyword ? `搜索结果：${currentPage.keyword}` : currentPage.title || "微博搜索结果"
          : currentPage.title || "微博首页信息流";
    ui.pageHint.textContent = isPost
      ? [post?.authorName, post?.publishedAtText, recognition?.summary].filter(Boolean).join(" · ") || "正在识别微博资料"
      : `${recognition?.summary || `当前找到 ${records.length} 条微博`} · 仅整理页面已加载内容`;
    if (isPost) {
      refreshWeiboPageIcon([post?.cover?.url, post?.images?.[0]?.url, post?.authorAvatarUrl]).catch(() => {});
    } else if (scope === "profile") {
      refreshWeiboProfilePageIcon(weiboPageData?.profile?.avatarUrl || "").catch(() => {});
    } else {
      // 首页和搜索结果属于混合作者、混合内容的集合，没有任何一条微博
      // 可以代表整个页面。页面级图标固定使用中性品牌图，避免把首条内容
      // 或上一个页面的头像错误继承给全部列表行。
      refreshWeiboPageIcon([]).catch(() => {});
    }
    renderWeiboPage();
  } else if (xhs) {
    const note = xhsPageData?.note;
    const records = xhsPageData?.records || [];
    const isNote = scope === "note";
    const recognition = isNote && note ? RecognitionState?.xiaohongshuNote(note, {
      currentSourceId: currentPage?.noteId
    }) : RecognitionState?.socialCollection("xiaohongshu", records, {
      selectedCount: xhsSelectedIds.size,
      contextId: currentPage?.profileId,
      keyword: currentPage?.keyword
    });
    setBadge(isNote ? note ? "当前笔记" : "识别中" : scope === "profile" ? "小红书主页" : "小红书搜索", note || records.length ? "ok" : "neutral");
    ui.pageTitle.textContent = isNote ? note?.title || currentPage.title || "当前小红书笔记"
      : scope === "profile" ? xhsPageData?.profile?.displayName || currentPage.title || "当前小红书主页"
        : currentPage.keyword ? `搜索结果：${currentPage.keyword}` : currentPage.title || "小红书搜索结果";
    ui.pageHint.textContent = isNote
      ? [note?.authorName, note?.publishedAtText, recognition?.summary].filter(Boolean).join(" · ") || "正在识别笔记资料"
      : scope === "search"
        ? `${recognition?.summary || `当前找到 ${records.length} 条笔记`} · ${XiaohongshuModel.searchFilterSummary(xhsPageData?.search || {})}`
        : `${recognition?.summary || `当前找到 ${records.length} 条笔记`} · 仅整理页面已加载内容`;
    setPageIcon(isNote
      ? [note?.images?.[0]?.url, note?.previewUrl]
      : scope === "profile"
        ? [xhsPageData?.profile?.avatarUrl]
        : [records.find((row) => row.coverUrl)?.coverUrl]
    , "xiaohongshu");
    renderXhsPage();
  } else if (commerce) {
    setBadge(`${TmallModel.platformLabel(currentPage)}商品`, "ok");
    ui.pageTitle.textContent = tmallProduct?.title || currentPage.title || `商品 ${currentPage.itemId}`;
    ui.pageHint.textContent = [tmallProduct?.shopName, `商品ID ${currentPage.itemId}`].filter(Boolean).join(" · ")
      || "商品资料、用户评价和问大家可分别下载";
    setPageIcon([
      tmallProduct?.media?.images?.find((row) => row.kind === "main_image")?.url,
      tmallProduct?.media?.images?.find((row) => row.kind === "detail_image")?.url
    ], "commerce");
    const mainCount = tmallProduct?.media?.images?.filter((row) => row.kind === "main_image").length || 0;
    const videoCount = tmallProduct?.media?.videos?.length || 0;
    const tmallRecognition = tmallProduct ? RecognitionState?.tmallProduct(tmallProduct) : null;
    if (tmallProduct) renderTmallScopeSummary();
    if (!renderTmallSkuProgress()) {
      ui.tmallAssetBadge.textContent = tmallProduct
        ? `${tmallRecognition?.download?.status === "partial" ? "部分资料" : "当前规格"} · ${mainCount}图${videoCount ? ` · ${videoCount}视频` : ""}`
        : "等待页面数据";
    }
  } else if (isWork) {
    const workRecognition = work && currentPlatform === "tiktok"
      ? RecognitionState?.tiktokWork(work, { currentSourceId: currentPage?.awemeId })
      : work ? RecognitionState?.douyinWork(work, { requireNetwork: true }) : null;
    setBadge(work ? "当前作品" : "读取中", work ? "ok" : "neutral");
    ui.pageTitle.textContent = work?.title || "正在读取当前作品";
    ui.pageHint.textContent = work
      ? [work.author, work.createTime?.slice(0, 10) || work.publishTimeText, workRecognition?.summary].filter(Boolean).join(" · ")
        || "可以下载作品内容、作品数据和一级评论"
      : "正在确认画面中的作品，请稍候";
    setPageIcon(work?.coverCandidates || []);
  } else if (scope === "creator") {
    setBadge("达人主页", "ok");
    ui.pageTitle.textContent = currentPage.profileDisplayName || currentPage.title || "当前达人主页";
    ui.pageHint.textContent = `当前找到 ${works.length} 条作品`;
    setPageIcon([currentPage.profileAvatarUrl]);
  } else if (scope === "search") {
    const entity = currentPlatform === "douyin" ? currentPage.searchCreatorEntity : null;
    if (entity) {
      setBadge("发现达人", "ok");
      ui.pageTitle.textContent = entity.nickname || `搜索结果：${currentPage.keyword || "达人"}`;
      ui.pageHint.textContent = "请进入达人主页后采集；当前页下方的综合结果不会混入达人作品。";
      ui.refreshPage.textContent = "进入达人主页";
      ui.refreshPage.dataset.navigateUrl = entity.profileUrl || "";
      setPageIcon("");
    } else if (currentPage?.resultType === "user") {
      setBadge("用户结果", "ok");
      ui.pageTitle.textContent = `用户搜索：${currentPage.keyword || ""}`;
      ui.pageHint.textContent = "请选择目标达人并进入主页后采集作品。";
      setPageIcon("");
    } else if (currentPage?.resultType === "live") {
      setBadge("直播结果", "warn");
      ui.pageTitle.textContent = `直播搜索：${currentPage.keyword || ""}`;
      ui.pageHint.textContent = "直播结果不进入作品批量下载，请切回综合或视频。";
      setPageIcon("");
    } else {
      setBadge("搜索结果", "ok");
      ui.pageTitle.textContent = currentPage.keyword ? `搜索结果：${currentPage.keyword}` : currentPage.title || `${platformName} 搜索结果`;
      ui.pageHint.textContent = douyinSearchRecognitionHint();
      setPageIcon(works.find((item) => item.coverCandidates?.length)?.coverCandidates || []);
    }
  } else if (scope === "feed") {
    setBadge(`${platformName}首页`, "ok");
    ui.pageTitle.textContent = currentPage.title || `当前${platformName}首页`;
    ui.pageHint.textContent = `当前找到 ${works.length} 条作品 · 可选择页面已加载内容`;
    setPageIcon(works.find((item) => item.coverCandidates?.length)?.coverCandidates || []);
  } else if (currentPage) {
    setBadge("暂不支持", "warn");
    ui.pageTitle.textContent = "当前页面暂不支持";
    ui.pageHint.textContent = isContentPlatform
      ? "请进入作品详情、达人主页或搜索结果页"
      : "请进入抖音、TikTok、小红书、天猫/淘宝或微博的受支持页面";
  } else {
    setBadge("需要处理", "error");
    ui.pageTitle.textContent = "暂未找到可下载内容";
    ui.pageHint.textContent = "请打开抖音、TikTok、小红书或微博的作品/主页页，或天猫/淘宝商品详情页";
    setPageIcon("");
  }
  renderPageIdentity();
  updateButtons();
}

function renderWorks() {
  workListRenderSignature = workRenderSignature(works);
  const work = currentWork();
  const representative = currentPage?.awemeId
    ? work
    : works.find((item) => item.coverCandidates?.length) || null;
  if (currentPlatform === "douyin" || currentPlatform === "tiktok") {
    setPageIcon(pageScope() === "creator"
      ? [currentPage?.profileAvatarUrl]
      : representative?.coverCandidates || []);
  }
  if (currentPage?.awemeId) {
    const workRecognition = work
      ? currentPlatform === "tiktok"
        ? RecognitionState?.tiktokWork(work, { currentSourceId: currentPage?.awemeId })
        : RecognitionState?.douyinWork(work, { requireNetwork: true })
      : null;
    const isTiktokWork = currentPlatform === "tiktok";
    if (ui.singleSectionLabel) ui.singleSectionLabel.textContent = isTiktokWork ? "当前 TikTok 作品" : "当前作品";
    if (ui.singleSectionTitle) ui.singleSectionTitle.textContent = "下载作品资料";
    const bundleTitle = ui.singleBundle?.querySelector("strong");
    if (bundleTitle) bundleTitle.textContent = !work ? "等待识别作品" : bundleLabel(workRecognition, "作品");
    if (!work) {
      ui.singleAssetBadge.textContent = "读取中";
      ui.singleAssetBadge.dataset.state = "blocked";
    } else {
      setRecognitionState(ui.singleAssetBadge, workRecognition);
      const workParts = [
        work.type === "图文" && work.imageCandidates?.length ? `${work.imageCandidates.length}张图片` : work.type === "视频" && work.videoVariants?.length ? "视频" : "",
        work.coverCandidates?.length ? "封面" : "",
        work.musicCandidates?.length ? "音频" : "",
        "发布文案"
      ].filter(Boolean);
      if (ui.singleBundleHint) ui.singleBundleHint.textContent = workParts.join(" · ");
    }
    const commerce = currentPlatform === "douyin"
      ? CommerceModel?.normalizeObservation(work?.commerce || {})
      : null;
    const products = commerce?.products || [];
    const product = products.find((item) => item.observationStatus === "detail_observed") || products[0] || null;
    const anchor = currentPlatform === "douyin" ? work?.commerceAnchor : null;
    const visibleCommerce = Boolean(product || (anchor && /^visible_/.test(anchor.status || "")));
    const hasDetail = product?.observationStatus === "detail_observed";
    const productRecognition = product?.recognitionState || (product ? RecognitionState?.douyinProduct(product) : null);
    ui.singleCommerceAnchor.hidden = !visibleCommerce;
    if (visibleCommerce) {
      ui.singleCommerceName.textContent = product?.title || product?.shortTitle || anchor?.displayName || "页面展示的商品";
      if (hasDetail) {
        ui.singleCommerceState.textContent = productRecognition?.summary || "商品详情已读取";
        ui.singleCommerceCollect.textContent = "重新读取商品资料";
        ui.singleCommerceDownload.hidden = false;
        const commerceDownloadHint = ui.singleCommerceDownload.querySelector("small");
        if (commerceDownloadHint) {
          const deliveryNotes = [
            productRecognition?.modules?.sku?.status === "observed" ? "当前规格已确认" : "",
            productRecognition?.modules?.sku?.status === "partial" ? "当前规格待确认" : ""
          ].filter(Boolean);
          commerceDownloadHint.textContent = product.images?.length
            ? `商品资料与 ${product.images.length} 张图片${deliveryNotes.length ? ` · ${deliveryNotes.join(" · ")}` : ""}`
            : `商品信息清单${deliveryNotes.length ? ` · ${deliveryNotes.join(" · ")}` : "（当前商品卡未识别到图片）"}`;
        }
      } else {
        ui.singleCommerceState.textContent = "页面已展示商品入口，可按需读取公开商品资料";
        ui.singleCommerceCollect.textContent = "读取商品资料";
        ui.singleCommerceDownload.hidden = true;
      }
      const detailUrl = product?.detailUrl || anchor?.url || "";
      ui.singleCommerceLink.hidden = !detailUrl;
      if (detailUrl) ui.singleCommerceLink.href = detailUrl;
      else ui.singleCommerceLink.removeAttribute("href");
    } else {
      ui.singleCommerceName.textContent = "";
      ui.singleCommerceState.textContent = "";
      ui.singleCommerceCollect.textContent = "读取商品资料";
      ui.singleCommerceDownload.hidden = true;
      ui.singleCommerceLink.hidden = true;
      ui.singleCommerceLink.removeAttribute("href");
    }
  }

  const recognitionDebug = currentPage?.recognitionDebug || {};
  const organicDouyinSearch = currentPlatform !== "douyin" || pageScope() !== "search"
    || DouyinPageModel.isBatchSearch(currentPage);
  const pendingSearchCards = pageScope() === "search" && organicDouyinSearch && !works.length
    ? Number(recognitionDebug.cardCount || recognitionDebug.domVisualCount || 0)
    : 0;
  ui.foundCount.textContent = pendingSearchCards > 0
    ? `已检测 ${pendingSearchCards} 张卡片，正在读取作品编号`
    : `当前找到 ${works.length} 条作品`;
  ui.selectedCount.textContent = `已选择 ${selectedIds.size} 条`;
  if (pageScope() === "creator") ui.pageHint.textContent = `达人主页 · 当前找到 ${works.length} 条作品`;
  if (pageScope() === "search" && organicDouyinSearch) ui.pageHint.textContent = douyinSearchRecognitionHint();
  if (pageScope() === "feed") ui.pageHint.textContent = `抖音首页 · 当前找到 ${works.length} 条作品`;
  if (!works.length) {
    ui.workList.innerHTML = pendingSearchCards > 0
      ? '<p class="empty-state">正在读取当前可见作品的编号，请稍候。</p>'
      : '<p class="empty-state">请在页面向下滚动，让页面加载更多作品，然后点击“重新识别”。</p>';
    updateButtons();
    return;
  }
  const logoUrl = chrome.runtime.getURL("assets/brandbai-logo.png");
  const displayedWorks = pageScope() === "creator"
    ? works
    : WorkModel.selectCurrentRange(works, works.length);
  ui.workList.innerHTML = displayedWorks.map((item) => {
    const cover = safePreviewCandidate(item.coverCandidates || []);
    const authorLabel = item.author || "达人待补充";
    const timeLabel = item.createTime ? item.createTime.slice(0, 10) : item.publishTimeText || "时间待补充";
    const meta = `${authorLabel} · ${timeLabel}`;
    const showPinned = pageScope() === "creator" && item.isPinned;
    const selected = selectedIds.has(item.awemeId);
    return `<div class="work-row" data-aweme-id="${escapeHtml(item.awemeId)}">
      <button class="work-select-button" type="button" data-work-select data-aweme-id="${escapeHtml(item.awemeId)}" aria-pressed="${selected}" aria-label="${selected ? "取消选择" : "选择"}作品：${escapeHtml(item.title || item.awemeId)}，作者：${escapeHtml(authorLabel)}，编号：${escapeHtml(item.awemeId)}"></button>
      <img class="work-cover" src="${escapeHtml(cover)}" alt="作品缩略图" loading="lazy" referrerpolicy="no-referrer">
      <span class="work-copy"><span class="work-title" title="${escapeHtml(item.title || `作品 ${item.awemeId}`)}">${escapeHtml(item.title || `作品 ${item.awemeId}`)}</span><span class="work-meta">${escapeHtml(meta)}</span></span>
      <span class="work-type${showPinned ? " pinned" : ""}">${showPinned ? "置顶" : escapeHtml(item.type)}</span>
    </div>`;
  }).join("");
  for (const image of ui.workList.querySelectorAll("img.work-cover")) {
    image.addEventListener("error", () => { image.src = logoUrl; }, { once: true });
  }
  updateButtons();
}

function workRenderSignature(rows) {
  return JSON.stringify((rows || []).map((item) => [
    item.awemeId || "",
    item.title || "",
    item.author || "",
    item.createTime || "",
    item.commerceAnchor?.status || "",
    item.commerceAnchor?.displayName || "",
    item.commerceAnchor?.url || "",
    item.commerce?.status || "",
    item.commerce?.productCount || item.commerce?.products?.length || 0,
    item.commerce?.products?.[0]?.productKey || "",
    item.commerce?.products?.[0]?.title || "",
    item.commerce?.products?.[0]?.images?.length || 0,
    item.publishTimeText || "",
    item.type || "",
    item.availability || "",
    item.videoVariants?.length || 0,
    item.imageCandidates?.length || 0,
    item.coverCandidates?.length || 0,
    Boolean(item.isPinned),
    safePreviewUrl(item.coverCandidates?.[0])
  ]));
}

function renderXhsProject() {
  if (!ui.xhsProjectCard) return;
  const project = XiaohongshuModel.normalizeBusinessProject(xhsBusinessProject || {});
  const storageUsage = XiaohongshuModel.businessProjectStorageUsage(project);
  const keywords = new Set((project.snapshots || []).map((row) => row.keyword).filter(Boolean));
  ui.xhsProjectKeywordCount.textContent = String(keywords.size);
  ui.xhsProjectNoteCount.textContent = String(project.notes.length);
  ui.xhsProjectCreatorCount.textContent = String(project.creators.length);
  ui.xhsProjectState.textContent = project.notes.length
    ? storageUsage.blocked
      ? `约 ${storageUsage.mebibytes.toFixed(2)} MB · 请先导出`
      : storageUsage.warning
        ? `约 ${storageUsage.mebibytes.toFixed(2)} MB · 建议导出`
        : `${project.snapshots.length} 次页面快照`
    : "尚未加入笔记";
  ui.xhsProjectState.dataset.capacity = storageUsage.blocked ? "blocked" : storageUsage.warning ? "warning" : "normal";
  if (document.activeElement !== ui.xhsProjectName) ui.xhsProjectName.value = project.nameCustomized ? project.name : xhsProjectNameDraft;
  ui.xhsProjectName.placeholder = project.notes.length && !project.nameCustomized ? `自动：${project.name}` : "留空则按关键词与达人自动命名";
}

function renderXhsPage() {
  if (!ui.xhsSection || !isXhsPage()) return;
  const scope = pageScope();
  const isNote = scope === "note";
  const records = xhsPageData?.records || [];
  const note = xhsPageData?.note || null;
  ui.xhsNoteActions.hidden = !isNote;
  ui.xhsListActions.hidden = isNote;
  ui.xhsSectionTitle.textContent = isNote ? "下载笔记资料" : scope === "profile" ? "整理主页笔记" : "整理搜索结果";
  if (isNote) {
    const recognition = note ? RecognitionState?.xiaohongshuNote(note, {
      currentSourceId: currentPage?.noteId
    }) : null;
    setRecognitionState(ui.xhsAssetBadge, recognition);
    const bundleTitle = ui.xhsBundle?.querySelector("strong");
    if (bundleTitle) bundleTitle.textContent = bundleLabel(recognition, "笔记");
    ui.xhsSection.dataset.recognition = recognition?.download?.status || "blocked";
    if (ui.xhsBundleHint) ui.xhsBundleHint.textContent = note ? socialAssetHint(recognition, {
      imageCount: note.images?.length,
      videoCount: note.videos?.length,
      dataText: "正文与公开数据"
    }) : "正在读取正文与素材";
    ui.xhsNoteBoundary.textContent = note?.hasBlobVideo && !note?.videos?.length
      ? "当前视频只提供临时播放地址，资料包会记录为未完整获取；评论为独立任务。"
      : "笔记资料包包含素材与数据；评论为下方独立任务。";
    updateButtons();
    return;
  }
  const collectionRecognition = RecognitionState?.socialCollection("xiaohongshu", records, {
    selectedCount: xhsSelectedIds.size,
    contextId: currentPage?.profileId,
    keyword: currentPage?.keyword
  });
  ui.xhsAssetBadge.textContent = collectionRecognition?.summary || `${records.length}条笔记已识别`;
  ui.xhsAssetBadge.dataset.state = collectionRecognition?.download?.status || "blocked";
  ui.xhsSection.dataset.recognition = collectionRecognition?.download?.status || "blocked";
  ui.xhsFoundCount.textContent = `当前找到 ${records.length} 条笔记`;
  ui.xhsSelectedCount.textContent = `已选择 ${xhsSelectedIds.size} 条`;
  ui.xhsRecentSelector.hidden = scope !== "profile";
  ui.xhsSelectPinnedRecent.hidden = scope !== "profile";
  const validIds = new Set(records.map((row) => row.noteId));
  for (const id of Array.from(xhsSelectedIds)) if (!validIds.has(id)) {
    xhsSelectedIds.delete(id);
    xhsSelectionReasons.delete(id);
  }
  if (!records.length) {
    ui.xhsRecordList.innerHTML = '<p class="empty-state">请先在页面向下滚动，让小红书加载笔记后重新识别。</p>';
  } else {
    const logoUrl = chrome.runtime.getURL("assets/brandbai-logo.png");
    ui.xhsRecordList.innerHTML = records.map((row) => `<label class="work-row">
      <input type="checkbox" data-xhs-note-id="${escapeHtml(row.noteId)}" aria-label="选择笔记：${escapeHtml(row.title || row.noteId)}，作者：${escapeHtml(row.authorName || "待补充")}，编号：${escapeHtml(row.noteId)}" ${xhsSelectedIds.has(row.noteId) ? "checked" : ""}>
      <img class="work-cover portrait-cover" src="${escapeHtml(safePreviewUrl(row.coverUrl, "xiaohongshu"))}" alt="笔记缩略图" loading="lazy" referrerpolicy="no-referrer">
      <span class="work-copy"><span class="work-title" title="${escapeHtml(row.title || `笔记 ${row.noteId}`)}">${escapeHtml(row.title || `笔记 ${row.noteId}`)}</span><span class="work-meta">${escapeHtml([row.authorName, row.publishedAtText, row.noteType].filter(Boolean).join(" · "))}</span></span>
      <span class="work-type${row.isPinned ? " pinned" : ""}">${row.isPinned ? "置顶" : escapeHtml(row.noteType || "笔记")}</span>
    </label>`).join("");
    for (const checkbox of ui.xhsRecordList.querySelectorAll("input[data-xhs-note-id]")) {
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) {
          xhsSelectedIds.add(checkbox.dataset.xhsNoteId);
          xhsSelectionReasons.set(checkbox.dataset.xhsNoteId, "手动选择");
        } else {
          xhsSelectedIds.delete(checkbox.dataset.xhsNoteId);
          xhsSelectionReasons.delete(checkbox.dataset.xhsNoteId);
        }
        renderXhsPage();
      });
    }
    for (const image of ui.xhsRecordList.querySelectorAll("img.work-cover")) image.addEventListener("error", () => { image.src = logoUrl; }, { once: true });
  }
  ui.xhsListSummary.textContent = xhsSelectedIds.size
    ? `将下载 ${xhsSelectedIds.size} 条笔记在列表页可见的封面，并生成对应数据清单。`
    : "请选择要整理的笔记。";
  ui.xhsListBundle.textContent = xhsSelectedIds.size ? `下载列表资料（${xhsSelectedIds.size}条）` : "下载列表资料";
  ui.xhsListData.textContent = xhsSelectedIds.size ? `导出笔记数据（${xhsSelectedIds.size}条）` : "导出笔记数据";
  renderXhsProject();
  updateButtons();
}

function renderWeiboPage() {
  if (!ui.weiboSection || !isWeiboPage()) return;
  const scope = pageScope();
  const isPost = scope === "post";
  const listScene = scope === "profile" ? {
    sectionTitle: "整理账号主页", source: "主页列表", download: "下载主页资料", range: "置顶＋最近", aria: "最近微博数量"
  } : scope === "search" ? {
    sectionTitle: "整理搜索结果", source: "搜索结果页", download: "下载搜索资料", range: "当前结果前", aria: "搜索结果微博数量"
  } : {
    sectionTitle: "整理首页信息流", source: "首页信息流", download: "下载首页资料", range: "当前列表前", aria: "首页微博数量"
  };
  const records = weiboPageData?.records || [];
  const post = weiboPageData?.post || null;
  ui.weiboPostActions.hidden = !isPost;
  ui.weiboProfileActions.hidden = isPost;
  ui.weiboSectionTitle.textContent = isPost ? "下载微博资料" : listScene.sectionTitle;
  if (isPost) {
    const recognition = post ? RecognitionState?.weiboPost(post, {
      currentSourceId: currentPage?.postId
    }) : null;
    setRecognitionState(ui.weiboAssetBadge, recognition);
    const bundleTitle = ui.weiboBundle?.querySelector("strong");
    if (bundleTitle) bundleTitle.textContent = bundleLabel(recognition, "微博");
    ui.weiboSection.dataset.recognition = recognition?.download?.status || "blocked";
    if (ui.weiboBundleHint) ui.weiboBundleHint.textContent = post ? socialAssetHint(recognition, {
      imageCount: post.images?.length,
      videoCount: post.videos?.length,
      dataText: "正文与公开数据"
    }) : "正在读取正文与素材";
    ui.weiboPostBoundary.textContent = post?.hasBlobVideo && !post?.videos?.length
      ? "当前视频只提供临时播放地址，资料包会记录为未完整获取；评论为独立下载。"
      : "评论下载只保存当前可见一级评论，不主动展开回复。";
    updateButtons();
    return;
  }
  const collectionRecognition = RecognitionState?.socialCollection("weibo", records, {
    selectedCount: weiboSelectedIds.size,
    contextId: currentPage?.profileId,
    keyword: currentPage?.keyword
  });
  ui.weiboAssetBadge.textContent = collectionRecognition?.summary || `${records.length}条微博已识别`;
  ui.weiboAssetBadge.dataset.state = collectionRecognition?.download?.status || "blocked";
  ui.weiboSection.dataset.recognition = collectionRecognition?.download?.status || "blocked";
  updateWeiboPreviewBadge();
  const rangeLabel = ui.weiboRecentN?.previousElementSibling;
  if (rangeLabel) rangeLabel.textContent = listScene.range;
  if (ui.weiboRecentN) ui.weiboRecentN.setAttribute("aria-label", listScene.aria);
  ui.weiboFoundCount.textContent = `当前找到 ${records.length} 条微博`;
  ui.weiboSelectedCount.textContent = `已选择 ${weiboSelectedIds.size} 条`;
  const validIds = new Set(records.map((row) => row.postId));
  for (const id of Array.from(weiboSelectedIds)) if (!validIds.has(id)) weiboSelectedIds.delete(id);
  if (!records.length) {
    ui.weiboRecordList.innerHTML = `<p class="empty-state">当前${escapeHtml(listScene.source)}尚未识别到微博，请等待页面加载或向下滚动后重新识别。</p>`;
  } else {
    const logoUrl = chrome.runtime.getURL("assets/brandbai-logo.png");
    const recordFallbackUrl = scope === "profile" ? (weiboPageIconObjectUrl || logoUrl) : logoUrl;
    ui.weiboRecordList.innerHTML = records.map((row) => {
      const initialPreviewUrl = row.coverUrl ? logoUrl : recordFallbackUrl;
      const previewAlt = row.coverUrl ? "微博内容缩略图" : scope === "profile" ? "微博账号头像" : "微博内容暂无缩略图";
      return `<label class="work-row">
      <input type="checkbox" data-weibo-post-id="${escapeHtml(row.postId)}" aria-label="选择微博：${escapeHtml(row.bodyPreview || row.postId)}，作者：${escapeHtml(row.authorName || "待补充")}，编号：${escapeHtml(row.postId)}" ${weiboSelectedIds.has(row.postId) ? "checked" : ""}>
      <img class="work-cover${row.coverUrl ? " landscape-cover" : " avatar-cover"}" data-weibo-cover-src="${escapeHtml(row.coverUrl || "")}" src="${escapeHtml(initialPreviewUrl)}" data-fallback-src="${escapeHtml(recordFallbackUrl)}" alt="${escapeHtml(previewAlt)}" loading="lazy" referrerpolicy="no-referrer">
      <span class="work-copy"><span class="work-title" title="${escapeHtml(row.bodyPreview || `微博 ${row.postId}`)}">${escapeHtml(row.bodyPreview || `微博 ${row.postId}`)}</span><span class="work-meta">${escapeHtml([row.authorName, row.publishedAtText, row.postType].filter(Boolean).join(" · "))}</span></span>
      <span class="work-type${row.isPinned ? " pinned" : ""}">${row.isPinned ? "置顶" : escapeHtml(row.postType || "微博")}</span>
    </label>`;
    }).join("");
    for (const checkbox of ui.weiboRecordList.querySelectorAll("input[data-weibo-post-id]")) {
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) weiboSelectedIds.add(checkbox.dataset.weiboPostId);
        else weiboSelectedIds.delete(checkbox.dataset.weiboPostId);
        renderWeiboPage();
      });
    }
    for (const image of ui.weiboRecordList.querySelectorAll("img.work-cover")) image.addEventListener("error", () => {
      const source = WeiboModel.safeMediaUrl(image.dataset.weiboCoverSrc || "");
      if (source) {
        weiboRecordCoverObjectUrls.delete(source);
        weiboRecordCoverFailures.set(source, "浏览器无法解码该微博缩略图");
        updateWeiboPreviewBadge();
      }
      const fallback = image.dataset.fallbackSrc || logoUrl;
      image.src = image.src === fallback ? logoUrl : fallback;
    }, { once: true });
    for (const image of ui.weiboRecordList.querySelectorAll("img[data-weibo-cover-src]")) {
      hydrateWeiboRecordCover(image).catch(() => {});
    }
    updateWeiboPreviewBadge();
  }
  ui.weiboListSummary.textContent = weiboSelectedIds.size
    ? `将下载 ${weiboSelectedIds.size} 条微博在${listScene.source}可见的封面，并生成对应数据清单。`
    : "请选择要整理的微博。";
  ui.weiboListBundle.textContent = weiboSelectedIds.size ? `${listScene.download} · ${weiboSelectedIds.size} 条` : listScene.download;
  ui.weiboListData.textContent = weiboSelectedIds.size ? `导出微博数据 · ${weiboSelectedIds.size} 条` : "导出微博数据";
  updateButtons();
}

function renderXhsCommentTask(task) {
  currentTask = task || null;
  const note = xhsPageData?.note || null;
  const count = Number(task?.commentCount || task?.comments?.length || 0);
  const declaredText = String(task?.declaredCommentText || note?.metrics?.comments || "").trim();
  const declaredCount = Number(task?.declaredCommentCount || 0);
  const status = task?.status === "stopped" ? "paused" : task?.status;
  const running = status === "running";
  const paused = status === "paused";
  const finished = status === "finished";
  const failed = status === "failed";
  const limited = task?.completeness === "partial_limit_sample";
  const currentLoaded = task?.completeness === "partial_current_loaded";
  ui.commentSection.querySelector(".section-label").textContent = "小红书评论下载";
  ui.sourceIdLabel.textContent = "笔记ID";
  ui.responseLabel.textContent = "本次读取次数";
  ui.domLabel.textContent = "页面显示评论";
  ui.commentSection.dataset.status = !task ? "idle" : finished ? "finished" : (failed || status === "interrupted") ? "interrupted" : paused ? "paused" : running ? "running" : "idle";
  ui.commentSection.setAttribute("aria-busy", String(running));
  ui.commentCount.textContent = `${count} 条`;
  ui.workId.textContent = task?.noteId || note?.noteId || "—";
  ui.taskStatus.textContent = task ? (STATUS_LABELS[status] || status || "未知") : "尚未开始";
  ui.responseCount.textContent = String(task?.rounds || 0);
  ui.domCount.textContent = declaredCount ? `${declaredCount} 条` : declaredText || "页面未明确显示";
  ui.completeness.textContent = !task
    ? "—"
    : currentLoaded ? "仅本次页面已加载范围，不代表全部评论"
    : limited
      ? `已完成前 ${task.limit} 条，不代表全部评论`
      : COMPLETENESS_LABELS[task.completeness] || task.completeness || "—";
  ui.progressBar.className = `progress-bar ${running ? "running" : finished ? "finished" : (failed || status === "interrupted") ? "interrupted" : paused ? "paused" : ""}`;
  ui.startButton.hidden = running;
  ui.stopButton.hidden = !running;
  ui.commentDismiss.hidden = !finished;
  ui.exportButton.textContent = finished ? "导出评论明细" : "导出已有评论";
  if (ui.xhsCommentLimit) {
    ui.xhsCommentLimit.value = "0";
    ui.xhsCommentLimit.disabled = running;
  }
  if (!task) {
    ui.commentStateTitle.textContent = "整理当前已加载评论";
    ui.commentStateHint.textContent = declaredText
      ? `页面显示 ${declaredText} 条评论；实际保存数量以当前页面可访问结果为准。`
      : "获取当前页面可访问的公开一级评论。";
    ui.progressDetail.textContent = "请先手动展开评论；本次只读取已加载内容，评论单独导出。";
    ui.startButton.textContent = "读取当前已加载评论";
  } else if (running) {
    ui.commentStateTitle.textContent = "正在下载小红书一级评论";
    ui.commentStateHint.textContent = `已保存 ${count} 条${declaredText ? ` · 页面显示 ${declaredText} 条` : ""}`;
    ui.progressDetail.textContent = "正在读取当前已加载评论并合并已有记录，不会自动滚动。";
  } else if (finished) {
    ui.commentStateTitle.textContent = currentLoaded ? "本次已加载评论已读取" : limited ? "所选评论范围已完成" : "当前可见评论已加载到底";
    ui.commentStateHint.textContent = `已保存 ${count} 条${declaredText ? ` · 页面显示 ${declaredText} 条` : ""}`;
    ui.progressDetail.textContent = "可先导出已有评论；手动加载更多后再次读取，按评论编号合并去重。";
    ui.startButton.textContent = "读取新增已加载评论";
  } else if (paused) {
    ui.commentStateTitle.textContent = "评论下载已暂停";
    ui.commentStateHint.textContent = `已保存 ${count} 条，可继续下载或导出已有评论`;
    ui.progressDetail.textContent = "继续时按评论 ID 自动去重；暂停期间进度保留在本机。";
    ui.startButton.textContent = "读取当前已加载评论";
  } else {
    ui.commentStateTitle.textContent = "评论下载暂时中断";
    ui.commentStateHint.textContent = count ? `已保存 ${count} 条，可继续尝试或先导出` : "当前页面尚未生成可导出的一级评论";
    ui.progressDetail.textContent = task?.completeness === "partial_storage_limit"
      ? "请先导出已有评论，再删除记录后新建任务。"
      : "请检查当前笔记页；手动加载后可再次读取，已有记录会合并去重。";
    ui.startButton.textContent = "读取当前已加载评论";
  }
  updateButtons();
}

function matchesCurrentDouyinCommentPage(identity) {
  return currentPlatform === "douyin"
    && currentTab?.id === identity?.tabId
    && Boolean(identity?.awemeId)
    && String(currentPage?.awemeId || "") === String(identity.awemeId);
}

function canRenderCommentTaskUpdate(task) {
  if (!task || task.tabId !== currentTab?.id) return false;
  if (currentPlatform !== "douyin") return true;
  if (!matchesCurrentDouyinCommentPage(task) || !task.id || retiredDouyinCommentTaskIds.has(task.id)) return false;
  if (douyinCommentMutation && (douyinCommentMutation.kind === "clearing" || douyinCommentMutation.taskId !== task.id)) return false;
  return !currentTask?.id || currentTask.id === task.id;
}

function renderTask(task) {
  if (isXhsPage() && pageScope() === "note") {
    renderXhsCommentTask(task);
    return;
  }
  currentTask = task || null;
  const commerce = isCommercePage();
  const qaTask = commerce && currentTask?.taskKind === "qa";
  const noun = qaTask ? "问答" : commerce ? "评价" : "评论";
  if (ui.sourceIdLabel) ui.sourceIdLabel.textContent = commerce ? "商品编号" : "作品编号";
  if (ui.responseLabel) ui.responseLabel.textContent = commerce ? "滚动加载次数" : "已读取分页";
  if (ui.domLabel) ui.domLabel.textContent = qaTask ? "已保存展示回答" : commerce ? "平台折叠提示" : "页面补充记录";
  ui.commentSection.querySelector(".section-label").textContent = qaTask ? "问大家下载" : commerce ? "评价下载" : "评论下载";
  if (!currentTask) {
    if (ui.commentDismiss) ui.commentDismiss.hidden = true;
    ui.commentSection.dataset.status = "idle";
    ui.commentSection.setAttribute("aria-busy", "false");
    ui.commentStateTitle.textContent = commerce
      ? (tmallReviewReady?.ready ? "全部评价已打开" : "请先打开全部评价")
      : "下载当前作品评论";
    ui.commentStateHint.textContent = commerce
      ? (tmallReviewReady?.ready
        ? "现在可以开始下载当前页面可访问的评价与追评。"
        : "请在商品页点击“查看全部评价”，否则页面通常只提供 2 条预览评价。")
      : "获取当前页面可访问的一级评论。";
    ui.taskStatus.textContent = "尚未开始";
    ui.commentCount.textContent = "0 条";
    ui.workId.textContent = commerce ? currentPage?.itemId || "—" : currentPage?.awemeId || "—";
    ui.completeness.textContent = "—";
    ui.responseCount.textContent = "0";
    ui.domCount.textContent = "0";
    ui.progressBar.className = "progress-bar";
    ui.progressBar.style.width = "";
    ui.progressDetail.textContent = commerce && !tmallReviewReady?.ready
      ? "点击下方按钮会帮你定位页面上的“查看全部评价”。"
      : "开始后会自动保存进度。";
    ui.startButton.textContent = commerce && !tmallReviewReady?.ready
      ? (tmallReviewGuided ? "已定位，打开后点此检查" : "定位“查看全部评价”")
      : "开始下载";
    ui.startButton.hidden = false;
    ui.stopButton.hidden = true;
    ui.exportButton.textContent = commerce ? "导出当前评价" : "导出当前评论";
    updateButtons();
    return;
  }
  const count = Number(qaTask ? currentTask.questionCount : commerce ? currentTask.reviewCount : currentTask.commentCount) || 0;
  const answerCount = Number(currentTask.answerCount || 0);
  const totalHint = Number(currentTask.totalHint || 0);
  const status = currentTask.status === "stopped" ? "paused" : currentTask.status;
  const previewOnly = commerce && !qaTask && currentTask.completeness === "complete_visible_panel_exhausted"
    && count <= 2 && tmallReviewReady?.ready === false;
  const completionClaim = ["complete_source_visible", "complete_visible_panel_exhausted", "complete_visible_qa_exhausted"].includes(currentTask.completeness);
  const zeroCommentConflict = currentPlatform === "douyin" && count === 0 && completionClaim
    && [currentTask.pageCommentCount, currentTask.panelCommentCount, currentTask.loadedFirstLevelCount, totalHint, currentWork()?.commentCount]
      .some((value) => Number(value) > 0);
  const complete = status === "finished" && completionClaim && !previewOnly && !zeroCommentConflict;
  const running = status === "running";
  const paused = status === "paused";
  const failed = status === "failed" || zeroCommentConflict;
  const interrupted = status === "interrupted" || previewOnly;
  if (ui.commentDismiss) ui.commentDismiss.hidden = !complete;
  ui.commentSection.dataset.status = complete ? "finished" : (interrupted || failed) ? "interrupted" : paused ? "paused" : running ? "running" : "idle";
  ui.commentSection.setAttribute("aria-busy", String(running));
  ui.taskStatus.textContent = zeroCommentConflict ? STATUS_LABELS.failed : STATUS_LABELS[currentTask.status] || currentTask.status || "未知";
  ui.commentCount.textContent = qaTask
    ? `${count}${totalHint ? `/${totalHint}` : ""} 问`
    : `${count} 条`;
  ui.workId.textContent = commerce ? currentTask.itemId || "—" : currentTask.awemeId || "—";
  ui.completeness.textContent = zeroCommentConflict
    ? "页面仍有评论，本次未读取成功"
    : previewOnly
    ? COMPLETENESS_LABELS.partial_preview_only
    : COMPLETENESS_LABELS[currentTask.completeness] || currentTask.completeness || "—";
  ui.responseCount.textContent = String(commerce ? currentTask.scrollActions || 0 : currentTask.responseCount || 0);
  ui.domCount.textContent = qaTask
    ? `${answerCount} 条`
    : commerce
    ? (currentTask.foldedCount ? `${currentTask.foldedCount} 条` : "未读取到")
    : String(currentTask.domFallbackCount || 0);
  const determinateProgress = qaTask && totalHint > 0;
  const progressPercent = determinateProgress
    ? Math.min(complete ? 100 : 99, Math.max(0, Math.round((count / totalHint) * 100)))
    : 0;
  ui.progressBar.className = `progress-bar ${running ? "running" : complete ? "finished" : (interrupted || failed) ? "interrupted" : paused ? "paused" : ""}${determinateProgress ? " determinate" : ""}`;
  ui.progressBar.style.width = determinateProgress ? `${progressPercent}%` : "";
  ui.startButton.hidden = running;
  ui.stopButton.hidden = !running;
  if (running) {
    ui.commentStateTitle.textContent = `正在下载${noun}`;
    ui.commentStateHint.textContent = qaTask
      ? `已保存 ${count} 个问题、${answerCount} 条展示回答 · 进度已保存`
      : `已获取 ${count} 条 · 进度已保存`;
    ui.progressDetail.textContent = qaTask
      ? `正在滚动加载问题${totalHint ? `，当前约 ${progressPercent}%` : ""}；每题只保存当前展示的一条回答。`
      : commerce ? "正在滚动加载更多评价，请保持当前商品页打开。" : "正在加载更多评论，请保持当前作品页面打开。";
  } else if (complete) {
    ui.commentStateTitle.textContent = `${noun}下载已完成`;
    ui.commentStateHint.textContent = qaTask
      ? `已保存 ${count} 个问题、${answerCount} 条当前展示回答`
      : `已获取当前页面可访问的 ${count} 条${noun}`;
    ui.progressDetail.textContent = qaTask
      ? "当前可见问题列表已经加载到底；未点击“查看全部回答”。"
      : commerce ? "当前可见评价面板已经加载到底。" : "当前页面的一级评论已经加载到底。";
    ui.startButton.textContent = "重新下载";
    ui.exportButton.textContent = qaTask ? "导出问答明细" : commerce ? "导出评价明细" : "导出评论明细";
  } else if (failed) {
    ui.commentStateTitle.textContent = `${noun}下载未完成`;
    ui.commentStateHint.textContent = count ? `已保存 ${count} 条，但当前页面未能继续加载` : "当前页面没有生成可导出的一级评论";
    ui.progressDetail.textContent = zeroCommentConflict
      ? "页面显示仍有评论，但本次没有读取到有效一级评论；请重新读取，仍失败时请刷新原作品页后再试。"
      : currentTask.doneReason === "comment_surface_unavailable"
      ? "未识别到评论面板；请刷新作品页后重新尝试。"
      : "评论面板已打开，但没有读取到有效一级评论。";
    ui.startButton.textContent = zeroCommentConflict ? "重新读取" : "重新尝试";
    ui.exportButton.textContent = qaTask ? "导出当前问答" : commerce ? "导出当前评价" : "导出当前评论";
  } else if (interrupted) {
    ui.commentStateTitle.textContent = `${noun}下载暂时中断`;
    ui.commentStateHint.textContent = previewOnly
      ? `当前只有 ${count} 条页面预览，请先打开“查看全部评价”`
      : `已保存 ${count} 条，可继续尝试或先导出`;
    ui.progressDetail.textContent = previewOnly ? "打开全部评价后，可以重新下载并自动去重。" : "已保存内容不会丢失。";
    ui.startButton.textContent = previewOnly
      ? (tmallReviewGuided ? "已定位，打开后点此检查" : "定位“查看全部评价”")
      : "继续下载";
    ui.exportButton.textContent = qaTask ? "导出当前问答" : commerce ? "导出当前评价" : "导出当前评论";
  } else {
    ui.commentStateTitle.textContent = `${noun}下载已暂停`;
    ui.commentStateHint.textContent = qaTask
      ? `已保存 ${count} 个问题、${answerCount} 条展示回答，可继续或先导出`
      : `已保存 ${count} 条，可继续下载或先导出`;
    ui.progressDetail.textContent = "暂停期间进度会保留。";
    ui.startButton.textContent = "继续下载";
    ui.exportButton.textContent = qaTask ? "导出当前问答" : commerce ? "导出当前评价" : "导出当前评论";
  }
  updateButtons();
}

function renderTmallQaAction() {
  if (!ui.tmallQa) return;
  const title = ui.tmallQa.querySelector("strong");
  const hint = ui.tmallQa.querySelector("small");
  if (tmallQaReady?.ready) {
    title.textContent = "下载问大家";
    hint.textContent = "每个问题只保存列表当前展示的一条回答";
  } else if (tmallQaGuided) {
    title.textContent = "已定位，打开后点此检查";
    hint.textContent = "请先在商品页点击橙框按钮";
  } else {
    title.textContent = "定位“查看全部问答”";
    hint.textContent = "打开问答列表后再下载";
  }
}

async function refreshTmallSurfaceStates() {
  if (!isCommercePage() || !currentTab?.id) return;
  const [reviewState, qaState, skuState] = await Promise.all([
    sendToTab({ type: "CHECK_TMALL_REVIEWS_READY" }).catch(() => null),
    sendToTab({ type: "CHECK_TMALL_QA_READY" }).catch(() => null),
    sendToTab({ type: "GET_TMALL_SKU_COLLECTION_STATE" }).catch(() => null)
  ]);
  const reviewChanged = Boolean(reviewState) && reviewState.ready !== tmallReviewReady?.ready;
  const qaChanged = Boolean(qaState) && qaState.ready !== tmallQaReady?.ready;
  if (reviewState) {
    tmallReviewReady = reviewState;
    if (reviewState.ready) tmallReviewGuided = false;
  }
  if (qaState) {
    tmallQaReady = qaState;
    if (qaState.ready) tmallQaGuided = false;
  }
  if (reviewChanged) renderTask(currentTask);
  if (qaChanged) renderTmallQaAction();
  if (skuState?.active && skuState.progress) {
    tmallSkuProgress = skuState.progress;
    renderTmallSkuProgress();
    updateButtons();
  }
}

function startCommerceSurfaceWatch() {
  clearInterval(commerceSurfaceTimer);
  commerceSurfaceTimer = setInterval(() => refreshTmallSurfaceStates().catch(() => {}), 900);
}

function updateButtons() {
  const accepted = ui.consent.checked;
  const work = currentWork();
  const hasSelection = selectedIds.size > 0;
  const selectedOptions = selectedDownloadOptions();
  const hasDownloadOption = [selectedOptions.video, selectedOptions.images, selectedOptions.cover, selectedOptions.audio, selectedOptions.caption].some(Boolean);
  const running = currentTask?.status === "running";
  const batchLocked = currentBatchJob && ["starting", "collecting", "running", "pausing", "paused", "exporting", "saving"].includes(currentBatchJob.status);
  const skuLocked = currentPlatform === "commerce" && (tmallPackageRequestActive || tmallSkuTaskActive());
  const commerceLocked = Boolean(batchLocked || skuLocked);
  for (const button of [ui.singleBundle, ui.singleMedia, ui.singleCover, ui.singleAudio, ui.singleCaption, ui.singleData]) {
    button.disabled = !accepted || !work || batchLocked;
  }
  const commerce = CommerceModel?.normalizeObservation(work?.commerce || {});
  const hasVisibleCommerce = currentPlatform === "douyin" && Boolean(
    commerce?.products?.length || /^visible_/.test(work?.commerceAnchor?.status || "")
  );
  const hasCommerceDetail = currentPlatform === "douyin" && Boolean(
    commerce?.products?.some((product) => product.observationStatus === "detail_observed")
  );
  if (ui.singleCommerceCollect) ui.singleCommerceCollect.disabled = !accepted || !work || !hasVisibleCommerce || Boolean(batchLocked);
  if (ui.singleCommerceDownload) ui.singleCommerceDownload.disabled = !accepted || !work || !hasCommerceDetail || Boolean(batchLocked);
  for (const button of [ui.tmallBundle, ui.tmallAllSkuMainImages, ui.tmallMainImages, ui.tmallDetailImages, ui.tmallVideo, ui.tmallData, ui.tmallQa]) {
    if (button) button.disabled = !accepted || !tmallProduct || commerceLocked;
  }
  if (ui.tmallQa) ui.tmallQa.disabled = !accepted || !tmallProduct || commerceLocked || running;
  const xhsNote = xhsPageData?.note || null;
  const xhsHasAssets = Boolean((xhsNote?.images?.length || 0) + (xhsNote?.videos?.length || 0));
  for (const button of [ui.xhsBundle, ui.xhsImages, ui.xhsData]) {
    if (button) button.disabled = !accepted || !xhsNote || batchLocked || running;
  }
  if (ui.xhsImages) ui.xhsImages.disabled = !accepted || !xhsNote || !xhsHasAssets || batchLocked || running;
  if (ui.xhsListBundle) ui.xhsListBundle.disabled = !accepted || !xhsSelectedIds.size || batchLocked;
  if (ui.xhsListData) ui.xhsListData.disabled = !accepted || !xhsSelectedIds.size || batchLocked;
  if (ui.xhsAddProject) ui.xhsAddProject.disabled = !accepted || !xhsSelectedIds.size || batchLocked;
  if (ui.xhsExportProject) ui.xhsExportProject.disabled = !accepted || !(xhsBusinessProject?.notes?.length) || batchLocked;
  if (ui.xhsClearProject) ui.xhsClearProject.disabled = !(xhsBusinessProject?.notes?.length || xhsBusinessProject?.snapshots?.length) || batchLocked;
  const weiboPost = weiboPageData?.post || null;
  const weiboHasAssets = Boolean((weiboPost?.images?.length || 0) + (weiboPost?.videos?.length || 0) + (weiboPost?.cover ? 1 : 0));
  for (const button of [ui.weiboBundle, ui.weiboAssets, ui.weiboData, ui.weiboComments]) {
    if (button) button.disabled = !accepted || !weiboPost || batchLocked;
  }
  if (ui.weiboAssets) ui.weiboAssets.disabled = !accepted || !weiboPost || !weiboHasAssets || batchLocked;
  if (ui.weiboListBundle) ui.weiboListBundle.disabled = !accepted || !weiboSelectedIds.size || batchLocked;
  if (ui.weiboListData) ui.weiboListData.disabled = !accepted || !weiboSelectedIds.size || batchLocked;
  ui.singleMedia.disabled = !accepted || !work || batchLocked || (work.type === "视频" ? !work.videoVariants?.length : !work.imageCandidates?.length);
  ui.singleCover.disabled = !accepted || batchLocked || !work?.coverCandidates?.length;
  ui.singleAudio.disabled = !accepted || batchLocked || work?.type === "图文" || !work?.videoVariants?.length;
  ui.batchDownload.disabled = !accepted || !hasSelection || !hasDownloadOption || batchLocked;
  ui.batchExport.disabled = !accepted || !hasSelection || batchLocked;
  ui.tmallMainImages.disabled = !accepted || !tmallProduct || commerceLocked;
  if (ui.tmallAllSkuMainImages) ui.tmallAllSkuMainImages.disabled = !accepted || !tmallProduct || commerceLocked || tmallVisibleSkuUpperBound(tmallProduct) <= 1;
  ui.tmallDetailImages.disabled = !accepted || !tmallProduct || commerceLocked;
  ui.tmallVideo.disabled = !accepted || !tmallProduct || commerceLocked;
  if (ui.refreshPage) ui.refreshPage.disabled = (currentPlatform === "commerce" && Boolean(skuLocked)) || Boolean(weiboCommentRun);
  if (ui.weiboComments) ui.weiboComments.disabled = ui.weiboComments.disabled || Boolean(weiboCommentRun);
  if (ui.weiboCommentsStop) {
    ui.weiboCommentsStop.hidden = !weiboCommentRun || !isWeiboPage() || String(currentPage?.postId) !== weiboCommentRun.postId;
    ui.weiboCommentsStop.disabled = !weiboCommentRun || weiboCommentRun.stopping;
    ui.weiboCommentsStop.textContent = weiboCommentRun?.stopping ? "正在停止并保存…" : `停止并导出已读取评论${weiboCommentRun?.count ? `（${weiboCommentRun.count}条）` : ""}`;
  }
  if (xhsNote && RecognitionState.xiaohongshuNote(xhsNote, { currentSourceId: currentPage?.noteId }).download.status === "blocked") {
    for (const button of [ui.xhsBundle, ui.xhsImages, ui.xhsData]) if (button) button.disabled = true;
  }
  if (weiboPost && RecognitionState.weiboPost(weiboPost, { currentSourceId: currentPage?.postId }).download.status === "blocked") {
    for (const button of [ui.weiboBundle, ui.weiboAssets, ui.weiboData, ui.weiboComments]) if (button) button.disabled = true;
  }
  ui.startButton.disabled = !accepted || !(currentPage?.awemeId || currentPage?.itemId || (isXhsPage() && xhsNote?.noteId)) || running || Boolean(batchLocked);
  ui.stopButton.disabled = !running;
  const currentEvidenceCount = isCommercePage() && currentTask?.taskKind === "qa"
    ? currentTask.questionCount
    : isCommercePage() ? currentTask?.reviewCount : currentTask?.commentCount;
  ui.exportButton.disabled = !currentTask || !(Number(currentEvidenceCount) > 0);
  ui.clearButton.disabled = !currentTask || running;
  if (douyinCommentMutation) {
    ui.startButton.disabled = true;
    ui.clearButton.disabled = true;
  }
  if (pageSwitchPending) {
    for (const button of [
      ui.singleBundle, ui.singleMedia, ui.singleCover, ui.singleAudio, ui.singleCaption, ui.singleData, ui.singleCommerceCollect, ui.singleCommerceDownload,
      ui.tmallBundle, ui.tmallAllSkuMainImages, ui.tmallMainImages, ui.tmallDetailImages, ui.tmallVideo, ui.tmallData, ui.tmallQa,
      ui.xhsBundle, ui.xhsImages, ui.xhsData, ui.xhsListBundle, ui.xhsListData,
      ui.weiboBundle, ui.weiboAssets, ui.weiboData, ui.weiboComments, ui.weiboListBundle, ui.weiboListData,
      ui.batchDownload, ui.batchExport, ui.startButton
    ]) if (button) button.disabled = true;
  }
  for (const button of busyButtons) button.disabled = true;
  const blockedReason = batchLocked ? "当前资料包任务尚未结束，完成、导出或清空后可继续操作" : "";
  const commerceBlockedReason = skuLocked
    ? "正在整理全部规格，完成或取消后可下载其他内容"
    : blockedReason;
  const consentReason = !accepted ? "请先确认《使用与数据说明》" : "";
  const transitionReason = pageSwitchPending ? "页面已变化，正在核对当前内容，请稍候。" : "";
  const workReason = consentReason || transitionReason || blockedReason;
  const commentBusyReason = running ? "当前评论任务正在进行，请先停止或等待本次读取完成。" : "";
  explainUnavailable(ui.singleBundle, workReason || (!work ? "当前作品信息尚未识别" : ""));
  explainUnavailable(ui.singleMedia, workReason || (!work ? "当前作品信息尚未识别" : "当前页面未提供可下载的视频或图文"));
  explainUnavailable(ui.singleCover, workReason || (!work ? "当前作品信息尚未识别" : "当前页面未提供独立封面"));
  explainUnavailable(ui.singleAudio, workReason || (!work ? "当前作品信息尚未识别" : "当前成片视频没有可提取的完整音轨"));
  explainUnavailable(ui.singleCommerceCollect, consentReason || blockedReason || (!work
    ? "当前作品信息尚未识别"
    : "当前作品画面内未观察到公开商品入口"));
  explainUnavailable(ui.singleCommerceDownload, consentReason || blockedReason || (!work
    ? "当前作品信息尚未识别"
    : !hasCommerceDetail ? "请先读取当前作品的商品资料" : ""));
  explainUnavailable(ui.xhsBundle, workReason || commentBusyReason || (!xhsNote ? "当前笔记信息尚未识别" : ""));
  explainUnavailable(ui.xhsImages, workReason || commentBusyReason || (!xhsNote ? "当前笔记信息尚未识别" : "当前笔记未提供可下载素材"));
  explainUnavailable(ui.weiboBundle, workReason || (!weiboPost ? "当前微博信息尚未识别" : ""));
  explainUnavailable(ui.weiboAssets, workReason || (!weiboPost ? "当前微博信息尚未识别" : "当前微博未提供可下载图片或视频"));
  for (const button of [ui.tmallBundle, ui.tmallAllSkuMainImages, ui.tmallMainImages, ui.tmallDetailImages, ui.tmallVideo, ui.tmallData, ui.tmallQa]) {
    explainUnavailable(button, consentReason || commerceBlockedReason || (!tmallProduct ? "当前商品信息尚未识别" : ""));
  }
  for (const button of [ui.batchDownload, ui.batchExport, ui.xhsListBundle, ui.xhsListData, ui.weiboListBundle, ui.weiboListData]) {
    explainUnavailable(button, consentReason || blockedReason || "请先选择至少一条内容");
  }
  renderBatchPlan();
  renderDouyinProductContext();
}

async function refreshWorksFromStore(forceRender = false) {
  if (!currentTab?.id) return;
  const requestGeneration = pageDetectionSequence;
  const requestContext = contextIdentityKey(currentContextDescriptor());
  const response = await chrome.runtime.sendMessage({
    type: "LIST_WORKS",
    tabId: currentTab.id,
    awemeId: currentPage?.awemeId || ""
  });
  if (requestGeneration !== pageDetectionSequence || requestContext !== contextIdentityKey(currentContextDescriptor())) return;
  if (!response?.ok) throw new Error(response?.error || "读取作品失败");
  const nextWorks = response.works || [];
  const shouldRender = forceRender || workRenderSignature(nextWorks) !== workListRenderSignature;
  works = nextWorks;
  const validIds = new Set(works.map((work) => work.awemeId));
  for (const id of Array.from(selectedIds)) if (!validIds.has(id)) selectedIds.delete(id);
  if (currentPage?.awemeId && !currentPage.isOverlayWork && validIds.has(currentPage.awemeId)) selectedIds.add(currentPage.awemeId);
  if (shouldRender) {
    // Header, thumbnail, cart and download controls are one atomic view of the
    // same current work. Re-render them together whenever the work store moves.
    renderPage();
    renderWorks();
  }
  else updateButtons();
}

function scheduleWorksRefreshFromStore() {
  if (worksRefreshTimer !== null) return;
  worksRefreshTimer = setTimeout(() => {
    worksRefreshTimer = null;
    refreshWorksFromStore(false).catch(() => {});
  }, 120);
}

async function loadWorks(waitForNetwork = false, resetExisting = false, attempt = {}) {
  if (!currentTab?.id) return;
  const discover = async (reset = false) => {
    try {
      const response = await sendToTab({ type: "DISCOVER_WORKS", reset });
      assertRecognitionCurrent(attempt);
      if (response?.page) {
        const pageIdentity = (page) => [
          page?.contextType || page?.pageType || "",
          page?.contextUrl || page?.url || "",
          page?.awemeId || "",
          page?.surfaceInstance || ""
        ].join("|");
        const previousIdentity = pageIdentity(currentPage);
        const nextIdentity = pageIdentity(response.page);
        if (previousIdentity && nextIdentity && previousIdentity !== nextIdentity) {
          works = [];
          selectedIds.clear();
        }
        currentPage = response.page;
        renderPage();
      }
      return response;
    } catch (_error) {
      return null;
    }
  };
  await discover(resetExisting);
  assertRecognitionCurrent(attempt);
  if (waitForNetwork) {
    await new Promise((resolve) => setTimeout(resolve, 800));
    assertRecognitionCurrent(attempt);
    if (currentPlatform === "tiktok" && pageScope() === "creator") {
      await discover(false);
      await new Promise((resolve) => setTimeout(resolve, 180));
    }
  }
  await refreshWorksFromStore(true);
}

async function loadTmallProduct(module = "overview", options = {}) {
  const modules = Array.isArray(module) ? module : [module];
  const collected = await sendToTab({ type: "COLLECT_TMALL_MODULE", modules, allSkus: options.allSkus === true });
  assertRecognitionCurrent(options);
  if (!collected?.ok) throw new Error(collected?.error || "商品资料识别失败");
  const mergeModule = modules.length > 1 ? "overview" : modules[0];
  const saved = await chrome.runtime.sendMessage({ type: "SAVE_TMALL_PRODUCT", product: collected.product, module: mergeModule });
  assertRecognitionCurrent(options);
  if (!saved?.ok) throw new Error(saved?.error || "商品资料保存失败");
  tmallProduct = saved.product;
  currentPage = { ...currentPage, title: tmallProduct.title, itemId: tmallProduct.itemId, platform: tmallProduct.platform };
  renderPage();
  return tmallProduct;
}

function showPageSwitchPending() {
  pageSwitchPending = true;
  tmallSkuProgress = null;
  setBadge("识别中", "neutral");
  showStatus("");
  if (ui.pageCard) ui.pageCard.dataset.state = "switching";
  if (ui.pageTransition) ui.pageTransition.hidden = false;
  updateButtons();
}

function detectPage(options = {}) {
  const sequence = ++pageDetectionSequence;
  pageDetectionQueue = pageDetectionQueue.catch(() => {}).then(async () => {
    if (sequence !== pageDetectionSequence) return { status: "superseded", message: "" };
    try {
      const result = await detectPageNow({ ...options, isCurrent: () => sequence === pageDetectionSequence });
      return sequence === pageDetectionSequence ? result : { status: "superseded", message: "" };
    } catch (error) {
      return sequence === pageDetectionSequence ? reportRecognitionFailure(error) : { status: "superseded", message: "" };
    } finally {
      if (sequence === pageDetectionSequence) {
        clearPageSwitchPending();
        updateButtons();
      }
    }
  });
  return pageDetectionQueue;
}

function scheduleActivePageDetection() {
  pageDetectionSequence += 1;
  clearTimeout(activePageDetectionTimer);
  showPageSwitchPending();
  activePageDetectionTimer = setTimeout(() => {
    activePageDetectionTimer = null;
    detectPage().catch((error) => {
      clearPageSwitchPending();
      setBadge("检测失败", "error");
      ui.pageTitle.textContent = "当前页面读取失败";
      ui.pageHint.textContent = errorText(error);
      updateButtons();
    });
  }, 220);
}

function commerceItemIdFromUrl(value) {
  try {
    const url = new URL(String(value || ""));
    if (RuntimePolicy.platformForPageUrl(url.href) !== "commerce") return "";
    return String(url.searchParams.get("id") || url.searchParams.get("itemId") || "").trim();
  } catch (_error) {
    return "";
  }
}

function isSameCommerceItemNavigation(tabId, value) {
  if (currentPlatform !== "commerce" || Number(tabId) !== Number(currentTab?.id)) return false;
  const currentItemId = String(currentPage?.itemId || tmallProduct?.itemId || "").trim();
  if (!currentItemId) return false;
  const url = String(value || "");
  const nextItemId = commerceItemIdFromUrl(url);
  return Boolean(nextItemId) && nextItemId === currentItemId;
}

async function detectPageNow(options = {}) {
  if (currentPage && (isXhsPage() || isWeiboPage())) {
    lastPageSelectionSnapshot = {
      context: currentContextDescriptor(), tabId: currentTab?.id,
      ids: Array.from(isXhsPage() ? xhsSelectedIds : weiboSelectedIds),
      reasons: new Map(xhsSelectionReasons)
    };
  }
  setBadge("检测中", "neutral");
  currentTab = await activeTab();
  assertRecognitionCurrent(options);
  const url = currentTab?.url || "";
  const detectedPlatform = RuntimePolicy.platformForPageUrl(url);
  const isDouyin = detectedPlatform === "douyin";
  const isTiktok = detectedPlatform === "tiktok";
  const isCommerce = detectedPlatform === "commerce";
  const isXhs = detectedPlatform === "xiaohongshu";
  const isWeibo = detectedPlatform === "weibo";
  currentPlatform = isDouyin ? "douyin" : isTiktok ? "tiktok" : isCommerce ? "commerce" : isXhs ? "xiaohongshu" : isWeibo ? "weibo" : "unsupported";
  stopDouyinProductSurfaceWatch(!isDouyin || douyinProductSurfaceTabId !== currentTab?.id);
  tmallProduct = null;
  tmallReviewReady = null;
  tmallQaReady = null;
  tmallReviewGuided = false;
  tmallQaGuided = false;
  xhsPageData = null;
  xhsSelectedIds.clear();
  xhsSelectionReasons.clear();
  weiboPageData = null;
  weiboCommentsData = null;
  weiboSelectedIds.clear();
  clearInterval(commerceSurfaceTimer);
  if (!isDouyin && !isTiktok && !isCommerce && !isXhs && !isWeibo) {
    currentPage = null;
    works = [];
    selectedIds.clear();
    renderPage();
    renderWorks();
    renderTask(null);
    return { status: "partial", message: "当前页面不在支持范围，请打开受支持的平台内容页面。" };
  }
  if (!ui.consent.checked) {
    currentPage = { url, title: currentTab?.title || "当前页面", platform: currentPlatform };
    works = [];
    selectedIds.clear();
    renderPage();
    renderWorks();
    renderTask(null);
    renderBatchJob(null);
    setBadge("待确认", "warn");
    ui.pageHint.textContent = "阅读并确认下方当前《使用与数据说明》后，再识别和下载页面内容。";
    return { status: "failed", message: "请先阅读并确认《使用与数据说明》。" };
  }
  if (isWeibo) {
    works = [];
    selectedIds.clear();
    let ping = null;
    try {
      ping = await sendToTab({ type: "PING_WEIBO" });
      assertRecognitionCurrent(options);
      if (!ping?.ok) throw new Error(ping?.error || "微博页面连接失败");
      currentPage = ping.page || null;
    } catch (error) {
      return reportRecognitionFailure(error);
    }
    try {
      const collected = await sendToTab({ type: "COLLECT_WEIBO_PAGE" });
      assertRecognitionCurrent(options);
      if (!collected?.ok) throw new Error(collected?.error || "微博页面识别失败");
      weiboPageData = collected;
      currentPage = collected.page || currentPage;
      if ((collected.records || []).length) {
        const selected = WeiboModel.selectVisibleRange(collected.records, Number(ui.weiboRecentN?.value || 5), pageScope());
        retainedSelection(lastPageSelectionSnapshot, currentContextDescriptor(), collected.records, "postId", selected.records.map((row) => row.postId), currentTab.id)
          .forEach((id) => weiboSelectedIds.add(id));
      }
      renderPage();
      renderTask(null);
      const batch = await chrome.runtime.sendMessage({ type: "GET_ACTIVE_BATCH_JOB", tabId: currentTab.id });
      assertRecognitionCurrent(options);
      renderContextBatchJob(batch?.ok ? batch.job : null);
    } catch (error) {
      weiboPageData = null;
      return reportRecognitionFailure(error);
    }
    return currentRecognitionResult();
  }
  if (isXhs) {
    works = [];
    selectedIds.clear();
    try {
      const ping = await sendToTab({ type: "PING_XHS" });
      assertRecognitionCurrent(options);
      if (!ping?.ok || !ping.page) throw new Error(ping?.error || "小红书页面尚未准备好，请检查页面后重新识别。");
      currentPage = ping?.page || null;
      const collected = await sendToTab({ type: "COLLECT_XHS_PAGE" });
      assertRecognitionCurrent(options);
      if (!collected?.ok) throw new Error(collected?.error || "小红书页面识别失败");
      xhsPageData = collected;
      currentPage = collected.page || currentPage;
      if ((collected.records || []).length) {
        const defaultRecords = currentPage?.pageType === "profile"
          ? XiaohongshuModel.selectPinnedAndRecent(collected.records, Number(ui.xhsRecentN?.value || 5)).records
          : collected.records.slice(0, 10);
        retainedSelection(lastPageSelectionSnapshot, currentContextDescriptor(), collected.records, "noteId", defaultRecords.map((row) => row.noteId), currentTab.id)
          .forEach((id) => {
            xhsSelectedIds.add(id);
            const sameContext = lastPageSelectionSnapshot && contextIdentityKey(lastPageSelectionSnapshot.context) === contextIdentityKey(currentContextDescriptor());
            xhsSelectionReasons.set(id, sameContext ? lastPageSelectionSnapshot.reasons?.get(id) || "手动选择" : defaultRecords.find((row) => row.noteId === id)?.selectionReason || "默认选择");
          });
      }
      renderPage();
      const commentTask = currentPage?.pageType === "note" && xhsPageData?.note?.noteId
        ? await chrome.runtime.sendMessage({
          type: "GET_XHS_COMMENT_TASK",
          noteId: xhsPageData.note.noteId,
          tabId: currentTab.id
        })
        : null;
      assertRecognitionCurrent(options);
      renderTask(commentTask?.ok ? commentTask.task : null);
      const batch = await chrome.runtime.sendMessage({ type: "GET_ACTIVE_BATCH_JOB", tabId: currentTab.id });
      assertRecognitionCurrent(options);
      renderContextBatchJob(batch?.ok ? batch.job : null);
    } catch (error) {
      return reportRecognitionFailure(error);
    }
    return currentRecognitionResult();
  }
  if (isCommerce) {
    works = [];
    selectedIds.clear();
    let skuState = null;
    try {
      const response = await sendToTab({ type: "PING_TMALL" });
      assertRecognitionCurrent(options);
      if (!response?.ok || !response.page) throw new Error(response?.error || "商品页面尚未准备好，请检查页面后重新识别。");
      currentPage = response?.page || null;
      skuState = await sendToTab({ type: "GET_TMALL_SKU_COLLECTION_STATE" }).catch(() => null);
      assertRecognitionCurrent(options);
      if (skuState?.active && skuState.progress) {
        tmallSkuProgress = skuState.progress;
      } else {
        await loadTmallProduct("overview", options);
      }
    } catch (error) {
      return reportRecognitionFailure(error);
    }
    const state = await chrome.runtime.sendMessage({
      type: "GET_TMALL_STATE",
      tabId: currentTab.id,
      itemId: currentPage?.itemId
    });
    assertRecognitionCurrent(options);
    if (!tmallProduct && state?.product) {
      tmallProduct = state.product;
      currentPage = { ...currentPage, title: tmallProduct.title, itemId: tmallProduct.itemId, platform: tmallProduct.platform };
      renderPage();
    }
    [tmallReviewReady, tmallQaReady] = await Promise.all([
      sendToTab({ type: "CHECK_TMALL_REVIEWS_READY" }).catch(() => ({ ready: false })),
      sendToTab({ type: "CHECK_TMALL_QA_READY" }).catch(() => ({ ready: false }))
    ]);
    assertRecognitionCurrent(options);
    renderTask(state?.ok ? state.task : null);
    renderTmallQaAction();
    renderTmallSkuProgress();
    startCommerceSurfaceWatch();
    const batch = await chrome.runtime.sendMessage({ type: "GET_ACTIVE_BATCH_JOB", tabId: currentTab.id });
    assertRecognitionCurrent(options);
    renderContextBatchJob(batch?.ok ? batch.job : null);
    return currentRecognitionResult();
  }
  try {
    const response = await sendToTab({ type: "PING_PAGE" });
    assertRecognitionCurrent(options);
    if (!response?.ok) throw new Error(response?.error || "当前页面采集脚本未就绪");
    currentPage = response?.page || null;
  } catch (error) {
    return reportRecognitionFailure(error);
  }
  if (isDouyin) {
    await refreshDouyinProductSurface();
    assertRecognitionCurrent(options);
    startDouyinProductSurfaceWatch();
  }
  renderPage();
  await loadWorks(true, currentPlatform === "douyin" && options.resetWorks === true, options);
  assertRecognitionCurrent(options);
  const active = await chrome.runtime.sendMessage({
    type: "GET_ACTIVE_TASK",
    tabId: currentTab.id,
    awemeId: currentPage?.awemeId
  });
  assertRecognitionCurrent(options);
  renderTask(active?.ok ? active.task : null);
  const batch = await chrome.runtime.sendMessage({
    type: "GET_ACTIVE_BATCH_JOB",
    tabId: currentTab.id
  });
  assertRecognitionCurrent(options);
  renderContextBatchJob(batch?.ok ? batch.job : null);
  return currentRecognitionResult();
}

async function requestDownload(awemeIds, options, mode = "single") {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  showStatus(`正在准备 ${awemeIds.length} 条作品，请稍候……`, "progress");
  const response = await chrome.runtime.sendMessage({
    type: "DOWNLOAD_WORKS",
    tabId: currentTab.id,
    pageType: pageScope(),
    awemeIds,
    options,
    mode,
    context: currentContextDescriptor()
  });
  if (!response?.ok) throw new Error(response?.error || "下载任务创建失败");
  if (response.packaging) {
    renderBatchJob(response);
    showStatus(response.singlePackage
      ? "正在整理当前作品并创建 ZIP，请保持浏览器打开。"
      : `正在整理 ${response.works} 条作品并创建 ZIP，请保持浏览器打开。`, "progress");
    return;
  }
  const unavailable = response.unavailable?.length || 0;
  const failed = response.failures?.length || 0;
  const failedLabels = Array.from(new Set((response.failures || []).map((item) => ({
    video: "视频", image: "图文图片", cover: "封面图片", audio: "作品音频", caption: "发布文案"
  }[item?.kind] || "素材"))));
  lastDownloadId = response.firstDownloadId || null;
  const folder = response.folder ? ` 文件保存在：下载文件夹\\${response.folder.replaceAll("/", "\\")}` : "";
  const kind = response.filesQueued === 0 ? "error" : failed || unavailable ? "warning" : "success";
  const lead = response.filesQueued === 0 ? `本次未能下载文件，请保持${platformDisplayName()}页面打开后重试。` : `已开始下载 ${response.works} 条作品，共 ${response.filesQueued} 个文件。`;
  showStatus(`${lead}${folder}${unavailable ? ` ${unavailable} 项暂未找到。` : ""}${failed ? ` ${failed} 项下载失败（${failedLabels.join("、")}）。` : ""}`, kind, { showDownloads: Boolean(lastDownloadId) });
}

async function requestDouyinCommercePackage() {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  assertDouyinProductDataAvailable();
  let awemeId = WorkModel.asText(currentPage?.awemeId);
  if (isDouyinProductMode()) {
    const tabId = currentTab?.id;
    const expectedPanel = douyinProductPanelKey(douyinProductSurface);
    const surface = await refreshDouyinProductSurface();
    if (!surface || currentTab?.id !== tabId || surface.mode !== "product"
      || !expectedPanel || douyinProductPanelKey(surface) !== expectedPanel) {
      throw new Error("当前商品面板已变化，请核对商品后重新下载");
    }
    awemeId = WorkModel.asText(surface.product?.sourceWorkId || surface.lease?.sourceWorkId);
  }
  assertDouyinProductDataAvailable();
  if (!/^\d{8,}$/.test(awemeId)) throw new Error("当前作品编号尚未稳定识别，请重新识别后再试");
  showStatus("正在重新核对当前作品、商品卡和已选规格，然后整理商品资料包…", "progress");
  const response = await chrome.runtime.sendMessage({
    type: "DOWNLOAD_DOUYIN_COMMERCE_PACKAGE",
    tabId: currentTab.id,
    awemeId,
    context: { ...currentContextDescriptor(), contextId: awemeId }
  });
  if (!response?.ok) throw new Error(response?.error || "商品资料包任务创建失败");
  renderBatchJob(response);
  showStatus("正在下载商品图片并生成商品资料包，请保持当前页面与浏览器打开。", "progress");
}

function selectedWeiboRecords() {
  return (weiboPageData?.records || []).filter((row) => weiboSelectedIds.has(row.postId));
}

function weiboPayload(extra = {}) {
  return {
    tabId: currentTab?.id,
    scope: pageScope(),
    page: currentPage,
    post: weiboPageData?.post || null,
    records: pageScope() === "post" ? [] : selectedWeiboRecords(),
    profile: weiboPageData?.profile || {},
    search: weiboPageData?.search || {},
    comments: weiboCommentsData?.comments || [],
    completeness: weiboCommentsData?.completeness || weiboPageData?.completeness || "",
    ...extra
  };
}

async function refreshWeiboPage() {
  const tabId = currentTab?.id;
  const generation = pageDetectionSequence;
  const collected = await sendToTab({ type: "COLLECT_WEIBO_PAGE" });
  assertRecognitionCurrent({ isCurrent: () => currentTab?.id === tabId && pageDetectionSequence === generation });
  if (!collected?.ok) throw new Error(collected?.error || "微博页面识别失败");
  const previousSelected = new Set(weiboSelectedIds);
  weiboPageData = collected;
  currentPage = collected.page || currentPage;
  weiboSelectedIds.clear();
  for (const row of collected.records || []) if (previousSelected.has(row.postId)) weiboSelectedIds.add(row.postId);
  renderPage();
  return collected;
}

async function collectWeiboComments(exportFile = false) {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  if (weiboCommentRun) throw new Error("当前微博评论任务尚未结束，请先停止或等待导出。");
  const payload = weiboPayload();
  if (!payload.post?.postId || !payload.tabId) throw new Error("请先识别当前微博详情。");
  const run = { tabId: payload.tabId, postId: String(payload.post.postId), count: 0, stopping: false };
  weiboCommentRun = run;
  updateButtons();
  showStatus("正在读取微博一级评论，可随时停止并导出已读取内容；请保持当前微博和侧栏打开。", "progress");
  try {
    const response = await chrome.tabs.sendMessage(run.tabId, { type: "COLLECT_WEIBO_COMMENTS", expectedPostId: run.postId, limit: 0 });
    if (!response?.ok) throw new Error(response?.error || "微博评论下载失败");
    if (String(response.post?.postId || "") !== run.postId) throw new Error("微博内容已变化，本次评论未绑定到原作品，已停止导出。");
    if (currentTab?.id === run.tabId && String(currentPage?.postId || "") === run.postId) weiboCommentsData = response;
    const complete = response.completeness === "complete_visible_comments_exhausted";
    const count = response.comments?.length || 0;
    showStatus(`已读取 ${count} 条一级评论${complete ? "，当前可见评论已加载到底" : "，仅代表本次已读取范围"}。`, complete ? "success" : "warning");
    if (!exportFile || !count) return response;
    const exported = await chrome.runtime.sendMessage({ type: "EXPORT_WEIBO_COMMENTS", ...payload, post: response.post, comments: response.comments, completeness: response.completeness });
    if (!exported?.ok) throw new Error(exported?.error || "微博评论导出失败");
    if (exported.downloadState === "interrupted") throw new Error(exported.downloadError || "微博评论文件下载中断");
    lastDownloadId = exported.downloadId || null;
    showStatus(exported.downloadState === "complete"
      ? `已导出 ${exported.commentCount} 条一级评论${complete ? "" : "（本次已读取范围）"}：${exported.filename}`
      : `评论文件已进入下载队列：${exported.filename}`, exported.downloadState === "complete" ? "success" : "warning", { showDownloads: Boolean(lastDownloadId) });
    return response;
  } finally {
    if (weiboCommentRun === run) weiboCommentRun = null;
    updateButtons();
  }
}

async function stopWeiboComments() {
  const run = weiboCommentRun;
  if (!run || run.stopping) return;
  run.stopping = true;
  updateButtons();
  try {
    const response = await chrome.tabs.sendMessage(run.tabId, { type: "PAUSE_WEIBO_COMMENTS" });
    if (!response?.ok) throw new Error(response?.error || "未能停止评论读取，请保持原微博页面打开。");
  } catch (error) {
    run.stopping = false;
    throw error;
  } finally { updateButtons(); }
}

async function requestWeiboPackage(options = {}) {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  await refreshWeiboPage();
  const scope = pageScope();
  const normalizedOptions = {
    includeData: options.includeData !== false,
    includeAssets: options.includeAssets !== false,
    includeComments: scope === "post" && Boolean(options.includeComments)
  };
  if (scope === "post" && normalizedOptions.includeComments && !weiboCommentsData) await collectWeiboComments(false);
  const records = scope === "post" ? [] : selectedWeiboRecords().map((row) => ({ ...row }));
  if (scope !== "post" && !records.length) throw new Error("请先选择需要下载的微博");
  const response = await chrome.runtime.sendMessage({
    type: "DOWNLOAD_WEIBO_PACKAGE",
    ...weiboPayload({ records }),
    comments: weiboCommentsData?.comments || [],
    options: normalizedOptions,
    context: currentContextDescriptor()
  });
  if (!response?.ok) throw new Error(response?.error || "微博资料包创建失败");
  renderBatchJob(response);
  showStatus(scope === "post"
    ? "正在创建微博单条资料 ZIP；一级评论请使用独立下载。"
    : `正在整理 ${records.length} 条${scope === "profile" ? "主页" : scope === "search" ? "搜索结果" : "首页"}微博资料；不会逐条打开详情。`, "progress");
}

async function exportWeiboData() {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  await refreshWeiboPage();
  const response = await chrome.runtime.sendMessage({ type: "EXPORT_WEIBO_DATA", ...weiboPayload() });
  if (!response?.ok) throw new Error(response?.error || "微博数据导出失败");
  if (response.downloadState === "interrupted") throw new Error(response.downloadError || "微博数据文件下载中断");
  lastDownloadId = response.downloadId || null;
  showStatus(response.downloadState === "complete"
    ? `微博数据已完成导出：${response.filename}`
    : `微博数据文件已进入下载队列：${response.filename}`, response.downloadState === "complete" ? "success" : "warning", { showDownloads: Boolean(lastDownloadId) });
}

function selectedXhsRecords() {
  return (xhsPageData?.records || [])
    .filter((row) => xhsSelectedIds.has(row.noteId))
    .map((row) => ({ ...row, selectionReason: xhsSelectionReasons.get(row.noteId) || row.selectionReason || "手动选择" }));
}

async function loadXhsBusinessProject() {
  let revision;
  try {
    revision = await currentConsentRevision();
  } catch (_error) {
    xhsBusinessProject = null;
    xhsProjectNameDraft = "";
    renderXhsProject();
    return null;
  }
  const stored = await chrome.storage.local.get(XHS_BUSINESS_PROJECT_KEY);
  await assertConsentRevision(revision);
  xhsBusinessProject = stored[XHS_BUSINESS_PROJECT_KEY]
    ? XiaohongshuModel.normalizeBusinessProject(stored[XHS_BUSINESS_PROJECT_KEY])
    : null;
  xhsProjectNameDraft = xhsBusinessProject?.nameCustomized ? xhsBusinessProject.name : "";
  renderXhsProject();
  updateButtons();
  return xhsBusinessProject;
}

async function saveXhsBusinessProject(project) {
  const normalized = XiaohongshuModel.normalizeBusinessProject(project || {});
  const response = await chrome.runtime.sendMessage({ type: "SAVE_XHS_BUSINESS_PROJECT_LOCAL", project: normalized });
  if (!response?.ok) throw new Error(response?.error || RuntimePolicy.CONSENT_REQUIRED_ERROR);
  xhsBusinessProject = normalized;
  xhsProjectNameDraft = normalized.nameCustomized ? normalized.name : "";
  renderXhsProject();
  updateButtons();
  return xhsBusinessProject;
}

async function addXhsSelectionToProject() {
  await requireCurrentDisclosureConsent();
  await refreshXhsPage();
  const storedProject = await loadXhsBusinessProject();
  const records = selectedXhsRecords();
  if (!records.length) throw new Error("请先选择要加入本次研究的笔记");
  const searchContext = pageScope() === "search"
    ? {
      ...(xhsPageData?.search || {}),
      filterDimensions: XiaohongshuModel.normalizeSearchFilterDimensions(xhsPageData?.search || {}),
      filters: XiaohongshuModel.searchFilterTags(xhsPageData?.search || {}),
      filterState: xhsPageData?.search?.filterState || "default_comprehensive"
    }
    : (xhsPageData?.search || {});
  const previousNotes = storedProject?.notes?.length || 0;
  const previousCreators = storedProject?.creators?.length || 0;
  const previousSources = (storedProject?.notes || []).reduce((total, row) => total + (row.sources?.length || 0), 0);
  const intake = {
    scope: pageScope(),
    page: xhsPageData?.page || currentPage || {},
    profile: xhsPageData?.profile || {},
    search: searchContext,
    records,
    loadedCount: xhsPageData?.records?.length || records.length,
    capturedAt: xhsPageData?.collectedAt || new Date().toISOString()
  };
  const typedResearchName = ui.xhsProjectName.value.trim();
  const response = await chrome.runtime.sendMessage({
    type: "MERGE_XHS_BUSINESS_PROJECT_LOCAL",
    intake,
    researchName: typedResearchName
  });
  if (!response?.ok || !response.project) throw new Error(response?.error || "当前研究保存失败");
  const project = XiaohongshuModel.normalizeBusinessProject(response.project);
  xhsBusinessProject = project;
  xhsProjectNameDraft = project.nameCustomized ? project.name : "";
  renderXhsProject();
  updateButtons();
  const addedNotes = Math.max(0, project.notes.length - previousNotes);
  const addedCreators = Math.max(0, project.creators.length - previousCreators);
  const addedSources = Math.max(0, project.notes.reduce((total, row) => total + (row.sources?.length || 0), 0) - previousSources);
  const duplicateNotes = Math.max(0, records.length - addedNotes);
  const storageUsage = XiaohongshuModel.businessProjectStorageUsage(project);
  showStatus(`已加入“${project.name}”：选中 ${records.length} 条，新增 ${addedNotes} 条笔记、${addedCreators} 位作者和 ${addedSources} 条来源证据；${duplicateNotes} 条重复笔记已按 ID 合并，本次来源已作为独立采集批次保留。${storageUsage.warning ? ` 当前研究约 ${storageUsage.mebibytes.toFixed(2)} MB，建议现在导出后再继续。` : ""}`, storageUsage.warning ? "warning" : "success");
}

async function exportXhsBusinessProject() {
  await requireCurrentDisclosureConsent();
  await loadXhsBusinessProject();
  if (!xhsBusinessProject?.notes?.length) throw new Error("当前多关键词研究中还没有笔记");
  const preparedProject = XiaohongshuModel.customizeBusinessProjectName(xhsBusinessProject, ui.xhsProjectName.value.trim());
  const storageUsage = XiaohongshuModel.businessProjectStorageUsage(preparedProject);
  const project = storageUsage.blocked ? preparedProject : await saveXhsBusinessProject(preparedProject);
  const response = await chrome.runtime.sendMessage({
    type: "DOWNLOAD_XHS_PROJECT_PACKAGE",
    tabId: currentTab?.id,
    project,
    context: currentContextDescriptor()
  });
  if (!response?.ok) throw new Error(response?.error || "多关键词研究资料包创建失败");
  renderBatchJob(response);
  showStatus(`正在生成“${project.name}”研究资料包：${project.notes.length} 条去重笔记、${project.creators.length} 位作者。${storageUsage.blocked ? " 导出完成后请结束并清空本次研究，再开始新批次。" : ""}`, storageUsage.blocked ? "warning" : "progress");
}

async function clearXhsBusinessProject() {
  if (!xhsBusinessProject) return;
  if (!confirm(`确认结束并清空“${xhsBusinessProject.name}”及其中 ${xhsBusinessProject.notes?.length || 0} 条笔记吗？已下载的文件不会受影响。`)) return;
  await chrome.storage.local.remove(XHS_BUSINESS_PROJECT_KEY);
  xhsBusinessProject = null;
  xhsProjectNameDraft = "";
  renderXhsProject();
  updateButtons();
  showStatus("本次多关键词研究已结束并清空。", "success");
}

function xhsPayload(extra = {}) {
  return {
    tabId: currentTab?.id,
    scope: pageScope(),
    page: currentPage,
    note: xhsPageData?.note || null,
    records: pageScope() === "note" ? [] : selectedXhsRecords(),
    profile: xhsPageData?.profile || {},
    search: xhsPageData?.search || {},
    comments: [],
    completeness: xhsPageData?.completeness || xhsPageData?.note?.completionState || "",
    ...extra
  };
}

async function refreshXhsPage() {
  const tabId = currentTab?.id;
  const generation = pageDetectionSequence;
  const collected = await sendToTab({ type: "COLLECT_XHS_PAGE" });
  assertRecognitionCurrent({ isCurrent: () => currentTab?.id === tabId && pageDetectionSequence === generation });
  if (!collected?.ok) throw new Error(collected?.error || "小红书页面识别失败");
  const previousSelected = new Set(xhsSelectedIds);
  xhsPageData = collected;
  currentPage = collected.page || currentPage;
  xhsSelectedIds.clear();
  for (const row of collected.records || []) if (previousSelected.has(row.noteId)) xhsSelectedIds.add(row.noteId);
  renderPage();
  return collected;
}

async function requestXhsPackage(options = {}) {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  await refreshXhsPage();
  const scope = pageScope();
  const sourceTab = currentTab ? { id: currentTab.id, windowId: currentTab.windowId } : null;
  const normalizedOptions = {
    includeData: options.includeData !== false,
    includeAssets: options.includeAssets !== false,
    includeComments: false,
    fullDetails: false
  };
  const selectedRecords = scope === "note" ? [] : selectedXhsRecords().map((row) => ({ ...row }));
  const payloadSnapshot = {
    tabId: sourceTab?.id,
    scope,
    page: currentPage ? { ...currentPage } : {},
    note: xhsPageData?.note || null,
    records: selectedRecords,
    profile: xhsPageData?.profile || {},
    search: xhsPageData?.search || {},
    completeness: xhsPageData?.completeness || xhsPageData?.note?.completionState || ""
  };
  if (scope !== "note" && !selectedRecords.length) throw new Error("请先选择需要下载的笔记");
  const response = await chrome.runtime.sendMessage({
    type: "DOWNLOAD_XHS_PACKAGE",
    ...payloadSnapshot,
    comments: [],
    options: normalizedOptions,
    notes: [],
    detailFailures: [],
    context: currentContextDescriptor()
  });
  if (!response?.ok) throw new Error(response?.error || "小红书资料包创建失败");
  renderBatchJob(response);
  showStatus(scope === "note" ? "正在创建小红书笔记资料 ZIP；评论请使用独立评论任务下载。" : `正在整理 ${selectedRecords.length} 条列表页笔记资料；不会打开单篇详情。`, "progress");
}

async function dismissBatchJob() {
  if (!currentBatchJob?.jobId) return;
  const response = await chrome.runtime.sendMessage({
    type: "DISMISS_BATCH_JOB",
    tabId: currentTab?.id,
    jobId: currentBatchJob.jobId
  });
  if (!response?.ok) throw new Error(response?.error || "关闭任务记录失败");
  renderBatchJob(null);
  showStatus("");
}

async function exportXhsData() {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  await refreshXhsPage();
  const response = await chrome.runtime.sendMessage({ type: "EXPORT_XHS_DATA", ...xhsPayload() });
  if (!response?.ok) throw new Error(response?.error || "小红书数据导出失败");
  lastDownloadId = response.downloadId || null;
  showStatus(`小红书数据已导出：${response.filename}`, "success", { showDownloads: Boolean(lastDownloadId) });
}

async function pauseBatchDownload() {
  if (!currentBatchJob?.jobId) return;
  const response = await chrome.runtime.sendMessage({
    type: "PAUSE_BATCH_JOB",
    tabId: currentTab.id,
    jobId: currentBatchJob.jobId
  });
  if (!response?.ok) throw new Error(response?.error || "批量任务暂停失败");
  renderBatchJob(response.job);
}

async function resumeBatchDownload() {
  if (!currentBatchJob?.jobId) return;
  const response = await chrome.runtime.sendMessage({
    type: "RESUME_BATCH_JOB",
    tabId: currentTab.id,
    jobId: currentBatchJob.jobId
  });
  if (!response?.ok) throw new Error(response?.error || "批量任务继续失败");
  renderBatchJob(response.job);
}

async function exportCurrentBatch() {
  if (!currentBatchJob?.jobId) return;
  if (!confirm("导出当前成果后，本批任务会以“部分完成”结束，尚未处理的文件不会进入 ZIP。\n\n如果还需要剩余内容，请选择“继续下载”。确认导出当前成果吗？")) return;
  const response = await chrome.runtime.sendMessage({
    type: "EXPORT_PARTIAL_BATCH_JOB",
    tabId: currentTab.id,
    jobId: currentBatchJob.jobId
  });
  if (!response?.ok) throw new Error(response?.error || "当前成果导出失败");
  renderBatchJob(response.job);
}

async function clearBatchDownload() {
  if (!currentBatchJob?.jobId) return;
  if (!confirm("清空后，本次批量任务已下载但尚未导出的临时文件和进度都会删除，且无法恢复。\n\n确认清空本次任务吗？")) return;
  const response = await chrome.runtime.sendMessage({
    type: "CLEAR_BATCH_JOB",
    tabId: currentTab.id,
    jobId: currentBatchJob.jobId
  });
  if (!response?.ok) throw new Error(response?.error || "批量任务清空失败");
  renderBatchJob(null);
  showStatus("本次批量下载任务已清空。", "success");
}

async function exportWorks(awemeIds) {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  showStatus("正在生成作品清单 Excel……", "progress");
  const response = await chrome.runtime.sendMessage({
    type: "EXPORT_WORKS",
    tabId: currentTab.id,
    awemeIds
  });
  if (!response?.ok) throw new Error(response?.error || "作品数据导出失败");
  lastDownloadId = response.downloadId || null;
  showStatus(`已生成 ${response.works} 条作品的 Excel：${response.filename}`, "success", { showDownloads: Boolean(lastDownloadId) });
}

async function controlTmallSkuCollection(action) {
  if (!tmallSkuTaskActive()) return;
  const optimisticPhase = action === "pause" ? "pausing" : action === "resume" ? "resuming" : "cancelling";
  tmallSkuProgress = { ...(tmallSkuProgress || {}), phase: optimisticPhase };
  renderTmallSkuProgress();
  updateButtons();
  const response = await sendToTab({ type: "CONTROL_TMALL_SKU_COLLECTION", action });
  if (!response?.ok) throw new Error(response?.error || "任务操作失败，请重试");
  if (response.progress) tmallSkuProgress = response.progress;
  if (action === "cancel" && response.active === false) {
    tmallSkuProgress = { ...(tmallSkuProgress || {}), phase: "cancelled", percent: 100 };
  }
  renderTmallSkuProgress();
  updateButtons();
}

function tmallCollectorConnectionInterrupted(error) {
  return /message channel closed|receiving end does not exist|context invalidated|extension context invalidated|port closed/i
    .test(String(error?.message || error || ""));
}

async function requestTmallPackage(options = { mainImages: true, detailImages: true, video: true, allSkuMainImages: false }) {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  if (tmallPackageRequestActive || tmallSkuTaskActive()) throw new Error("当前商品下载任务正在进行，请先暂停、取消或等待完成");
  tmallPackageRequestActive = true;
  const allSkuMainImages = options.mainImages === true && options.allSkuMainImages === true;
  if (!allSkuMainImages) {
    tmallSkuProgress = null;
  } else {
    tmallSkuProgress = { phase: "preparing", current: 0, total: tmallVisibleSkuUpperBound(tmallProduct), percent: 4, uniqueGalleryCount: 0, failureCount: 0, excludedOptionCount: tmallUnavailableSkuOptionCount(tmallProduct), linkedProductOptionCount: tmallLinkedProductOptionCount(tmallProduct) };
    renderTmallSkuProgress();
  }
  updateButtons();
  try {
    const skuModules = ["product_data", ...(options.mainImages ? ["main_images"] : []), ...(options.video ? ["video"] : [])];
    const modules = [
      [skuModules, allSkuMainImages ? "全部规格与对应主图" : "当前规格与商品资料"],
      ...(options.detailImages ? [["detail_images", "图文详情"]] : [])
    ];
    const collectionFailures = [];
    for (const [index, [module, label]] of modules.entries()) {
      const stagePercent = index === 0 ? 8 : 34;
      if (!allSkuMainImages) {
        showStatus(`正在读取${label}`, "progress", { percent: stagePercent, dismissible: false });
      }
      try {
        await loadTmallProduct(module, { allSkus: allSkuMainImages });
      } catch (error) {
        if (/已取消全部规格读取/.test(error?.message || String(error))) {
          tmallSkuProgress = { ...(tmallSkuProgress || {}), phase: "cancelled", percent: 100 };
          renderTmallSkuProgress();
          showStatus("已取消进阶下载，并恢复任务开始前选择的规格。", "success");
          return;
        }
        if (allSkuMainImages) {
          const interrupted = tmallCollectorConnectionInterrupted(error);
          const userMessage = interrupted
            ? "页面在切换规格时发生了跳转，全部规格读取已停止；本次不会生成不完整资料包。页面重新识别后可再次下载。"
            : `全部规格读取未完成：${error?.message || String(error)}`;
          tmallSkuProgress = {
            ...(tmallSkuProgress || {}),
            phase: "error",
            percent: 100,
            failureCount: Math.max(1, Number(tmallSkuProgress?.failureCount || 0)),
            currentLabel: userMessage
          };
          renderTmallSkuProgress();
          if (interrupted) scheduleActivePageDetection();
          throw new Error(userMessage);
        }
        collectionFailures.push({ name: label, error: error?.message || String(error) });
      }
    }
    if (!tmallProduct) throw new Error("当前商品的基础资料尚未识别成功");
    showStatus("页面资料已读取，正在确认可下载的视频", "progress", { percent: 48, dismissible: false });
    const resolvedVideos = options.video
      ? await sendToTab({ type: "RESOLVE_TMALL_VIDEOS", videos: tmallProduct?.media?.videos || [] }).catch(() => ({ ok: false, videoCandidates: [] }))
      : { ok: true, videoCandidates: [] };
    const response = await chrome.runtime.sendMessage({
      type: "DOWNLOAD_TMALL_PACKAGE",
      tabId: currentTab.id,
      itemId: currentPage.itemId,
      options: { ...options, allSkuMainImages },
      videoCandidates: resolvedVideos?.videoCandidates || [],
      collectionFailures,
      context: currentContextDescriptor()
    });
    if (!response?.ok) throw new Error(response?.error || "商品资料包创建失败");
    renderBatchJob(response);
    showStatus("资料包已开始生成，进度会持续显示在右侧任务卡中；评价和问大家需单独下载。", "progress", { percent: 55, dismissible: false });
  } finally {
    tmallPackageRequestActive = false;
    updateButtons();
  }
}

async function ensureTmallQaReady() {
  tmallQaReady = await sendToTab({ type: "CHECK_TMALL_QA_READY" }).catch(() => ({ ready: false }));
  if (tmallQaReady?.ready) {
    tmallQaGuided = false;
    renderTmallQaAction();
    return true;
  }
  await sendToTab({ type: "GUIDE_TMALL_OPEN_QA" }).catch(() => {});
  tmallQaGuided = true;
  renderTmallQaAction();
  showStatus("请先在商品页点击橙色框标出的“查看全部问答”，打开问答列表后再点下载。", "warning");
  return false;
}

async function exportTmallData() {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  await loadTmallProduct("product_data", { allSkus: false });
  const response = await chrome.runtime.sendMessage({ type: "EXPORT_TMALL_PRODUCT", itemId: currentPage.itemId });
  if (!response?.ok) throw new Error(response?.error || "商品数据导出失败");
  lastDownloadId = response.downloadId || null;
  showStatus(`商品数据已导出：${response.filename}`, "success", { showDownloads: Boolean(lastDownloadId) });
}

async function collectTmallQa() {
  if (!ui.consent.checked) throw new Error("请先确认使用范围");
  if (!(await ensureTmallQaReady())) return null;
  const response = await chrome.runtime.sendMessage({
    type: "START_TMALL_TASK",
    taskKind: "qa",
    tabId: currentTab.id,
    itemId: currentPage.itemId,
    sourceUrl: currentPage.url,
    sourceTitle: tmallProduct?.title || currentPage.title
  });
  if (!response?.ok) throw new Error(response?.error || "问大家任务创建失败");
  renderTask(response.task);
  const started = await sendToTab({
    type: "START_TMALL_QA",
    taskId: response.task.id,
    tabId: currentTab.id,
    savedCount: response.task.questionCount || 0
  });
  if (!started?.ok) throw new Error(started?.error || "问大家下载未能开始");
  showStatus("问大家下载已开始，可查看进度、暂停或继续；每题只保存当前展示的一条回答。", "progress");
  return response.task;
}

async function startDouyinCommentCollection() {
  if (douyinCommentMutation) throw new Error("正在切换评论任务，请稍后再试");
  const identity = { tabId: currentTab?.id, awemeId: String(currentPage?.awemeId || "") };
  if (!matchesCurrentDouyinCommentPage(identity)) throw new Error("请先重新识别当前抖音作品");
  douyinCommentMutation = { ...identity, kind: "starting" };
  updateButtons();
  try {
    const refreshed = await sendToTab({ type: "PING_PAGE" });
    if (!refreshed?.ok) throw new Error(refreshed?.error || "当前作品未能识别");
    if (!matchesCurrentDouyinCommentPage(identity) || String(refreshed.page?.awemeId || "") !== identity.awemeId) {
      throw new Error("当前作品已变化，请重新识别后再读取评论");
    }
    currentPage = refreshed.page;
    const previousTask = currentTask;
    const resumable = previousTask && String(previousTask.awemeId) === identity.awemeId
      && ["paused", "stopped", "interrupted"].includes(previousTask.status);
    const response = await chrome.runtime.sendMessage(resumable ? {
      type: "RESUME_TASK", taskId: previousTask.id, tabId: identity.tabId, sourceUrl: currentPage.url
    } : {
      type: "START_TASK", tabId: identity.tabId, sourceUrl: currentPage.url,
      sourceTitle: currentWork()?.title || currentPage.title, sourceAuthor: currentWork()?.author || ""
    });
    if (!response?.ok) throw new Error(response?.error || "评论任务创建失败");
    if (!matchesCurrentDouyinCommentPage(identity) || response.task?.tabId !== identity.tabId
        || String(response.task?.awemeId || "") !== identity.awemeId || !response.task?.id) {
      throw new Error("评论任务与当前作品不一致，请重新识别后再读取");
    }
    if (previousTask?.id && previousTask.id !== response.task.id) retiredDouyinCommentTaskIds.add(previousTask.id);
    douyinCommentMutation.taskId = response.task.id;
    renderTask(response.task);
    const startResponse = await chrome.tabs.sendMessage(identity.tabId, {
      type: "START_COMMENTS", taskId: response.task.id, awemeId: identity.awemeId
    });
    if (!startResponse?.ok) throw new Error(startResponse?.error || "评论下载未能开始");
  } finally {
    douyinCommentMutation = null;
    updateButtons();
  }
}

async function startCollection() {
  if (isXhsPage() && pageScope() === "note") {
    if (!ui.consent.checked) throw new Error("请先确认使用范围");
    await refreshXhsPage();
    const note = xhsPageData?.note;
    if (!note?.noteId) throw new Error("请先重新识别当前小红书笔记");
    const lockedTabId = currentTab.id;
    const lockedNoteId = String(note.noteId);
    const isCurrentNote = () => currentTab?.id === lockedTabId && String(xhsPageData?.note?.noteId || "") === lockedNoteId;
    const resumable = currentTask
      && currentTask.noteId === note.noteId
      && ["paused", "interrupted", "failed", "finished"].includes(currentTask.status);
    const limit = 0;
    const started = await chrome.runtime.sendMessage({
      type: "START_XHS_COMMENT_TASK",
      tabId: lockedTabId,
      note,
      sourceUrl: currentPage.url,
      limit,
      reset: !resumable
    });
    if (!started?.ok) throw new Error(started?.error || "小红书评论任务创建失败");
    if (isCurrentNote()) renderTask(started.task);
    let collected;
    try {
      collected = await chrome.tabs.sendMessage(lockedTabId, {
        type: "COLLECT_XHS_COMMENTS",
        expectedNoteId: lockedNoteId,
        taskId: started.task.id,
        limit,
        seedComments: started.task.comments || []
      });
      if (!collected?.ok) throw new Error(collected?.error || "小红书评论下载未能继续");
      if (String(collected.note?.noteId || "") !== lockedNoteId) throw new Error("当前笔记已变化，本次读取未写入原笔记记录。");
    } catch (error) {
      const interrupted = await chrome.runtime.sendMessage({
        type: "FINISH_XHS_COMMENT_TASK",
        taskId: started.task.id,
        noteId: lockedNoteId,
        tabId: lockedTabId,
        completeness: "partial_interrupted",
        doneReason: "page_interrupted"
      }).catch(() => null);
      if (interrupted?.task && isCurrentNote()) renderTask(interrupted.task);
      throw error;
    }
    const finished = await chrome.runtime.sendMessage({
      type: "FINISH_XHS_COMMENT_TASK",
      taskId: started.task.id,
      noteId: lockedNoteId,
      tabId: lockedTabId,
      comments: collected.completeness === "partial_storage_limit" ? [] : (collected.comments || []),
      declared: collected.declared,
      rounds: collected.rounds,
      completeness: collected.completeness,
      doneReason: collected.doneReason
    });
    if (!finished?.ok) throw new Error(finished?.error || "小红书评论进度保存失败");
    if (isCurrentNote()) renderTask(finished.task);
    if (isCurrentNote()) {
      const savedCount = Number.isFinite(finished.task.commentCount) && finished.task.commentCount >= 0
        ? finished.task.commentCount : null;
      const savedSummary = savedCount === null ? "已保存数量尚未确认" : `当前已确认保存 ${savedCount} 条`;
      const feedback = {
        complete_visible_panel_exhausted: [`当前可见一级评论已加载到底；${savedSummary}。可导出已有结果。`, "success"],
        partial_limit_sample: [`本次已按数量范围停止；${savedSummary}。可导出已有结果，更多评论需手动加载后再读取。`, "warning"],
        partial_current_loaded: [`本次已读取当前已加载评论；${savedSummary}。手动加载更多后可再次读取，或导出已有结果。`, "warning"],
        partial_selector_drift: [`未能确认当前评论区，无法确认读取完整；${savedSummary}。请手动打开原笔记评论区后重新读取，或导出已有结果。`, "warning"],
        partial_storage_limit: [`本地任务空间已达安全上限；${savedSummary}，未保存的评论不计入结果。请先导出已有结果，再按需清理旧任务后重新读取。`, "warning"],
        partial_progress_save_failed: [`读取期间保存进度失败；${savedSummary}。请先导出已有结果，再留在原笔记重新读取并核对数量。`, "error"],
        partial_page_changed: [`读取期间页面已切换；${savedSummary}，仅保留原笔记评论。请回到原笔记核对后重新读取，或导出原笔记已有结果。`, "warning"],
        partial_user_paused: [`本次读取已停止；${savedSummary}。可导出已有结果，需要补充时请在原笔记手动加载后再次读取。`, "warning"],
        partial_interrupted: [`本次读取已中断；${savedSummary}。请先导出已有结果，回到原笔记重新识别后再读取。`, "warning"]
      }[finished.task.completeness] || [`本次读取状态尚未确认；${savedSummary}。请先核对并导出已有结果，再重新识别原笔记后读取。`, "warning"];
      showStatus(feedback[0], savedCount === null ? "warning" : feedback[1]);
    }
    return;
  }
  if (isCommercePage()) {
    const refreshed = await sendToTab({ type: "PING_TMALL" });
    currentPage = refreshed.page;
    const qaTask = currentTask?.taskKind === "qa";
    if (qaTask) {
      if (!(await ensureTmallQaReady())) return;
      const response = await chrome.runtime.sendMessage({
        type: "START_TMALL_TASK",
        taskKind: "qa",
        tabId: currentTab.id,
        itemId: currentPage.itemId,
        sourceUrl: currentPage.url,
        sourceTitle: tmallProduct?.title || currentPage.title
      });
      if (!response?.ok) throw new Error(response?.error || "问大家任务继续失败");
      renderTask(response.task);
      const started = await sendToTab({
        type: "START_TMALL_QA",
        taskId: response.task.id,
        tabId: currentTab.id,
        savedCount: response.task.questionCount || 0
      });
      if (!started?.ok) throw new Error(started?.error || "问大家下载未能继续");
      return;
    }
    tmallReviewReady = await sendToTab({ type: "CHECK_TMALL_REVIEWS_READY" });
    if (!tmallReviewReady?.ready) {
      await sendToTab({ type: "GUIDE_TMALL_OPEN_REVIEWS" }).catch(() => {});
      tmallReviewGuided = true;
      renderTask(currentTask);
      showStatus("请先在商品页点击橙色框标出的“查看全部评价”，打开评价列表后再点开始下载。", "warning");
      return;
    }
    tmallReviewGuided = false;
    const response = await chrome.runtime.sendMessage({
      type: "START_TMALL_TASK",
      taskKind: "reviews",
      tabId: currentTab.id,
      itemId: currentPage.itemId,
      sourceUrl: currentPage.url,
      sourceTitle: tmallProduct?.title || currentPage.title
    });
    if (!response?.ok) throw new Error(response?.error || "评价任务创建失败");
    renderTask(response.task);
    const started = await sendToTab({
      type: "START_TMALL_REVIEWS",
      taskId: response.task.id,
      tabId: currentTab.id,
      savedCount: response.task.reviewCount || 0
    });
    if (!started?.ok) throw new Error(started?.error || "评价下载未能开始");
    return;
  }
  if (currentPlatform === "douyin") return startDouyinCommentCollection();
  const refreshed = await sendToTab({ type: "PING_PAGE" });
  currentPage = refreshed.page;
  const resumable = currentTask
    && currentTask.awemeId === currentPage.awemeId
    && ["paused", "stopped", "interrupted"].includes(currentTask.status);
  const response = await chrome.runtime.sendMessage(resumable ? {
    type: "RESUME_TASK",
    taskId: currentTask.id,
    tabId: currentTab.id,
    sourceUrl: currentPage.url
  } : {
    type: "START_TASK",
    tabId: currentTab.id,
    sourceUrl: currentPage.url,
    sourceTitle: currentWork()?.title || currentPage.title,
    sourceAuthor: currentWork()?.author || ""
  });
  if (!response?.ok) throw new Error(response?.error || "评论任务创建失败");
  renderTask(response.task);
  const startResponse = await sendToTab({ type: "START_COMMENTS" });
  if (!startResponse?.ok) throw new Error(startResponse?.error || "评论下载未能开始");
}

async function stopCollection() {
  if (!currentTask) return;
  if (isXhsPage() && pageScope() === "note") {
    try { await sendToTab({ type: "PAUSE_XHS_COMMENTS" }); } catch (_error) { /* page may have changed */ }
    const response = await chrome.runtime.sendMessage({
      type: "PAUSE_XHS_COMMENT_TASK",
      tabId: currentTab.id,
      noteId: currentTask.noteId,
      taskId: currentTask.id
    });
    if (!response?.ok) throw new Error(response?.error || "小红书评论任务暂停失败");
    renderTask(response.task);
    return;
  }
  if (isCommercePage()) {
    const qaTask = currentTask.taskKind === "qa";
    try { await sendToTab({ type: qaTask ? "PAUSE_TMALL_QA" : "PAUSE_TMALL_REVIEWS" }); } catch (_error) { /* page may have changed */ }
    const response = await chrome.runtime.sendMessage({
      type: "PAUSE_TMALL_TASK",
      tabId: currentTab.id,
      itemId: currentPage.itemId,
      taskId: currentTask.id
    });
    if (response?.ok) renderTask(response.task);
    return;
  }
  try { await sendToTab({ type: "STOP_COMMENTS" }); } catch (_error) { /* page may have changed */ }
  const response = await chrome.runtime.sendMessage({
    type: "PAUSE_TASK",
    tabId: currentTab.id,
    taskId: currentTask.id,
    reason: "user_paused"
  });
  if (response?.ok) renderTask(response.task);
}

async function exportComments() {
  if (isXhsPage() && pageScope() === "note") {
    const response = await chrome.runtime.sendMessage({
      type: "EXPORT_XHS_COMMENT_TASK",
      noteId: currentTask?.noteId,
      taskId: currentTask?.id
    });
    if (!response?.ok) throw new Error(response?.error || "小红书评论导出失败");
    lastDownloadId = response.downloadId || null;
    showStatus(`已独立导出 ${response.commentCount} 条一级评论：${response.filename}`, "success", { showDownloads: Boolean(lastDownloadId) });
    return;
  }
  if (isCommercePage()) {
    if (currentTask?.taskKind === "qa") {
      const response = await chrome.runtime.sendMessage({
        type: "EXPORT_TMALL_QA",
        tabId: currentTab.id,
        itemId: currentPage.itemId,
        taskId: currentTask.id
      });
      if (!response?.ok) throw new Error(response?.error || "问大家导出失败");
      lastDownloadId = response.downloadId || null;
      showStatus(`已生成 ${response.questionCount} 个问题、${response.answerCount} 条展示回答：${response.filename}`, "success", {
        showDownloads: Boolean(lastDownloadId)
      });
      return;
    }
    const response = await chrome.runtime.sendMessage({
      type: "EXPORT_TMALL_REVIEWS",
      tabId: currentTab.id,
      itemId: currentPage.itemId,
      taskId: currentTask.id
    });
    if (!response?.ok) throw new Error(response?.error || "评价导出失败");
    lastDownloadId = response.downloadId || null;
    showStatus(`已生成 ${response.reviewCount} 条评价：${response.filename}`, "success", { showDownloads: Boolean(lastDownloadId) });
    renderTask(response.task);
    return;
  }
  const response = await chrome.runtime.sendMessage({ type: "EXPORT_TASK", taskId: currentTask.id });
  if (!response?.ok) throw new Error(response?.error || "评论导出失败");
  lastDownloadId = response.downloadId || null;
  showStatus(`已生成 ${response.commentCount} 条一级评论：${response.filename}`, "success", { showDownloads: Boolean(lastDownloadId) });
  renderTask(response.task);
}

async function clearComments() {
  const noun = isCommercePage() ? (currentTask?.taskKind === "qa" ? "问答" : "评价") : "评论";
  if (!currentTask || !confirm(`删除后将无法继续本次${noun}下载，已导出的文件不会受到影响。\n\n确认删除本次记录吗？`)) return;
  if (currentPlatform === "douyin") {
    if (douyinCommentMutation) throw new Error("正在切换评论任务，请稍后再试");
    const task = currentTask;
    const identity = { tabId: task.tabId, awemeId: String(task.awemeId || "") };
    if (!matchesCurrentDouyinCommentPage(identity)) throw new Error("当前作品已变化，请返回原作品后再删除记录");
    douyinCommentMutation = { ...identity, taskId: task.id, kind: "clearing" };
    updateButtons();
    try {
      const reset = await chrome.tabs.sendMessage(identity.tabId, { type: "RESET_COMMENTS", taskId: task.id, awemeId: identity.awemeId });
      if (!reset?.ok) throw new Error(reset?.error || "页面评论任务未能重置，记录尚未删除；请刷新原作品页后再试");
      const cleared = await chrome.runtime.sendMessage({ type: "CLEAR_TASK", taskId: task.id, tabId: identity.tabId, awemeId: identity.awemeId });
      if (!cleared?.ok) throw new Error(cleared?.error || "评论记录删除失败，原记录仍保留");
      retiredDouyinCommentTaskIds.add(task.id);
      if (matchesCurrentDouyinCommentPage(identity) && currentTask?.id === task.id) renderTask(null);
    } finally {
      douyinCommentMutation = null;
      updateButtons();
    }
    return;
  }
  const response = await chrome.runtime.sendMessage(isXhsPage() && pageScope() === "note"
    ? { type: "CLEAR_XHS_COMMENT_TASK", noteId: currentTask.noteId, taskId: currentTask.id }
    : { type: isCommercePage() ? "CLEAR_TMALL_TASK" : "CLEAR_TASK", taskId: currentTask.id });
  if (response?.ok) renderTask(null);
}

async function dismissCurrentTask() {
  if (!currentTask?.id) return;
  const noun = isCommercePage() ? (currentTask?.taskKind === "qa" ? "问答" : "评价") : "评论";
  const response = await chrome.runtime.sendMessage(isXhsPage() && pageScope() === "note"
    ? { type: "DISMISS_XHS_COMMENT_TASK", noteId: currentTask.noteId, taskId: currentTask.id }
    : {
      type: "DISMISS_TASK_CARD",
      platform: isCommercePage() ? "commerce" : "douyin",
      taskId: currentTask.id
    });
  if (!response?.ok) throw new Error(response?.error || `关闭${noun}下载记录失败`);
  renderTask(null);
  showStatus(`已收起本次${noun}下载记录，已下载或已导出的文件不受影响。`, "success");
}

async function guarded(operation, button = null) {
  if (button && busyButtons.has(button)) return;
  if (button) {
    busyButtons.add(button);
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
  }
  try {
    await operation();
  } catch (error) {
    showStatus(errorText(error), "error");
  } finally {
    if (button) {
      busyButtons.delete(button);
      button.removeAttribute("aria-busy");
      // Buttons such as “重新识别” and “加载更多” are not state-managed by
      // updateButtons(). Restore their interactive state after the task ends;
      // stateful actions will be disabled again by updateButtons() when needed.
      button.disabled = false;
    }
    updateButtons();
  }
}

ui.refreshPage.addEventListener("click", () => guarded(async () => {
  const navigateUrl = String(ui.refreshPage.dataset.navigateUrl || "");
  if (navigateUrl && currentTab?.id) {
    await chrome.tabs.update(currentTab.id, { url: navigateUrl });
    return;
  }
  showStatus(isCommercePage() ? "正在重新识别当前商品……" : isXhsPage() ? "正在读取当前小红书页面……" : isWeiboPage() ? "正在读取当前微博页面……" : "正在读取当前页面已加载作品……");
  const result = await detectPage({ resetWorks: currentPlatform === "douyin" });
  if (result?.status !== "superseded") showStatus(result?.message || "识别尚未完成，请检查当前页面。", result?.status === "success" ? "success" : result?.status === "failed" ? "error" : "warning");
}, ui.refreshPage));
ui.consent.addEventListener("change", async (event) => {
  if (!event.isTrusted) {
    await hasCurrentDisclosureConsent();
    return;
  }
  const requestedAccepted = ui.consent.checked;
  ui.consent.disabled = true;
  try {
    const response = await chrome.runtime.sendMessage({
      type: "SET_DISCLOSURE_CONSENT",
      accepted: requestedAccepted
    });
    if (!response?.ok) throw new Error(response?.error || "授权状态更新失败");
    ui.consent.checked = response.accepted === true;
    ui.disclosureCard.hidden = ui.consent.checked;
    if (ui.consent.checked) await loadXhsBusinessProject();
    else {
      xhsBusinessProject = null;
      xhsProjectNameDraft = "";
      renderXhsProject();
    }
    await detectPage();
  } catch (error) {
    await hasCurrentDisclosureConsent().catch(() => {});
    showStatus(error?.message || String(error), "error");
  } finally {
    ui.consent.disabled = false;
    updateButtons();
  }
});
ui.manageConsent.addEventListener("click", (event) => {
  if (!event.isTrusted) return;
  ui.disclosureCard.hidden = false;
  ui.consent.focus();
});

chrome.storage.onChanged.addListener((changes, areaName) => {
  if (areaName !== "local") return;
  if (Object.hasOwn(changes, XHS_BUSINESS_PROJECT_KEY)) {
    hasCurrentDisclosureConsent().then(async (accepted) => {
      if (accepted) await loadXhsBusinessProject();
      else {
        xhsBusinessProject = null;
        xhsProjectNameDraft = "";
        renderXhsProject();
        updateButtons();
      }
    }).catch(() => {});
  }
  if (!RuntimePolicy.consentStorageKeys().some((key) => Object.hasOwn(changes, key))) return;
  hasCurrentDisclosureConsent().then(async (accepted) => {
    if (!accepted) {
      xhsBusinessProject = null;
      xhsProjectNameDraft = "";
      xhsSelectedIds.clear();
      xhsSelectionReasons.clear();
      weiboPageData = null;
      weiboCommentsData = null;
      weiboSelectedIds.clear();
      works = [];
      selectedIds.clear();
      renderXhsProject();
      renderWorks();
      renderTask(null);
    } else {
      await loadXhsBusinessProject();
    }
    updateButtons();
    await detectPage();
  }).catch(() => {});
});
ui.copyOfficialAccount.addEventListener("click", () => guarded(async () => {
  await copyText("布兰德老白BrandBai");
  showContactStatus("公众号名称已复制");
}, ui.copyOfficialAccount));
ui.copySupportEmail.addEventListener("click", () => guarded(async () => {
  await copyText("brandlaobai@163.com");
  showContactStatus("邮箱地址已复制");
}, ui.copySupportEmail));
ui.singleCommerceCollect.addEventListener("click", () => guarded(async () => {
  assertDouyinProductDataAvailable();
  showStatus("正在打开当前作品的商品卡并读取公开商品资料…", "progress");
  const response = await sendToTab({ type: "COLLECT_DOUYIN_COMMERCE_PRODUCTS" });
  if (!response?.ok) throw new Error(response?.error || "商品资料读取失败");
  await refreshWorksFromStore(true);
  await refreshDouyinProductSurface();
  const product = response.commerce?.products?.[0] || null;
  const recognition = response.recognitionState || (product ? RecognitionState?.douyinProduct(product) : null);
  const pauseNote = response.playbackPaused ? "；作品已暂停，避免自动切换" : "";
  showStatus(`${recognition?.summary || "商品资料已绑定到当前作品"}${pauseNote}`, "success");
}, ui.singleCommerceCollect));
ui.singleCommerceDiagnostic?.addEventListener("click", () => guarded(exportDouyinProductDiagnostic, ui.singleCommerceDiagnostic));
ui.singleCommerceDownload.addEventListener("click", () => guarded(
  () => requestDouyinCommercePackage(),
  ui.singleCommerceDownload
));
ui.douyinProductReviewStart.addEventListener("click", () => guarded(startDouyinProductReviews, ui.douyinProductReviewStart));
ui.douyinProductReviewLocate.addEventListener("click", () => guarded(locateDouyinProductReviewTab, ui.douyinProductReviewLocate));
ui.douyinProductReviewPause.addEventListener("click", () => guarded(pauseDouyinProductReviews, ui.douyinProductReviewPause));
ui.douyinProductReviewExport.addEventListener("click", () => guarded(exportDouyinProductReviews, ui.douyinProductReviewExport));
ui.douyinProductReviewClear.addEventListener("click", () => guarded(clearDouyinProductReviews, ui.douyinProductReviewClear));
ui.singleBundle.addEventListener("click", () => guarded(() => requestDownload([currentPage.awemeId], {
  video: true, images: true, cover: true, audio: true, caption: false
}, "single_bundle"), ui.singleBundle));
ui.singleMedia.addEventListener("click", () => guarded(() => requestDownload([currentPage.awemeId], { video: true, images: true }), ui.singleMedia));
ui.singleCover.addEventListener("click", () => guarded(() => requestDownload([currentPage.awemeId], { video: false, images: false, cover: true }), ui.singleCover));
ui.singleAudio.addEventListener("click", () => guarded(() => requestDownload([currentPage.awemeId], { video: false, images: false, audio: true }), ui.singleAudio));
ui.singleCaption.addEventListener("click", () => guarded(() => requestDownload([currentPage.awemeId], { video: false, images: false, caption: true }), ui.singleCaption));
ui.singleData.addEventListener("click", () => guarded(() => exportWorks([currentPage.awemeId]), ui.singleData));
ui.tmallBundle.addEventListener("click", () => guarded(() => requestTmallPackage({ mainImages: true, detailImages: true, video: true, allSkuMainImages: false }), ui.tmallBundle));
ui.tmallAllSkuMainImages.addEventListener("click", () => guarded(() => requestTmallPackage({ mainImages: true, detailImages: false, video: false, allSkuMainImages: true }), ui.tmallAllSkuMainImages));
ui.tmallSkuPause.addEventListener("click", () => guarded(() => controlTmallSkuCollection("pause"), ui.tmallSkuPause));
ui.tmallSkuResume.addEventListener("click", () => guarded(() => controlTmallSkuCollection("resume"), ui.tmallSkuResume));
ui.tmallSkuCancel.addEventListener("click", () => guarded(() => controlTmallSkuCollection("cancel"), ui.tmallSkuCancel));
ui.tmallMainImages.addEventListener("click", () => guarded(() => requestTmallPackage({ mainImages: true, detailImages: false, video: false, allSkuMainImages: false }), ui.tmallMainImages));
ui.tmallDetailImages.addEventListener("click", () => guarded(() => requestTmallPackage({ mainImages: false, detailImages: true, video: false }), ui.tmallDetailImages));
ui.tmallVideo.addEventListener("click", () => guarded(() => requestTmallPackage({ mainImages: false, detailImages: false, video: true }), ui.tmallVideo));
ui.tmallData.addEventListener("click", () => guarded(exportTmallData, ui.tmallData));
ui.tmallQa.addEventListener("click", () => guarded(() => collectTmallQa(true), ui.tmallQa));
ui.xhsBundle.addEventListener("click", () => guarded(() => requestXhsPackage({ includeData: true, includeAssets: true, includeComments: false }), ui.xhsBundle));
ui.xhsImages.addEventListener("click", () => guarded(() => requestXhsPackage({ includeData: false, includeAssets: true, includeComments: false }), ui.xhsImages));
ui.xhsData.addEventListener("click", () => guarded(exportXhsData, ui.xhsData));
ui.xhsSelectAll.addEventListener("click", () => {
  (xhsPageData?.records || []).forEach((row) => {
    xhsSelectedIds.add(row.noteId);
    xhsSelectionReasons.set(row.noteId, "手动选择");
  });
  renderXhsPage();
});
ui.xhsClearSelection.addEventListener("click", () => { xhsSelectedIds.clear(); xhsSelectionReasons.clear(); renderXhsPage(); });
ui.xhsSelectPinnedRecent.addEventListener("click", () => {
  const selected = XiaohongshuModel.selectPinnedAndRecent(xhsPageData?.records || [], Number(ui.xhsRecentN.value) || 5);
  xhsSelectedIds.clear();
  xhsSelectionReasons.clear();
  selected.records.forEach((row) => {
    xhsSelectedIds.add(row.noteId);
    xhsSelectionReasons.set(row.noteId, row.selectionReason);
  });
  showStatus(selected.completeness === "complete_visible_pinned_plus_recent_n"
    ? `已选择全部 ${selected.pinnedCount} 条置顶和最近 ${selected.recentSelected} 条非置顶笔记。`
    : `当前仅加载到 ${selected.recentSelected} 条非置顶笔记，可继续加载更多。`, selected.completeness.startsWith("complete") ? "success" : "warning");
  renderXhsPage();
});
ui.xhsLoadMore.addEventListener("click", () => guarded(async () => {
  const beforeIds = new Set((xhsPageData?.records || []).map((row) => row.noteId));
  showStatus("正在更新小红书页面已加载笔记；更多内容请先在页面手动加载。", "progress");
  await refreshXhsPage();
  const records = xhsPageData?.records || [];
  const added = records.filter((row) => !beforeIds.has(row.noteId)).length;
  showStatus(`当前页面已加载 ${records.length} 条笔记${added ? `，新增 ${added} 条` : ""}；更多内容请手动加载后再更新。`, records.length ? "success" : "warning");
}, ui.xhsLoadMore));
ui.xhsRecentN.addEventListener("change", () => { ui.xhsRecentN.value = String(Math.min(100, Math.max(1, Number(ui.xhsRecentN.value) || 5))); });
ui.xhsListBundle.addEventListener("click", () => guarded(() => requestXhsPackage({ includeData: true, includeAssets: true, includeComments: false }), ui.xhsListBundle));
ui.xhsListData.addEventListener("click", () => guarded(exportXhsData, ui.xhsListData));
ui.xhsAddProject.addEventListener("click", () => guarded(addXhsSelectionToProject, ui.xhsAddProject));
ui.xhsExportProject.addEventListener("click", () => guarded(exportXhsBusinessProject, ui.xhsExportProject));
ui.xhsClearProject.addEventListener("click", () => guarded(clearXhsBusinessProject, ui.xhsClearProject));
ui.weiboBundle.addEventListener("click", () => guarded(() => requestWeiboPackage({ includeData: true, includeAssets: true, includeComments: false }), ui.weiboBundle));
ui.weiboAssets.addEventListener("click", () => guarded(() => requestWeiboPackage({ includeData: false, includeAssets: true, includeComments: false }), ui.weiboAssets));
ui.weiboData.addEventListener("click", () => guarded(exportWeiboData, ui.weiboData));
ui.weiboComments.addEventListener("click", () => guarded(() => collectWeiboComments(true), ui.weiboComments));
if (ui.weiboCommentsStop) ui.weiboCommentsStop.addEventListener("click", () => guarded(stopWeiboComments, ui.weiboCommentsStop));
ui.weiboSelectAll.addEventListener("click", () => {
  (weiboPageData?.records || []).forEach((row) => weiboSelectedIds.add(row.postId));
  renderWeiboPage();
});
ui.weiboClearSelection.addEventListener("click", () => { weiboSelectedIds.clear(); renderWeiboPage(); });
ui.weiboSelectPinnedRecent.addEventListener("click", () => {
  const scope = pageScope();
  const selected = WeiboModel.selectVisibleRange(weiboPageData?.records || [], Number(ui.weiboRecentN.value) || 5, scope);
  weiboSelectedIds.clear();
  selected.records.forEach((row) => weiboSelectedIds.add(row.postId));
  const successText = scope === "profile"
    ? `已选择全部 ${selected.pinnedCount} 条置顶和最近 ${selected.recentSelected} 条非置顶微博。`
    : `已选择当前${scope === "search" ? "搜索结果" : "首页列表"}前 ${selected.selected} 条微博。`;
  const partialCount = scope === "profile" ? selected.recentSelected : selected.selected;
  showStatus(selected.completeness.startsWith("complete")
    ? successText
    : `当前仅加载到 ${partialCount} 条微博，可继续加载更多。`, selected.completeness.startsWith("complete") ? "success" : "warning");
  renderWeiboPage();
});
ui.weiboLoadMore.addEventListener("click", () => guarded(async () => {
  const scope = pageScope();
  showStatus(`正在低频滚动微博${scope === "profile" ? "主页" : scope === "search" ? "搜索结果页" : "首页"}并识别更多内容……`);
  const response = await sendToTab({ type: "AUTO_LOAD_MORE_WEIBO", rounds: 6 });
  if (!response?.ok) throw new Error(response?.error || "微博页面自动加载失败");
  await refreshWeiboPage();
  showStatus(`本轮新增识别 ${response.added || 0} 条，当前共 ${weiboPageData?.records?.length || 0} 条微博。`, response.added ? "success" : "warning");
}, ui.weiboLoadMore));
ui.weiboRecentN.addEventListener("change", () => { ui.weiboRecentN.value = String(Math.min(100, Math.max(1, Number(ui.weiboRecentN.value) || 5))); });
ui.weiboListBundle.addEventListener("click", () => guarded(() => requestWeiboPackage({ includeData: true, includeAssets: true, includeComments: false }), ui.weiboListBundle));
ui.weiboListData.addEventListener("click", () => guarded(exportWeiboData, ui.weiboListData));
ui.xhsProjectName.addEventListener("change", () => guarded(async () => {
  const storedProject = await loadXhsBusinessProject();
  if (!storedProject) return;
  await saveXhsBusinessProject(XiaohongshuModel.customizeBusinessProjectName(storedProject, ui.xhsProjectName.value.trim()));
}, ui.xhsProjectName));
ui.xhsProjectName.addEventListener("input", () => { xhsProjectNameDraft = ui.xhsProjectName.value; });
ui.batchDismiss.addEventListener("click", () => guarded(dismissBatchJob, ui.batchDismiss));
ui.batchTaskToggle.addEventListener("click", () => {
  const collapsed = ui.batchTaskCard.dataset.collapsed === "true";
  ui.batchTaskCard.dataset.collapsed = String(!collapsed);
  ui.batchTaskToggle.textContent = collapsed ? "收起详情" : "查看详情";
  ui.batchTaskToggle.setAttribute("aria-expanded", String(collapsed));
  syncTaskCenter();
});
ui.statusDismiss.addEventListener("click", () => showStatus(""));
ui.workList.addEventListener("click", (event) => {
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;
  const row = target.closest(".work-row[data-aweme-id]");
  if (!row || !ui.workList.contains(row)) return;
  const selectButton = target.closest("button[data-work-select]")
    || row.querySelector("button[data-work-select]");
  if (!selectButton) return;
  const awemeId = selectButton.dataset.awemeId;
  const selected = selectButton.getAttribute("aria-pressed") !== "true";
  selectButton.setAttribute("aria-pressed", String(selected));
  selectButton.setAttribute("aria-label", `${selected ? "取消选择" : "选择"}作品`);
  showStatus("");
  if (selected) selectedIds.add(awemeId);
  else selectedIds.delete(awemeId);
  ui.selectedCount.textContent = `已选择 ${selectedIds.size} 条`;
  updateButtons();
});
ui.selectAll.addEventListener("click", () => { showStatus(""); works.forEach((work) => selectedIds.add(work.awemeId)); renderWorks(); });
ui.clearSelection.addEventListener("click", () => { showStatus(""); selectedIds.clear(); renderWorks(); });
ui.loadMoreWorks.addEventListener("click", () => guarded(async () => {
  showStatus("正在自动滚动页面并识别更多作品……", "progress");
  const response = await sendToTabWithTimeout({ type: "AUTO_LOAD_MORE_WORKS", rounds: 6 });
  if (!response?.ok) throw new Error(response?.error || "自动加载失败");
  await refreshWorksFromStore(true);
  if (response.timedOut) {
    showStatus(`页面已完成滚动，后台识别未能及时结束；当前显示 ${works.length} 条，可稍后重试。`, "warning");
  } else {
    showStatus(`本轮新增识别 ${response.added || 0} 条，当前共 ${works.length} 条作品。`, response.added ? "success" : "warning");
  }
}, ui.loadMoreWorks));
ui.selectPinnedRecent.addEventListener("click", () => guarded(async () => {
  if (currentPlatform === "tiktok" && pageScope() === "creator") {
    showStatus("正在确认当前页面的置顶作品与最近作品……", "progress");
    await loadWorks(true, false);
  }
  const response = await chrome.runtime.sendMessage({
    type: "SELECT_PINNED_RECENT",
    tabId: currentTab.id,
    pageType: pageScope(),
    recentN: Number(ui.recentN.value) || 5
  });
  if (!response?.ok) throw new Error(response?.error || "选择失败");
  selectedIds.clear();
  response.works.forEach((work) => selectedIds.add(work.awemeId));
  showStatus("");
  renderWorks();
}, ui.selectPinnedRecent));
for (const option of [ui.optionPrimary, ui.optionCover, ui.optionAudio, ui.optionCaption, ui.batchQualityStandard, ui.batchQualityHd]) {
  option.addEventListener("change", () => { showStatus(""); updateButtons(); });
}
ui.recentN.addEventListener("change", () => {
  ui.recentN.value = String(Math.min(100, Math.max(1, Number(ui.recentN.value) || 5)));
});
if (ui.xhsCommentLimit) ui.xhsCommentLimit.addEventListener("change", () => {
  showStatus("");
  updateButtons();
});
ui.batchDownload.addEventListener("click", () => guarded(() => requestDownload(Array.from(selectedIds), selectedDownloadOptions(), "batch"), ui.batchDownload));
ui.batchExport.addEventListener("click", () => guarded(() => exportWorks(Array.from(selectedIds)), ui.batchExport));
ui.batchPause.addEventListener("click", () => guarded(pauseBatchDownload, ui.batchPause));
ui.batchResume.addEventListener("click", () => guarded(resumeBatchDownload, ui.batchResume));
ui.batchExportCurrent.addEventListener("click", () => guarded(exportCurrentBatch, ui.batchExportCurrent));
ui.batchClear.addEventListener("click", () => guarded(clearBatchDownload, ui.batchClear));
ui.startButton.addEventListener("click", () => guarded(startCollection, ui.startButton));
ui.stopButton.addEventListener("click", () => guarded(stopCollection, ui.stopButton));
ui.exportButton.addEventListener("click", () => guarded(exportComments, ui.exportButton));
ui.clearButton.addEventListener("click", () => guarded(clearComments, ui.clearButton));
ui.commentDismiss.addEventListener("click", () => guarded(dismissCurrentTask, ui.commentDismiss));
ui.showDownloads.addEventListener("click", () => guarded(async () => {
  const response = await chrome.runtime.sendMessage({ type: "SHOW_DOWNLOAD", downloadId: lastDownloadId });
  if (!response?.ok) throw new Error(response?.error || "无法打开下载文件夹");
}, ui.showDownloads));

chrome.tabs.onActivated.addListener(() => {
  scheduleActivePageDetection();
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  const nextUrl = String(changeInfo?.url || tab?.url || "");
  if (isSameCommerceItemNavigation(tabId, nextUrl)) {
    currentTab = { ...(currentTab || {}), ...(tab || {}), id: tabId, url: nextUrl || currentTab?.url || "" };
    if (currentPage) currentPage = { ...currentPage, url: currentTab.url, contextUrl: currentTab.url };
    return;
  }
  const activeContextChanged = Boolean(tab?.active)
    && (Boolean(changeInfo?.url) || changeInfo?.status === "complete");
  const currentContextChanged = tabId === currentTab?.id && Boolean(changeInfo?.url);
  if (activeContextChanged || currentContextChanged) scheduleActivePageDetection();
});

chrome.runtime.onMessage.addListener((message, sender) => {
  if (!message || typeof message !== "object") return;
  if (message.type === "DOUYIN_COMMERCE_REVIEW_INTENT") {
    receiveDouyinProductReviewIntent(message, sender).catch(() => {});
    return;
  }
  if (message.type === "DOUYIN_COMMERCE_REVIEWS_UPDATED") {
    acceptDouyinProductReviewTask(message.task);
  }
  if (message.type === "TMALL_SKU_PROGRESS"
    && currentPlatform === "commerce"
    && (!sender?.tab?.id || sender.tab.id === currentTab?.id)) {
    const progress = message.progress || {};
    tmallSkuProgress = progress;
    renderTmallSkuProgress();
    const current = Number(progress.current || 0);
    const total = Number(progress.total || 0);
    const suffix = total ? ` · ${current}/${total}` : "";
    const sharedGalleryNote = tmallSharedGalleryCompletionNote(progress);
    const gallery = sharedGalleryNote
      ? ` · ${sharedGalleryNote}`
      : Number(progress.uniqueGalleryCount || 0) ? ` · 已识别 ${Number(progress.uniqueGalleryCount)} 组主图` : "";
    const failures = Number(progress.failureCount || 0) ? ` · ${Number(progress.failureCount)} 个规格暂未读取成功` : "";
    const currentLabel = String(progress.currentLabel || "").trim();
    const currentSku = currentLabel ? ` · ${currentLabel}` : "";
    const phaseText = {
      preparing: "正在确认页面规格",
      collecting: "正在整理全部规格与对应主图",
      pausing: "正在完成当前规格并暂停",
      paused: "全部规格读取已暂停",
      resuming: "正在继续读取全部规格",
      cancelling: "正在取消并恢复原规格",
      cancelled: "已取消全部规格读取",
      restoring: "正在恢复你原先选择的规格",
      complete: "全部规格与对应主图已整理，正在准备下载",
      partial: "已整理当前可读取的规格，正在准备下载",
      error: "部分规格主图暂未读取成功"
    }[progress.phase] || "正在整理全部规格与对应主图";
    const overallPercent = Math.min(35, Math.max(2, Math.round(Number(progress.percent || 0) * 0.35)));
    if (tmallSkuTaskActive(progress)) {
      showStatus("");
    } else {
      showStatus(`${phaseText}${suffix}${gallery}${currentSku}${failures}`, progress.phase === "error" ? "error" : progress.phase === "partial" ? "warning" : progress.phase === "cancelled" ? "success" : progress.phase === "complete" ? "success" : "progress", {
        persist: progress.phase === "complete",
        percent: overallPercent,
        dismissible: ["complete", "partial", "error", "cancelled"].includes(progress.phase)
      });
    }
    renderTmallScopeSummary();
    updateButtons();
  }
  if (message.type === "WORK_LOAD_MORE_PROGRESS"
    && (currentPlatform === "douyin" || currentPlatform === "tiktok")
    && (!sender?.tab?.id || sender.tab.id === currentTab?.id)) {
    if (message.stage === "scroll") {
      showStatus(`正在加载更多作品 ${message.round || 1}/${message.rounds || 6}……`, "progress");
    } else if (message.stage === "saving") {
      showStatus("页面滚动完成，正在保存识别结果……", "progress");
    }
  }
  if (message.type === "WORKS_RESET" && currentTab && message.tabId === currentTab.id) {
    works = [];
    selectedIds.clear();
    renderPage();
    renderWorks();
  }
  if (message.type === "WORKS_UPDATED" && currentTab && message.tabId === currentTab.id) {
    scheduleWorksRefreshFromStore();
  }
  if (message.type === "DOUYIN_PAGE_CHANGED"
    && (currentPlatform === "douyin" || currentPlatform === "tiktok")
    && sender?.tab?.id === currentTab?.id) {
    detectPage().catch(() => {});
  }
  if (message.type === "TASK_UPDATED" && canRenderCommentTaskUpdate(message.task)) {
    renderTask(message.task);
  }
  if (message.type === "TMALL_TASK_UPDATED" && message.task && currentTab && message.task.tabId === currentTab.id) {
    renderTask(message.task);
  }
  if (message.type === "XHS_PAGE_CHANGED" && isXhsPage() && sender?.tab?.id === currentTab?.id) {
    if (currentTask?.status === "running") showStatus("已自动暂停上一笔记的评论任务；已保存进度不会丢失。", "warning");
    (async () => {
      if (await hasCurrentDisclosureConsent()) await loadXhsBusinessProject();
      await detectPage();
    })().catch(() => {});
  }
  if (message.type === "XHS_SEARCH_FILTER_CHANGED" && isXhsPage() && pageScope() === "search"
    && sender?.tab?.id === currentTab?.id && message.search) {
    xhsPageData = {
      ...(xhsPageData || {}),
      search: { ...(xhsPageData?.search || {}), ...message.search }
    };
    renderPage();
  }
  if (message.type === "XHS_COMMENT_TASK_UPDATED" && isXhsPage() && pageScope() === "note"
    && message.task?.noteId === xhsPageData?.note?.noteId) {
    renderTask(message.task);
  }
  if (message.type === "WEIBO_PAGE_CHANGED" && isWeiboPage() && sender?.tab?.id === currentTab?.id) {
    detectPage().catch(() => {});
  }
  if (message.type === "WEIBO_COMMENT_PROGRESS" && weiboCommentRun && sender?.tab?.id === weiboCommentRun.tabId && String(message.postId || "") === weiboCommentRun.postId) {
    weiboCommentRun.count = Number(message.count || 0);
    updateButtons();
    if (isWeiboPage() && currentTab?.id === weiboCommentRun.tabId && String(currentPage?.postId || "") === weiboCommentRun.postId) showStatus(`正在读取微博一级评论 · 已读取 ${message.count || 0} 条，可停止并导出。`, "progress");
  }
  if (message.type === "DOWNLOAD_PROGRESS" && currentTab && message.tabId === currentTab.id) {
    showStatus(`正在准备第 ${message.current}/${message.total} 条作品……`, "progress");
  }
  if (message.type === "BATCH_ZIP_PROGRESS" && canRenderBatchMessage(message)) {
    renderBatchJob({ ...(currentBatchJob || {}), ...message, status: message.status || "running" });
  }
  if (message.type === "BATCH_ZIP_PAUSING" && canRenderBatchMessage(message)) {
    renderBatchJob({ ...(currentBatchJob || {}), ...message, status: "pausing" });
  }
  if (message.type === "BATCH_ZIP_PAUSED" && canRenderBatchMessage(message)) {
    renderBatchJob({ ...(currentBatchJob || {}), ...message, status: "paused" });
  }
  if (message.type === "BATCH_ZIP_RESUMED" && canRenderBatchMessage(message)) {
    renderBatchJob({ ...(currentBatchJob || {}), ...message, status: "running" });
  }
  if (message.type === "BATCH_ZIP_CLEARED" && canRenderBatchMessage(message)) {
    renderBatchJob(null);
    showStatus("本次批量下载任务已清空。", "success");
  }
  if (message.type === "BATCH_ZIP_DOWNLOAD_STARTED" && canRenderBatchMessage(message)) {
    renderBatchJob({ ...(currentBatchJob || {}), ...message, status: "saving" });
    lastDownloadId = message.downloadId || null;
    showStatus(`ZIP 已生成，正在保存：${compactDownloadFilename(message.filename)}`, "success", { showDownloads: Boolean(lastDownloadId), fullFilename: message.filename });
  }
  if (message.type === "BATCH_ZIP_DONE" && canRenderBatchMessage(message)) {
    const unavailableCount = Number(message.unavailableCount || 0);
    const failureCount = Number(message.failureCount || 0);
    const qualityExcludedCount = Number(message.qualityExcludedCount || 0);
    const optionalAbsentCount = Number(message.optionalAbsentCount || 0);
    const outcome = BatchOutcome.classify(message);
    const otherUnavailableCount = Math.max(0, unavailableCount - outcome.audioUnavailableWithVideoCount);
    renderBatchJob({
      ...(currentBatchJob || {}),
      ...message,
      status: outcome.status
    });
    lastDownloadId = message.downloadId || lastDownloadId;
    const realGapCounts = [
      outcome.audioUnavailableWithVideoCount
        ? `${outcome.audioUnavailableWithVideoCount} 项成片音频无法提取（对应视频已保存，可直接播放检查声音）`
        : "",
      otherUnavailableCount ? `${otherUnavailableCount} 项页面未提供` : "",
      failureCount ? `${failureCount} 项下载失败` : "",
      outcome.pendingCount ? `${outcome.pendingCount} 项尚未处理` : ""
    ].filter(Boolean);
    const qualityNote = qualityExcludedCount ? `${qualityExcludedCount} 项无效素材已自动过滤` : "";
    const optionalNote = optionalAbsentCount ? "当前商品页未展示主图视频，不计为资料缺口" : "";
    const sharedGalleryNote = currentPlatform === "commerce" ? tmallSharedGalleryCompletionNote() : "";
    if (outcome.qualityOnly) {
      const optionalText = optionalNote ? `；${optionalNote}` : "";
      const sharedGalleryText = sharedGalleryNote ? `；${sharedGalleryNote}` : "";
      showStatus(
        `批量下载完成：${compactDownloadFilename(message.filename)}；已自动过滤 ${qualityExcludedCount} 项无效素材，不计为资料缺口，不影响后续使用${sharedGalleryText}${optionalText}；详情已写入压缩包说明。`,
        "success",
        { showDownloads: Boolean(lastDownloadId), fullFilename: message.filename, persist: Boolean(sharedGalleryNote) }
      );
    } else {
      const noteParts = [...realGapCounts, qualityNote].filter(Boolean);
      if (sharedGalleryNote) noteParts.push(sharedGalleryNote);
      if (optionalNote) noteParts.push(optionalNote);
      const note = noteParts.length ? `；${noteParts.join("、")}，详情已写入压缩包说明` : "";
      let taskLabel = message.singlePackage ? "作品包" : "批量下载";
      if (message.packageKind === "douyin_commerce") taskLabel = "商品资料包";
      const lead = outcome.partial ? "当前已下载内容已导出" : outcome.hasRealGap ? `${taskLabel}部分完成` : `${taskLabel}完成`;
      showStatus(`${lead}：${compactDownloadFilename(message.filename)}${note}。`, outcome.tone, { showDownloads: Boolean(lastDownloadId), fullFilename: message.filename, persist: Boolean(sharedGalleryNote) });
    }
  }
  if (message.type === "BATCH_ZIP_FAILED" && canRenderBatchMessage(message)) {
    renderBatchJob({ ...(currentBatchJob || {}), ...message, status: message.status || "failed", resumable: Boolean(message.resumable) });
    showStatus(`ZIP 创建失败：${errorText(message.error || `请保持${platformDisplayName()}页面打开后重新创建资料包。`)}`, "error");
  }
  if (message.type === "COLLECTOR_PROGRESS" && message.progress) {
    const progress = message.progress;
    if (progress.status === "error") ui.progressDetail.textContent = "评论暂时无法继续加载，现有进度已保存。";
    if (progress.status === "opening_comment_surface") ui.progressDetail.textContent = "正在打开评论区，请保持当前作品页面打开。";
    if (progress.status === "collecting") {
      const saved = Number(progress.savedComments || currentTask?.commentCount || 0);
      const loaded = Number(progress.visibleItems || 0);
      ui.progressDetail.textContent = progress.reachedVisibleEnd
        ? `已自动滚动到当前评论区底部，正在确认并保存 ${saved} 条评论。`
        : `正在自动滚动评论区：已保存 ${saved} 条，页面已加载 ${loaded} 条。`;
    }
  }
});

(async () => {
  const stored = await chrome.storage.local.get(RuntimePolicy.consentStorageKeys());
  ui.consent.checked = RuntimePolicy.isCurrentConsent(stored);
  ui.disclosureCard.hidden = ui.consent.checked;
  if (ui.consent.checked) await loadXhsBusinessProject();
  await detectPage();
  await claimDouyinProductReviewIntent();
})().catch((error) => {
  setBadge("检测失败", "error");
  ui.pageHint.textContent = errorText(error);
  updateButtons();
});
