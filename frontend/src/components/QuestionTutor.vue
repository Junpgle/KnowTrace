<script setup lang="ts">
import { ref } from 'vue'
import StudySource from './StudySource.vue'
import { api } from '../api'

const props = defineProps<{ itemId: string }>()
const question = ref('请结合我的作答讲解这道题的关键步骤。')
const provider = ref<'ollama' | 'mimo' | 'guide'>('guide')
const result = ref<Awaited<ReturnType<typeof api.tutor>>>()
const busy = ref(false)
const error = ref('')
function preset(text: string) {
  question.value = text
  if (provider.value === 'guide') void ask()
}
async function ask() {
  if (busy.value || !question.value.trim()) return
  busy.value = true
  error.value = ''
  result.value = undefined
  try { result.value = await api.tutor(props.itemId, question.value, provider.value) }
  catch (e) { error.value = e instanceof Error ? e.message : '答疑失败' }
  finally { busy.value = false }
}
</script>

<template>
  <details class="tutor">
    <summary>本题答疑与自检</summary>
    <div class="shortcuts">
      <button v-for="text in ['为什么是这个答案？','下一步怎么练？','给我自检提示','课件出处在哪里？']"
              type="button" :disabled="busy" :key="text" @click="preset(text)">{{text}}</button>
    </div>
    <textarea v-model="question" aria-label="本题提问" maxlength="500" :disabled="busy" rows="2" />
    <select v-model="provider" aria-label="答疑模型" :disabled="busy" @change="result=undefined; error=''">
      <option value="guide">离线讲解 · 题库与记录</option>
      <option value="ollama">Ollama 本地模型</option>
      <option value="mimo">MiMo 云端模型</option>
    </select>
    <button class="button button-primary button-small" :disabled="busy || !question.trim()" @click="ask">
      {{busy ? '正在讲解…' : '发送提问'}}
    </button>
    <p v-if="provider==='guide'" class="qb-hint">按题库解析和作答记录提供固定主题的讲解，不调用模型。自由问答可切换到已配置的模型。</p>
    <p v-else class="qb-hint">仅发送本题、作答、参考答案、解析、知识点、课件摘录及提问。{{provider === 'mimo' ? '将发送至云端，可能产生费用。' : ''}}回答仅供参考，不改变成绩。</p>
    <p v-if="error" role="alert">{{error}}</p>
    <div v-if="result" aria-live="polite">
      <p>{{result.answer}}</p>
      <StudySource v-if="result.source" :document-id="result.source.document_id" :type="result.source.media_type"
        :name="result.source.original_filename" :page="result.source.page_start" :excerpt="result.source.excerpt" />
      <small v-else>本题没有可用的课件摘录。</small>
    </div>
  </details>
</template>

<style scoped>
.tutor {margin:16px 0;font-size:14px;line-height:1.7;overflow-wrap:anywhere}
summary {cursor:pointer;color:#0a716b;font-weight:650}
.shortcuts {display:flex; flex-wrap:wrap; gap:6px; margin-top:12px}
.shortcuts button {font-size:12px; padding:6px 10px; border-radius:14px; color:#0a6b60; border:1px solid #b9dfd9; background:#f8fcfb}
.shortcuts button:hover {background:#e5f6f3}
.tutor div[aria-live] {background:#f0f8f8; padding:10px 16px; border-radius:12px; margin:12px 0}
textarea,select {max-width:100%;padding:10px;border-radius:10px;border:1px solid #c7dadd;font:inherit;background:white}
textarea {display:block;width:100%;margin:12px 0;resize:vertical}
select {margin:0 10px 8px 0}
p {white-space:pre-wrap;margin:8px 0}
</style>
