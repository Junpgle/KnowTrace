<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, ChevronDown, Plus, UsersRound, X } from '@lucide/vue'
import { api, type Profile, activeProfileId, selectProfile } from '../api'

const props = defineProps<{ profiles: Profile[]; busy: boolean }>()
const dialog = ref<HTMLDialogElement>()
const choices = ref<Profile[]>([])
const working = ref(false)
const message = ref('')
const name = ref('')
const active = computed(() => props.profiles.find(p => p.id === activeProfileId))
async function open() {
  if (props.busy || working.value) return
  message.value = ''
  choices.value = props.profiles
  dialog.value?.showModal()
  working.value = true
  try { choices.value = await api.profiles() }
  catch (err) { message.value = err instanceof Error ? err.message : '读取档案失败' }
  finally { working.value = false }
}
function use(profile: Profile) {
  if (profile.id === activeProfileId) return
  try { selectProfile(profile.id) }
  catch { message.value = '浏览器阻止了会话存储，暂时无法切换档案。' }
}
async function add() {
  if (!name.value.trim() || working.value || props.busy) return
  message.value = ''
  working.value = true
  try {
    const profile = await api.createProfile(name.value.trim())
    choices.value.push(profile)
    name.value = ''
    use(profile)
  } catch (err) { message.value = err instanceof Error ? err.message : '新建档案失败' }
  finally { working.value = false }
}
defineExpose({open})
</script>

<template>
  <button type="button" class="profile-toggle" :disabled="busy" aria-haspopup="dialog"
          :aria-label="'切换学习档案，当前为' + (active?.name ?? '未知档案')" @click="open">
    <UsersRound :size="16" /><span>{{active?.name ?? '学习档案'}}</span><ChevronDown :size="14" />
  </button>
  <Teleport to="body">
    <dialog class="profile-picker" ref="dialog" aria-labelledby="learner-title"
            @click.self="dialog?.close()">
      <section>
        <header>
          <div><p class="eyebrow">LEARNER PROFILES</p><h2 id="learner-title">学习档案</h2></div>
          <button class="icon-button" aria-label="关闭学习档案" type="button" @click="dialog?.close()"><X :size="20"/></button>
        </header>
        <p>课程和题库共用，练习记录、答对概率和学习报告按档案分开。本机使用者都能切换档案，请使用昵称。</p>
        <ul>
          <li v-for="p in choices" :key="p.id">
            <button type="button" :disabled="busy || working || p.id === activeProfileId"
                    :class="{chosen:p.id === activeProfileId}" @click="use(p)">
              <i>{{Array.from(p.name)[0]}}</i><strong>{{p.name}}</strong>
              <span v-if="p.id === activeProfileId"><Check :size="15"/> 使用中</span><span v-else>切换</span>
            </button>
          </li>
        </ul>
        <form @submit.prevent="add">
          <label for="profile-name">新建学习档案</label>
          <div class="create">
            <input id="profile-name" v-model="name" maxlength="24" placeholder="输入昵称" required autocomplete="off" />
            <button type="submit" class="button button-primary button-small" :disabled="busy || working || !name.trim()">
              <Plus :size="15" />创建并切换
            </button>
          </div>
          <p v-if="message" class="warning" role="alert">{{message}}</p>
          <p class="hint">切换会重新载入当前标签页，已提交的作答会保留。请先保存正在编辑的内容。</p>
        </form>
      </section>
    </dialog>
  </Teleport>
</template>

<style scoped>
.profile-toggle { display:flex; align-items:center; gap:6px; background:#eff8f7; border:1px solid #cae6e1; border-radius:28px; font-size:13px; font-weight:650; color:#196f67; padding:9px 12px }
.profile-toggle:hover { background:#def4ef }
.profile-toggle span { overflow:hidden; white-space:nowrap; text-overflow:ellipsis; max-width:8em }
.profile-picker { color:#182f3c; border:0; padding:0; border-radius:20px; width:min(440px,calc(100vw - 28px)); max-height:90dvh; box-shadow:0 28px 90px #06203d45 }
.profile-picker::backdrop { background:#0b263675; backdrop-filter:blur(3px) }
section { padding:26px }
header,.create,li button,li span { display:flex; align-items:center; gap:9px }
header { justify-content:space-between }
header h2 { font-size:22px; margin:0 }
p:not(.eyebrow) { font-size:13px; line-height:1.7; margin:12px 0 0; color:#526976 }
ul { margin:18px 0; padding:0; list-style:none; max-height:35vh; overflow:auto }
li + li { margin-top:6px }
li button { width:100%; border:1px solid #dce8ec; border-radius:12px; padding:12px; color:#264455; background:white; font-size:14px; text-align:left }
li button.chosen, li button:hover:not(:disabled) { color:#15665e; border-color:#8ccbc0; background:#eef9f6 }
li button.chosen { cursor:default }
li i { display:grid; place-items:center; background:#d6eee9; height:32px; width:32px; flex:none; font-style:normal; font-weight:bold; border-radius:50%; color:#196960 }
li strong { flex:1; overflow-wrap:anywhere }
li span { font-size:12px; flex:none; gap:3px }
form { padding-top:18px; border-top:1px solid #e1e8ee }
label { font-size:14px; font-weight:bold }
.create { margin-top:10px; align-items:stretch; flex-wrap:wrap }
input { flex:1 1 130px; min-width:0; padding:10px; font:inherit; font-size:14px; border-radius:9px; color:#263f4c; border:1px solid #c5d8df }
input:focus-visible { outline:2px solid #11988a }
p.warning:not(.eyebrow) { color:#b63e33 }
p.hint:not(.eyebrow) { font-size:12px }
@media(max-width:670px) {
  .profile-toggle { padding:8px; gap:3px }
  .profile-toggle span { max-width:4em }
  .profile-toggle svg:last-child { display:none }
  section { padding:18px }
}
@media(max-width:374px) { .profile-toggle span { max-width:2em } }
</style>
