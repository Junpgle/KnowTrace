<script setup lang="ts">
import { computed } from 'vue'
import { Printer } from '@lucide/vue'
import type { LearningReport, Insights } from '../api'

const props = defineProps<{
  learner: string; course: string; report: LearningReport; data: Insights
  audience: 'teacher' | 'family'
}>()
const teaching = computed(() => props.audience === 'teacher')
const behavior = computed(() => props.data.behavior)
const topic = computed(() => props.data.review.topics[0])
const evidence = computed(() => props.report.evidence_summary)
const skills = computed(() => behavior.value.skills.filter(s => s.n > 0))
const names = { recall:'概念识记', application:'知识应用', reasoning:'分析推理' }
const ratio = (n:number, total:number) => total ? Math.round(100*n/total) + '%' : '—'
const print = () => window.print()
</script>

<template>
  <article class="brief panel">
    <header>
      <div>
        <p class="brand">知迹　/　{{teaching ? '教师简报' : '家庭学习简报'}}</p>
        <h2>{{course}}</h2>
        <p class="who">{{learner}}　{{behavior.trend.length ? '最近一次练习 ' + behavior.trend[behavior.trend.length-1]?.date + '（UTC）' : '尚无正式客观题记录'}}</p>
      </div>
      <button class="button button-outline button-small" @click="print"><Printer :size="16"/>打印 / 保存 PDF</button>
    </header>
    <dl class="numbers">
      <div><dt>正式答对 / 作答</dt><dd>{{report.correct}} / {{report.answered}}</dd></div>
      <div><dt>练习天数</dt><dd>{{behavior.days}} 天</dd></div>
      <div><dt>最近仍答错</dt><dd>{{behavior.unresolved}} 题</dd></div>
      <div><dt>曾错后改对</dt><dd>{{behavior.recovered}} 题</dd></div>
    </dl>
    <template v-if="report.answered">
      <section>
        <h3>{{teaching ? '拟复核的知识点' : '下一次练习'}}</h3>
        <p v-if="topic">建议先回顾「{{topic.name}}」。目前有 {{topic.count}} 道错题可重做，{{topic.repeated ? '其中 ' + topic.repeated + ' 道曾多次答错。' : '可以先请学习者说一说解题时忽略了哪个条件。'}}</p>
        <p v-else-if="behavior.unresolved">历史记录中还有错题，当前没有符合复练条件的版本。建议先检查题库的审核状态。</p>
        <p v-else>最近作答中没有尚未改对的题。可以换一组题，在其他日期检验能否独立解答。</p>
        <p v-if="teaching">有 {{data.scores.n}} 次作答符合单知识点诊断条件。{{evidence?.observed_points ?? 0}} 个知识点已有观察，其中 {{evidence?.repeated_evidence_points ?? 0}} 个满足跨日重复观察要求。</p>
        <p v-else-if="behavior.timed">记录了 {{behavior.timed}} 次前台作答时长，单题中位数约 {{ Math.round((behavior.median_ms ?? 0) / 1000) }} 秒。用时受题目与操作环境影响，不宜据此评价专注程度。</p>
      </section>
      <section v-if="teaching && skills.length">
        <h3>按题目任务查看表现</h3>
        <table>
          <thead><tr><th>任务</th><th>不同题数</th><th>答对 / 作答</th><th>正确率</th></tr></thead>
          <tbody><tr v-for="s in skills" :key="s.skill ?? 'other'">
            <th>{{s.skill ? names[s.skill] : '未标注'}}</th><td>{{s.unique}}</td>
            <td>{{s.correct}} / {{s.n}}</td><td>{{ratio(s.correct,s.n)}}</td>
          </tr></tbody>
        </table>
        <p class="fine">任务标签只描述本组题的要求。不同题数过少、重复作答和题目难度都会影响正确率。</p>
      </section>
      <section v-else-if="!teaching">
        <h3>一起回顾最近的学习</h3>
        <div class="days">
          <div v-for="d in behavior.trend.slice(-5)" :key="d.date">
            <strong>{{d.date.slice(5)}}</strong><span>答对 {{d.correct}} / {{d.n}}</span>
          </div>
        </div>
        <p>请学习者挑一道{{behavior.recovered ? '已经改对' : '印象较深'}}的题，不看解析讲一次理由。{{behavior.repeat_errors ? '有 ' + behavior.repeat_errors + ' 道题曾经反复答错，可先复习相关概念，再换一道同类题。' : '隔一天换一道相似的题，再独立完成一次。'}}</p>
      </section>
    </template>
    <section v-else>
      <h3>从一次短测开始</h3>
      <p>目前还无法判断学习表现。{{data.coverage.eligible ? '可以先做 ' + Math.min(5,data.coverage.eligible) + ' 道已审核诊断题，再看需要补充哪些概念。' : '请补充并审核单知识点诊断题，再安排练习。'}}</p>
    </section>
    <section v-if="data.path.length">
      <h3>建议复习顺序</h3>
      <ol>
        <li v-for="(step,i) in data.path.slice(0,3)" :key="step.id">
          <span>{{i+1}}</span><strong>{{step.name}}</strong>
          <p>{{step.reason}}。{{step.available ? '可选 ' + Math.min(step.available,5) + ' 题练习。' : '建议先阅读资料。'}}</p>
        </li>
      </ol>
    </section>
    <footer>本页仅汇总该学习档案在本课程中的记录。正确率只计正式客观题，错题按原题去重。题目做对一次还需要在新的练习中验证。</footer>
  </article>
