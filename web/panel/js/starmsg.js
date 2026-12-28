/* 星标重新检测结果判定：纯函数，无 DOM 依赖，便于 Node 行为测试（R9-S2 / R9-S3） */

const FALLBACK = "检测服务请求失败，请稍后重试";

export function safeStarError(err) {
  const s = String(err == null ? "" : err).trim();
  // 网关 HTML、异常类型前缀、HTTP 状态行或超长文本不直接展示给用户，统一为可读提示（R9-S3/R10-S1）
  if (!s || s.length > 80 || /[<>]/.test(s)
      || /^(?:<!doctype|<\?xml|HTTP\s*\d{3}\b|(?:[A-Za-z_$][\w$.]*)?(?:Error|Exception)\b)/i.test(s)) {
    return FALLBACK;
  }
  return s;
}

export function starRecheckOutcome(j, rejected = false) {
  if (rejected) return { pass: false, msg: "网络请求失败，请重试" };
  if (!j || !j.ok) return { pass: false, msg: safeStarError(j && j.error) };
  const d = j.data || {};
  if (d.starred && !d.checking) return { pass: true, msg: "" };
  if (d.checking) return { pass: false, msg: "检测中，请稍后重试" };
  return { pass: false, msg: d.error ? safeStarError(d.error) : "还没检测到 Star，点完稍等几秒再试" };
}
