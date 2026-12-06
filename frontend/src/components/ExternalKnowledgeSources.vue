<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ArrowDownToLine, ExternalLink, RefreshCw, ShieldCheck, BookOpen, AlertCircle } from '@lucide/vue'
import { api, type Course, type HfutSourceCourse, type HfutSourceImportPreview } from '../api'

const props = defineProps<{ courseId: string; courseName: string }>()
const emit = defineEmits<{ updated: [] }>()
const sourceCourses = ref<HfutSourceCourse[]>([])
const localCourses = ref<Course[]>([])
const sourceCourseId = ref('')
const targetCourseId = ref(props.courseId)
const preview = ref<HfutSourceImportPreview | null>(null)
const loading = ref(false)
const checking = ref(false)
const importing = ref(false)
const error = ref('')
const message = ref('')

const selectedSource = computed(() => sourceCourses.value.find(x => x.id === sourceCourseId.value) ?? null)
const selectedTarget = computed(() => localCourses.value.find(x => x.id === targetCourseId.value) ?? null)
const canImport = computed(() => Boolean(preview.value &&
  (preview.value.new_points + preview.value.changed_points + preview.value.missing_points > 0) && !importing.value))
const courseGroups = computed(() => {
  const groups = new Map<string, HfutSourceCourse[]>()
  for (const course of sourceCourses.value) {
    const items = groups.get(course.semester) ?? []
    items.push(course)
    groups.set(course.semester, items)
  }
  return [...groups.entries()].map(([semester, courses]) => ({ semester, courses }))
})

async function loadCatalog() {
  loading.value = true
  error.value = ''
  try {
    const [upstream, local] = await Promise.all([api.hfutSourceCourses(), api.courses()])
    sourceCourses.value = upstream
    localCourses.value = local
    targetCourseId.value = props.courseId
    const matched = upstream.find(x => x.name === props.courseName)
    sourceCourseId.value = matched?.id ?? upstream[0]?.id ?? ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : '课程目录加载失败'
  } finally {
    loading.value = false
  }
}

async function checkPreview() {
  if (!sourceCourseId.value || !targetCourseId.value || checking.value) return
  checking.value = true
  error.value = ''
  preview.value = null
  try {
    preview.value = await api.previewHfutSourceImport(targetCourseId.value, sourceCourseId.value)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '读取上游课程失败'
  } finally {
    checking.value = false
  }
}

async function importCourse() {
  if (!canImport.value || !sourceCourseId.value || !targetCourseId.value) return
  importing.value = true
  error.value = ''
  message.value = ''
  try {
    const result = await api.importHfutSourceCourse(targetCourseId.value, sourceCourseId.value)
    message.value = '已完成：新增 ' + result.created_points + ' 个知识点，复用 '
      + result.reused_points + ' 个已有知识点，更新 ' + result.refreshed_sources
      + ' 条来源证据，新增 ' + result.created_chapters + ' 个章节。'
    if (targetCourseId.value === props.courseId) emit('updated')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '导入课程失败'
  } finally {
    importing.value = false
  }
  if (!error.value) await checkPreview()
}

watch([sourceCourseId, targetCourseId], () => {
  preview.value = null
  message.value = ''
})
watch(() => props.courseId, next => {
  targetCourseId.value = next
})
onMounted(loadCatalog)
</script>

