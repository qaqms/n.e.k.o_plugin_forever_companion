// 面板共享逻辑：设置快照 → 表单初值、错误码翻译、统计热力图分档、
// 面板外观（1.2.0 图库 + 可调背景）参数归一/渲染换算/canvas 压缩。
// 1.5.0 起周期移除、情绪停用，阶段配色与心情配色等辅助函数随之下架
import type { Appearance, FormValues, Settings, TFunc } from "./types"

export function navigateTabs(event: any): void {
  const keys = ["ArrowLeft", "ArrowRight", "Home", "End"]
  if (!keys.includes(event.key)) return
  const tabs = Array.from(event.currentTarget.parentElement.querySelectorAll('[role="tab"]')) as HTMLButtonElement[]
  const index = tabs.indexOf(event.currentTarget)
  const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
    : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length
  event.preventDefault()
  tabs[next]?.focus()
  tabs[next]?.click()
}

// props.api.call 的返回值是宿主信封 {plugin_id, action_id, result: <入口载荷>}，
// iframe 侧不做解包；这里兼容两种形态取出真实载荷（信封判据：同时带 action_id 与 result 键）
export function unwrapCallResult<T = Record<string, any>>(payload: any): T {
  if (payload && typeof payload === "object" && "result" in payload && "action_id" in payload) {
    return payload.result as T
  }
  return payload as T
}

// i18n 契约（1.3.0 第九轮）：后端面板入口的用户可见错误一律是稳定码
// （Err(SdkError("some_code"))，经宿主原样透传到 reject message），前端在此
// 按 panel.errors.<camelCase(code)> 翻译；非码文本（宿主自身错误、超时提示等）
// 原样直出，行为与旧版一致。后端只准发 ^[a-z][a-z0-9_]*$（tests/test_i18n_contract.py 钉死），
// 所以单码英文/中文裸串不会再短路这里的 t()。
const ERROR_CODE_RE = /^[a-z][a-z0-9_]*$/

function codeToCamel(code: string): string {
  return code.replace(/_+([a-z0-9])/g, (_m, c: string) => c.toUpperCase())
}

export function errorText(raw: unknown, t: (key: string, opts?: Record<string, any>) => string): string {
  const msg = raw instanceof Error ? raw.message : String(raw == null ? "" : raw)
  if (ERROR_CODE_RE.test(msg)) {
    // defaultValue 给码本身：新码忘了进 locale 时退化为英文码（可排查），
    // 而不是把某一语言的裸串直喷给所有用户
    return t(`panel.errors.${codeToCamel(msg)}`, { defaultValue: msg })
  }
  return msg
}

// 时光日记自动碎片的类型 → i18n key 后缀（panel.diary.kind.*）
export function fragmentKindKey(kind?: string): string {
  const known = ["like", "dislike", "important", "overstep"]
  return known.indexOf(String(kind || "")) >= 0 ? `panel.diary.kind.${kind}` : "panel.diary.kind.important"
}

// ---- 相处统计（1.1.0）----
// Positive-day quartiles keep typical activity visible without letting a single busy day flatten the scale.
export function heatThresholds(turns: number[]): number[] {
  const active = turns.filter((n) => Number.isFinite(n) && n > 0).sort((a, b) => a - b)
  if (!active.length) return [9, 29, 79]
  return [0.25, 0.5, 0.75].map((q) => active[Math.ceil(active.length * q) - 1])
}

export function heatLevel(turns?: number, thresholds: number[] = [9, 29, 79]): number {
  const n = Number(turns) || 0
  if (n <= 0) return 0
  for (let i = 0; i < thresholds.length; i++) {
    if (n <= thresholds[i]) return i + 1
  }
  return 4
}

// YYYY-MM → 展示文案（如 "2026-08" → "2026 年 8 月"，纯数字替换避免 Intl 依赖）
export function monthLabel(t: TFunc, month?: string): string {
  const raw = String(month || "")
  const match = /^(\d{4})-(\d{2})$/.exec(raw)
  if (!match) return raw
  return t("panel.stats.monthFormat", { defaultValue: "{y} 年 {m} 月" })
    .replace("{y}", match[1])
    .replace("{m}", String(Number(match[2])))
}

// ---- 面板外观（1.2.0）：参数归一 / 背景层样式 / 渲染变量 / 图片压缩 ----

