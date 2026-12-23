<script setup lang="ts">
import StudySource from "./StudySource.vue"
import { forecastLabel } from '../forecast'
import { computed, ref } from 'vue'
import { api, type Insights, type PracticeStep, type ReviewTopic } from '../api'
const props = defineProps<{ data: Insights; active: boolean; busy: boolean }>()
defineEmits<{ practice: [step: PracticeStep]; bank: []; resume: []; review: [topic?: ReviewTopic] }>()
const selected = ref('')
const generating = ref(false)
const message = ref('')
const generated = ref<string[]>([])
const gap = computed(() => props.data.coverage.gaps.find(x => x.id === selected.value) ?? props.data.coverage.gaps[0])
const behavior = computed(() => props.data.behavior)
const score = computed(() => props.data.scores)
const percent = (x: number, n: number) => n ? Math.round(x * 100 / n) + '%' : '—'
function duration(ms: number | null) {
  if (ms === null) return '—'
  const seconds = Math.round(ms / 1000)
  return seconds < 60 ? seconds + ' 秒' : Math.floor(seconds / 60) + ' 分 ' + seconds % 60 + ' 秒'
}
async function fillGap() {
  const target = gap.value
  if (!target || generating.value || generated.value.includes(target.id)) return
  generating.value = true
  message.value = ''
  try {
    const result = await api.generateQuestions(target.id, {provider:'ollama',
      question_types:['single_choice','true_false'], count: Math.min(4, 5 - target.available)})
    message.value = target.name + ' 新增 ' + result.created + ' 道候选题。请核对来源、去重并审核，再更新报告。'
    if (result.created) generated.value.push(target.id)
  } catch (e) { message.value = e instanceof Error ? e.message : '本地出题失败' }
  finally { generating.value = false }
}
function printReport() { window.print() }
</script>

