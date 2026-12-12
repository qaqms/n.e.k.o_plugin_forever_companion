// 「状态」页（1.6.0，内部 id bond；1.6.1 重绘为「夜空月相」）：夜空主卡（七档月相弧线 + 中央月亮）、
// 她愿意的事（印章）、心意仪表、路线卡、第一次（拍立得）、近况时间线。
// 设置卡（分析间隔/每日上限/重置）也住在这里，省一个文件名额（宿主面板依赖限 32 个文件）。
// hosted-tsx 约束：导出只做单行转发、集中在第一段 JSX 之前；不支持 <svg>，月相/弧线/仪表全用 CSS 画。
import { Button, Card, EmptyState, Field, NumberInput, useEffect, useRef, useState } from "@neko/plugin-ui"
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

type Flash = { n: number; text: string }
type Row = { title: string; note: string; kind: string; icon: string }

export function BondPane(props: BondPaneProps) { return renderBondPane(props) }
export function BondSettingsCard(props: BondSettingsCardProps) { return renderBondSettings(props) }
export function bondTierName(t: TFunc, tier?: number, side?: string): string { return tierName(t, tier, side) }

// 固定语义色：纯真冷银蓝、恋慕玫瑰粉、正常暖灰；夜空主卡不随主题与壁纸变化，下方卡片沿用面板表面色
export const BOND_STYLES = `
.tm-ico-bond { border: 1.5px solid currentColor; border-radius: 50%; overflow: hidden; }
.tm-ico-bond::before { content: ""; position: absolute; inset: -1px -1px -1px 45%; border-radius: 50%; background: currentColor; }
.tm-bond { --bs: "Noto Serif SC","Source Han Serif SC","Songti SC","STSong","SimSun",serif; --bl: "Cormorant Garamond","Iowan Old Style",Georgia,"Times New Roman",serif; --bk: "LXGW WenKai","KaiTi","STKaiti","Kaiti SC",serif; position: relative; display: grid; gap: 18px; align-content: start; }
.tm-bond-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.tm-bond-h1 { display: inline; margin: 0; font-family: var(--bs); font-size: 24px; font-weight: 700; letter-spacing: .08em; }
.tm-bond-orn { font-family: var(--bl); font-style: italic; font-size: 16px; color: var(--muted); margin-left: 10px; }
.tm-bond-tag { font-size: 12px; color: var(--muted); }
.tm-bond-sky { position: relative; overflow: hidden; border-radius: 24px; padding: 22px 28px 26px; color: #f4efe4; background: linear-gradient(165deg, #182136 0%, #222c46 52%, #2c2a45 100%); box-shadow: 0 20px 50px rgba(24,33,54,.26); animation: tm-bond-rise .6s cubic-bezier(.2,.8,.2,1) both; }
.tm-bond-halo { position: absolute; left: 50%; top: 46%; width: 480px; height: 480px; border-radius: 50%; pointer-events: none; background: radial-gradient(circle, var(--halo-in) 0%, var(--halo-out) 38%, transparent 70%); animation: tm-bond-halo 6s ease-in-out infinite; }
.tm-bond-star { position: absolute; border-radius: 50%; background: #f4efe4; box-shadow: 0 0 6px rgba(244,239,228,.8); animation: tm-bond-twinkle 3s ease-in-out infinite; }
.tm-bond-side { position: absolute; top: 50%; transform: translateY(-50%); writing-mode: vertical-rl; font-family: var(--bs); font-size: 36px; letter-spacing: .5em; pointer-events: none; }
.tm-bond-sky-top { position: relative; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.tm-bond-now { font-size: 12px; letter-spacing: .3em; color: #b9c2d0; }
.tm-bond-pill { display: inline-flex; align-items: center; gap: 8px; padding: 6px 14px; border-radius: 999px; background: rgba(255,255,255,.08); border: 1px solid rgba(255,255,255,.12); font-size: 12px; color: #d6dce6; }
.tm-bond-pill i { width: 12px; height: 12px; border-radius: 50%; background: conic-gradient(#9fd3b4 var(--used), rgba(255,255,255,.18) 0); -webkit-mask: radial-gradient(farthest-side, transparent 52%, #000 56%); mask: radial-gradient(farthest-side, transparent 52%, #000 56%); }
.tm-bond-arc { position: relative; width: 100%; max-width: 760px; aspect-ratio: 760 / 280; margin: 4px auto 0; }
.tm-bond-arc-clip { position: absolute; left: 0; right: 0; top: 0; height: 93.6%; overflow: hidden; pointer-events: none; }
.tm-bond-ring { position: absolute; left: 22.37%; width: 55.26%; top: 20%; aspect-ratio: 1; border-radius: 50%; box-sizing: border-box; }
.tm-bond-ring.base { border: 1.5px dashed rgba(255,255,255,.16); }
.tm-bond-ring.fill { background: conic-gradient(from var(--from), var(--col) 0deg var(--span), transparent 0); -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 3px), #000 calc(100% - 2.5px)); mask: radial-gradient(farthest-side, transparent calc(100% - 3px), #000 calc(100% - 2.5px)); animation: tm-bond-fade 1.2s ease both; }
.tm-bond-ring.glow { filter: drop-shadow(0 0 5px var(--col)); -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 4.5px), #000 calc(100% - 4px)); mask: radial-gradient(farthest-side, transparent calc(100% - 4.5px), #000 calc(100% - 4px)); animation-delay: .4s; }
.tm-bond-mini { position: absolute; width: 32px; height: 32px; transform: translate(-50%,-50%); border-radius: 50%; box-sizing: border-box; display: grid; place-items: center; border: 1.5px solid transparent; transition: border-color .4s ease; }
.tm-bond-mini[data-cur="1"] { border-color: var(--glow); box-shadow: 0 0 12px var(--glow-soft); }
.tm-bond-mlabel { position: absolute; transform: translate(-50%,-50%); white-space: nowrap; font-family: var(--bs); font-size: 12px; color: #9ea8b8; }
.tm-bond-mlabel[data-cur="1"] { color: #fff; font-weight: 700; }
.tm-bond-moon { position: relative; display: block; border-radius: 50%; overflow: hidden; background: radial-gradient(circle at 38% 36%, #fff, var(--lit)); box-shadow: inset 0 0 0 1px rgba(255,255,255,.3); }
.tm-bond-moon[data-flip="1"] { transform: scaleX(-1); }
.tm-bond-moon > b { position: absolute; inset: 0; border-radius: 50%; background: var(--shade, #2a3552); }
.tm-bond-moon[data-phase="0"] { background: radial-gradient(circle at 38% 36%, #3b4869, var(--shade, #2a3552) 70%); box-shadow: inset 0 0 0 1.5px rgba(230,224,210,.32); }
.tm-bond-moon[data-phase="0"] > b, .tm-bond-moon[data-phase="3"] > b { display: none; }
.tm-bond-moon[data-phase="1"] > b { transform: translateX(-30%); }
.tm-bond-moon[data-phase="2"] > b { border-radius: 0; right: 50%; }
.tm-bond-big { position: absolute; left: 50%; top: 69.6%; width: 19.74%; aspect-ratio: 1; transform: translate(-50%,-50%); animation: tm-bond-float 7s ease-in-out infinite; }
.tm-bond-big .tm-bond-moon { position: absolute; inset: 10%; filter: drop-shadow(0 0 22px var(--glow-soft)); }
.tm-bond-big .tm-bond-moon::after { content: ""; position: absolute; inset: 0; background: radial-gradient(circle at 36% 40%, rgba(40,50,70,.07) 0 6%, transparent 7%), radial-gradient(circle at 60% 66%, rgba(40,50,70,.06) 0 9%, transparent 10%), radial-gradient(circle at 64% 34%, rgba(40,50,70,.06) 0 4%, transparent 5%); }
.tm-bond-ripple { position: absolute; left: 50%; top: 50%; width: 100%; height: 100%; box-sizing: border-box; border-radius: 50%; border: 2px solid var(--glow); opacity: 0; transform: translate(-50%,-50%); animation: tm-bond-ripple 1.4s ease-out both; }
.tm-bond-title { position: relative; display: grid; justify-items: center; gap: 8px; text-align: center; }
.tm-bond-name { font-family: var(--bs); font-size: 40px; font-weight: 700; letter-spacing: .12em; line-height: 1.1; color: var(--title); }
.tm-bond-latin { font-family: var(--bl); font-style: italic; font-size: 19px; color: #b9c2d0; margin-left: 12px; }
.tm-bond-short { font-size: 14px; letter-spacing: .2em; color: #d6dce6; }
.tm-bond-rel { margin: 4px 0 0; max-width: 560px; font-family: var(--bs); font-size: 15px; line-height: 2; color: #dfe3ea; }
.tm-bond-prog { display: flex; align-items: center; gap: 12px; margin-top: 8px; font-size: 13px; color: #c3cad6; }
.tm-bond-prog > span:nth-child(2) { position: relative; width: 140px; height: 4px; border-radius: 999px; background: rgba(255,255,255,.14); overflow: hidden; }
.tm-bond-prog i { position: absolute; left: 0; top: 0; bottom: 0; border-radius: 999px; background: var(--glow); box-shadow: 0 0 8px var(--glow); transition: width .8s ease; }
.tm-bond-hint { font-size: 12px; color: #9ea8b8; }
.tm-bond-lock { display: inline-flex; align-items: center; gap: 6px; margin-top: 6px; padding: 6px 16px; border-radius: 999px; border: 1px solid var(--glow); color: var(--title); font-size: 13px; }
.tm-bond-toast { position: absolute; top: 8px; left: 50%; z-index: 9; display: flex; align-items: center; gap: 10px; padding: 11px 22px; border-radius: 999px; background: #1f2a3e; color: #f4efe4; font-family: var(--bs); font-size: 15px; white-space: nowrap; box-shadow: 0 10px 30px rgba(20,28,45,.28); animation: tm-bond-drop 2.8s cubic-bezier(.2,.8,.2,1) both; }
.tm-bond-toast::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: var(--glow); box-shadow: 0 0 10px var(--glow); }
.tm-bond-notice { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 10px 16px; border-radius: 14px; font-size: 13px; color: var(--tm-warning-text); background: rgba(var(--tm-surface-rgb), var(--tm-surface-alpha)); border: 1px solid var(--tm-border); }
.tm-bond-cols { display: flex; gap: 18px; flex-wrap: wrap; align-items: stretch; }
.tm-bond-side-col { flex: 1 1 300px; min-width: 0; display: grid; gap: 18px; align-content: start; }
.tm-bond-card { border: 1px solid var(--tm-border); border-radius: 20px; padding: 22px 24px; display: grid; gap: 16px; align-content: start; min-width: 0; background: rgba(var(--tm-surface-rgb), calc(var(--tm-surface-alpha) * var(--tm-card-k, 1))); -webkit-backdrop-filter: var(--tm-glass-filter, none); backdrop-filter: var(--tm-glass-filter, none); box-shadow: var(--tm-shadow); animation: tm-bond-rise .6s cubic-bezier(.2,.8,.2,1) both; }
.tm-bond-card-head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
.tm-bond-h2 { display: inline; margin: 0; font-family: var(--bs); font-size: 18px; font-weight: 600; }
.tm-bond-h2 + .tm-bond-orn { font-size: 14px; }
.tm-bond-meta { font-size: 12px; color: var(--muted); }
.tm-bond-meta b { font-family: var(--bs); font-size: 16px; color: var(--accent-text); }
.tm-bond-row { display: grid; grid-template-columns: 48px minmax(0, 1fr); gap: 10px; align-items: start; }
.tm-bond-row-head { display: grid; justify-items: center; gap: 2px; padding-top: 14px; }
.tm-bond-row-head b { font-family: var(--bs); font-size: 14px; color: var(--muted); }
.tm-bond-row-head span { font-size: 10px; color: var(--muted); }
.tm-bond-row[data-cur="1"] .tm-bond-row-head b { color: var(--accent-text); }
.tm-bond-seals { display: flex; flex-wrap: wrap; gap: 10px 4px; padding: 8px 10px; border-radius: 16px; }
.tm-bond-row[data-cur="1"] .tm-bond-seals { background: var(--accent-soft); }
.tm-bond-row[data-past="1"] .tm-bond-seals { background: var(--tm-hover); }
.tm-bond-seal { width: 68px; display: grid; justify-items: center; gap: 6px; padding: 4px 0; border: 0; background: none; cursor: pointer; font: inherit; color: inherit; }
.tm-bond-seal > span:first-child { position: relative; width: 48px; height: 48px; box-sizing: border-box; border-radius: 50%; display: grid; place-items: center; font-family: var(--bs); font-size: 20px; font-weight: 700; transition: transform .22s cubic-bezier(.2,.8,.2,1), box-shadow .22s ease; }
.tm-bond-seal:hover > span:first-child { transform: translateY(-2px) rotate(-4deg); }
.tm-bond-seal > span:last-child { font-size: 11px; line-height: 1.35; text-align: center; color: var(--muted); }
.tm-bond-seal[data-state="done"] > span:first-child { background: var(--soft); color: var(--ink); border: 2px solid var(--main); box-shadow: 0 3px 8px rgba(40,52,70,.08); transform: rotate(var(--tilt)); }
.tm-bond-seal[data-state="done"] > span:first-child::after { content: "✦"; position: absolute; right: -4px; top: -6px; font-size: 13px; color: var(--main); }
.tm-bond-seal[data-state="ready"] > span:first-child { background: rgb(var(--tm-surface-rgb)); color: var(--text); border: 1.5px dashed rgba(120,135,150,.55); }
.tm-bond-seal[data-state="later"] > span:first-child { color: rgba(120,135,150,.6); border: 1.5px dotted rgba(120,135,150,.4); }
.tm-bond-seal[data-state="ready"] > span:last-child { color: var(--text); }
.tm-bond-seal[aria-pressed="true"] > span:first-child { box-shadow: 0 0 0 4px var(--tm-accent-soft), 0 6px 14px rgba(40,52,70,.14); }
.tm-bond-seal:focus-visible, .tm-bond-route:focus-visible, .tm-bond-more:focus-visible, .tm-bond-link:focus-visible { outline: 2px solid var(--tm-focus); outline-offset: 3px; border-radius: 12px; }
.tm-bond-detail { display: flex; align-items: center; gap: 16px; padding: 14px 18px; border-radius: 18px; background: var(--tm-hover); transition: background .3s ease; }
.tm-bond-detail[data-state="done"] { background: var(--tint); }
.tm-bond-detail > span:first-child { flex: none; width: 54px; height: 54px; border-radius: 50%; box-sizing: border-box; display: grid; place-items: center; font-family: var(--bs); font-size: 24px; font-weight: 700; background: #fff; color: var(--ink); border: 2px solid var(--main); transform: rotate(-6deg); animation: tm-bond-pop .35s cubic-bezier(.2,.8,.2,1) both; }
.tm-bond-detail b { display: block; font-family: var(--bs); font-size: 16px; }
.tm-bond-detail small { font-size: 13px; opacity: .8; }
.tm-bond-detail em { margin-left: auto; font-family: var(--bk); font-style: normal; font-size: 22px; color: var(--main); white-space: nowrap; }
.tm-bond-more { justify-self: center; background: none; border: 0; padding: 4px 8px; min-height: 32px; font: inherit; font-size: 13px; color: var(--primary); cursor: pointer; }
.tm-bond-more:hover { text-decoration: underline; }
.tm-bond-gauge { position: relative; width: 240px; height: 128px; margin: 0 auto; overflow: hidden; }
.tm-bond-gauge > i { position: absolute; left: 12px; top: 12px; width: 216px; height: 216px; border-radius: 50%; }
.tm-bond-gauge > i:nth-child(1) { background: var(--tm-hover); -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 16px), #000 calc(100% - 15.5px)); mask: radial-gradient(farthest-side, transparent calc(100% - 16px), #000 calc(100% - 15.5px)); }
.tm-bond-gauge > i:nth-child(2) { left: 15px; top: 15px; width: 210px; height: 210px; background: conic-gradient(from -90deg, #8fbde3, #d8dde3 90deg, #e89ab8 180deg, transparent 0); -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 10px), #000 calc(100% - 9.5px)); mask: radial-gradient(farthest-side, transparent calc(100% - 10px), #000 calc(100% - 9.5px)); }
.tm-bond-needle { position: absolute; left: 120px; top: 119px; width: 80px; height: 2px; border-radius: 2px; background: var(--text); transform-origin: 0 50%; transition: transform 1s cubic-bezier(.2,.8,.2,1); }
.tm-bond-needle::after { content: ""; position: absolute; right: -6px; top: -5px; width: 12px; height: 12px; border-radius: 50%; background: var(--needle); box-shadow: 0 0 0 3px rgb(var(--tm-surface-rgb)); }
.tm-bond-gauge > b { position: absolute; left: 114px; top: 114px; width: 12px; height: 12px; border-radius: 50%; background: var(--text); }
.tm-bond-ends { display: flex; justify-content: space-between; font-size: 11px; color: var(--muted); width: 240px; margin: -4px auto 0; }
.tm-bond-routes { position: relative; display: grid; gap: 8px; }
.tm-bond-routes[data-locked="1"] { opacity: .65; }
.tm-bond-routes > i { position: absolute; left: 0; right: 0; top: 0; height: 60px; border-radius: 16px; box-sizing: border-box; background: rgb(var(--tm-surface-rgb)); border: 1.5px solid var(--route); box-shadow: 0 6px 16px rgba(40,52,70,.08); transition: transform .4s cubic-bezier(.2,.8,.2,1), border-color .4s ease; }
.tm-bond-route { position: relative; height: 60px; display: flex; align-items: center; gap: 12px; padding: 0 14px; border: 0; border-radius: 16px; background: none; font: inherit; color: var(--muted); text-align: left; cursor: pointer; }
.tm-bond-route:disabled { cursor: default; }
.tm-bond-route .tm-bond-moon { flex: none; box-shadow: inset 0 0 0 1px rgba(120,135,150,.35); --shade: rgba(120,135,150,.28); }
.tm-bond-route b { display: block; font-family: var(--bs); font-size: 15px; font-weight: 500; }
.tm-bond-route small { font-size: 11px; color: var(--muted); }
.tm-bond-route[aria-pressed="true"] { color: var(--text); }
.tm-bond-route[aria-pressed="true"] b { font-weight: 700; }
.tm-bond-sub { margin: 0; font-size: 12px; line-height: 1.7; color: var(--muted); }
.tm-bond-polars { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 20px 18px; padding: 0 4px 6px; }
.tm-bond-polar { display: grid; gap: 8px; padding: 10px 10px 12px; border-radius: 6px; background: #fff; color: #29303a; box-shadow: 0 6px 18px rgba(40,52,70,.10); transform: rotate(var(--rot)); transition: transform .3s cubic-bezier(.2,.8,.2,1), box-shadow .3s ease; }
.tm-bond-polar:hover { transform: translateY(-4px); box-shadow: 0 14px 30px rgba(40,52,70,.16); }
.tm-bond-polar > span:first-child { position: relative; height: 88px; border-radius: 3px; display: grid; place-items: center; background: var(--soft); color: var(--ink); font-family: var(--bs); font-size: 38px; font-weight: 700; }
.tm-bond-polar > span:first-child::after { content: "✦"; position: absolute; right: 9px; top: 6px; font-size: 12px; color: #fff; }
.tm-bond-polar small { font-size: 13px; padding: 0 2px; }
.tm-bond-polar em { font-family: var(--bk); font-style: normal; font-size: 18px; line-height: 1; padding: 0 2px; color: var(--ink); }
.tm-bond-line { position: relative; display: grid; gap: 2px; }
.tm-bond-line::before { content: ""; position: absolute; left: 15.5px; top: 18px; bottom: 18px; width: 1px; background: linear-gradient(180deg, var(--tm-border), transparent); }
.tm-bond-ev { position: relative; display: grid; grid-template-columns: 32px minmax(0, 1fr) auto; gap: 14px; align-items: start; padding: 9px 0; }
.tm-bond-ev > span:first-child { width: 32px; height: 32px; border-radius: 50%; display: grid; place-items: center; font-size: 14px; background: var(--tm-hover); color: var(--muted); box-shadow: 0 0 0 4px rgb(var(--tm-surface-rgb)); }
.tm-bond-ev[data-kind="key"] > span:first-child { background: var(--accent-soft); color: var(--accent-text); }
.tm-bond-ev[data-kind="down"] > span:first-child { background: rgba(214,160,110,.18); color: var(--tm-warning-text); }
.tm-bond-ev b { display: block; font-size: 14px; font-weight: 500; }
.tm-bond-ev[data-kind="key"] b { font-weight: 700; }
.tm-bond-ev q { font-family: var(--bs); font-size: 13px; color: var(--muted); quotes: "「" "」"; }
.tm-bond-ev time { font-size: 12px; color: var(--muted); padding-top: 7px; white-space: nowrap; }
.tm-bond-empty { font-size: 13px; color: var(--muted); }
.tm-bond-foot { display: flex; justify-content: center; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); }
.tm-bond-link { background: none; border: 0; padding: 0; color: var(--primary); cursor: pointer; font: inherit; }
.tm-bond-chip { margin-top: 8px; padding: 3px 12px; border-radius: 999px; border: 0; cursor: pointer; font-size: 12px; background: #eceef1; color: #4a4f57; }
.tm-bond-chip[data-side="pure"] { background: #dcebf7; color: #24618f; }
.tm-bond-chip[data-side="love"] { background: #f8e0ea; color: #9c3a63; }
.tm-bond-status { font-size: 13px; line-height: 1.6; }
@keyframes tm-bond-rise { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
@keyframes tm-bond-fade { from { opacity: 0; } to { opacity: 1; } }
@keyframes tm-bond-pop { from { transform: rotate(-6deg) scale(.8); } to { transform: rotate(-6deg) scale(1); } }
@keyframes tm-bond-twinkle { 0%, 100% { opacity: .25; transform: scale(.7); } 50% { opacity: 1; transform: scale(1); } }
@keyframes tm-bond-halo { 0%, 100% { transform: translate(-50%,-50%) scale(1); opacity: .85; } 50% { transform: translate(-50%,-50%) scale(1.12); opacity: .55; } }
@keyframes tm-bond-float { 0%, 100% { transform: translate(-50%,-50%); } 50% { transform: translate(-50%, calc(-50% - 4px)); } }
@keyframes tm-bond-ripple { from { transform: translate(-50%,-50%) scale(.5); opacity: .7; } to { transform: translate(-50%,-50%) scale(2.6); opacity: 0; } }
@keyframes tm-bond-drop { 0% { opacity: 0; transform: translate(-50%,-16px); } 12%, 82% { opacity: 1; transform: translate(-50%,0); } 100% { opacity: 0; transform: translate(-50%,-6px); } }
@media (max-width: 640px) {
  .tm-bond-sky { padding: 18px 14px 22px; }
  .tm-bond-side, .tm-bond-orn { display: none; }
  .tm-bond-arc { margin-top: 14px; }
  .tm-bond-mini { width: 22px; height: 22px; }
  .tm-bond-mini .tm-bond-moon { width: 15px !important; height: 15px !important; }
  .tm-bond-mlabel:not([data-cur="1"]) { display: none; }
  .tm-bond-name { font-size: 30px; }
  .tm-bond-latin { display: block; margin: 2px 0 0; font-size: 15px; }
  .tm-bond-rel { font-size: 14px; line-height: 1.85; }
  .tm-bond-card { padding: 18px 16px; }
  .tm-bond-row { grid-template-columns: 36px minmax(0, 1fr); gap: 6px; }
  .tm-bond-seal { width: 60px; }
  .tm-bond-detail em { font-size: 18px; }
}
@media (prefers-reduced-motion: reduce) {
  .tm-bond-sky, .tm-bond-card, .tm-bond-halo, .tm-bond-star, .tm-bond-big, .tm-bond-ripple, .tm-bond-ring.fill, .tm-bond-detail > span:first-child { animation: none; }
  .tm-bond-halo, .tm-bond-big { transform: translate(-50%,-50%); }
  .tm-bond-toast { animation-duration: .01s; animation-delay: 2.6s; }
}
`

