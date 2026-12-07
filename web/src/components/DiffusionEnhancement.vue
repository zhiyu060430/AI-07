<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {Sparkles,ArrowRight} from 'lucide-vue-next'
import {api,statusNames,time} from '../api'
import {
 eligibleBaseSynthesisJobs,
 enhancementModeLabel,
 relatedEnhancementJobs,
 resolveInitialBaseJob,
 type SynthesisJob,
} from './diffusionEnhancement'

const props=defineProps<{
 project:string
 runId:string
 jobs:SynthesisJob[]
 busy:boolean
 canBuild:boolean
 openRequested?:boolean
 submit:(jobId:string,data:any)=>Promise<any>
}>()
const emit=defineEmits<{openRun:[runId:string];openJob:[job:SynthesisJob]}>()

const caps=ref<{inpainting?:boolean;controlnet_depth?:boolean}|null>(null)
const capsError=ref('')
const chosenJobId=ref('')
const mode=ref<'background'|'flame'|''>('background')
const variants=ref(1)
const controlnet=ref(false)
const submitError=ref('')
const submitting=ref(false)
const isOpen=ref(Boolean(props.openRequested))

const eligibleJobs=computed(()=>eligibleBaseSynthesisJobs(props.jobs))
const activeBaseJob=computed(()=>
 eligibleJobs.value.find(job=>job.id===chosenJobId.value)
 ??resolveInitialBaseJob(eligibleJobs.value,props.runId)
)
const historyJobs=computed(()=>activeBaseJob.value?relatedEnhancementJobs(props.jobs,activeBaseJob.value.id):[])
const latestJob=computed(()=>historyJobs.value[0]??null)

async function loadCapabilities(){
 capsError.value=''
 try{
  caps.value=await api(`/projects/${encodeURIComponent(props.project)}/synthesis/capabilities`)
 }catch(e){
  capsError.value=(e as Error).message
 }
}

onMounted(loadCapabilities)
watch(()=>props.project,loadCapabilities)
watch(()=>props.openRequested,value=>{if(value)isOpen.value=true})

watch([eligibleJobs,()=>props.runId],([jobs,run])=>{
 const byRun=run&&run!=='all'?jobs.find(job=>job.result?.run_id===run):undefined
 if(byRun){
  chosenJobId.value=byRun.id
  return
 }
 if(!jobs.some(job=>job.id===chosenJobId.value)){
  chosenJobId.value=jobs[0]?.id??''
 }
},{immediate:true})

async function runEnhancement(){
 if(!activeBaseJob.value||!mode.value||!caps.value?.inpainting||!props.canBuild||submitting.value)return
 submitting.value=true
 submitError.value=''
 try{
  await props.submit(activeBaseJob.value.id,{
   mode:mode.value,
   variants:variants.value,
   controlnet:controlnet.value&&Boolean(caps.value.controlnet_depth),
   idempotency_key:crypto.randomUUID(),
  })
 }catch(e){
  submitError.value=(e as Error).message
 }finally{
  submitting.value=false
 }
}

function baseJobLabel(job:SynthesisJob){
 const count=job.result?.samples??job.payload?.plan?.counts?.raw
 const countText=count!=null?`${count} 张基础图`:'基础渲染'
 return `${job.payload?.name||'基础合成'} · ${countText} · ${time(job.created||0)}`
}
</script>

