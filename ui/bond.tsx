// 「状态」页（1.6.0，内部 id bond）：七格档位条、她现在的样子、心意倾向、路线、回忆、最近变化、分析状态。
// 设置卡（分析间隔/每日上限/重置）也住在这里，省一个文件名额（宿主面板依赖限 32 个文件）。
// hosted-tsx 约束：导出只做单行转发、集中在第一段 JSX 之前；组件本体与辅助函数排在后面。
import { Button, Card, EmptyState, Field, NumberInput, useState } from "@neko/plugin-ui"
import type { BondEvent, BondLadderItem, BondReason, BondView, FormValues, TFunc } from "./types"

type BondPaneProps = {
  t: TFunc
  bond?: BondView
  lanlan?: string
  busy?: boolean
  onSetRoute: (route: string) => void
  onClearLog: () => void
  onGoto: (tab: string) => void
}

type BondSettingsCardProps = {
  t: TFunc
  form: FormValues
  updateForm: (patch: Partial<FormValues>) => void
  bond?: BondView
  canReset: boolean
  resetting?: boolean
  onReset: () => void
}

// 七格顺序：纯真三/二/一 · 正常 · 恋慕一/二/三
const CELLS: Array<{ tier: number; side: string }> = [
  { tier: 3, side: "pure" }, { tier: 2, side: "pure" }, { tier: 1, side: "pure" },
  { tier: 0, side: "" },
  { tier: 1, side: "love" }, { tier: 2, side: "love" }, { tier: 3, side: "love" },
]

export function BondPane(props: BondPaneProps) { return renderBondPane(props) }
export function BondSettingsCard(props: BondSettingsCardProps) { return renderBondSettings(props) }
export function bondTierName(t: TFunc, tier?: number, side?: string): string { return tierName(t, tier, side) }

// 页签图标与状态页样式（固定语义色：纯真淡蓝、恋慕淡粉、正常中性灰，不随壁纸联动）
export const BOND_STYLES = `
.tm-ico-bond { border: 1.5px solid currentColor; border-radius: 3px; }
.tm-ico-bond::before {
  content: ""; position: absolute; left: 2px; right: 2px; top: 50%;
  height: 1.5px; margin-top: -0.75px; background: currentColor;
}
.tm-ico-bond::after {
  content: ""; position: absolute; left: 50%; top: 2px; bottom: 2px;
  width: 1.5px; margin-left: -0.75px; background: currentColor;
}
.tm-bond-bar { display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px; }
.tm-bond-cell {
  border-radius: 8px; padding: 8px 2px; text-align: center; font-size: 12px;
  border: 1.5px solid transparent; color: #4a4f57; background: #eceef1; opacity: .55;
}
.tm-bond-cell[data-side="pure"] { background: #d7ebfa; color: #24618f; }
.tm-bond-cell[data-side="love"] { background: #fadbe6; color: #9c3a63; }
.tm-bond-cell[data-reached="1"] { opacity: .85; }
.tm-bond-cell[data-active="1"] { opacity: 1; font-weight: 600; border-color: currentColor; }
.tm-bond-progress { margin-top: 8px; height: 4px; border-radius: 999px; background: rgba(127,127,127,.18); overflow: hidden; }
.tm-bond-progress > span { display: block; height: 100%; border-radius: 999px; background: #8aa4bd; }
.tm-bond-progress[data-side="pure"] > span { background: #6aa9d8; }
.tm-bond-progress[data-side="love"] > span { background: #e08aab; }
.tm-bond-sub { margin-top: 6px; font-size: 12px; color: var(--muted); }
.tm-bond-locked { display: inline-block; margin-top: 8px; padding: 2px 10px; border-radius: 999px; font-size: 12px; background: rgba(127,127,127,.12); }
.tm-bond-relation { font-size: 14px; line-height: 1.7; }
.tm-bond-items { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.tm-bond-item { padding: 3px 10px; border-radius: 999px; font-size: 12px; background: rgba(127,127,127,.1); }
.tm-bond-item[data-side="pure"] { background: #e3f1fb; color: #24618f; }
.tm-bond-item[data-side="love"] { background: #fbe4ec; color: #9c3a63; }
.tm-bond-item[data-done="1"]::before { content: "✓ "; }
.tm-bond-item[data-off="1"] { opacity: .45; }
.tm-bond-ladder { margin-top: 12px; }
.tm-bond-ladder summary { cursor: pointer; font-size: 13px; color: var(--muted); }
.tm-bond-tier-row { margin-top: 10px; }
.tm-bond-tier-name { font-size: 12px; font-weight: 600; color: var(--muted); }
.tm-bond-routes { display: flex; gap: 8px; flex-wrap: wrap; }
.tm-bond-route[data-on="1"] { font-weight: 600; }
.tm-bond-list { display: flex; flex-direction: column; gap: 6px; }
.tm-bond-row { display: flex; gap: 10px; font-size: 13px; line-height: 1.5; }
.tm-bond-row-ts { flex: none; width: 86px; color: var(--muted); font-size: 12px; }
.tm-bond-status { font-size: 13px; line-height: 1.6; }
.tm-bond-chip {
  margin-top: 8px; padding: 3px 12px; border-radius: 999px; border: 0; cursor: pointer;
  font-size: 12px; background: #eceef1; color: #4a4f57;
}
.tm-bond-chip[data-side="pure"] { background: #d7ebfa; color: #24618f; }
.tm-bond-chip[data-side="love"] { background: #fadbe6; color: #9c3a63; }
.tm-bond-link { background: none; border: 0; padding: 0; color: var(--primary); cursor: pointer; font: inherit; }
`

