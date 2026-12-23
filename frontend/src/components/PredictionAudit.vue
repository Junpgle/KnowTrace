<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChartNoAxesCombined } from '@lucide/vue'
import ValidationEvidence from './ValidationEvidence.vue'
import { candidates, explanation, modelNames, relativeChange, type ForecastReport } from '../forecast'

const props = defineProps<{ score: ForecastReport }>()
const live = ref(false)
const current = computed(() => props.score.selection.current)
const stats = computed(() => live.value ? props.score.selection.logged : props.score.selection.replay)
const names = { auto:'自动选模 v7', v6:'收益保护 v6', v5:'融合选模 v5', v4:'练习校准 v4', v3:'校准选模 v3', guard:'保护式选模', old:'直接选模', ...modelNames }
const matched = computed(() => stats.value.changed_brier)
const onAdjusted = ['v2', 'guard', 'v3', 'v4', 'v5', 'v6', 'auto'] as const
const matchedTitle = { ...names, v2:'固定 v2' }
const lowestMatched = computed(() =>
  Math.min(...onAdjusted.map(m => matched.value?.[m] ?? Infinity)),
)
const vsPrevious = computed(() => {
  const {auto, v6} = matched.value ?? {}
  return auto == null || v6 == null ? null : auto - v6
})
const keys = Object.keys(names) as (keyof typeof names)[]
const columns = { brier:'Brier ↓', logloss:'Log Loss ↓', auc:'AUC ↑', ece:'ECE ↓' }
const best = computed(() => Math.min(...keys.map(k => stats.value.models[k].brier ?? Infinity)))
const used = computed(() => candidates.filter(k => stats.value.counts[k]))
const short = { v2:'v2', pooled:'共享', history:'历史', fixed:'固定' }
function show(n?: number | null) { return n == null ? '—' : n.toFixed(6) }
function signed(n: number) {
  if (Math.abs(n) < 1e-12) return '0.000000'
  if (Math.abs(n) < 0.0000005) return n > 0 ? '增加不足 0.000001' : '减少不足 0.000001'
  return (n > 0 ? '+' : '') + n.toFixed(6)
}
const safety = computed(() => current.value.safety)
</script>

