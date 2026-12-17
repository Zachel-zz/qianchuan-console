(function initXhsCommentTaskModel(globalScope) {
  "use strict";

  const ALLOWED_LIMITS = new Set([0, 100, 500]);

  function asText(value) {
    return value === null || value === undefined ? "" : String(value).replace(/\s+/g, " ").trim();
  }

  function normalizeLimit(value) {
    const number = Number(value);
    return ALLOWED_LIMITS.has(number) ? number : 0;
  }

  function visibleCount(value) {
    const text = asText(value).toLowerCase().replace(/[,+]/g, "");
    const number = Number.parseFloat(text);
    if (!Number.isFinite(number)) return 0;
    if (text.includes("万") || text.includes("w")) return Math.round(number * 10000);
    if (text.includes("k")) return Math.round(number * 1000);
    return Math.max(0, Math.round(number));
  }

  function mergeComments(existing, incoming) {
    const rows = new Map();
    for (const row of [...(existing || []), ...(incoming || [])]) {
      const id = asText(row?.commentId || row?.comment_id);
      if (!id) continue;
      rows.set(id, { ...(rows.get(id) || {}), ...row, commentId: id });
    }
    return Array.from(rows.values());
  }

  function statusFor(completeness, fallback = "interrupted") {
    const code = asText(completeness);
    if (["complete_visible_panel_exhausted", "partial_limit_sample", "partial_current_loaded"].includes(code)) return "finished";
    if (["partial_user_paused", "partial_user_stopped"].includes(code)) return "paused";
    if (code === "collecting") return "running";
    return asText(fallback) || "interrupted";
  }

  function limitLabel(limit) {
    const normalized = normalizeLimit(limit);
    return normalized ? `当前已加载一级评论（最多 ${normalized} 条）` : "当前已加载一级评论";
  }

  function upsertTask(current, patch = {}) {
    const existing = current && typeof current === "object" ? current : {};
    const now = new Date().toISOString();
    const comments = mergeComments(existing.comments, patch.comments);
    const completeness = asText(patch.completeness || existing.completeness || "collecting");
    const limit = normalizeLimit(patch.limit ?? existing.limit);
    return {
      ...existing,
      ...patch,
      id: asText(patch.id || existing.id),
      taskId: asText(patch.taskId || patch.id || existing.taskId || existing.id),
      noteId: asText(patch.noteId || existing.noteId),
      tabId: Number(patch.tabId ?? existing.tabId) || 0,
      limit,
      comments,
      commentCount: comments.length,
      declaredCommentText: asText(patch.declaredCommentText || patch.declared || existing.declaredCommentText),
      declaredCommentCount: visibleCount(patch.declaredCommentText || patch.declared || existing.declaredCommentText),
      rounds: Math.max(0, Number(patch.rounds ?? existing.rounds) || 0),
      completeness,
      status: asText(patch.status) || statusFor(completeness, existing.status),
      startedAt: asText(existing.startedAt || patch.startedAt || now),
      updatedAt: now,
      dismissed: Boolean(patch.dismissed ?? existing.dismissed)
    };
  }

  function pruneTaskMap(rawTasks, maxTasks = 5) {
    const entries = Object.entries(rawTasks && typeof rawTasks === "object" ? rawTasks : {})
      .filter(([noteId, task]) => asText(noteId) && task && typeof task === "object")
      .sort((a, b) => Date.parse(b[1].updatedAt || 0) - Date.parse(a[1].updatedAt || 0))
      .slice(0, Math.max(1, Number(maxTasks) || 5));
    return Object.fromEntries(entries);
  }

  const api = { normalizeLimit, visibleCount, mergeComments, statusFor, limitLabel, upsertTask, pruneTaskMap };
  globalScope.XhsCommentTaskModel = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