</template>

<style scoped>
.brief {padding:clamp(18px,3vw,36px); font-size:14px; color:#243d4f; overflow-wrap:anywhere}
header {display:flex; gap:12px; flex-wrap:wrap; align-items:center; justify-content:space-between}
header>div {flex:1 1 245px}
p {line-height:1.75; margin:6px 0}
p.brand {color:#0c786d;font-weight:750;letter-spacing:1.5px}
h2 {margin:0;color:#153447;font-size:24px}
h3 {font-size:16px;margin:0 0 8px;color:#113646}
section {margin:24px 0;break-inside:avoid}
.numbers,.days {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,125px),1fr));gap:10px}
.numbers {margin:22px 0}
.numbers div,.days div {background:#edf7f6;border-radius:12px;padding:15px}
dt {font-size:12px;color:#396562}
dd {color:#086358;font-weight:750;margin:8px 0 0;font-size:21px}
.days span {display:block;margin-top:5px;font-size:13px}
table {width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td {text-align:right;padding:9px 4px;border-bottom:1px solid #e2e9ed}
th:first-child {text-align:left}
ol {list-style:none;padding:0;margin:0}
li {display:flex;align-items:baseline;gap:10px;line-height:1.7;padding:7px 0;flex-wrap:wrap;border-bottom:1px solid #e2eaec}
li strong {flex:1 1 140px}
li p {flex:3 1 215px;margin:0}
li span {color:#0d746c; font-weight:bold}
.fine,.who,footer {font-size:12px;line-height:1.7;color:#546e7e}
@media(max-width:500px) {
  .numbers,.days {grid-template-columns:repeat(2,minmax(0,1fr))}
  .numbers div {padding:10px}
  dd {font-size:18px}
  li {gap:3px 8px}
  table {font-size:12px}
  th,td {padding:8px 2px}
}
@media print {
  @page {size:A4; margin:15mm}
  :global(.sidebar), :global(.topbar), :global(.page-footer), :global(.view-stack .section-heading), :global(.report-view), button {display:none!important}
  :global(.app-shell), :global(.view-stack), :global(.workspace) {display:block!important;min-height:0!important;animation:none!important}
  :global(.page-content) {padding:0;width:100%}
  .brief {padding:0;box-shadow:none;border:none;print-color-adjust:exact;-webkit-print-color-adjust:exact}
  .numbers {grid-template-columns:repeat(4,minmax(0,1fr))}
  .days {grid-template-columns:repeat(5,minmax(0,1fr))}
  .days div {padding:10px}
  section {margin:17px 0}
}
</style>