<template>
  <div class="hfut-source">
    <header class="hfut-source-heading">
      <div>
        <p class="eyebrow">EXTERNAL KNOWLEDGE SOURCE</p>
        <h2>按课程导入知识点</h2>
        <p>从 HFUT-CS-Online 获取结构化章节目录与正文，导入后进入 KnowTrace 原有知识审核和图谱流程。</p>
      </div>
      <a class="hfut-source-site" href="https://saltgardenia.github.io/HFUT-CS-Online/" target="_blank" rel="noopener noreferrer">
        打开上游网站 <ExternalLink :size="14" />
      </a>
    </header>

    <section class="hfut-source-panel">
      <div class="hfut-source-fields">
        <label>
          <span>导入到 KnowTrace 课程</span>
          <select v-model="targetCourseId" :disabled="loading || importing">
            <option v-for="course in localCourses" :key="course.id" :value="course.id">{{ course.title }}</option>
          </select>
        </label>
        <label>
          <span>选择上游课程</span>
          <select v-model="sourceCourseId" :disabled="loading || importing">
            <optgroup v-for="group in courseGroups" :key="group.semester" :label="group.semester">
              <option v-for="course in group.courses" :key="course.id" :value="course.id">
                {{ course.name }} · {{ course.chapter_count }} 章
              </option>
            </optgroup>
          </select>
        </label>
      </div>
      <div class="hfut-source-actions">
        <p v-if="selectedSource" class="hfut-source-meta">
          上游课程：{{ selectedSource.semester }} · {{ selectedSource.name }}
          <span>许可：{{ selectedSource.license }}</span>
        </p>
        <button type="button" class="button button-primary" :disabled="loading || checking || !sourceCourseId || !targetCourseId"
          @click="checkPreview">
          <RefreshCw :size="15" :class="{ 'hfut-spin': checking }" />
          {{ checking ? '正在检查课程内容…' : '检查课程内容' }}
        </button>
      </div>
    </section>

    <div v-if="loading" class="hfut-source-state">正在读取上游课程目录…</div>
    <div v-if="error" class="hfut-source-error" role="alert"><AlertCircle :size="17" /> {{ error }}</div>
    <div v-if="message" class="hfut-source-success" role="status"><ShieldCheck :size="17" /> {{ message }}</div>

    <section v-if="preview" class="hfut-source-preview">
      <div class="hfut-source-preview-heading">
        <div>
          <h3>{{ preview.source_course_name }} · 导入预览</h3>
          <p>目标课程：{{ selectedTarget?.title || courseName }} · {{ preview.already_imported ? '已建立来源关联，可检查更新' : '首次导入' }}</p>
        </div>
        <a v-if="preview.source_url" :href="preview.source_url" target="_blank" rel="noopener noreferrer">
          查看课程 <ExternalLink :size="13" />
        </a>
      </div>

      <div class="hfut-source-stats">
        <div><strong>{{ preview.chapter_count }}</strong><span>章节</span></div>
        <div><strong>{{ preview.total_points }}</strong><span>知识点</span></div>
        <div><strong>{{ preview.new_points }}</strong><span>待新增</span></div>
        <div><strong>{{ preview.duplicate_points }}</strong><span>可复用</span></div>
        <div><strong>{{ preview.changed_points }}</strong><span>来源有更新</span></div>
        <div><strong>{{ preview.missing_points }}</strong><span>上游已移除</span></div>
      </div>

      <div class="hfut-source-chapters">
        <div v-for="chapter in preview.chapters" :key="chapter.id" class="hfut-source-chapter">
          <div class="hfut-source-chapter-title">
            <strong>{{ chapter.title }}</strong>
            <span>{{ chapter.point_count }} 个知识点</span>
          </div>
          <div class="hfut-source-chapter-counts">
            <span>新增 {{ chapter.new_points }}</span>
            <span>复用 {{ chapter.duplicate_points }}</span>
            <span>更新 {{ chapter.changed_points }}</span>
            <span>无变化 {{ chapter.unchanged_points }}</span>
          </div>
        </div>
      </div>

      <p class="hfut-source-note">{{ preview.note }} 上游变更只追加来源证据，不覆盖本地编辑、审核结果或学习记录。</p>
      <footer class="hfut-source-footer">
        <span>来源：SaltGardenia/HFUT-CS-Online · Apache License 2.0</span>
        <button type="button" class="button button-primary" :disabled="!canImport" @click="importCourse">
          <ArrowDownToLine :size="16" />
          {{ importing ? '正在导入…' : preview.already_imported ? '同步新增内容与来源更新' : '导入整门课程' }}
        </button>
      </footer>
    </section>

    <div v-else-if="!loading && !error" class="hfut-source-empty">
      <BookOpen :size="23" />
      <strong>先选择一门上游课程</strong>
      <span>预览会列出章节、知识点、重复项和上游更新；确认后才会写入课程库。</span>
    </div>
  </div>
</template>