<template>
 <details class="integration-details sd-enhancer" :open="isOpen" @toggle="isOpen=($event.target as HTMLDetailsElement).open">
  <summary><Sparkles :size="15" class="sd-ico"/>扩散增强 · SD1.5 外观派生</summary>
  <p class="context-note">基于已完成的基础渲染批次进行 Stable Diffusion 后处理，生成背景或火焰外观变体，产出新批次后直接在本页对比原图审核。</p>
  <div v-if="caps" class="sd-status-row">
   <span class="badge" :class="caps.inpainting?'approved':'pending'">SD1.5 Inpainting：{{caps.inpainting?'就绪':'未就绪'}}</span>
   <span class="badge" :class="caps.controlnet_depth?'approved':'neutral'">ControlNet 深度约束：{{caps.controlnet_depth?'就绪':'未安装'}}</span>
  </div>
  <p v-if="capsError" role="alert" class="message error">{{capsError}}</p>
  <p v-if="!eligibleJobs.length" class="context-note">暂无可增强的基础合成批次。请先在「仿真与合成」或 3D 编辑器中完成一次正式的基础渲染。</p>
  <form v-else class="form-grid sd-form" @submit.prevent="runEnhancement">
   <label>基础合成批次
    <select v-model="chosenJobId" :disabled="busy||submitting">
     <option v-for="job in eligibleJobs" :key="job.id" :value="job.id">{{baseJobLabel(job)}}</option>
    </select>
   </label>
   <label>增强方式
    <select v-model="mode" required :disabled="busy||submitting">
     <option value="background">背景增强 · 保留火焰原像素</option>
     <option value="flame">火焰重绘 · 独立实验</option>
    </select>
   </label>
   <label>每张基础图派生数
    <input v-model.number="variants" type="number" min="1" max="3" required :disabled="busy||submitting">
   </label>
   <label class="sd-check">
    <input v-model="controlnet" type="checkbox" :disabled="!caps?.controlnet_depth||busy||submitting">
    <span>启用 ControlNet 深度约束</span>
   </label>
   <button class="primary" :disabled="busy||submitting||!canBuild||!mode||!caps?.inpainting">
    {{submitting?'正在提交…':'开始 SD 扩散增强'}}
   </button>
  </form>
  <p v-if="mode==='flame'&&eligibleJobs.length" class="context-note">提示：火焰重绘会产生新的候选火焰框，生成后请逐图复核可见火焰边界与火点数量。</p>
  <p v-if="caps&&!caps.inpainting" class="context-note">当前部署缺少可用的 SD1.5 模型权重或未开启 GPU（需准备 <code>models/sd15/model_index.json</code> 并启用 GPU）。</p>
  <p v-if="!canBuild" class="context-note">仅管理员或研究员可发起扩散增强任务。</p>
  <p v-if="submitError" role="alert" class="message error">{{submitError}}</p>

  <section v-if="historyJobs.length" class="sd-history" aria-label="该基础批次的扩散增强记录">
   <h4>关联增强记录（{{historyJobs.length}}）</h4>
   <ul class="sd-history-list">
    <li v-for="job in historyJobs.slice(0,5)" :key="job.id">
     <div>
      <strong>{{enhancementModeLabel(job)}}</strong>
      <span> · {{job.payload?.plan?.options?.variants??1}} 变体{{job.payload?.plan?.options?.controlnet?' · ControlNet':''}} · {{time(job.created||0)}}</span>
     </div>
     <div class="sd-history-actions">
      <span class="badge" :class="job.status==='succeeded'?'approved':job.status==='failed'?'rejected':'pending'">{{statusNames[job.status]||job.status}}</span>
      <button v-if="job.status==='succeeded'&&job.result?.run_id" type="button" class="text-button" @click="emit('openRun',job.result.run_id)">审核增强样本 <ArrowRight :size="14"/></button>
      <button v-else type="button" class="text-button" @click="emit('openJob',job)">查看任务 <ArrowRight :size="14"/></button>
     </div>
    </li>
   </ul>
   <p v-if="latestJob?.result?.error" class="message error">{{latestJob.result.error}}</p>
  </section>
 </details>
</template>

<style scoped>
.sd-enhancer{margin-bottom:14px}
.sd-enhancer summary{display:flex;align-items:center;gap:6px}
.sd-ico{color:var(--orange)}
.sd-status-row{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 12px}
.sd-form{margin-top:10px;align-items:end}
.sd-check{display:flex;align-items:center;gap:8px;flex-direction:row!important;padding-bottom:8px;cursor:pointer}
.sd-check input{width:auto;margin:0}
.sd-history{margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
.sd-history h4{margin:0 0 8px;font-size:13px;font-weight:600;color:var(--ink)}
.sd-history-list{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.sd-history-list li{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;font-size:13px;color:var(--muted)}
.sd-history-list strong{color:var(--ink)}
.sd-history-actions{display:flex;align-items:center;gap:10px}
</style>
