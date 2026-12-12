// 设置卡合集：三张设置卡同住一个模块（1.5.0 起周期/情绪/语气三张卡随功能移除或停用下架）。宿主对面板运行时依赖限 32 个文件 / 512 KiB
// （tests/test_ui_dependency_budget.py 守着），小卡片合并以腾出文件名额。
import { Card, Field, Grid, NumberInput } from "@neko/plugin-ui"
import { TmSelect, TmSwitch } from "./tmswitch"
import type { AgentTierUsage, ChannelStatusItem, FormValues, TFunc, ToneSlotOption } from "./types"

// 宿主链接器的导出扫描不懂 JSX（`</tag>` 里的 `/` 会被当成正则起点），扫过第一段 JSX
// 之后的 export 都可能漏采、整面白屏（见 ui/capintro.tsx 签名纪律）。故导出只做
// 单行转发、集中在 JSX 之前，卡片本体（render*）与辅助函数一律排在后面。

// 通道模式：与 core/state.py 的 _CHANNEL_MODE_* 一字不差
const MODE_HOST = "host"
const MODE_CUSTOM = "custom"
const MODE_GATEWAY = "gateway"

type InjectSettingsCardProps = {
  t: TFunc
  form: FormValues
  updateForm: (patch: Partial<FormValues>) => void
}

type ChannelSettingsCardProps = {
  t: TFunc
  form: FormValues
  updateForm: (patch: Partial<FormValues>) => void
  toneSlotOptions?: ToneSlotOption[]
  channelStatus?: { fragments?: ChannelStatusItem; review?: ChannelStatusItem }
  agentUsage?: AgentTierUsage
}

type DiarySettingsCardProps = {
  t: TFunc
  form: FormValues
  updateForm: (patch: Partial<FormValues>) => void
}

// 对外导出：只做转发、不含 JSX，必须排在文件里第一段 JSX 之前
export function InjectSettingsCard(props: InjectSettingsCardProps) { return renderInjectSettings(props) }
export function ChannelSettingsCard(props: ChannelSettingsCardProps) { return renderChannelSettings(props) }
export function DiarySettingsCard(props: DiarySettingsCardProps) { return renderDiarySettings(props) }

// 设置 · 状态提示（全局）：活动感知以何种频率/方式进入对话上下文（1.5.0 起只剩活动感知）。
function renderInjectSettings(props: InjectSettingsCardProps) {
  const { t, form, updateForm } = props

  const injectModes = [
    { value: "every_user_message", label: t("panel.settings.modeEvery", { defaultValue: "每次消息" }) },
    { value: "interval_n", label: t("panel.settings.modeInterval", { defaultValue: "每 N 条消息" }) },
    { value: "on_trigger", label: t("panel.settings.modeTrigger", { defaultValue: "关键词触发" }) },
    { value: "off", label: t("panel.settings.modeOff", { defaultValue: "关闭提示" }) },
  ]

  return (
    <Card title={t("panel.settings.sectionInject", { defaultValue: "状态提示" })}>
      <div className="tm-derived">
        {t("panel.settings.sectionGlobalHint", { defaultValue: "以下设置对所有角色生效" })}
      </div>
      <Grid cols={2}>
        <Field label={t("panel.settings.injectMode", { defaultValue: "状态提示方式" })} help={t("panel.settings.injectModeHelp", { defaultValue: "设置后台状态提示加入对话的频率" })}>
          <TmSelect label={t("panel.settings.injectMode", { defaultValue: "状态提示方式" })} value={form.inject_mode} options={injectModes} onChange={(v: string) => updateForm({ inject_mode: v })} />
        </Field>
        {form.inject_mode === "interval_n" ? (
          <Field className="tm-reserve-help" label={t("panel.settings.intervalN", { defaultValue: "每 N 条消息检查一次" })}>
            <NumberInput value={form.inject_interval_n} min={1} max={50} step={1} onChange={(v: number | string) => updateForm({ inject_interval_n: typeof v === "number" ? v : 3 })} />
          </Field>
        ) : null}
      </Grid>
    </Card>
  )
}