function renderBondPane(props: BondPaneProps) {
  const { t, bond, busy, onSetRoute, onClearLog, onGoto } = props
  const view = bond || {}
  if (!bond) {
    return <div className="tm-pane"><Card><EmptyState title={t("panel.bond.loading", { defaultValue: "正在读取状态…" })} /></Card></div>
  }
  if (!view.enabled) {
    const master = view.source === "master_off"
    return (
      <div className="tm-pane">
        <Card title={t("panel.bond.title", { defaultValue: "状态" })}>
          <div className="tm-bond-status">
            {master
              ? t("panel.bond.offMaster", { defaultValue: "插件总开关已关闭，状态暂停变化。已有状态会保留。" })
              : t("panel.bond.offFeature", { defaultValue: "「状态」功能已关闭，状态暂停变化。已有状态会保留。" })}
          </div>
          <div style={{ marginTop: "10px" }}>
            <Button onClick={() => onGoto(master ? "overview" : "features")}>
              {master
                ? t("panel.bond.gotoOverview", { defaultValue: "去总览开启" })
                : t("panel.bond.gotoFeatures", { defaultValue: "去功能页开启" })}
            </Button>
          </div>
        </Card>
      </div>
    )
  }
  const tier = Number(view.tier || 0)
  const side = String(view.side || "")
  const ladder = view.ladder || []
  return (
    <div className="tm-pane">
      <Card title={t("panel.bond.title", { defaultValue: "状态" })}>
        <TierBar t={t} tier={tier} side={side} progress={Number(view.progress || 0)} locked={!!view.locked} />
      </Card>
      <Card title={t("panel.bond.now", { defaultValue: "她现在的样子" })}>
        <div className="tm-bond-relation">{t(`panel.bond.relation.${tier}${side ? "_" + side : ""}`, { defaultValue: view.relation || "" })}</div>
        <div className="tm-bond-items">
          {ladder.filter((item) => accepts(item, tier, side)).map((item) => <LadderChip key={item.id} t={t} item={item} />)}
        </div>
        <details className="tm-bond-ladder">
          <summary>{t("panel.bond.fullLadder", { defaultValue: "查看全部档位能接受的互动" })}</summary>
          {[0, 1, 2, 3].map((level) => (
            <div key={level} className="tm-bond-tier-row">
              <div className="tm-bond-tier-name">{levelName(t, level)}</div>
              <div className="tm-bond-items">
                {ladder.filter((item) => item.tier === level).map((item) => (
                  <LadderChip key={item.id} t={t} item={item} off={!accepts(item, tier, side)} />
                ))}
              </div>
            </div>
          ))}
        </details>
      </Card>
      <Card title={t("panel.bond.heart", { defaultValue: "心意倾向" })}>
        <div className="tm-bond-relation">{heartText(t, String(view.heart_hint || "neutral"))}</div>
      </Card>
      <Card title={t("panel.bond.route", { defaultValue: "路线" })}>
        <div className="tm-bond-routes">
          {["natural", "pure", "love"].map((route) => (
            <Button key={route} className="tm-bond-route" data-on={view.route === route ? "1" : "0"}
              tone={view.route === route ? "primary" : "default"}
              disabled={busy || !!view.locked || view.route === route}
              onClick={() => onSetRoute(route)}>
              {routeName(t, route)}
            </Button>
          ))}
        </div>
        <div className="tm-bond-sub">
          {view.locked
            ? t("panel.bond.routeLocked", { defaultValue: "已进入三档，路线已锁定；想重来可在设置页重置状态。" })
            : t("panel.bond.routeHint", { defaultValue: "选择后不会立刻换侧，仍需相处慢慢推动；进入三档后锁定。角色不知道路线的存在。" })}
        </div>
      </Card>
      <Card title={t("panel.bond.memories", { defaultValue: "回忆" })}>
        <Memories t={t} ladder={ladder} />
      </Card>
      <Card title={t("panel.bond.recent", { defaultValue: "最近变化" })}>
        <Recent t={t} events={view.events || []} reasons={view.reasons || []} />
        {(view.events || []).length || (view.reasons || []).length ? (
          <div style={{ marginTop: "10px" }}>
            <Button disabled={busy} onClick={onClearLog}>{t("panel.bond.clearLog", { defaultValue: "清空记录" })}</Button>
          </div>
        ) : null}
      </Card>
      <Card title={t("panel.bond.analysis", { defaultValue: "分析状态" })}>
        <AnalysisLine t={t} view={view} onGoto={onGoto} />
      </Card>
    </div>
  )
}

