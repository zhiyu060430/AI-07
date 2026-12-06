<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {ArrowRight,Box,RefreshCw,Sparkles} from 'lucide-vue-next'
import {api,statusNames as sn,time} from '../api'
const props=defineProps<{project:string;config:any;scenes:any[];submit:(payload:any)=>Promise<any>;simulate:(payload:any)=>Promise<any>}>()
const emit=defineEmits<{navigate:[page:string,run?:string]}>()
const sceneId=ref(new URLSearchParams(location.search).get('scene')||'room'),sourceId=ref(''),jobs=ref<any[]>([]),error=ref('')
const scene=computed(()=>props.scenes.find(s=>s.id===sceneId.value))
const videos=computed(()=>jobs.value.filter(j=>j.kind==='video'&&j.status==='succeeded'&&j.payload.scene_id===sceneId.value&&j.payload.scene_revision===scene.value?.config.editor_scene?.revision))
const source=computed(()=>videos.value.find(j=>j.id===sourceId.value))
const batches=computed(()=>jobs.value.filter(j=>['generate','editor','synthesis'].includes(j.kind)&&(j.payload.scene_id===sceneId.value||j.payload.scene_ids?.includes(sceneId.value))))
const editorLink=computed(()=>`/scene-editor/index.html?project=${encodeURIComponent(props.project)}&scene=${encodeURIComponent(sceneId.value)}`)
watch(videos,rows=>{if(!rows.some(j=>j.id===sourceId.value))sourceId.value=rows[0]?.id||''})
async function refresh(){try{jobs.value=await api(`/projects/${props.project}/jobs`)}catch(e){error.value=(e as Error).message}}

let timer:ReturnType<typeof setInterval>|undefined
onMounted(()=>{refresh();timer=setInterval(refresh,5000)});onUnmounted(()=>clearInterval(timer))
</script>

<template>
 <div class="dataset-workflow">
  <section class="scene-overview">
   <div>
    <h2>选择场景</h2>
    <label>当前场景
     <select v-model="sceneId">
      <option v-for="s in scenes" :key="s.id" :value="s.id">{{s.name}}{{s.config.editor_scene?' · v'+s.config.editor_scene.revision:''}}</option>
     </select>
    </label>
   </div>
   <a class="primary" :href="editorLink"><Box :size="16"/>打开 3D 编辑器 <ArrowRight :size="15"/></a>
  </section>

  <div class="workflow-columns">
   <section class="form-panel">
    <div class="section-heading"><h2>多条件数据合成</h2><Sparkles :size="17"/></div>
    <p v-if="!videos.length" class="context-note">在 3D 编辑器完成仿真后，可在此组合天气与机位批量生成数据。</p>
    <label>来源仿真
     <select v-model="sourceId" :disabled="!videos.length">
      <option v-if="!videos.length" value="">暂无已完成仿真</option>
      <option v-for="j in videos" :key="j.id" :value="j.id">{{time(j.created)}} · {{j.id.slice(0,8)}}</option>
     </select>
    </label>
    <a v-if="source" class="primary" :href="editorLink+'&tab=synthesis&job='+sourceId">配置合成批次 <ArrowRight :size="15"/></a>
    <a v-else class="secondary" :href="editorLink">前往 3D 编辑器</a>
   </section>

   <section class="batch-list">
    <div class="section-heading"><h2>数据批次</h2><button class="icon-button" aria-label="刷新" @click="refresh"><RefreshCw :size="15"/></button></div>
    <p v-if="!batches.length" class="context-note">当前场景暂无生成批次。</p>
    <article v-for="job in batches" :key="job.id" class="batch-row">
     <div><strong>{{job.payload.name}}</strong><span class="badge" :class="job.status">{{sn[job.status]||job.status}}</span></div>
     <p v-if="job.result.error" class="message error">{{job.result.error}}</p>
     <div class="button-row">
      <button v-if="job.result.run_id" class="secondary small" @click="emit('navigate','samples',job.result.run_id)">查看样本 <ArrowRight :size="14"/></button>
      <button v-if="job.result.run_id" class="text-button" @click="emit('navigate','versions',job.result.run_id)">发布版本</button>
      <button class="text-button" @click="emit('navigate','jobs')">日志</button>
     </div>
    </article>
   </section>
  </div>
 </div>
</template>

<style scoped>
.scene-overview{display:flex;gap:24px;align-items:flex-end;justify-content:space-between;border-bottom:1px solid var(--line);padding-bottom:22px;margin-bottom:26px}
.scene-overview>div{flex:1;max-width:460px}
.scene-overview h2,.form-panel h2{margin:0 0 14px}
.scene-overview label,.form-panel>label{display:block;font-size:13.5px}
.scene-overview select,.form-panel select{display:block;width:100%;margin:8px 0 0}
.scene-overview .primary{white-space:nowrap}
.workflow-columns{display:grid;grid-template-columns:minmax(280px,.8fr) minmax(0,1.2fr);gap:28px}
.form-panel>.primary,.form-panel>.secondary{margin-top:18px;width:100%;justify-content:center}
.batch-row{padding:16px 0;border-bottom:1px solid var(--line);font-size:14px}
.batch-row>div:first-child{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px}
.batch-list{min-width:0}
@media(max-width:900px){.workflow-columns{grid-template-columns:1fr}.scene-overview{align-items:stretch;flex-direction:column}}
</style>