// 全局模型通道：槽位选择模型，通道选择宿主管线或读取宿主配置直连。
// 状态灯反映实际通道与休眠原因，具体行为在各自功能卡配置。
// 自绘下拉直接保留宿主默认槽位的空串。
function renderChannelSettings(props: ChannelSettingsCardProps) {
  const { t, form, updateForm } = props

  // 槽位下拉：label = i18n 槽位显示名 + （拿到宿主配置时）· 当前模型名；后端失败时静态兜底
  const slotFallback = ["", "conversation", "summary", "correction", "emotion", "vision", "agent"]
  const allSlots = (Array.isArray(props.toneSlotOptions) && props.toneSlotOptions.length
    ? props.toneSlotOptions
    : slotFallback.map((value) => ({ value, model: "" }))
  ).map((opt) => {
    const value = String(opt.value || "")
    const name = t(`panel.settings.tone_slot_names.${value || "default"}`, { defaultValue: value || "default" })
    const model = String(opt.model || "").trim()
    return {
      value,
      label: model ? `${name} · ${model}` : name,
    }
  })
  // 碎片/成文的下拉不给空串与 emotion：空串档是"跟随宿主情感端点"（五分类专用，
  // 对这两条要自定义 prompt 的通道无意义）
  if (!allSlots.some(opt => opt.value === MODE_GATEWAY)) allSlots.push({
    value: MODE_GATEWAY, label: t("panel.settings.gateway", { defaultValue: "插件模型 API" }),
  })
  const directSlots = allSlots.filter((opt) => opt.value !== "" && opt.value !== "emotion" && opt.value !== MODE_GATEWAY)
  const modeOptions = [
    { value: MODE_HOST, label: t("panel.settings.channelModeHost", { defaultValue: "通过宿主" }) },
    { value: MODE_CUSTOM, label: t("panel.settings.channelModeCustom", { defaultValue: "自定义直连" }) },
    { value: MODE_GATEWAY, label: t("panel.settings.gateway", { defaultValue: "插件模型 API" }) },
  ]

  const cs = props.channelStatus || {}
  const fragCh = cs.fragments
  const reviewCh = cs.review

  return (
    <Card title={t("panel.settings.channels", { defaultValue: "模型通道" })}>
      <div className="tm-derived">
        {t("panel.settings.sectionGlobalHint", { defaultValue: "以下设置对所有角色生效" })}
      </div>

      {/* 碎片提取：默认复用宿主管线，可切自定义直连 */}
      <ChannelRow
        t={t}
        label={t("panel.settings.channelFragments", { defaultValue: "对话片段提取" })}
        hint={channelHint(t, form.fragments_mode)}
        light={channelLight(t, fragCh, form.fragments_enabled, form.fragments_mode || MODE_HOST)}
      >
        {form.fragments_mode !== MODE_GATEWAY ? <TmSelect label={t("panel.settings.channelFragments", { defaultValue: "对话片段提取" })} value={form.fragments_slot} options={directSlots} onChange={(v: string) => updateForm({ fragments_slot: v })} /> : null}
        <TmSelect
          label={`${t("panel.settings.channelFragments", { defaultValue: "对话片段提取" })} · ${t("panel.settings.channels", { defaultValue: "模型通道" })}`}
          value={form.fragments_mode || MODE_HOST}
          options={modeOptions}
          onChange={(v: any) => updateForm({ fragments_mode: String(v) })}
        />
      </ChannelRow>

      {/* 我的日记成文：与碎片提取同款通道 */}
      <ChannelRow
        t={t}
        label={t("panel.settings.channelReview", { defaultValue: "我的日记生成" })}
        hint={channelHint(t, form.review_mode)}
        light={channelLight(t, reviewCh, form.review_enabled, form.review_mode || MODE_HOST)}
      >
        {form.review_mode !== MODE_GATEWAY ? <TmSelect label={t("panel.settings.channelReview", { defaultValue: "我的日记生成" })} value={form.review_slot} options={directSlots} onChange={(v: string) => updateForm({ review_slot: v })} /> : null}
        <TmSelect
          label={`${t("panel.settings.channelReview", { defaultValue: "我的日记生成" })} · ${t("panel.settings.channels", { defaultValue: "模型通道" })}`}
          value={form.review_mode || MODE_HOST}
          options={modeOptions}
          onChange={(v: any) => updateForm({ review_mode: String(v) })}
        />
      </ChannelRow>

      <div className="tm-channel-divider" />

      {/* agent 档节流（1.3.3 修订轮）：碎片与成文只要走 agent 槽就合记一份当日计数
          （按角色分账），用完休眠到次日。这里给的是全局预算旋钮 + 当前角色的已用读数；
          300 秒间隔地板刻意不开放配置（它防的是自动节拍砸配额，用户没有调它的理由），
          只在说明里讲清"还有一道在代码里"。5/150/100 三个字面量与后端同值，
          由 test_ui_budget_input_range_matches_backend_bounds / 出厂值同源门钉住 */}
      <div className="tm-derived">
        {t("panel.settings.agentBudgetHelp", { defaultValue: "对话片段和我的日记使用 agent 模型时，共享此上限，按角色分别计数；用完后次日恢复。默认 100 次，可设为 5～150 次。调用间隔至少 300 秒，宿主服务还可能有额外额度限制。" })}
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <span>{t("panel.settings.agentBudget", { defaultValue: "agent 模型每日调用上限" })}</span>
        <NumberInput
          value={form.agent_daily_budget}
          min={5}
          max={150}
          step={1}
          onChange={(v: number | string) => updateForm({ agent_daily_budget: typeof v === "number" ? v : 100 })}
        />
        <span>
          {t("panel.settings.agentBudgetUsed", {
            defaultValue: "今日已用 {used}/{budget} 次",
            used: String(props.agentUsage?.used ?? 0),
            budget: String(props.agentUsage?.budget ?? form.agent_daily_budget),
          })}
        </span>
      </div>

      {/* 免费路由说明只在"直连这条路确实因为免费路由而不通"时说：自定义模式选了
          免费路由，或宿主模式回落到直连后仍拼不出端点——其余状态各灯自己解释 */}
      {isFreeRoute(fragCh) || isFreeRoute(reviewCh) ? (
        <div className="tm-channel-warn">
          {t("panel.settings.freeRouteWarn", { defaultValue: "免费路由不支持自定义直连。可选择通过宿主使用 agent 模型（受宿主调用额度限制），或在宿主中配置自己的模型服务。" })}
        </div>
      ) : null}
    </Card>
  )
}