function renderBondSettings(props: BondSettingsCardProps) {
  const { t, form, updateForm, bond, canReset, resetting, onReset } = props
  const today = bond ? Number(bond.analyses || 0) : 0
  return (
    <Card title={t("panel.bond.settings", { defaultValue: "状态" })}>
      <div className="tm-derived">{t("panel.settings.sectionGlobalHint", { defaultValue: "以下设置对所有角色生效" })}</div>
      <Field className="tm-reserve-help" label={t("panel.bond.interval", { defaultValue: "分析间隔（分钟）" })}
        help={t("panel.bond.intervalHelp", { defaultValue: "两次分析之间至少隔多久，5~60 分钟。只有真的发出分析请求才开始计时。" })}>
        <NumberInput value={form.bond_interval_minutes} min={5} max={60} step={1}
          onChange={(v: number | string) => updateForm({ bond_interval_minutes: typeof v === "number" ? v : 7 })} />
      </Field>
      <Field className="tm-reserve-help" label={t("panel.bond.dailyLimit", { defaultValue: "每天最多完整分析次数" })}
        help={t("panel.bond.dailyLimitHelp", { defaultValue: "判定相关并做了深度分析才算一次；设 0 表示今天不分析。" })}>
        <NumberInput value={form.bond_daily_limit} min={0} max={50} step={1}
          onChange={(v: number | string) => updateForm({ bond_daily_limit: typeof v === "number" ? v : 50 })} />
      </Field>
      <div className="tm-derived">
        {t("panel.bond.todayCount", { defaultValue: "当前角色今天已分析 {n} 次" }).replace("{n}", String(today))}
      </div>
      <div style={{ marginTop: "10px" }}>
        <Button tone="danger" disabled={!canReset || resetting} onClick={onReset}>
          {t("actions.bond_reset.label", { defaultValue: "重置状态" })}
        </Button>
      </div>
    </Card>
  )
}

// ---- 内部组件与辅助 ----

function TierBar(props: { t: TFunc; tier: number; side: string; progress: number; locked: boolean }) {
  const { t, tier, side, progress, locked } = props
  return (
    <div>
      <div className="tm-bond-bar">
        {CELLS.map((cell) => {
          const active = cell.tier === tier && (tier === 0 || cell.side === side)
          const reached = cell.tier === 0 || (cell.side === side && cell.tier <= tier)
          return (
            <div key={`${cell.side}${cell.tier}`} className="tm-bond-cell" data-side={cell.side}
              data-active={active ? "1" : "0"} data-reached={reached ? "1" : "0"}>
              {tierName(t, cell.tier, cell.side)}
            </div>
          )
        })}
      </div>
      {locked ? (
        <span className="tm-bond-locked">
          {t("panel.bond.locked", { defaultValue: "路线已定：{route}" }).replace("{route}", routeName(t, side))}
        </span>
      ) : (
        <div>
          <div className="tm-bond-progress" data-side={side}><span style={{ width: `${Math.round(progress * 100)}%` }} /></div>
          <div className="tm-bond-sub">{t("panel.bond.progress", { defaultValue: "离下一档的距离" })}</div>
        </div>
      )}
    </div>
  )
}

function LadderChip(props: { key?: string; t: TFunc; item: BondLadderItem; off?: boolean }) {
  const { t, item, off } = props
  const label = t(`panel.bond.item.${item.id}`, { defaultValue: item.label })
  return (
    <span className="tm-bond-item" data-side={item.side === "both" ? "" : item.side}
      data-done={item.first ? "1" : "0"} data-off={off ? "1" : "0"}
      title={item.first ? t("panel.bond.happened", { defaultValue: "已发生 · {d}" }).replace("{d}", shortDate(item.first)) : label}>
      {label}
    </span>
  )
}