<template>
  <section class="forecasts panel" tabindex="-1" aria-label="下一题预测实验">
    <h3>下一题预测实验</h3>
    <div class="decision">
      <div class="head">
        <ChartNoAxesCombined :size="19" aria-hidden="true"/>
        <strong v-if="current.model==='v2'">下一题用{{names.v2}}</strong>
        <strong v-else>下一题可结合{{current.raw_share === 1 ? '' : '校准后的'}}{{names[current.model]}}</strong>
        <span>本课程 · {{score.n}} 次有效诊断</span>
      </div>
      <p>{{explanation(current, score.n)}}每次有效作答后重新比较。</p>
      <div v-if="safety && safety.n" class="balance">
        <span>本版已归档 {{safety.n}} 次</span>
        <span v-if="safety.excess !== null">Brier 相对 v2 <b>{{signed(safety.excess)}}</b></span>
        <span>允许上限 +{{safety.limit.toFixed(3)}}</span>
      </div>
      <details v-if="score.n" class="basis">
        <summary>查看选模依据</summary>
        <p>先按本课程的历史 Brier 加上保护项排名。标出的是这一轮得分最低的候选。前 {{current.warmup}} 次统一用 v2，之后再检查领先是否稳定。</p>
        <div class="formula"><span>候选模型</span><span>历史 Brier</span><span>保护项</span><span>选模分数</span></div>
        <div v-for="m in candidates" :key="m" class="formula" :class="{chosen:score.n >= current.warmup && m===current.proposal}">
          <span>{{names[m]}}</span><span>{{show(current.criteria[m].brier)}}</span>
          <span>+{{show(current.criteria[m].cost/score.n)}}</span>
          <span>{{show(current.criteria[m].adjusted)}}</span>
        </div>
        <p v-if="current.proposal && current.proposal!=='v2'">
          {{names[current.proposal]}} 已连续领先 {{current.streak}} 次，至少需要 {{current.confirmations}} 次。
          相比 v2，累计少损失 {{show(current.advantage)}}，波动门槛为 {{show(current.noise_floor)}}。
          最近 {{current.recent_n}} 次的平方误差总和改善值为 {{show(current.recent_gain)}}，需大于零。
        </p>
        <p v-if="current.bias != null && current.min_bias != null">
          最近 {{current.bias_n}} 次的正确率减去 v2 的平均预测为 {{current.bias>0?'+':''}}{{(current.bias*100).toFixed(1)}} 个百分点。
          偏差至少 {{Math.round(current.min_bias*100)}} 个百分点，且候选能朝纠偏方向调整时，才考虑调整。
        </p>
        <p v-if="current.raw_share === 1 && current.model !== 'v2'">历史正确率按（答对数 + 1）除以（答题数 + 2）平滑。当前记录偏向同一种结果，本次跳过二次校准。</p>
        <p v-else-if="current.raw_share != null && current.model !== 'v2'">
          这次若触发调整，原候选在校准结果中占 {{(100 * current.raw_share).toFixed(0)}}%，其余由公开数据训练的校准模型提供。校准时会参考本课程的历史偏差，以及连续练习、换知识点和答错后再练的表现。校准可能改变原候选相对 v2 的调整方向。同一知识点此前练习不足 3 次时，候选的初始权重为 55%，否则为 70%。有至少 3 次调整记录后，系统可在误差上限内提高权重。
        </p>
        <p v-if="safety">系统分别估算答对、答错时的误差，按较差情况限制权重。相对固定 v2，全部归档的平均 Brier 增量至多 {{safety.limit}}，从首次调整起至多 {{safety.post_limit}}。<template v-if="safety.changed_limit != null">只算实际调整题也有独立上限 {{safety.changed_limit}}。</template>归档与回放分别计算。单题仍可能超出这些均值。</p>
        <p v-if="current.raw_share != null && current.raw_share < 1 && current.model !== 'v2'">v5 在校准支持较弱时会缩小调整幅度。若 v5 此前优于 v2，而两种估计对调整方向意见不一，还会进一步收紧额度。</p>
        <p v-if="safety?.retention != null">系统在同一段记录里比较 v5、v6 和 v7。前 10 次调整沿用 v6 的概率。若 v6 在本课程累计优于固定 v2，v7 至少保留其累计优势的 90%。若 v6 落后，v7 的累计误差不高于 v6。这项约束不保证每次预测都更准。</p>
        <p v-if="safety?.protecting">本课程调整还不足 {{safety.early_changes}} 次。若一次答题可能抵消此前优势，系统会检查缩小本次调整能否保住优势。</p>
        <p>共享 BKT 在知识点间共享 24 组参数权重。校准融合 v2 还结合了公开数据和个人历史。保护项随记录增多而减小，只用于排名。</p>
      </details>
    </div>
    <div class="switch" role="group" aria-label="比较范围">
      <button type="button" :aria-pressed="!live" @click="live=false">历史回放 · {{score.n}}</button>
      <button type="button" :aria-pressed="live" @click="live=true">实际归档 · {{score.selection.logged.n}}</button>
    </div>
    <p>{{live ? '仅统计本版已归档的作答。v5、v6 和 v7 使用答题前保存的概率，其他策略按当时的历史回放。' : '按时间逐题回放，每次只用此前的记录选模。首次遇到知识点 ' + score.cold + ' 次，重复观测 ' + (score.n-score.cold) + ' 次。'}}</p>
    <template v-if="stats.n">
      <section v-if="matched && stats.changed && stats.changed_delta != null" class="matched" aria-label="仅调整题同题对比">
        <div class="match-head">
          <strong>只看实际调整的 {{stats.changed}} 题</strong>
          <span>同题 Brier · 越低越好</span>
        </div>
        <div class="values">
          <div v-for="m in onAdjusted" :key="m" :class="{lowest:matched[m]===lowestMatched}">
            <span>{{matchedTitle[m]}}<small v-if="matched[m]===lowestMatched">最低</small></span><b>{{show(matched[m])}}</b>
          </div>
        </div>
        <p>本版比固定 v2 <b :class="{caution:stats.changed_delta>0}">{{signed(stats.changed_delta)}}</b><template v-if="vsPrevious != null">，比 v6 <b :class="{caution:vsPrevious>0}">{{signed(vsPrevious)}}</b></template>。负值表示误差更小。</p>
        <p>其中 {{stats.changed_worse}} 题的误差高于固定 v2。<template v-if="safety?.changed_limit != null">本版相对固定 v2 的平均差上限为 +{{safety.changed_limit.toFixed(3)}}。</template></p>
        <p v-if="stats.changed_reversed">有 {{stats.changed_reversed}} 题在校准后改变了原候选相对 v2 的调整方向。</p>
        <p v-if="stats.changed < 10" class="caution">目前调整题较少，结果容易随下一次作答变化。</p>
      </section>
      <p v-else class="no-match">这 {{stats.n}} 题都沿用了固定 v2 的概率，暂无实际调整可比较。</p>
      <h4>全部 {{stats.n}} 次有效诊断</h4>
      <p>答对 {{stats.correct}} 次，答错 {{stats.n-stats.correct}} 次。{{relativeChange(stats)}}</p>
      <div class="scroll" tabindex="0" aria-label="预测指标表，可横向滚动">
        <table>
          <thead><tr><th>模型或策略</th><th v-for="title in columns" :key="title">{{title}}</th></tr></thead>
          <tbody><tr v-for="key in keys" :key="key">
            <th scope="row">{{names[key]}}</th>
            <td v-for="(title, m) in columns" :key="title" :data-label="title" :class="{best:m==='brier' && stats.models[key].brier===best}">{{show(stats.models[key][m])}}</td>
          </tr></tbody>
        </table>
      </div>
      <p class="usage">{{stats.limited}} 次受误差额度限制。预测方式切换 {{stats.switches}} 次。</p>
      <div v-if="safety && stats.post_delta != null" class="after">
        <strong>自首次调整起 · {{stats.post_n}} 题（含回到 v2 的题）</strong>
        <span>平均 Brier 相对 v2 {{signed(stats.post_delta)}}，上限 +{{safety.post_limit.toFixed(3)}}</span>
        <p v-if="stats.post_old_delta != null">同一时段相对直接选模 {{signed(stats.post_old_delta)}}。<template v-if="stats.post_n > 5 && stats.recent_five_delta != null">最近 5 题相对 v2 <b :class="{caution:stats.recent_five_delta > 0}">{{signed(stats.recent_five_delta)}}</b>。</template>负值表示误差更小。</p>
      </div>
      <p class="usage"><span v-for="k in used" :key="k">{{k==='v2'?'仅用 v2':'候选为'+names[k]}} {{stats.counts[k]}} 次</span></p>
      <div class="timeline" aria-label="由早到晚的选模记录">
        <small>最近 {{stats.recent.length}} 次候选</small>
        <span v-for="(m, i) in stats.recent" :key="i" :class="m" :title="names[m]">{{short[m]}}</span>
      </div>
      <p v-if="Math.min(stats.correct,stats.n-stats.correct)<5" class="caution">
        答对或答错少于 5 次，排名容易波动。只出现一种结果时无法计算 AUC。
      </p>
      <details class="help">
        <summary>怎样看这些指标</summary>
        <p>Brier 是概率预测的均方误差，Log Loss 对过度自信的错误惩罚更大，ECE 衡量 10 个概率区间的校准偏差。三者越低越好。AUC 衡量区分答对和答错的能力，越高越好。</p>
        <p>直接选模使用第一轮选中的模型。保护式选模检查历史优势后混合原候选和 v2。v3 加入历史校准，并单独限制实际调整题的平均误差。v4 还参考本课程的练习模式。v5 结合多种概率估计，在校准结果对调整方向支持较弱时收紧误差额度。v6 在同一批题上参考 v5 的累计表现，决定每次调整的幅度。v7 同时核对两种可能结果，再决定是否放大或缩小 v6 的调整幅度。每个范围内，所有方法比较的作答完全相同。</p>
        <p>负的 Brier 差值表示优于 v2。预测的是答对概率，不能用来判断掌握程度或学习进步。</p>
      </details>
    </template>
    <p v-else>完成已审核的单知识点单选或判断题后再查看。同题 24 小时内重复作答不增加诊断记录。</p>
    <details v-if="live && score.logged.n>stats.n" class="help">
      <summary>含旧版归档的四个候选模型 · {{score.logged.n}} 次</summary>
      <p>其中 {{score.logged.n-stats.n}} 次未记录本版策略的选择，无法与上表直接比较。</p>
      <p v-for="k in candidates" :key="k">{{names[k]}} · Brier {{show(score.logged.models[k].brier)}} · Log Loss {{show(score.logged.models[k].logloss)}} · AUC {{show(score.logged.models[k].auc)}} · ECE {{show(score.logged.models[k].ece)}}</p>
    </details>
    <ValidationEvidence />
  </section>
