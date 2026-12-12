// 总览页 · 陪伴仪表盘：插件状态 + 近况与相处（三本日记速览 + 相处信号）。
// 1.5.0 起周期移除、情绪停用，月相环与心情卡随之下架。
// hosted-tsx 约束：唯一 export 在任何 JSX 闭合标签之前；辅助组件放文件尾部靠函数声明提升
import { Card } from "@neko/plugin-ui"
import type { BondView, Onboarding, ReviewBrief, Status, TFunc } from "./types"
import { GuideCard } from "./guidecard"
import { bondTierName } from "./bond"

export function OverviewPane(props: {
  t: TFunc
  status: Status
  lanlan?: string
  diaryTotal: number
  fragmentTotal: number
  journalIndex: Array<{ entry_count?: number }>
  reviewBrief?: ReviewBrief
  weekActivity?: number
  // 「状态」（1.6.0）：她的现在卡上的小标签，点击跳到状态页
  bond?: BondView
  // 新手引导/就绪清单（1.2.6）：清单数据随 dashboard 即时下发，零新增拉取
  onboarding?: Onboarding
  canEnable?: boolean
  onEnable?: () => void
  onGoto: (tab: string) => void
}) {
  const {
    t, status, lanlan,
    diaryTotal, fragmentTotal, journalIndex, reviewBrief, weekActivity,
    bond, onboarding, canEnable, onEnable, onGoto,
  } = props

  const enabled = status.enabled !== false
  const journalCount = journalIndex.length
  const selfCount = diaryTotal - fragmentTotal

  return (
    <div className="tm-pane">
      {/* 配置引导（1.2.6）：还差什么一直提醒，全就绪自动收起 */}
      <GuideCard
        t={t}
        readiness={onboarding ? onboarding.readiness : undefined}
        canEnable={canEnable !== false}
        onEnable={onEnable || (() => {})}
        onGoto={onGoto}
      />

      {/* ---- 她的现在 ---- */}
      <Card title={t("panel.overview.now", { defaultValue: "当前状态" })}>
        <div className="tm-ov-hero">
          <div className="tm-ov-hero-text">
            {lanlan ? <div className="tm-ov-name">{lanlan}</div> : null}
            <div className="tm-phase-label" style={{ color: enabled ? "var(--primary)" : "var(--muted)" }}>
              {enabled ? t("panel.on", { defaultValue: "已开启" }) : t("panel.off", { defaultValue: "已关闭" })}
            </div>
            <div className="tm-status-sub">
              {enabled
                ? t("panel.onSub", { defaultValue: "活动感知、日记与提醒按各自设置运行" })
                : t("panel.offSub", { defaultValue: "插件已关闭，已有记录会保留" })}
            </div>
            {bond && bond.enabled ? (
              <button type="button" className="tm-bond-chip" data-side={bond.side || ""} onClick={() => onGoto("bond")}>
                {t("panel.bond.chip", { defaultValue: "状态：{name}" }).replace("{name}", bondTierName(t, bond.tier, bond.side))}
              </button>
            ) : null}
          </div>
        </div>
      </Card>

      {/* ---- 近况与相处 ---- */}
      <Card title={t("panel.overview.recent", { defaultValue: "近况与相处" })}>
        <div className="tm-ov-diary-grid">
          {/* 三本日记速览：点卡片跳日记页 */}
          <button type="button" className="tm-ov-tile" onClick={() => onGoto("diary")}>
            <span className="tm-ov-tile-num">{diaryTotal}</span>
            <span className="tm-ov-tile-label">{t("panel.overview.tileDiary", { defaultValue: "时光日记" })}</span>
            <span className="tm-ov-tile-sub">
              {t("panel.overview.tileDiarySub", { defaultValue: "手记 {n} · 片段 {m}" })
                .replace("{n}", String(selfCount))
                .replace("{m}", String(fragmentTotal))}
            </span>
          </button>
          <button type="button" className="tm-ov-tile" onClick={() => onGoto("diary")}>
            <span className="tm-ov-tile-num">{journalCount}</span>
            <span className="tm-ov-tile-label">{t("panel.overview.tileJournal", { defaultValue: "个人日记" })}</span>
            <span className="tm-ov-tile-sub">
              {t("panel.journal.entryCount", { defaultValue: "{n} 段" })
                .replace("{n}", String(journalIndex.reduce((sum: number, p: { entry_count?: number }) => sum + (p.entry_count || 0), 0)))}
            </span>
          </button>
          <button type="button" className="tm-ov-tile" onClick={() => onGoto("diary")}>
            <span className="tm-ov-tile-num">{reviewBrief ? (reviewBrief.entries || 0) : 0}</span>
            <span className="tm-ov-tile-label">{t("panel.overview.tileReview", { defaultValue: "我的日记" })}</span>
            <span className="tm-ov-tile-sub">
              {reviewBrief && reviewBrief.turns_threshold
                ? t("panel.overview.tileReviewSub", { defaultValue: "下一篇 {n}/{m} 轮" })
                    .replace("{n}", String(reviewBrief.progress_turns || 0))
                    .replace("{m}", String(reviewBrief.turns_threshold))
                : ""}
            </span>
          </button>
        </div>

        {/* 相处信号卡：陪伴型功能的第一块可视化阵地，未来新信号都长在这里 */}
        <CompanionSignalsCard
          t={t}
          weekActivity={weekActivity || 0}
          reviewBrief={reviewBrief}
        />
      </Card>
    </div>
  )
}

// 相处信号卡：近 7 天活跃 + 我的日记素材进度——陪伴型功能的可视化阵地
function CompanionSignalsCard(props: { t: TFunc; weekActivity: number; reviewBrief?: ReviewBrief }) {
  const { t, weekActivity, reviewBrief } = props
  const turns = reviewBrief ? (reviewBrief.progress_turns || 0) : 0
  const threshold = reviewBrief ? (reviewBrief.turns_threshold || 50) : 50
  const ratio = Math.min(1, threshold > 0 ? turns / threshold : 0)
  return (
    <div className="tm-ov-signals">
      <div className="tm-ov-signal">
        <span className="tm-ov-signal-label">{t("panel.overview.weekActivity", { defaultValue: "近 7 天相处" })}</span>
        <span className="tm-ov-signal-value">
          {t("panel.overview.weekActivityValue", { defaultValue: "{n} 条时光记录" }).replace("{n}", String(weekActivity))}
        </span>
      </div>
      <div className="tm-ov-signal">
        <span className="tm-ov-signal-label">{t("panel.overview.nextReview", { defaultValue: "下一篇我的日记" })}</span>
        <span className="tm-ov-signal-value">
          {t("panel.overview.nextReviewValue", { defaultValue: "{n} / {m} 轮" })
            .replace("{n}", String(turns))
            .replace("{m}", String(threshold))}
        </span>
        <div className="tm-review-bar">
          <div className="tm-review-bar-fill" style={{ width: `${Math.round(ratio * 100)}%` }} />
        </div>
      </div>
    </div>
  )
}