function Memories(props: { t: TFunc; ladder: BondLadderItem[] }) {
  const { t, ladder } = props
  const done = ladder.filter((item) => item.first).sort((a, b) => String(b.first).localeCompare(String(a.first)))
  if (!done.length) {
    return <div className="tm-bond-sub">{t("panel.bond.noMemories", { defaultValue: "还没有「第一次」。阶梯上的互动第一次发生时，会记在这里。" })}</div>
  }
  return (
    <div className="tm-bond-list">
      {done.map((item) => (
        <div key={item.id} className="tm-bond-row">
          <span className="tm-bond-row-ts">{shortDate(item.first)}</span>
          <span>{t("panel.bond.firstTime", { defaultValue: "第一次：{item}" }).replace("{item}", t(`panel.bond.item.${item.id}`, { defaultValue: item.label }))}</span>
        </div>
      ))}
    </div>
  )
}

function Recent(props: { t: TFunc; events: BondEvent[]; reasons: BondReason[] }) {
  const { t, events, reasons } = props
  const rows = [
    ...events.map((event) => ({ ts: String(event.ts || ""), text: eventText(t, event) })),
    ...reasons.map((reason) => ({ ts: String(reason.ts || ""), text: reasonText(t, reason) })),
  ].filter((row) => row.text).sort((a, b) => b.ts.localeCompare(a.ts)).slice(0, 40)
  if (!rows.length) {
    return <div className="tm-bond-sub">{t("panel.bond.noRecent", { defaultValue: "还没有变化记录。理由只保存在本地。" })}</div>
  }
  return (
    <div className="tm-bond-list">
      {rows.map((row, index) => (
        <div key={`${row.ts}-${index}`} className="tm-bond-row">
          <span className="tm-bond-row-ts">{shortTime(row.ts)}</span>
          <span>{row.text}</span>
        </div>
      ))}
    </div>
  )
}

function AnalysisLine(props: { t: TFunc; view: BondView; onGoto: (tab: string) => void }) {
  const { t, view, onGoto } = props
  const count = t("panel.bond.count", { defaultValue: "今日已分析 {n} / {limit}" })
    .replace("{n}", String(view.analyses || 0)).replace("{limit}", String(view.limit ?? 50))
  const next = view.next_ts && view.next_ts * 1000 > Date.now()
    ? t("panel.bond.next", { defaultValue: "下次最早 {time}" }).replace("{time}", clock(view.next_ts))
    : t("panel.bond.nextReady", { defaultValue: "有新对话时即可分析" })
  const reasons: Record<string, string> = {
    budget: t("panel.bond.statusBudget", { defaultValue: "今日模型调用总额度已用完，状态分析暂停到明天。可在模型通道卡调高总额度（最高 150）。" }),
    limit: t("panel.bond.statusLimit", { defaultValue: "今天的完整分析次数已用完，明天继续。" }),
    dormant: t("panel.bond.statusDormant", { defaultValue: "模型通道暂不可用，状态分析休眠中。" }),
    rejected: t("panel.bond.statusRejected", { defaultValue: "请求被拒绝，通道已暂停。" }),
  }
  const reason = reasons[String(view.status || "")]
  return (
    <div className="tm-bond-status">
      <div>{count} · {next}</div>
      {reason ? (
        <div className="tm-bond-sub">
          {reason}{" "}
          <button type="button" className="tm-bond-link" onClick={() => onGoto("settings")}>
            {t("panel.bond.gotoSettings", { defaultValue: "去设置" })}
          </button>
        </div>
      ) : null}
    </div>
  )
}

function accepts(item: BondLadderItem, tier: number, side: string): boolean {
  return item.tier <= tier && (item.side === "both" || item.side === side)
}

function tierName(t: TFunc, tier?: number, side?: string): string {
  const level = Number(tier || 0)
  if (level <= 0) return t("panel.bond.tier.normal", { defaultValue: "正常" })
  const names: Record<string, string> = {
    pure1: t("panel.bond.tier.pure1", { defaultValue: "纯真一" }),
    pure2: t("panel.bond.tier.pure2", { defaultValue: "纯真二" }),
    pure3: t("panel.bond.tier.pure3", { defaultValue: "纯真三" }),
    love1: t("panel.bond.tier.love1", { defaultValue: "恋慕一" }),
    love2: t("panel.bond.tier.love2", { defaultValue: "恋慕二" }),
    love3: t("panel.bond.tier.love3", { defaultValue: "恋慕三" }),
  }
  return names[`${side === "love" ? "love" : "pure"}${Math.min(3, level)}`]
}