</template>

<style scoped>
.forecasts {padding:clamp(16px,3vw,30px);scroll-margin-top:90px;overflow-wrap:anywhere;min-width:0;font-size:14px}
h3 {margin:0 0 12px}
.decision {border:1px solid #cce9e4;background:#f1faf8;border-radius:14px;padding:16px 18px;margin-bottom:15px}
.head {display:flex;align-items:center;gap:8px;color:#08675f;flex-wrap:wrap;font-size:16px}
.head span {font-size:12px;color:#496973;margin-left:auto}
.balance,.usage {display:flex;align-items:center;gap:4px 14px;flex-wrap:wrap}
.balance {padding:9px 0;border-top:1px solid #d8e9e7;color:#315b65;font-size:12px;line-height:1.6;font-variant-numeric:tabular-nums}
.balance b {color:#075a53}
h4 {margin:16px 0 5px;font-size:14px;color:#18394a}
.matched {container-type:inline-size;margin:14px 0 18px;border:1px solid #c8dadd;background:#fbfdfd;border-radius:14px;padding:14px 16px;break-inside:avoid}
.match-head {display:flex;align-items:baseline;justify-content:space-between;flex-wrap:wrap;gap:5px 14px;font-size:14px;color:#203e50}
.match-head span,.values span {font-size:12px;color:#4c6671}
.values {display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:8px;margin:12px 0}
@container (max-width:930px) { .values {grid-template-columns:repeat(4,minmax(0,1fr))} }
@container (max-width:520px) { .values {grid-template-columns:repeat(2,minmax(0,1fr))} }
@container (max-width:255px) { .values {grid-template-columns:1fr} }
.values div {background:#eef3f6;border-radius:9px;padding:10px 12px}
.values .lowest {background:#ddf4ed}
.values small {display:inline-block;font-size:11px;margin-left:6px;font-weight:600}
.values b {display:block;margin-top:4px;color:#223f52;font-size:18px;font-variant-numeric:tabular-nums}
.values .lowest b,.values .lowest span {color:#056052}
.matched p {margin:5px 0 0;font-variant-numeric:tabular-nums}
.no-match {padding:10px 12px;background:#f1f5f7;border-radius:8px}
.after {margin:10px 0;padding:12px 14px;background:#f4f7fa;color:#385c70;font-size:13px;border-radius:10px;line-height:1.8;font-variant-numeric:tabular-nums}
.after strong {margin-right:12px}
.after span {display:inline-block}
.after p {margin:4px 0 0}
summary {cursor:pointer;color:#096e68;font-size:13px;line-height:1.65}
.formula {display:grid;grid-template-columns:1.4fr repeat(3,1fr);gap:6px;align-items:center;padding:8px 4px;font-size:13px;text-align:right;border-bottom:1px solid #d8e9e7;font-variant-numeric:tabular-nums}
.formula span:first-child {text-align:left}
.chosen {color:#056057;font-weight:700;background:#dff3ed}
.switch,.timeline {display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.timeline {font-size:12px;gap:4px;color:#536b78;margin-bottom:10px}
.timeline small {font-size:12px;margin-right:5px}
.timeline span {background:#f8ead5;color:#79491e;text-align:center;min-width:34px;line-height:24px;border-radius:5px}
.timeline .v2 {color:#2f5784;background:#eaf1fa}
.timeline .pooled {color:#046451;background:#def5ee}
.timeline .history {color:#75459a;background:#f1e9fa}
button {padding:8px 11px;border:1px solid #d2e7e5;color:#315b65;border-radius:9px;background:white;font-size:13px}
button[aria-pressed=true] {background:#096e68;color:white;border-color:#096e68}
p {font-size:13px;color:#536b78;line-height:1.75;margin:9px 0}
.scroll {max-width:100%;overflow:auto}
table {width:100%;white-space:nowrap;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
th,td {padding:10px 9px;text-align:right;border-bottom:1px solid #e5ecee}
th:first-child {text-align:left;position:sticky;left:0;background:white}
thead th {color:#43616c;background:#f3f8fa}
.best {color:#00695e;font-weight:750;background:#e7f8f3}
.caution {color:#865218}
@media screen and (max-width:620px) {
  .decision {padding:12px}
  .head span {width:100%}
  .formula {grid-template-columns:1.05fr 1fr 1.14fr 1fr;font-size:10px;gap:2px;padding:6px 0}
  table,tbody {display:block}
  thead {position:absolute;width:1px;height:1px;clip-path:inset(50%);overflow:hidden}
  tr {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:8px 0;border-bottom:1px solid #e1ecec}
  th:first-child {position:static;grid-column:1/-1;padding:2px 0 5px;border:none}
  td {padding:5px 1px;text-align:center;font-size:11px;border:none;border-radius:6px}
  td::before {display:block;content:attr(data-label);font-size:10px;color:#506975;font-weight:500}
}
@media print {
  .switch,.help,.basis {display:none}
  .forecasts {break-inside:auto;break-before:page;margin:0;border:0;padding:0}
  .decision,.matched,.after,.timeline,.scroll,.scroll tr {break-inside:avoid}
  h3,h4 {break-after:avoid}
  .values {grid-template-columns:repeat(4,minmax(0,1fr))}
  .values b {font-size:15px}
  .after {padding:8px 10px}
  th:first-child {position:static}
  .scroll {overflow:visible}
  .head {font-size:14px}
  p,.usage {font-size:12px;line-height:1.55;margin:5px 0}
  .decision,.matched {padding:10px 13px;margin:8px 0}
  .balance {padding-top:4px}
  .values {margin:6px 0;gap:5px}
  .values div {padding:6px}
  .values b {font-size:14px;margin-top:2px}
  .after {margin:5px 0;font-size:12px;line-height:1.5}
  .timeline {margin:4px 0}
  .timeline span {line-height:18px}
  table {font-size:12px}
  th,td {padding:4px}
  .decision,.timeline,.best {print-color-adjust:exact;-webkit-print-color-adjust:exact}
}
</style>
