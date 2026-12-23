<script setup lang="ts">
import { computed, ref } from 'vue'
import { BookOpen, ExternalLink, X } from '@lucide/vue'
import { documentPagePreviewUrl } from '../api'

const props = defineProps<{ documentId:string; type:string; name:string; page:number; excerpt:string }>()
const pdf = computed(() => props.type === 'application/pdf')
const preview = computed(() => documentPagePreviewUrl(props.documentId, props.page))
const dialog = ref<HTMLDialogElement>()
const opened = ref(false)
const failed = ref(false)
function show() {
  failed.value = false
  opened.value = true
  dialog.value?.showModal()
}
</script>

<template>
  <div class="study-source">
    <button type="button" class="trigger" :aria-label="'查看课件 '+name+' 第 '+page+' 页'" @click="show">
      <BookOpen :size="15" aria-hidden="true" /><span>{{name}} · 第 {{page}} 页</span>
    </button>
    <Teleport to="body">
      <dialog ref="dialog" :aria-label="name+' 第 '+page+' 页'" @close="opened=false" @click.self="dialog?.close()">
        <div class="sheet" v-if="opened">
          <header>
            <strong>{{name}}　·　第 {{page}} 页</strong>
            <button type="button" aria-label="关闭学习资料" autofocus @click="dialog?.close()"><X :size="19" /></button>
          </header>
          <div class="body">
            <img v-if="pdf && !failed" :src="preview" :alt="name+' 第 '+page+' 页'" @error="failed=true" />
            <p v-if="failed" role="status">暂时无法载入 PDF 原页，下方保留了课程摘录。</p>
            <a v-else-if="pdf" :href="preview" target="_blank" rel="noopener noreferrer">在新标签页放大查看 <ExternalLink :size="14" /></a>
            <h4>关联摘录</h4>
            <blockquote>{{excerpt}}</blockquote>
          </div>
        </div>
      </dialog>
    </Teleport>
  </div>
</template>

<style scoped>
.study-source {margin-top:6px}
button,a {font:inherit;cursor:pointer;display:inline-flex;align-items:center;gap:6px;color:#07695f}
.trigger {max-width:100%;font-size:13px;line-height:1.6;overflow-wrap:anywhere;text-align:left;background:transparent;border:0;padding:3px 0}
.trigger:hover {text-decoration:underline}
.trigger svg {flex-shrink:0}
dialog {padding:0;border:0;border-radius:18px;max-width:min(94vw,800px);width:100%;max-height:90vh;overflow:hidden;color:#213c4b}
dialog::backdrop {background:#0b223ab0}
.sheet {display:flex;flex-direction:column;max-height:90vh;overflow-wrap:anywhere}
header {display:flex;gap:12px;justify-content:space-between;align-items:center;border-bottom:1px solid #e4edef;padding:16px 20px}
header button {padding:8px;border:0;border-radius:50%;background:#ecf4f5}
.body {overflow:auto;overscroll-behavior:contain;padding:16px clamp(12px,3vw,24px) 24px;font-size:14px;line-height:1.7}
img {width:100%;display:block;border:1px solid #e0ebee}
a {font-size:13px;margin-top:6px}
blockquote {margin:0;border-left:3px solid #28877f;padding:8px 12px;white-space:pre-wrap;color:#445e70;background:#f2f7f8}
h4 {font-size:14px;margin:12px 0 6px}
@media print {.trigger {color:#324d64;font-size:11px} dialog {display:none}}
</style>
