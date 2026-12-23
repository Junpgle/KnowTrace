<script setup lang="ts">
import { computed, ref } from 'vue'
import evidence from '../validation.json'

const names = { independent: '两组合计', xes: 'XES3G5M 数学', ednet: 'EdNet 英语' } as const
const group = ref<keyof typeof names>('independent')
const data = computed(() => evidence.groups[group.value])
const number = (n: number) => n.toLocaleString('zh-CN')
const score = (n: number) => n.toFixed(8)
const delta = computed(() => data.value.models.v7.macro_brier - data.value.models.v6.macro_brier)
</script>

<template>
  <details class="validation">
    <summary>公开数据验证 · 和我的答题记录分开统计</summary>
    <div class="cohorts" role="group" aria-label="选择验证数据集">
      <button v-for="(name, key) in names" :key="key" type="button" :aria-pressed="group===key"
              @click="group=key">{{name}}</button>
    </div>
    <div aria-live="polite">
      <p>模型冻结后，按答题顺序回放 {{number(data.learners)}} 位学习者的 {{number(data.answers)}} 次作答。
        下表只比较 v7 实际改变固定 v2 概率的 {{number(data.n)}} 题，涉及 {{number(data.active)}} 人。</p>
      <div class="comparison">
        <div v-for="(model,key) in data.models" :key="key">
          <strong>{{key==='v2' ? '固定 v2' : key==='v6' ? '收益保护 v6' : '自动选模 v7'}}</strong>
          <dl>
            <dt>学生与课程等权 Brier</dt><dd>{{score(model.macro_brier)}}</dd>
            <dt>逐题 Brier</dt><dd>{{score(model.brier)}}</dd>
            <dt>比固定 v2 更好 / 更差</dt>
            <dd>{{key==='v2' ? '基准' : number(model.people_better)+' / '+number(model.people_worse)+' 人'}}</dd>
          </dl>
        </div>
      </div>
      <p>等权计算先对每位学生在每门课中的误差取平均，再对这些均值取平均。Brier 越低越好。以固定 v2 为基准，原先用 v6 受益的人中有 {{number(data.lost)}} 人失去优势，另有 {{number(data.added)}} 人开始受益。</p>
      <p>直接与 v6 相比，{{number(data.improved)}} 人误差降低，{{number(data.declined)}} 人误差上升。等权差值为 {{score(delta)}}，按学生配对重抽样 {{number(evidence.repetitions)}} 次的 95% 区间为 [{{score(data.interval[0]!)}}, {{score(data.interval[1]!)}}]。{{data.interval[1]! >= 0 ? '区间包含零，尚不能确认本组较 v6 有稳定提升。' : ''}}</p>
      <p class="limit">公开数据上的平均变化不能保证个人受益，也不能证明学习成绩提高。数学数据只保留可还原的单知识点题，英语数据使用 KT1 的一个分片。</p>
    </div>
  </details>
</template>

<style scoped>
.validation {border-top:1px solid #dae5e9;padding-top:14px;margin:18px 0 0;container-type:inline-size}
summary {color:#096e68;cursor:pointer;font-size:14px;font-weight:650;line-height:1.6}
.cohorts,.comparison {display:flex;flex-wrap:wrap;gap:8px;margin:14px 0}
.cohorts button {border:1px solid #d6e2e7;border-radius:9px;padding:7px 11px;background:white;color:#3a566a;cursor:pointer;font-size:13px}
button[aria-pressed=true] {color:#fff;background:#086b62;border-color:#086b62}
.comparison>div {flex:1 1 165px;padding:13px 16px;background:#f3f7f9;border-radius:10px;font-size:14px;color:#223f52}
dl {margin:0;font-variant-numeric:tabular-nums}
dt {color:#4e6573;font-size:12px;margin-top:10px}
dd {margin:2px 0 0}
p {font-size:13px;color:#435f70;line-height:1.75;margin:10px 0;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.limit {color:#79501f}
@container (max-width:550px) {
  .comparison>div {flex-basis:100%}
  dl {display:grid;grid-template-columns:1fr auto;gap:6px;margin-top:10px;align-items:center}
  dt,dd {margin:0}
  dd {text-align:right;font-size:13px}
}
@media print {.validation {display:none}}
</style>