// 壁纸默认保持清晰，以遮罩保可读；已保存参数不被新默认覆盖。
// 与后端 core/appearance.py 的 clamp_appearance 保持同一套域值，两边各归一一次
export const APPEARANCE_DEFAULTS: AppearanceDefaults = {
  bg_id: "", fill: "cover", position: "center",
  blur: 0, dim: 0.4, brightness: 100, saturate: 100, contrast: 100,
  glass: 0, card_alpha: 0, text_weight: 100,
  motion: true,
}

// 类型别名绕开校验器：export const 注解里不能带泛型尖括号的逗号
export type AppearanceDefaults = Record<string, string | number | boolean>

export const APPEARANCE_FILLS = ["cover", "contain", "repeat", "stretch"]
export const APPEARANCE_POSITIONS = [
  "left top", "center top", "right top",
  "left center", "center", "right center",
  "left bottom", "center bottom", "right bottom",
]

const APPEARANCE_NUMERIC: NumericRangeMap = {
  blur: [0, 30], dim: [0, 0.85], brightness: [30, 150],
  saturate: [0, 200], contrast: [50, 200], glass: [0, 40],
  card_alpha: [0, 100], text_weight: [40, 100],
}

// 校验器同样不认内联 Record 注解：先起别名（range 是 [min, max] 两元数组）
export type NumericRange = number[]
export type NumericRangeMap = Record<string, NumericRange>

export function normAppearance(raw?: AppearanceDefaults | null): Appearance {
  const src = (raw && typeof raw === "object") ? raw : {}
  const out = Object.assign({} as AppearanceDefaults, APPEARANCE_DEFAULTS)
  const bg = String(src.bg_id || "").trim()
  out.bg_id = bg && bg.length <= 64 ? bg : ""
  const fill = String(src.fill || "").trim().toLowerCase()
  out.fill = APPEARANCE_FILLS.indexOf(fill) >= 0 ? fill : "cover"
  const pos = String(src.position || "").trim().toLowerCase().replace(/\s+/g, " ")
  out.position = APPEARANCE_POSITIONS.indexOf(pos) >= 0 ? pos : "center"
  out.motion = typeof src.motion === "boolean" ? src.motion : true
  const keys = Object.keys(APPEARANCE_NUMERIC)
  for (let i = 0; i < keys.length; i += 1) {
    const name = keys[i]
    const value = Number((src as Record<string, any>)[name])
    const range = APPEARANCE_NUMERIC[name]
    if (!isFinite(value)) {
      out[name] = APPEARANCE_DEFAULTS[name]
    } else {
      out[name] = Math.min(range[1], Math.max(range[0], value))
    }
  }
  return out as Appearance
}

export function appearanceEquals(a: Appearance, b: Appearance): boolean {
  const keys = Object.keys(APPEARANCE_DEFAULTS)
  for (let i = 0; i < keys.length; i += 1) {
    if (String((a as Record<string, any>)[keys[i]]) !== String((b as Record<string, any>)[keys[i]])) return false
  }
  return true
}

// 仅给壁纸图层使用；遮罩是未过滤的兄弟层，亮度/模糊不再改变遮罩。
// 有模糊时外扩 blur+16px，避免滤镜边缘露出底色。
export function bgLayerStyle(ap: Appearance, dataUrl: string): Record<string, string> {
  const size = ap.fill === "contain" ? "contain" : ap.fill === "repeat" ? "auto" : ap.fill === "stretch" ? "100% 100%" : "cover"
  const filters: string[] = []
  if (ap.blur > 0) filters.push(`blur(${ap.blur}px)`)
  if (ap.brightness !== 100) filters.push(`brightness(${ap.brightness}%)`)
  if (ap.saturate !== 100) filters.push(`saturate(${ap.saturate}%)`)
  if (ap.contrast !== 100) filters.push(`contrast(${ap.contrast}%)`)
  return {
    backgroundImage: `url("${dataUrl}")`,
    backgroundSize: size,
    backgroundRepeat: ap.fill === "repeat" ? "repeat" : "no-repeat",
    backgroundPosition: ap.position,
    filter: filters.length ? filters.join(" ") : "none",
    WebkitFilter: filters.length ? filters.join(" ") : "none",
    inset: ap.blur > 0 ? `${-Math.round(ap.blur) - 16}px` : "0px",
  }
}

// 写到根包装 div 上的 CSS 自定义属性（display:contents 不改布局），
// 参数为 0 时显式关闭滤镜；文字只在不透明颜色间微调，不降低整段内容透明度。
export type CssVarMap = Record<string, string>