const ORDER: Array<{ tier: number; side: string }> = [
  { tier: 3, side: "pure" }, { tier: 2, side: "pure" }, { tier: 1, side: "pure" },
  { tier: 0, side: "" },
  { tier: 1, side: "love" }, { tier: 2, side: "love" }, { tier: 3, side: "love" },
]
const PALETTE: Record<string, Record<string, string>> = {
  pure: { main: "#5b97c6", soft: "#e2eef8", ink: "#24618f", lit: "#cfe2f3", glow: "#9cc9ee", glowSoft: "rgba(156,201,238,.55)", tint: "rgba(91,151,198,.16)", title: "#e2eefa", haloIn: "rgba(120,175,225,.32)", haloOut: "rgba(120,175,225,.10)", line: "#7fb2dc" },
  love: { main: "#d07399", soft: "#f8e3ec", ink: "#9c3a63", lit: "#f5d3e0", glow: "#f2a6c4", glowSoft: "rgba(242,166,196,.55)", tint: "rgba(208,115,153,.16)", title: "#fbe6ee", haloIn: "rgba(235,150,185,.30)", haloOut: "rgba(235,150,185,.09)", line: "#e58fb1" },
  "": { main: "#8d98a3", soft: "#eceff2", ink: "#4a525b", lit: "#e6e2d8", glow: "#d9d4c6", glowSoft: "rgba(230,224,210,.40)", tint: "rgba(141,152,163,.16)", title: "#f4efe4", haloIn: "rgba(230,224,210,.20)", haloOut: "rgba(230,224,210,.06)", line: "#cfc9bb" },
}
const NEUTRAL_INK: Record<string, string> = { soft: "#efede6", ink: "#6b6455", main: "#a39b85", tint: "rgba(185,178,159,.16)" }
const LATIN: Record<string, string> = { "0": "friends", pure1: "innocence I", pure2: "innocence II", pure3: "innocence III", love1: "adoration I", love2: "adoration II", love3: "adoration III" }
const HEART_POS: Record<string, number> = { settled_pure: 0.08, pure: 0.2, neutral: 0.5, curious: 0.64, love: 0.8, deep_love: 0.92 }
const STARS = [[6, 14], [13, 62], [21, 30], [28, 82], [36, 10], [44, 70], [57, 18], [64, 88], [71, 40], [78, 12], [86, 66], [92, 28], [17, 46], [82, 50]]
const TILTS = [-5, 6, -3, 4, -6, 3]
const ROTS = [-2.5, 1.8, -1.2, 2.4, -1.8, 1.2]

