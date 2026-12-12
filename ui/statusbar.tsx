// 顶部状态条（精简版）：她是谁 · 插件开关状态 · 总开关。
// 1.5.0 起周期与情绪移除/停用，状态条不再显示阶段与心情；点击空白处跳转总览。
// hosted-tsx 约束：唯一 export 在任何 JSX 闭合标签之前；辅助组件放文件尾部靠函数声明提升
import { TmSwitch } from "./tmswitch"
import type { Status, TFunc } from "./types"

type StatusBarProps = {
  t: TFunc
  status: Status
  lanlan?: string
  canToggle: boolean
  // 返回 Promise：resolve false（确认取消/失败）时开关动画回落（见 tmswitch 乐观回滚契约）
  onToggle: () => any
  onGotoOverview: () => void
  // 关闭状态细提示（卡片内第二行）：插件关闭→行内直接开启
  showOffHint: boolean
}

export function StatusBar(props: StatusBarProps) {
  const { t, status, lanlan, canToggle, onToggle, onGotoOverview, showOffHint } = props

  const enabled = status.enabled !== false
  const dotColor = enabled ? "var(--primary)" : "var(--muted)"
  const summary = enabled
    ? t("panel.on", { defaultValue: "已开启" })
    : t("panel.off", { defaultValue: "已关闭" })

  return (
    <div className="tm-statusbar tm-statusbar-slim">
      <button type="button" className="tm-status-main" onClick={onGotoOverview} title={t("panel.overview.gotoTip", { defaultValue: "点击查看总览" })}>
        <span className="tm-status-dot" style={{ background: dotColor }} />
        {lanlan ? <span className="tm-status-name">{lanlan}</span> : null}
        <span className="tm-status-summary" style={{ color: enabled ? "var(--primary)" : undefined }}>{summary}</span>
      </button>
      <div className="tm-status-right">
        {/* 总开关（1.3.1）：动画开关，动作文案保留在悬停 title（也钉住 i18n 键引用面） */}
        <TmSwitch
          checked={enabled}
          disabled={!canToggle}
          small
          title={enabled ? t("panel.turnOff", { defaultValue: "关闭插件" }) : t("panel.turnOn", { defaultValue: "开启插件" })}
          onChange={() => onToggle()}
        />
      </div>
      {showOffHint ? (
        <div className="tm-status-hints">
          <span className="tm-offhint-item">
            {t("panel.offHintState", { defaultValue: "插件已关闭" })}
            <span className="tm-offhint-dot">·</span>
            <button type="button" className="tm-offhint-link" disabled={!canToggle} onClick={onToggle}>
              {t("panel.offHintAction", { defaultValue: "点击开启" })}
            </button>
          </span>
        </div>
      ) : null}
    </div>
  )
}