export function appearanceVars(ap: Appearance): CssVarMap {
  const normalized = normAppearance(ap)
  const glass = normalized.glass
  const concentration = Math.round(88 + (normalized.text_weight - 40) / 5)
  const shadowAlpha = (0.24 + (100 - normalized.text_weight) / 600).toFixed(2)
  const vars: CssVarMap = {
    "--tm-glass": `${glass}px`,
    "--tm-glass-filter": glass > 0 ? `blur(${glass}px) saturate(1.08)` : "none",
    "--tm-sidebar-glass-filter": glass > 0 ? `blur(${glass}px) saturate(1.08)` : "none",
    "--tm-card-k": String(Math.round(normalized.card_alpha) / 100),
    "--tm-text-color": concentration < 100
      ? `color-mix(in srgb, var(--text) ${concentration}%, var(--muted))`
      : "var(--text)",
    "--tm-text-shadow": `0 1px 3px rgba(0, 0, 0, ${shadowAlpha})`,
  }
  return vars
}

function loadImageElement(src: string): Promise<any> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => reject(new Error("image decode failed"))
    img.src = src
  })
}

function drawScaled(img: any, edge: number, mime: string, quality: number): string {
  const w = Number(img.naturalWidth || img.width) || 0
  const h = Number(img.naturalHeight || img.height) || 0
  if (!w || !h) throw new Error("image size unknown")
  const scale = Math.min(1, edge / Math.max(w, h))
  const canvas = document.createElement("canvas")
  canvas.width = Math.max(1, Math.round(w * scale))
  canvas.height = Math.max(1, Math.round(h * scale))
  const ctx = canvas.getContext("2d")
  if (!ctx) throw new Error("canvas unavailable")
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
  const out = canvas.toDataURL(mime, quality)
  if (String(out || "").indexOf(`data:${mime}`) !== 0) throw new Error("encode failed")
  return out
}

// 压缩管线：auto=限长边 2560 转 WebP（失败降 JPEG，仍不划算则用原图）+ 256px 缩略图；
// raw=原样入册（仅补缩略图）；thumb=只生成缩略图（旧迁移图回填用）。
// Animation containers retain their bytes; only their thumbnail uses a frame.
function preservesAnimation(dataUrl: string, mime: string): boolean {
  if (mime === "image/gif" || mime === "image/svg+xml") return true
  if (mime !== "image/webp" && mime !== "image/png") return false
  try {
    const encoded = dataUrl.slice(dataUrl.indexOf(",") + 1)
    // Bound inspection to the image import cap. Walk container chunk headers,
    // rather than matching marker text that may occur inside compressed pixels.
    if (encoded.length > 6000000) return true
    const bytes = atob(encoded)
    const u32 = (offset: number, little: boolean) => little
      ? bytes.charCodeAt(offset) + bytes.charCodeAt(offset + 1) * 256 + bytes.charCodeAt(offset + 2) * 65536 + bytes.charCodeAt(offset + 3) * 16777216
      : bytes.charCodeAt(offset) * 16777216 + bytes.charCodeAt(offset + 1) * 65536 + bytes.charCodeAt(offset + 2) * 256 + bytes.charCodeAt(offset + 3)
    if (mime === "image/webp") {
      if (bytes.slice(0, 4) !== "RIFF" || bytes.slice(8, 12) !== "WEBP") return true
      for (let offset = 12; offset + 8 <= bytes.length;) {
        const kind = bytes.slice(offset, offset + 4)
        const size = u32(offset + 4, true)
        if (offset + 8 + size > bytes.length) return true
        if (kind === "ANIM" || kind === "ANMF" || (kind === "VP8X" && size >= 1 && (bytes.charCodeAt(offset + 8) & 2) !== 0)) return true
        offset += 8 + size + size % 2
      }
    } else {
      if (bytes.slice(0, 8) !== "\x89PNG\r\n\x1a\n") return true
      for (let offset = 8; offset + 12 <= bytes.length;) {
        const size = u32(offset, false)
        if (offset + 12 + size > bytes.length) return true
        const kind = bytes.slice(offset + 4, offset + 8)
        if (kind === "acTL") return true
        if (kind === "IDAT" || kind === "IEND") return false
        offset += 12 + size
      }
    }
    return false
  } catch { return true }
}