// 设置 · 日记功能行为（全局）：碎片捕获与我的日记的开关/门槛（放在日记页，
// 与浏览同页）。槽位选择统一在「设置」页的模型通道卡。
function renderDiarySettings(props: DiarySettingsCardProps) {
  const { t, form, updateForm } = props

  return (
    <Card title={t("panel.settings.diary", { defaultValue: "时光日记（对话片段）" })}>
      <div className="tm-derived">
        {t("panel.settings.sectionGlobalHint", { defaultValue: "以下设置对所有角色生效" })}
      </div>

      {/* 时光日记 · 自动碎片 */}
      <TmSwitch
        checked={form.fragments_enabled}
        label={t("panel.settings.fragmentsEnabled", { defaultValue: "自动保存喜好和重要表达" })}
        onChange={(value: boolean) => updateForm({ fragments_enabled: value })}
      />
      {form.fragments_enabled ? (
        <>
          <div className="tm-derived">
            {t("panel.settings.fragmentsHint", { defaultValue: "用户消息会交给配置的模型分析，片段保存在本地，供角色检索。模型可能遗漏或误判，可在时光日记中查看和删除。" })}
          </div>
          {/* 碎片日限（1.5.0）：这条闸保的是"你自己的花费"——槽位切到付费模型后，
              agent 日上限与 300 秒间隔地板双双失效，就只剩它管"一天总共几次"。
              0 是合法值（= 今天不分析）；上下界与后端 _FRAGMENT_MIN/MAX_DAILY_LIMIT
              同源，由 test_ui_fragments_limit_range_matches_backend_bounds 钉住 */}
          <Field
            className="tm-reserve-help"
            label={t("panel.settings.fragmentsDailyLimit", { defaultValue: "每天最多分析次数" })}
            help={t("panel.settings.fragmentsDailyLimitHelp", { defaultValue: "设 0 表示今天不分析（等于暂停自动保存，已存片段仍可检索）。用付费模型时可调低以控制花费。" })}
          >
            <NumberInput
              value={form.fragments_daily_limit}
              min={0}
              max={500}
              step={1}
              onChange={(v: number | string) => updateForm({ fragments_daily_limit: typeof v === "number" ? v : 60 })}
            />
          </Field>
        </>
      ) : null}

      <div className="tm-review-settings">
        <div className="tm-subcard-title">{t("panel.settings.stats", { defaultValue: "相处统计（时光页）" })}</div>
        <TmSwitch
          checked={form.anniversary_inject}
          label={t("settings.anniversary.title", { defaultValue: "纪念日提醒" })}
          onChange={(value: boolean) => updateForm({ anniversary_inject: value })}
        />
        <div className="tm-derived">
          {t("settings.anniversary.desc", { defaultValue: "到达 30、60 等相伴纪念节点时提醒角色，是否在聊天中提起由角色决定。" })}
        </div>
      </div>

      <div className="tm-review-settings">
        <div className="tm-subcard-title">{t("panel.settings.review", { defaultValue: "我的日记（相处记录）" })}</div>
        <TmSwitch
          checked={form.review_enabled}
          label={t("panel.settings.reviewEnabled", { defaultValue: "定期生成近期相处记录" })}
          onChange={(value: boolean) => updateForm({ review_enabled: value })}
        />
        {form.review_enabled ? (
          <>
            <div className="tm-derived">
              {t("panel.settings.reviewHint", { defaultValue: "互动素材会交给配置的模型整理，结果可能有偏差，仅供回顾。记录不自动加入角色对话或宿主记忆，也不提供角色读取工具。" })}
            </div>
            <Field
              className="tm-reserve-help"
              label={t("panel.settings.review_turns", { defaultValue: "生成条件：互动轮数" })}
              help={t("panel.settings.review_turns_help", { defaultValue: "达到互动轮数或天数条件之一即可生成" })}
            >
              <NumberInput value={form.review_turns_threshold} min={10} max={500} step={1} onChange={(v: number | string) => updateForm({ review_turns_threshold: typeof v === "number" ? v : 50 })} />
            </Field>
            <Field
              className="tm-reserve-help"
              label={t("panel.settings.review_days", { defaultValue: "生成条件：累计天数" })}
              help={t("panel.settings.review_days_help", { defaultValue: "达到设定天数且期间有聊天时生成；无互动时不生成" })}
            >
              <NumberInput value={form.review_days_threshold} min={1} max={90} step={1} onChange={(v: number | string) => updateForm({ review_days_threshold: typeof v === "number" ? v : 7 })} />
            </Field>
          </>
        ) : null}
      </div>
    </Card>
  )
}

