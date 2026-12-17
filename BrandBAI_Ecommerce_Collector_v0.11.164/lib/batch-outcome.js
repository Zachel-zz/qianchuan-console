(function attachBatchOutcome(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiBatchOutcome = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildBatchOutcome() {
  "use strict";

  function count(value) {
    const parsed = Number(value || 0);
    return Number.isFinite(parsed) ? Math.max(0, Math.floor(parsed)) : 0;
  }

  function classify(input = {}) {
    const partial = Boolean(input.partial);
    const unavailableCount = count(input.unavailableCount);
    const failureCount = count(input.failureCount);
    const qualityExcludedCount = count(input.qualityExcludedCount);
    const pendingCount = count(input.pendingCount);
    const optionalAbsentCount = count(input.optionalAbsentCount);
    const audioUnavailableWithVideoCount = Math.min(
      unavailableCount,
      count(input.audioUnavailableWithVideoCount)
    );
    const hasRealGap = partial || unavailableCount > 0 || failureCount > 0 || pendingCount > 0;
    const qualityOnly = !hasRealGap && qualityExcludedCount > 0;
    const status = partial
      ? "partial_exported"
      : hasRealGap
        ? "completed_with_gaps"
        : "finished";
    return Object.freeze({
      partial,
      unavailableCount,
      failureCount,
      qualityExcludedCount,
      pendingCount,
      optionalAbsentCount,
      audioUnavailableWithVideoCount,
      hasRealGap,
      qualityOnly,
      status,
      tone: status === "finished" ? "success" : "warning"
    });
  }

  function presentation(input = {}, options = {}) {
    const outcome = classify(input);
    const subject = String(options.subject || "批量下载");
    const successCount = count(options.successCount ?? input.successCount);
    const metricLabel = outcome.unavailableCount && outcome.qualityExcludedCount
      ? "缺失／过滤"
      : outcome.qualityExcludedCount
        ? "已过滤"
        : "未提供";
    const metricCount = outcome.unavailableCount + outcome.qualityExcludedCount;
    const optionalAbsenceText = outcome.optionalAbsentCount
      ? String(options.optionalAbsenceText || `页面有 ${outcome.optionalAbsentCount} 项可选内容未展示，属于正常情况，不计为资料缺口。`)
      : "";
    if (outcome.partial) {
      return Object.freeze({
        ...outcome,
        stateLabel: "部分完成",
        title: "当前已下载内容已导出",
        hint: `已导出阶段成果，尚有 ${outcome.pendingCount} 个文件未处理。`,
        metricLabel,
        metricCount
      });
    }
    if (outcome.qualityOnly) {
      return Object.freeze({
        ...outcome,
        stateLabel: "已完成",
        title: `${subject}已完成`,
        hint: successCount > 0
          ? `已自动过滤 ${outcome.qualityExcludedCount} 项无效素材，不计为资料缺口，不影响已收录资料的正常使用；${optionalAbsenceText}详情已写入压缩包说明。`
          : `处理已完成，已过滤 ${outcome.qualityExcludedCount} 项无效素材；未发现可收录素材，请查看压缩包说明。`,
        metricLabel,
        metricCount
      });
    }
    if (outcome.hasRealGap) {
      const otherUnavailableCount = Math.max(0, outcome.unavailableCount - outcome.audioUnavailableWithVideoCount);
      const gaps = [
        outcome.audioUnavailableWithVideoCount
          ? `${outcome.audioUnavailableWithVideoCount} 项成片音频无法提取（对应视频已保存，可直接播放检查声音）`
          : "",
        otherUnavailableCount ? `页面未提供 ${otherUnavailableCount} 项` : "",
        outcome.failureCount ? `下载失败 ${outcome.failureCount} 项` : "",
        outcome.pendingCount ? `尚未处理 ${outcome.pendingCount} 项` : ""
      ].filter(Boolean);
      const filtered = outcome.qualityExcludedCount ? `；另已过滤 ${outcome.qualityExcludedCount} 项无效素材` : "";
      return Object.freeze({
        ...outcome,
        stateLabel: "部分完成",
        title: `${subject}有资料缺口`,
        hint: `${gaps.join("，")}${filtered}；${optionalAbsenceText}详情已写入压缩包说明。`,
        metricLabel,
        metricCount
      });
    }
    return Object.freeze({
      ...outcome,
      stateLabel: "已完成",
      title: `${subject}已完成`,
      hint: optionalAbsenceText || "全部可用资料已保存，可继续用于后续分析与工作。",
      metricLabel,
      metricCount
    });
  }

  function commerceCompletionState(currentState, input = {}) {
    const outcome = classify(input);
    if (outcome.partial) return "partial_user_paused";
    if (outcome.pendingCount > 0) return "partial_asset_pending";
    if (outcome.unavailableCount > 0 || outcome.failureCount > 0) return "partial_asset_failure";
    return String(currentState || "complete_observed_product");
  }

  function optionalCommerceVideoAbsence(input = {}) {
    if (!input.requested) return null;
    if (count(input.observedCount) > 0 || count(input.resolvedCount) > 0) return null;
    return Object.freeze({
      kind: "video",
      name: "商品视频",
      status: "optional_absent",
      reason: "当前商品页未展示主图视频（可选内容，不计资料缺口）"
    });
  }

  return Object.freeze({ count, classify, presentation, commerceCompletionState, optionalCommerceVideoAbsence });
});