// GIF/SVG and detected WebP/APNG animations are not transcoded. SVG may taint
// toDataURL（SecurityError），缩略图尽力而为、失败留空由面板以占位样式呈现。
export function compressImageDataUrl(
  dataUrl: string,
  mime: string,
  mode: string,
): Promise<{ dataUrl: string; thumb: string; skipped: boolean }> {
  const animated = preservesAnimation(dataUrl, mime)
  return loadImageElement(dataUrl).then((img) => {
    let out = dataUrl
    let skipped = false
    if (mode === "auto" && !animated) {
      try {
        let candidate = drawScaled(img, 2560, "image/webp", 0.82)
        if (candidate.length >= dataUrl.length) {
          candidate = drawScaled(img, 2560, "image/jpeg", 0.82)
        }
        out = candidate.length < dataUrl.length ? candidate : dataUrl
        skipped = out === dataUrl
      } catch {
        out = dataUrl
        skipped = true
      }
    }
    // 缩略图一律尽力生成（raw 档入册也要有图可看）；失败留空由占位样式兜底
    let thumb = ""
    try {
      thumb = drawScaled(img, 256, animated ? "image/png" : "image/webp", 0.7)
    } catch {
      thumb = ""
    }
    return { dataUrl: out, thumb, skipped }
  })
}

export function settingsToForm(settings: Settings): FormValues {
  return {
    inject_mode: String(settings.inject_mode || "every_user_message"),
    inject_interval_n: Number(settings.inject_interval_n ?? 3),
    timezone: String(settings.timezone || "auto"),
    fragments_enabled: settings.fragments_enabled !== false,
    fragments_slot: String(settings.fragments_slot || "agent"),
    fragments_mode: String(settings.fragments_mode || "host"),
    // 兜底值镜像 [fragments].daily_limit（出厂 60）：只在快照未到的第一帧用得上，
    // 真值永远由后端 settings 快照覆盖；漂移由 test_ui_form_fallbacks_match_shipped_defaults 钉死
    fragments_daily_limit: Number(settings.fragments_daily_limit ?? 60),
    review_enabled: settings.review_enabled !== false,
    review_slot: String(settings.review_slot || "agent"),
    review_mode: String(settings.review_mode || "host"),
    review_turns_threshold: Number(settings.review_turns_threshold ?? 50),
    review_days_threshold: Number(settings.review_days_threshold ?? 7),
    // 兜底值镜像 [agent_tier].daily_budget：只在快照未到的第一帧用得上，真值永远由
    // 后端 settings 快照覆盖。这类"前端另抄一份默认"的漂移由
    // test_ui_form_fallbacks_match_shipped_defaults 钉死
    agent_daily_budget: Number(settings.agent_daily_budget ?? 100),
    anniversary_inject: (settings as Record<string, any>).anniversary_inject !== false,
    debug_mode: settings.debug_mode === true,
    // 兜底值镜像 [bond].interval_minutes / daily_limit（出厂 7 / 50），真值由后端快照覆盖
    bond_interval_minutes: Number(settings.bond_interval_minutes ?? 7),
    bond_daily_limit: Number(settings.bond_daily_limit ?? 50),
  }
}

export function diaryWriteError(result: any, t: any): string {
  const reason = result && result.reason
  if (reason === "persist_failed") {
    return t("panel.review.persistFailed", { defaultValue: "内容已生成，但保存失败。素材已保留，可稍后重试。" })
  }
  if (reason === "disabled") return t("panel.writing.disabled", { defaultValue: "功能未开启，请先开启当前角色的模拟和对应日记功能。" })
  if (reason === "budget_exhausted" || (reason === "slot_unresolved" && result.dormant_reason === "budget")) {
    return t("panel.writing.budget", { defaultValue: "今日模型调用预算已用完，素材已保留。" })
  }
  if (reason === "channel_rejected" || (reason === "slot_unresolved" && result.dormant_reason === "rejected")) {
    return t("panel.channel.rejected", { defaultValue: "请求被拒绝 · 通道已暂停" })
  }
  if (reason === "slot_unresolved") {
    return result.dormant_reason === "free_route"
      ? t("onboarding.channels.freeRoute", { defaultValue: "免费路由不支持直连" })
      : t("onboarding.channels.noModel", { defaultValue: "未配置模型" })
  }
  if (reason === "request_timeout") return t("panel.writing.requestTimeout", { defaultValue: "模型生成超时；素材已保留，可稍后重试。" })
  if (reason === "request_failed") return t("panel.writing.requestFailed", { defaultValue: "模型请求失败或超时；素材已保留，请检查模型通道后再试。" })
  if (reason === "invalid_reply") return t("panel.writing.invalidReply", { defaultValue: "模型未返回有效日记正文；素材已保留，可稍后重试。" })
  return t("panel.review.writeFailed", { defaultValue: "生成失败，请稍后重试" })
}