// ---- 内部辅助 ----

function channelHint(t: TFunc, mode: string | undefined): string {
  if (mode === MODE_GATEWAY) return t("panel.settings.gatewayHint", { defaultValue: "在宿主插件详情中绑定对应模型用途。不自动改用其他通道；计入本插件每日上限，片段调用间隔至少 300 秒。" })
  return (mode || MODE_HOST) === MODE_CUSTOM
    ? t("panel.settings.channelHintCustom", { defaultValue: "读取宿主本地模型配置，直接调用所选服务。未配置模型或使用免费路由时，直连功能不可用。" })
    : t("panel.settings.channelHintHost", { defaultValue: "通过宿主模型通道调用，默认使用 agent 槽位。可用性取决于宿主配置和服务权限；通道不可用时可能尝试直连。" })
}

// 通道行：名称 + 状态灯 + 说明 + 槽位/通道下拉
function ChannelRow(props: { t: TFunc; label: string; hint: string; light: { cls: string; text: string }; children?: any }) {
  const { label, hint, light, children } = props
  return (
    <div className="tm-channel-row">
      <div className="tm-channel-head">
        <span className="tm-channel-label">{label}</span>
        <span className={`tm-channel-light ${light.cls}`} title={light.text}>{light.text}</span>
      </div>
      <div className="tm-derived">{hint}</div>
      {children ? <div className="tm-channel-control">{children}</div> : null}
    </div>
  )
}