<template>
  <section class="panel insights">
    <div class="row">
      <div><p class="eyebrow">NEXT PRACTICE</p><h2>建议复习顺序</h2></div>
      <button class="button button-outline button-small controls" @click="printReport">打印 / 保存 PDF</button>
    </div>
    <p class="note">优先处理最近仍答错的题目，先回顾已审核的必要前置知识，再练目标知识点。每次最多列出 6 步。</p>
    <p v-if="active" class="note controls">有未完成的测评。<button class="text-link" @click="$emit('resume')">继续上次测评</button> 后再开始专项练习。</p>
    <p v-if="!data.path.length">审核课程知识点后，这里会生成复习建议。</p>
    <ol>
      <li v-for="(step, i) in data.path" :key="step.id">
        <span class="ordinal">{{ i + 1 }}</span>
        <div class="step">
          <strong>{{step.name}}</strong>
          <p>{{step.reason}} · {{step.available}} 道诊断题</p>
          <p v-if="step.prediction !== null && step.prediction_model">下一道诊断题预计答对 {{(step.prediction * 100).toFixed(2)}}% · {{forecastLabel(step.prediction_model, step.prediction_weight, score.selection.current.policy, score.selection.current.raw_share)}}</p>
          <StudySource v-if="step.source" :document-id="step.source.document_id" :type="step.source.media_type"
            :name="step.source.filename" :page="step.source.page" :excerpt="step.source.excerpt" />
        </div>
        <button v-if="step.available" class="button button-outline button-small controls"
          :disabled="busy || active" @click="$emit('practice',step)">练 {{Math.min(step.available,5)}} 题</button>
        <small v-else>先读材料</small>
      </li>
    </ol>
    <div class="cols">
      <div>
        <h3>练习节奏</h3>
        <strong>{{behavior.days}} 天 · {{behavior.timed ? duration(behavior.ms) : '暂无用时'}}</strong>
        <p>共 {{behavior.timed}} 道有计时，单题中位数 {{duration(behavior.median_ms)}}</p>
        <div v-if="behavior.trend.length" class="trend">
          <div v-for="d in behavior.trend" :key="d.date" :title="d.date + ' · ' + d.correct + '/' + d.n">
            <small>{{percent(d.correct,d.n)}}</small>
            <div class="rail"><span :style="{height: percent(d.correct,d.n)}"></span></div>
            <small>{{d.date.slice(5)}}</small><small>{{d.correct}}/{{d.n}}</small>
          </div>
        </div>
        <p>最近 14 个练习日的正确率（UTC），下方为答对数 / 作答数。</p>
      </div>
      <div>
        <h3>不同难度的表现</h3>
        <div v-for="l in behavior.levels" :key="l.difficulty" class="level">
          <div class="row"><strong>{{['基础','进阶','挑战'][l.difficulty-1]}} · {{l.correct}}/{{l.n}}</strong>
            <span>{{duration(l.ms)}} · {{percent(l.correct,l.n)}}</span></div>
          <div class="bar"><span :style="{width:l.n ? percent(l.correct,l.n) : '0%'}"></span></div>
        </div>
        <p>仅统计正式客观题。新作答按当前页面可见时间计时，刷新后重新计时；旧记录可能含后台停留时间。</p>
      </div>
    </div>
    <h3>思维任务表现</h3>
    <div class="skills">
      <div v-for="s in behavior.skills" :key="s.skill ?? 'other'">
        <span>{{s.skill ? ({recall:'概念识记',application:'知识应用',reasoning:'分析推理'})[s.skill] : '未标注'}}</span>
        <strong>{{percent(s.correct,s.n)}}</strong>
        <small>{{s.correct}} / {{s.n}} 次正确 · {{s.unique}} 道题</small>
      </div>
    </div>
    <p>按题库中人工标注的解题任务分组。样本量和重复练习会影响正确率，不能据此判断一般思维能力。</p>
    <h3>错题变化</h3>
    <p>按原题去重，最近仍答错 <b>{{behavior.unresolved}}</b> 道，曾错后改对 <b>{{behavior.recovered}}</b> 道。历史上有 <b>{{behavior.repeat_errors}}</b> 道题答错至少两次。</p>
    <section v-if="data.review.available" class="revisit">
      <div class="row">
        <strong>可复练 {{data.review.available}} 道错题</strong>
        <button class="button button-primary button-small controls" :disabled="busy || active"
                @click="$emit('review')">复练 {{Math.min(data.review.available,5)}} 道错题</button>
      </div>
      <p>仅列出仍可使用的正式客观题。优先复练多次答错的题，同一题在 24 小时内重复作答不重复更新 BKT。</p>
      <p v-if="active" class="controls">请先完成当前测评。</p>
      <div class="targets">
        <button v-for="topic in data.review.topics" :key="topic.id"
                :disabled="busy || active" type="button" @click="$emit('review',topic)">
          {{topic.name}} · {{topic.count}} 题<small v-if="topic.repeated">（{{topic.repeated}} 道反复错）</small>
        </button>
      </div>
    </section>
    <details class="audit controls">
      <summary>诊断题库 · {{data.coverage.covered}} 个知识点有题，{{data.coverage.ready}} 个达到 {{data.coverage.minimum}} 道不同题</summary>
      <p>共 {{data.coverage.eligible}} 道合格诊断题。优先列出最多 12 个需要补题的知识点。候选题审核通过后才能参与测评。</p>
      <template v-if="gap">
        <select v-model="selected" :disabled="generating" aria-label="补题知识点">
          <option value="" disabled>选择知识点（默认第一项）</option>
          <option v-for="g in data.coverage.gaps" :key="g.id" :value="g.id">{{g.name}} · 已有 {{g.available}} 题</option>
        </select>
        <p>使用 Ollama 为「{{gap.name}}」生成最多 {{Math.min(4,5-gap.available)}} 道单选或判断题，需已配置本地模型和课件来源。</p>
        <button class="button button-primary button-small" :disabled="generating || generated.includes(gap.id)" @click="fillGap">
          {{generating ? '生成中…' : '本地生成候选题'}}</button>
        <p aria-live="polite">{{message}}</p>
      </template>
      <button class="text-link" @click="$emit('bank')">前往题库审核 →</button>
    </details>
  </section>