function renderBondPane(props: BondPaneProps) {
  const { t, bond, busy, onSetRoute, onClearLog, onGoto } = props
  const view = bond || {}
  const tier = Number(view.tier || 0)
  const side = String(view.side || "")
  const [picked, setPicked] = useState("")
  const [showAll, setShowAll] = useState(false)
  const [flash, setFlash] = useState<Flash>({ n: 0, text: "" })
  const lastStage = useRef("")
  const stageKey = bond && view.enabled ? `${tier}:${side}:${view.locked ? 1 : 0}` : ""
  useEffect(() => {
    const before = lastStage.current
    lastStage.current = stageKey
    if (!before || !stageKey || before === stageKey) return undefined
    const n = flash.n + 1
    setFlash({ n, text: stageToast(t, before, tier, side, !!view.locked) })
    const timer = setTimeout(() => setFlash({ n, text: "" }), 2800)
    return () => clearTimeout(timer)
  }, [stageKey])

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

  const pal = PALETTE[side] || PALETTE[""]
  const ladder = view.ladder || []
  const accepted = ladder.filter((item) => accepts(item, tier, side))
  const done = accepted.filter((item) => item.first)
  const latest = done.slice().sort((a, b) => String(b.first).localeCompare(String(a.first)))[0]
  const current = ladder.find((item) => item.id === picked) || latest || accepted[0] || ladder[0]
  const countParts = t("panel.bond.sealCount", { defaultValue: "已盖下 {n} / {total} 枚" }).replace("{total}", String(accepted.length)).split("{n}")
  const vars: Record<string, string> = {
    "--glow": pal.glow, "--glow-soft": pal.glowSoft, "--title": pal.title, "--halo-in": pal.haloIn, "--halo-out": pal.haloOut,
    "--accent-soft": pal.tint, "--accent-text": pal.main,
  }
  return (
    <div className="tm-pane tm-bond" style={vars}>
      {flash.text ? <div key={`toast-${flash.n}`} className="tm-bond-toast" role="status">{flash.text}</div> : null}
      <div className="tm-bond-head">
        <div>
          <h1 className="tm-bond-h1">{t("panel.bond.title", { defaultValue: "状态" })}</h1>
          <span className="tm-bond-orn" aria-hidden="true">the distance between us</span>
        </div>
        <span className="tm-bond-tag">{t("panel.bond.tagline", { defaultValue: "只看你们真实的相处，不认口头加分" })}</span>
      </div>
      <Sky t={t} view={view} tier={tier} side={side} ripple={flash.n} />
      <AnalysisNotice t={t} view={view} onGoto={onGoto} />
      <div className="tm-bond-cols">
        <section className="tm-bond-card" style={{ flex: "999 1 520px", animationDelay: ".08s" }}>
          <div className="tm-bond-card-head">
            <div>
              <h2 className="tm-bond-h2">{t("panel.bond.accepts", { defaultValue: "她愿意的事" })}</h2>
              <span className="tm-bond-orn" aria-hidden="true">seals</span>
            </div>
            <span className="tm-bond-meta">{countParts[0]}<b>{done.length}</b>{countParts[1] || ""}</span>
          </div>
          <Seals t={t} ladder={ladder} tier={tier} side={side} showAll={showAll} picked={current ? current.id : ""} onPick={setPicked} />
          {current ? <SealDetail t={t} item={current} tier={tier} side={side} /> : null}
          <button type="button" className="tm-bond-more" aria-expanded={showAll ? "true" : "false"} onClick={() => setShowAll(!showAll)}>
            {showAll
              ? t("panel.bond.showLess", { defaultValue: "收起，只看她现在的样子" })
              : t("panel.bond.showAll", { defaultValue: "展开全部档位与两侧的互动" })}
          </button>
        </section>
        <div className="tm-bond-side-col">
          <Heart t={t} code={String(view.heart_hint || "neutral")} />
          <Routes t={t} route={String(view.route || "natural")} side={side} locked={!!view.locked} busy={!!busy} onSetRoute={onSetRoute} />
        </div>
      </div>
      <Firsts t={t} items={done} side={side} />
      <Recent t={t} events={view.events || []} reasons={view.reasons || []} busy={!!busy} onClearLog={onClearLog} />
      <div className="tm-bond-foot">
        <span aria-hidden="true">✦</span>
        <span>{t("panel.bond.localOnly", { defaultValue: "分析理由只保存在本地" })}</span>
        <button type="button" className="tm-bond-link" onClick={() => onGoto("settings")}>
          {t("panel.bond.gotoSettings", { defaultValue: "去设置" })}
        </button>
      </div>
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

// ---- 内部组件 ----

function Sky(props: { t: TFunc; view: BondView; tier: number; side: string; ripple: number }) {
  const { t, view, tier, side, ripple } = props
  const pal = PALETTE[side] || PALETTE[""]
  const locked = !!view.locked
  const progress = Math.max(0, Math.min(1, Number(view.progress || 0)))
  const idx = stageIndex(tier, side)
  const angle = (idx - 3) * 30
  const passed = side === "pure" ? { from: angle, span: -angle } : side === "love" ? { from: 0, span: angle } : null
  const span = progress * 30
  const glow = locked || span < 0.5 ? null
    : side === "pure" ? { from: angle - span, span } : side === "love" ? { from: angle, span } : { from: -span, span: span * 2 }
  const relKey = `${tier}${side ? "_" + side : ""}`
  const used = Math.round(Math.min(1, Number(view.analyses || 0) / Math.max(1, Number(view.limit ?? 50))) * 100)
  const next = view.next_ts && view.next_ts * 1000 > Date.now()
    ? t("panel.bond.next", { defaultValue: "下次最早 {time}" }).replace("{time}", clock(view.next_ts))
    : t("panel.bond.nextReady", { defaultValue: "有新对话时即可分析" })
  const name = tierName(t, tier, side)
  return (
    <section className="tm-bond-sky">
      <div className="tm-bond-halo" aria-hidden="true" />
      {STARS.map((s, i) => (
        <span key={`s${i}`} className="tm-bond-star" aria-hidden="true"
          style={{ left: `${s[0]}%`, top: `${s[1]}%`, width: `${2 + (i % 3)}px`, height: `${2 + (i % 3)}px`, animationDuration: `${2.6 + (i % 4) * 0.9}s`, animationDelay: `${(i * 0.37).toFixed(2)}s` }} />
      ))}
      <span className="tm-bond-side" aria-hidden="true" style={{ left: "26px", color: `rgba(185,214,240,${side === "pure" ? 0.42 : 0.14})` }}>{routeName(t, "pure")}</span>
      <span className="tm-bond-side" aria-hidden="true" style={{ right: "26px", color: `rgba(246,200,218,${side === "love" ? 0.42 : 0.14})` }}>{routeName(t, "love")}</span>
      <div className="tm-bond-sky-top">
        <span className="tm-bond-now">{t("panel.bond.nowShort", { defaultValue: "她现在" })}</span>
        <span className="tm-bond-pill" style={{ "--used": `${used}%` }}>
          <i aria-hidden="true" />
          {t("panel.bond.count", { defaultValue: "今日已分析 {n} / {limit}" }).replace("{n}", String(view.analyses || 0)).replace("{limit}", String(view.limit ?? 50))}
          {" · "}{next}
        </span>
      </div>
      <div className="tm-bond-arc">
        <div className="tm-bond-arc-clip" aria-hidden="true">
          <div className="tm-bond-ring base" />
          {passed ? <div key={`p-${tier}-${side}`} className="tm-bond-ring fill" style={{ "--from": `${passed.from}deg`, "--span": `${passed.span}deg`, "--col": pal.line }} /> : null}
          {glow ? <div key={`g-${tier}-${side}-${Math.round(span)}`} className="tm-bond-ring fill glow" style={{ "--from": `${glow.from}deg`, "--span": `${glow.span}deg`, "--col": pal.glow }} /> : null}
        </div>
        {ORDER.map((cell, i) => {
          const rad = (180 - i * 30) * Math.PI / 180
          const x = 380 + 210 * Math.cos(rad), y = 262 - 210 * Math.sin(rad)
          const lx = 380 + 244 * Math.cos(rad), ly = 262 - 244 * Math.sin(rad)
          const cur = i === idx
          const cp = PALETTE[cell.side]
          return (
            <div key={`m${i}`}>
              <span className="tm-bond-mini" data-cur={cur ? "1" : "0"} aria-hidden="true"
                style={{ left: `${(x / 7.6).toFixed(2)}%`, top: `${(y / 2.8).toFixed(2)}%`, "--glow": cp.glow, "--glow-soft": cp.glowSoft }}>
                <Moon size={22} tier={cell.tier} side={cell.side} />
              </span>
              <span className="tm-bond-mlabel" data-cur={cur ? "1" : "0"} style={{ left: `${(lx / 7.6).toFixed(2)}%`, top: `${(ly / 2.8).toFixed(2)}%` }}>
                {tierName(t, cell.tier, cell.side)}
              </span>
            </div>
          )
        })}
        <div className="tm-bond-big" role="img" aria-label={name}>
          {ripple ? <span key={`r${ripple}`} className="tm-bond-ripple" /> : null}
          <Moon tier={tier} side={side} />
        </div>
      </div>
      <div className="tm-bond-title">
        <div>
          <span className="tm-bond-name">{name}</span>
          <span className="tm-bond-latin" aria-hidden="true">{LATIN[tier ? `${side}${Math.min(3, tier)}` : "0"]}</span>
        </div>
        <span className="tm-bond-short">— {t(`panel.bond.short.${relKey}`, { defaultValue: "" })} —</span>
        <p className="tm-bond-rel">{t(`panel.bond.relation.${relKey}`, { defaultValue: view.relation || "" })}</p>
        {locked ? (
          <span className="tm-bond-lock">{t("panel.bond.lockedFull", { defaultValue: "路线已定，月亮不会再缺" })}</span>
        ) : (
          <div style={{ display: "grid", justifyItems: "center", gap: "6px" }}>
            <div className="tm-bond-prog">
              <span>{name}</span>
              <span aria-hidden="true"><i style={{ width: `${Math.round(progress * 100)}%` }} /></span>
              <span>{side ? tierName(t, tier + 1, side) : `${tierName(t, 1, "pure")} / ${tierName(t, 1, "love")}`}</span>
            </div>
            <span className="tm-bond-hint">
              {progress >= 0.5
                ? t("panel.bond.halfDone", { defaultValue: "离下一档已经过半，再多陪陪她吧" })
                : t("panel.bond.approaching", { defaultValue: "正在慢慢靠近下一档" })}
            </span>
          </div>
        )}
      </div>
    </section>
  )
}

function Moon(props: { size?: number; tier: number; side: string }) {
  const { size, tier, side } = props
  const pal = PALETTE[side] || PALETTE[""]
  return (
    <span className="tm-bond-moon" data-phase={String(Math.max(0, Math.min(3, tier)))} data-flip={side === "pure" ? "1" : "0"}
      style={size ? { width: `${size}px`, height: `${size}px`, "--lit": pal.lit } : { "--lit": pal.lit }}>
      <b />
    </span>
  )
}

function AnalysisNotice(props: { t: TFunc; view: BondView; onGoto: (tab: string) => void }) {
  const { t, view, onGoto } = props
  const reasons: Record<string, string> = {
    budget: t("panel.bond.statusBudget", { defaultValue: "今日模型调用总额度已用完，状态分析暂停到明天。可在模型通道卡调高总额度（最高 150）。" }),
    limit: t("panel.bond.statusLimit", { defaultValue: "今天的完整分析次数已用完，明天继续。" }),
    dormant: t("panel.bond.statusDormant", { defaultValue: "模型通道暂不可用，状态分析休眠中。" }),
    rejected: t("panel.bond.statusRejected", { defaultValue: "请求被拒绝，通道已暂停。" }),
  }
  const reason = reasons[String(view.status || "")]
  if (!reason) return null
  return (
    <div className="tm-bond-notice" role="status">
      <span>{reason}</span>
      <button type="button" className="tm-bond-link" onClick={() => onGoto("settings")}>{t("panel.bond.gotoSettings", { defaultValue: "去设置" })}</button>
    </div>
  )
}

function Seals(props: { t: TFunc; ladder: BondLadderItem[]; tier: number; side: string; showAll: boolean; picked: string; onPick: (id: string) => void }) {
  const { t, ladder, tier, side, showAll, picked, onPick } = props
  const maxTier = showAll ? 3 : Math.min(3, tier + 1)
  const rows = [0, 1, 2, 3].filter((level) => level <= maxTier)
  return (
    <div style={{ display: "grid", gap: "12px" }}>
      {rows.map((level) => {
        const items = ladder.filter((item) => item.tier === level && (showAll || !side || item.side === "both" || item.side === side))
        return (
          <div key={`row${level}`} className="tm-bond-row" data-cur={level === tier ? "1" : "0"} data-past={level < tier ? "1" : "0"}>
            <div className="tm-bond-row-head">
              <b>{levelName(t, level)}</b>
              <span>{t(`panel.bond.cap${level}`, { defaultValue: "" })}</span>
            </div>
            <div className="tm-bond-seals">
              {items.map((item, j) => {
                const ip = inkFor(item, side)
                return (
                  <SealButton key={item.id} t={t} item={item} state={sealState(item, tier, side)} pressed={picked === item.id}
                    vars={{ "--soft": ip.soft, "--ink": ip.ink, "--main": ip.main, "--tilt": `${TILTS[j % TILTS.length]}deg` }}
                    onPick={onPick} />
                )
              })}
            </div>
          </div>
        )
      })}
    </div>
  )
}

function SealButton(props: { key?: string; t: TFunc; item: BondLadderItem; state: string; pressed: boolean; vars: Record<string, string>; onPick: (id: string) => void }) {
  const { t, item, state, pressed, vars, onPick } = props
  return (
    <button type="button" className="tm-bond-seal" data-state={state} aria-pressed={pressed ? "true" : "false"} style={vars} onClick={() => onPick(item.id)}>
      <span aria-hidden="true">{sealChar(t, item)}</span>
      <span>{itemLabel(t, item)}</span>
    </button>
  )
}

function SealDetail(props: { t: TFunc; item: BondLadderItem; tier: number; side: string }) {
  const { t, item, tier, side } = props
  const state = sealState(item, tier, side)
  const ip = inkFor(item, side)
  const needSide = item.side === "both" ? (side || "pure") : item.side
  const text = state === "done"
    ? t("panel.bond.sealDone", { defaultValue: "这是你们的第一次，盖下了这枚印章。" })
    : state === "ready"
      ? t("panel.bond.sealReady", { defaultValue: "她已经愿意了，只是还没有发生过。" })
      : t("panel.bond.sealLater", { defaultValue: "要到「{name}」，她才会接受。" }).replace("{name}", tierName(t, Math.max(item.tier, 1), needSide))
  return (
    <div key={`d-${item.id}`} className="tm-bond-detail" data-state={state}
      style={{ "--tint": ip.tint, "--ink": state === "done" ? ip.ink : "#4a525b", "--main": state === "done" ? ip.main : "#c3ccd3" }}>
      <span aria-hidden="true">{sealChar(t, item)}</span>
      <div style={{ minWidth: "0" }}>
        <b>{itemLabel(t, item)}</b>
        <small>{text}</small>
      </div>
      {state === "done" ? <em>{dotDate(item.first)}</em> : null}
    </div>
  )
}

function Heart(props: { t: TFunc; code: string }) {
  const { t, code } = props
  const pos = HEART_POS[code] ?? 0.5
  const needle = pos < 0.5 ? PALETTE.pure.main : pos > 0.5 ? PALETTE.love.main : PALETTE[""].main
  return (
    <section className="tm-bond-card" style={{ animationDelay: ".14s" }}>
      <div>
        <h2 className="tm-bond-h2">{t("panel.bond.heart", { defaultValue: "心意" })}</h2>
        <span className="tm-bond-orn" aria-hidden="true">heart</span>
      </div>
      <div>
        <div className="tm-bond-gauge" aria-hidden="true">
          <i />
          <i />
          <span className="tm-bond-needle" style={{ transform: `rotate(${180 + pos * 180}deg)`, "--needle": needle }} />
          <b />
        </div>
        <div className="tm-bond-ends">
          <span>{t("panel.bond.heartPureEnd", { defaultValue: "单纯" })}</span>
          <span>{t("panel.bond.heartLoveEnd", { defaultValue: "心动" })}</span>
        </div>
      </div>
    </section>
  )
}

function Routes(props: { t: TFunc; route: string; side: string; locked: boolean; busy: boolean; onSetRoute: (route: string) => void }) {
  const { t, route, side, locked, busy, onSetRoute } = props
  const keys = ["natural", "pure", "love"]
  const active = locked ? (side || route) : route
  const index = Math.max(0, keys.indexOf(active))
  const ring = active === "pure" ? "#8fbde3" : active === "love" ? "#e89ab8" : "#d7d2c4"
  const desc: Record<string, string> = {
    natural: t("panel.bond.routeNaturalDesc", { defaultValue: "让相处决定她走向哪一边" }),
    pure: t("panel.bond.routePureDesc", { defaultValue: "她始终懵懂，把亲近当作玩耍" }),
    love: t("panel.bond.routeLoveDesc", { defaultValue: "她会慢慢懂得亲近的意味" }),
  }
  return (
    <section className="tm-bond-card" style={{ animationDelay: ".2s" }}>
      <div>
        <h2 className="tm-bond-h2">{t("panel.bond.route", { defaultValue: "路线" })}</h2>
        <span className="tm-bond-orn" aria-hidden="true">path</span>
      </div>
      <div className="tm-bond-routes" role="group" aria-label={t("panel.bond.route", { defaultValue: "路线" })} data-locked={locked ? "1" : "0"}>
        <i aria-hidden="true" style={{ transform: `translateY(${index * 68}px)`, "--route": ring }} />
        {keys.map((key) => (
          <button key={key} type="button" className="tm-bond-route" aria-pressed={active === key ? "true" : "false"}
            disabled={busy || locked || active === key} onClick={() => onSetRoute(key)}>
            <Moon size={22} tier={key === "natural" ? 2 : 1} side={key === "natural" ? "" : key} />
            <span>
              <b>{routeName(t, key)}</b>
              <small>{desc[key]}</small>
            </span>
          </button>
        ))}
      </div>
      <p className="tm-bond-sub">
        {locked
          ? t("panel.bond.routeLocked", { defaultValue: "已进入三档，路线已锁定；想重来可在设置页重置状态。" })
          : t("panel.bond.routeHint", { defaultValue: "选择后不会立刻换侧，仍需相处慢慢推动；进入三档后锁定。角色不知道路线的存在。" })}
      </p>
    </section>
  )
}

function Firsts(props: { t: TFunc; items: BondLadderItem[]; side: string }) {
  const { t, items, side } = props
  const list = items.slice().sort((a, b) => String(b.first).localeCompare(String(a.first)))
  return (
    <section className="tm-bond-card" style={{ animationDelay: ".26s" }}>
      <div className="tm-bond-card-head">
        <div>
          <h2 className="tm-bond-h2">{t("panel.bond.firsts", { defaultValue: "第一次" })}</h2>
          <span className="tm-bond-orn" aria-hidden="true">first times</span>
        </div>
        <span className="tm-bond-meta">{t("panel.bond.memoryCount", { defaultValue: "共 {n} 张" }).replace("{n}", String(list.length))}</span>
      </div>
      {list.length ? (
        <div className="tm-bond-polars">
          {list.map((item, i) => {
            const ip = item.tier ? inkFor(item, side) : NEUTRAL_INK
            return (
              <div key={item.id} className="tm-bond-polar" style={{ "--rot": `${ROTS[i % ROTS.length]}deg`, "--soft": ip.soft, "--ink": ip.ink }}>
                <span aria-hidden="true">{sealChar(t, item)}</span>
                <small>{itemLabel(t, item)}</small>
                <em>{dotDate(item.first)}</em>
              </div>
            )
          })}
        </div>
      ) : (
        <div className="tm-bond-empty">{t("panel.bond.noMemories", { defaultValue: "还没有「第一次」。阶梯上的互动第一次发生时，会记在这里。" })}</div>
      )}
    </section>
  )
}

function Recent(props: { t: TFunc; events: BondEvent[]; reasons: BondReason[]; busy: boolean; onClearLog: () => void }) {
  const { t, events, reasons, busy, onClearLog } = props
  const rows = [
    ...events.map((event) => ({ ts: String(event.ts || ""), ...eventRow(t, event) })),
    ...reasons.map((reason) => ({ ts: String(reason.ts || ""), ...reasonRow(t, reason) })),
  ].filter((row) => row.title).sort((a, b) => b.ts.localeCompare(a.ts)).slice(0, 30)
  return (
    <section className="tm-bond-card" style={{ animationDelay: ".32s" }}>
      <div className="tm-bond-card-head">
        <div>
          <h2 className="tm-bond-h2">{t("panel.bond.recent", { defaultValue: "近况" })}</h2>
          <span className="tm-bond-orn" aria-hidden="true">lately</span>
        </div>
        {rows.length ? (
          <button type="button" className="tm-bond-link" style={{ fontSize: "12px", color: "var(--muted)" }} disabled={busy} onClick={onClearLog}>
            {t("panel.bond.clearLog", { defaultValue: "清空记录" })}
          </button>
        ) : null}
      </div>
      {rows.length ? (
        <div className="tm-bond-line">
          {rows.map((row, index) => (
            <div key={`${row.ts}-${index}`} className="tm-bond-ev" data-kind={row.kind}>
              <span aria-hidden="true">{row.icon}</span>
              <div style={{ minWidth: "0", paddingTop: "5px" }}>
                <b>{row.title}</b>
                {row.note ? <q>{row.note}</q> : null}
              </div>
              <time>{shortTime(row.ts)}</time>
            </div>
          ))}
        </div>
      ) : (
        <div className="tm-bond-empty">{t("panel.bond.noRecent", { defaultValue: "还没有变化记录。理由只保存在本地。" })}</div>
      )}
    </section>
  )
}

// ---- 辅助 ----

function accepts(item: BondLadderItem, tier: number, side: string): boolean {
  return item.tier <= tier && (item.side === "both" || item.side === side)
}

function sealState(item: BondLadderItem, tier: number, side: string): string {
  if (!accepts(item, tier, side)) return "later"
  return item.first ? "done" : "ready"
}

function inkFor(item: BondLadderItem, side: string): Record<string, string> {
  const key = item.side === "both" ? side : item.side
  return key ? (PALETTE[key] || PALETTE[""]) : NEUTRAL_INK
}

function stageIndex(tier: number, side: string): number {
  if (!tier || !side) return 3
  return side === "pure" ? 3 - Math.min(3, tier) : 3 + Math.min(3, tier)
}

function stageToast(t: TFunc, before: string, tier: number, side: string, locked: boolean): string {
  const parts = before.split(":")
  const name = tierName(t, tier, side)
  if (locked && parts[2] !== "1") return t("panel.bond.toastLock", { defaultValue: "路线已定 · {name}" }).replace("{name}", name)
  if (parts[1] === "pure" && side === "love") return t("panel.bond.toastAwaken", { defaultValue: "开窍了 · {name}" }).replace("{name}", name)
  if (tier > Number(parts[0] || 0)) return t("panel.bond.ev.up", { defaultValue: "升到「{name}」" }).replace("{name}", name)
  return t("panel.bond.ev.down", { defaultValue: "回到「{name}」" }).replace("{name}", name)
}

function itemLabel(t: TFunc, item: BondLadderItem): string {
  return t(`panel.bond.item.${item.id}`, { defaultValue: item.label })
}

function sealChar(t: TFunc, item: BondLadderItem): string {
  return t(`panel.bond.seal.${item.id}`, { defaultValue: itemLabel(t, item).charAt(0) })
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

function eventRow(t: TFunc, event: BondEvent): Row {
  const name = tierName(t, event.tier, event.side)
  const row = (title: string, kind: string, icon: string): Row => ({ title, note: "", kind, icon })
  switch (event.kind) {
    case "up": return row(t("panel.bond.ev.up", { defaultValue: "升到「{name}」" }).replace("{name}", name), "key", "☾")
    case "awaken": return row(t("panel.bond.ev.awaken", { defaultValue: "开窍了：她明白了那些亲近的意义" }), "key", "☾")
    case "lock": return row(t("panel.bond.ev.lock", { defaultValue: "路线已定：{route}" }).replace("{route}", routeName(t, String(event.side || ""))), "key", "☾")
    case "first": return row(t("panel.bond.firstTime", { defaultValue: "第一次：{item}" }).replace("{item}", t(`panel.bond.item.${event.item}`, { defaultValue: String(event.item || "") })), "key", "✦")
    case "down": return row(t("panel.bond.ev.down", { defaultValue: "回到「{name}」" }).replace("{name}", name), "down", "↓")
    case "back_pure": return row(t("panel.bond.ev.backPure", { defaultValue: "心动淡去，回到纯真" }), "down", "↓")
    case "unlock": return row(t("panel.bond.ev.unlock", { defaultValue: "离开三档，路线重新可变" }), "down", "↓")
    case "halfway": return row(t("panel.bond.ev.halfway", { defaultValue: "亲近 ↑ 离下一档过半" }), "", "↑")
    case "reset": return row(t("panel.bond.ev.reset", { defaultValue: "状态已重置" }), "", "·")
    case "route": return row(t("panel.bond.ev.route", { defaultValue: "路线改为：{route}" }).replace("{route}", routeName(t, String(event.route || ""))), "", "·")
    default: return row("", "", "")
  }
}

function reasonRow(t: TFunc, reason: BondReason): Row {
  const text = String(reason.text || "")
  if (reason.low_confidence) {
    return { title: t("panel.bond.lowConfidence", { defaultValue: "把握不足，未计分" }), note: text, kind: "", icon: "·" }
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
  const title = t("panel.bond.reason", { defaultValue: "亲近 {arrow} · {romance}" })
    .replace("{arrow}", arrow).replace("{romance}", romance[String(reason.romance || "neutral")] || romance.neutral)
  return { title, note: text, kind: delta < 0 ? "down" : "", icon: delta < 0 ? "↓" : delta > 0 ? "↑" : "·" }
}

function dotDate(ts?: string): string {
  const d = new Date(String(ts || ""))
  if (isNaN(d.getTime())) return String(ts || "").slice(5, 10).replace("-", ".")
  const pad = (n: number) => (n < 10 ? "0" + n : String(n))
  return `${pad(d.getMonth() + 1)}.${pad(d.getDate())}`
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