// 通道 → 状态灯（cls 控配色，text 是一句话状态）。mode = 这条通道用户选的走法：
// 只有"选了宿主管线却实际落在直连上"才是一次该如实说的回落。语气分析没有 mode
// 旋钮（槽位留空走宿主端点、选别的槽本就是插件直连），调用方不传 mode 即不参与该判定。
function channelLight(
  t: TFunc,
  ch: ChannelStatusItem | undefined,
  featureOn: boolean,
  mode?: string,
): { cls: string; text: string } {
  if (!featureOn) {
    return { cls: "tm-light-off", text: t("panel.channel.off", { defaultValue: "未启用" }) }
  }
  if (!ch) return { cls: "tm-light-ok", text: t("panel.channel.ok", { defaultValue: "正常" }) }
  if (ch.dormant_reason === "free_route") {
    return { cls: "tm-light-dormant", text: t("panel.channel.freeRoute", { defaultValue: "免费路由不支持直连" }) }
  }
  if (ch.dormant_reason === "no_model") {
    return { cls: "tm-light-dormant", text: t("panel.channel.noModel", { defaultValue: "未配置模型" }) }
  }
  if (ch.dormant_reason === "unverified") {
    return { cls: "tm-light-dormant", text: t("panel.channel.unverified", { defaultValue: "等待首次调用验证" }) }
  }
  // 端点解析得到、真发出去却被服务端连着拒 → 已熔断（不再发请求）。这一档必须单独
  // 有灯：1.3.3 实机就是"解析成功=绿灯 + 15 次静默失败"，用户看不出任何异常
  if (ch.dormant_reason === "rejected") {
    return { cls: "tm-light-dormant", text: t("panel.channel.rejected", { defaultValue: "请求被拒绝 · 通道已暂停" }) }
  }
  // 当日 agent 档预算用完：这是我们自己按下不发（不是故障），说明与"改路"无关，
  // 所以不和 rejected 共用文案，免得用户以为服务端把他拒了
  if (ch.dormant_reason === "budget") {
    return { cls: "tm-light-dormant", text: t("panel.channel.budget", { defaultValue: "今日额度已用完 · 次日恢复" }) }
  }
  if (ch.dormant_reason === "disabled") {
    return { cls: "tm-light-off", text: t("panel.channel.off", { defaultValue: "未启用" }) }
  }
  // 选的是宿主通道却实际在直连（宿主模块没给到端点）：能干活，但不是用户选的那条路，
  // 如实说——否则"正常"灯会藏住一次静默回落。反之 mode=custom 走 direct 是用户自己
  // 选的，报"回落"就等于把一次正常配置说成故障，所以这里必须带上 mode 判据。
  if (mode === MODE_HOST && ch.transport === "direct") {
    return { cls: "tm-light-dormant", text: t("panel.channel.fellBackDirect", { defaultValue: "宿主通道不可用 · 已改用直连" }) }
  }
  return { cls: "tm-light-ok", text: t("panel.channel.ok", { defaultValue: "正常" }) }
}

// 这条通道此刻是不是"直连被免费路由挡住"（免费路由警告只在这种状态下才说得出道理）
function isFreeRoute(ch: ChannelStatusItem | undefined): boolean {
  return !!ch && ch.dormant_reason === "free_route"
}