<style scoped>
.hfut-source{display:grid;gap:16px;min-width:0}
.hfut-source-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:16px}
.hfut-source-heading h2{margin:3px 0 7px;font-size:21px;color:#23434f}
.hfut-source-heading p:not(.eyebrow){margin:0;color:#6e8790;font-size:13px;line-height:1.65}
.hfut-source-site,.hfut-source-preview-heading>a{display:inline-flex;align-items:center;gap:6px;color:#168879;font-size:12px;font-weight:700;text-decoration:none;white-space:nowrap}
.hfut-source-site:hover,.hfut-source-preview-heading>a:hover{text-decoration:underline}
.hfut-source-panel,.hfut-source-preview{padding:17px;border:1px solid #dce8e9;border-radius:14px;background:#fff;display:grid;gap:14px}
.hfut-source-fields{display:grid;grid-template-columns:1fr 1.2fr;gap:13px}
.hfut-source-fields label{display:grid;gap:7px;min-width:0}
.hfut-source-fields label>span{font-size:12px;font-weight:700;color:#46636c}
.hfut-source-fields select{width:100%;min-width:0;height:42px;padding:0 11px;border:1px solid #d8e4e6;border-radius:9px;background:#fbfdfd;color:#284751;font:inherit;font-size:13px}
.hfut-source-actions{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.hfut-source-meta{margin:0;color:#6f8790;font-size:12px}
.hfut-source-meta span{margin-left:9px;color:#83989e}
.hfut-source-state,.hfut-source-empty{padding:24px;text-align:center;color:#7a9299;background:#f7faf9;border:1px dashed #d5e3e2;border-radius:12px}
.hfut-source-error,.hfut-source-success{display:flex;align-items:flex-start;gap:9px;padding:11px 13px;border-radius:9px;font-size:13px;line-height:1.5}
.hfut-source-error{color:#a44f3d;background:#fff3ee}
.hfut-source-success{color:#147e70;background:#eaf8f3}
.hfut-source-preview-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.hfut-source-preview-heading h3{margin:0 0 5px;font-size:16px;color:#294a54}
.hfut-source-preview-heading p{margin:0;color:#82969b;font-size:12px}
.hfut-source-stats{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:8px}
.hfut-source-stats>div{display:grid;gap:5px;padding:11px 8px;background:#f5faf8;border-radius:9px;text-align:center;min-width:0}
.hfut-source-stats strong{font-size:20px;color:#1e6f69;font-variant-numeric:tabular-nums}
.hfut-source-stats span{font-size:11px;color:#789095}
.hfut-source-chapters{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.hfut-source-chapter{padding:10px 12px;border:1px solid #e4ecec;border-radius:9px;min-width:0}
.hfut-source-chapter-title{display:flex;justify-content:space-between;gap:8px;align-items:flex-start}
.hfut-source-chapter-title strong{font-size:12px;color:#36545d;line-height:1.5}
.hfut-source-chapter-title span{font-size:11px;color:#84989d;white-space:nowrap}
.hfut-source-chapter-counts{display:flex;gap:9px;flex-wrap:wrap;margin-top:7px;color:#7c9297;font-size:10px}
.hfut-source-note{margin:0;color:#70878e;font-size:12px;line-height:1.65}
.hfut-source-footer{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding-top:12px;border-top:1px solid #edf1f1}
.hfut-source-footer>span{font-size:11px;color:#87999e}
.hfut-source-empty{display:grid;justify-items:center;gap:8px}
.hfut-source-empty strong{color:#4d6b73;font-size:14px}
.hfut-source-empty span{max-width:520px;font-size:12px;line-height:1.6}
.hfut-spin{animation:hfut-spin .9s linear infinite}
@keyframes hfut-spin{to{transform:rotate(360deg)}}
@media(max-width:760px){
 .hfut-source-heading{display:grid}
 .hfut-source-fields{grid-template-columns:1fr}
 .hfut-source-stats{grid-template-columns:repeat(3,minmax(0,1fr))}
 .hfut-source-chapters{grid-template-columns:1fr}
 .hfut-source-actions{align-items:stretch}
 .hfut-source-actions button{width:100%;justify-content:center}
}
@media(prefers-reduced-motion:reduce){.hfut-spin{animation:none}}
</style>