</template>

<style scoped>
.insights {padding:clamp(16px,3vw,30px);min-width:0;font-size:14px;overflow-wrap:anywhere}
.row,li {display:flex;align-items:center;gap:12px;justify-content:space-between;flex-wrap:wrap}
h2,h3,.eyebrow {margin-bottom:6px}
p:not(.eyebrow),small {font-size:13px;color:#536b78;line-height:1.7;margin:6px 0}
ol {padding:0;margin:14px 0 22px}
li {padding:14px 0;border-top:1px solid #e4edef}
.ordinal {background:#dcf5f0;color:#086a65;border-radius:50%;width:30px;text-align:center;line-height:30px;font-weight:700}
.step {flex:1;min-width:min(170px,80%)}
summary {cursor:pointer;color:#096e68;font-size:13px;line-height:1.6}
.cols {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:16px;margin-bottom:24px}
.cols>div {background:#f6f9fa;border-radius:16px;padding:20px;min-width:0}
.skills {display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:10px;margin-top:12px}
.skills>div {background:#f1f8f8;padding:14px;border-radius:12px}
.skills strong {display:block;font-size:20px;margin:8px 0}
.level {margin:16px 0;font-size:13px}
.bar,.rail {background:#dae8ec;border-radius:8px;overflow:hidden}
.bar {margin-top:7px;height:7px}
.bar span,.rail span {display:block;background:#13897f;height:100%;border-radius:8px}
.trend {display:flex;gap:12px;overflow:auto}
.trend>div {text-align:center;flex-shrink:0}
.trend small {display:block;font-size:11px;line-height:1.2}
.rail {height:62px;width:15px;margin:auto;display:flex;flex-direction:column-reverse}
.audit {border-top:1px solid #e4edef;margin-top:16px;padding-top:16px}
.audit summary {font-weight:650;font-size:14px}
select {max-width:100%;padding:8px;border:1px solid #ccdce0;border-radius:8px}
.revisit {background:#f0f8f7; border:1px solid #d9eeeb; padding:16px; border-radius:14px; margin:15px 0}
.targets {display:flex; gap:8px; flex-wrap:wrap; max-height:200px; overflow:auto; padding:4px}
.targets button {max-width:100%; overflow-wrap:anywhere; border-radius:9px; padding:8px 12px; background:white; color:#126a63; border:1px solid #c1ddd7; font-size:13px}
.targets button:hover:not(:disabled) {background:#dcefea}
.targets button:disabled {color:#607c7a}
@media print {
  :global(.section-heading button),.controls,:global(.sidebar),:global(.topbar),:global(.report-bottom-action) {display:none!important}
  :global(.app-shell),:global(.view-stack) {display:block!important}
  .insights {padding:10px 0;border:none;box-shadow:none}
  .insights h2,.insights h3 {break-after:avoid}
  li,.cols>div,.revisit,.skills {break-inside:avoid}
  li {padding:7px 0}
  .cols {grid-template-columns:1fr 1fr;gap:10px;margin-bottom:14px}
  .cols>div {padding:13px}
  .skills {grid-template-columns:repeat(4,minmax(0,1fr))}
  .skills>div {padding:10px}
  .step {min-width:0}
  .targets button {padding:4px 6px}
  .revisit {padding:12px}
  .eyebrow {display:none}
  .trend {flex-wrap:wrap}
  .targets {max-height:none;overflow:visible}
  :global(.report-feature),:global(.report-feature *) {color:#173849!important}
  :global(.page-content) {padding:0}
  .rail,.bar {print-color-adjust:exact;-webkit-print-color-adjust:exact}
}
</style>