function levelName(t: TFunc, level: number): string {
  const names = [
    t("panel.bond.level0", { defaultValue: "正常" }),
    t("panel.bond.level1", { defaultValue: "一档" }),
    t("panel.bond.level2", { defaultValue: "二档" }),
    t("panel.bond.level3", { defaultValue: "三档" }),
  ]
  return names[level] || names[0]
}

function routeName(t: TFunc, route: string): string {
  if (route === "pure") return t("panel.bond.routePure", { defaultValue: "纯真" })
  if (route === "love") return t("panel.bond.routeLove", { defaultValue: "恋慕" })
  return t("panel.bond.routeNatural", { defaultValue: "自然发展" })
}

function heartText(t: TFunc, code: string): string {
  const map: Record<string, string> = {
    settled_pure: t("panel.bond.heartSettledPure", { defaultValue: "把你当成最亲的伙伴，心思单纯" }),
    pure: t("panel.bond.heartPure", { defaultValue: "完全没往那方面想" }),
    neutral: t("panel.bond.heartNeutral", { defaultValue: "还没有特别的想法" }),
    curious: t("panel.bond.heartCurious", { defaultValue: "好像开始在意了" }),
    love: t("panel.bond.heartLove", { defaultValue: "心里已经有你了" }),
    deep_love: t("panel.bond.heartDeepLove", { defaultValue: "满心都是你" }),
  }
  return map[code] || map.neutral
}

function eventText(t: TFunc, event: BondEvent): string {
  const name = tierName(t, event.tier, event.side)
  switch (event.kind) {
    case "up": return t("panel.bond.ev.up", { defaultValue: "升到「{name}」" }).replace("{name}", name)
    case "down": return t("panel.bond.ev.down", { defaultValue: "回到「{name}」" }).replace("{name}", name)
    case "awaken": return t("panel.bond.ev.awaken", { defaultValue: "开窍了：她明白了那些亲近的意义" })
    case "back_pure": return t("panel.bond.ev.backPure", { defaultValue: "心动淡去，回到纯真" })
    case "lock": return t("panel.bond.ev.lock", { defaultValue: "路线已定：{route}" }).replace("{route}", routeName(t, String(event.side || "")))
    case "unlock": return t("panel.bond.ev.unlock", { defaultValue: "离开三档，路线重新可变" })
    case "halfway": return t("panel.bond.ev.halfway", { defaultValue: "亲近 ↑ 离下一档过半" })
    case "first": return t("panel.bond.firstTime", { defaultValue: "第一次：{item}" }).replace("{item}", t(`panel.bond.item.${event.item}`, { defaultValue: String(event.item || "") }))
    case "reset": return t("panel.bond.ev.reset", { defaultValue: "状态已重置" })
    case "route": return t("panel.bond.ev.route", { defaultValue: "路线改为：{route}" }).replace("{route}", routeName(t, String(event.route || "")))
    default: return ""
  }
}

function reasonText(t: TFunc, reason: BondReason): string {
  const text = String(reason.text || "")
  if (reason.low_confidence) {
    return t("panel.bond.lowConfidence", { defaultValue: "把握不足，未计分" }) + (text ? ` · ${text}` : "")
  }
  const delta = Number(reason.closeness || 0)
  const arrow = delta > 0 ? `↑${delta}` : delta < 0 ? `↓${-delta}` : "→"
  const romance: Record<string, string> = {
    love: t("panel.bond.romanceLove", { defaultValue: "明确恋慕" }),
    flirt: t("panel.bond.romanceFlirt", { defaultValue: "暧昧" }),
    neutral: t("panel.bond.romanceNeutral", { defaultValue: "日常" }),
    friend: t("panel.bond.romanceFriend", { defaultValue: "朋友式" }),
    line: t("panel.bond.romanceLine", { defaultValue: "划清界限" }),
  }
  const head = t("panel.bond.reason", { defaultValue: "亲近 {arrow} · {romance}" })
    .replace("{arrow}", arrow).replace("{romance}", romance[String(reason.romance || "neutral")] || romance.neutral)
  return text ? `${head} · ${text}` : head
}

function shortDate(ts?: string): string {
  return String(ts || "").slice(0, 10)
}

function shortTime(ts: string): string {
  const d = new Date(ts)
  if (isNaN(d.getTime())) return ts.slice(5, 16)
  const pad = (n: number) => (n < 10 ? "0" + n : String(n))
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function clock(seconds: number): string {
  const d = new Date(seconds * 1000)
  const pad = (n: number) => (n < 10 ? "0" + n : String(n))
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`
}
