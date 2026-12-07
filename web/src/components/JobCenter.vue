<script setup lang="ts">
import {computed,onUnmounted,ref,watch} from 'vue'
import {Check,ChevronDown,Clock,Copy,Loader2,Terminal,XCircle} from 'lucide-vue-next'
import {api,time,statusNames as sn} from '../api'
import {durationLabel,jobStages} from './jobStages'
import {hasVideo,selectJob} from './jobSelection'
import BatchCalibrationResult from './BatchCalibrationResult.vue'
import FrameSequencePlayer from './FrameSequencePlayer.vue'
import {evaluationReportForJob} from './experimentSummary'
import {isEligibleBaseSynthesisJob} from './diffusionEnhancement'
const props=defineProps<{jobs:any[],selected:any,busy:boolean,project:string,samples?:any[],experiments:any[],versions?:any[]}>()
const emit=defineEmits(['select','cancel','retry','samples','sample','enhance'])
const kindLabels:Record<string,string>={
 video:'FDS 仿真',
 editor:'Blender 渲染',
 synthesis:'数据合成',
 simulation:'FDS 求解',
 generate:'批量生成',
 fid:'分布评价',
 'detector-pair':'检测评价',
 'detector-inference':'批次检测',
 'batch-calibration':'批量对照',
}
const query=ref(''),status=ref('all'),page=ref(1),videos=ref<any[]>([]),videoError=ref(''),videoLoading=ref(false),videoIndex=ref(0)
const logOpen=ref(false),copiedLog=ref(false)
let videoRequest=0,copyTimer:number|undefined,liveTimer:number|undefined
const matching=computed(()=>props.jobs.filter(j=>(status.value==='all'||j.status===status.value)&&(!query.value||`${j.payload.name||''} ${kindLabels[j.kind]||j.kind}`.toLowerCase().includes(query.value.toLowerCase()))))
const pages=computed(()=>Math.max(1,Math.ceil(matching.value.length/8)))
const visible=computed(()=>matching.value.slice((page.value-1)*8,page.value*8))
const active=computed(()=>selectJob(matching.value,props.selected?.id))
watch(active,job=>{if(job&&!props.selected)emit('select',job)},{immediate:true})
const references=computed(()=>{
 const payload=active.value?.payload
 if(!payload)return []
 const inputs=[payload.real_reference,...(payload.plan?.sources??[]).map((source:any)=>source.real_reference)]
 const entries=new Map<string,{id:string;name:string}>()
 for(const reference of inputs)if(reference?.id)entries.set(reference.id,reference)
 return [...entries.values()]
})
function referenceUrl(id:string){return `/?${new URLSearchParams({project:props.project,reference:id})}#simulation`}
function jobUrl(id:string){return `/?${new URLSearchParams({project:props.project,job:id})}#jobs`}
const currentVideo=computed(()=>videos.value[videoIndex.value]??videos.value[0])
const isWorking=computed(()=>['queued','running'].includes(active.value?.status))
const hasLiveFrames=computed(()=>isWorking.value&&['video','editor'].includes(active.value?.kind))
const showFramePlayer=computed(()=>hasVideo(active.value)||hasLiveFrames.value)
const canRetry=computed(()=>['failed','interrupted','cancelled'].includes(active.value?.status))
const canEnhanceActive=computed(()=>isEligibleBaseSynthesisJob(active.value))
const isEvaluation=computed(()=>['fid','detector-pair'].includes(active.value?.kind))
const evaluationReport=computed(()=>evaluationReportForJob(active.value,props.experiments))
const evaluationUrl=computed(()=>{
 if(!evaluationReport.value)return ''
 const fragment=active.value.kind==='detector-pair'?'evaluation/detector':'evaluation'
 return `/?${new URLSearchParams({project:props.project,experiment:evaluationReport.value.id})}#${fragment}`
})
const detectionUrl=computed(()=>{
 const job=active.value
 if(job?.kind!=='detector-inference'||job.status!=='succeeded'||!job.result.report_sha256||!job.payload.run_id)return ''
 return `/?${new URLSearchParams({project:props.project,run:job.payload.run_id,detection:job.id})}#samples`
})
const hasSampleCount=computed(()=>active.value?.status==='succeeded'&&active.value.kind!=='detector-inference'&&Number.isFinite(active.value.result.samples))
const sampleBatchId=computed(()=>active.value?.status==='succeeded'?active.value.result.run_id??'':'')
const sourceBatchId=computed(()=>{
 const job=active.value
 if(job?.status!=='succeeded')return ''
 if(job.kind==='fid')return job.result.evaluation_snapshot?.synthetic_run??''
 if(job.kind!=='detector-pair')return ''
 const versionId=job.result.synthetic_version??job.payload.synthetic_version
 return props.versions?.find(version=>version.id===versionId)?.run_id??''
})
const batchSamples=computed(()=>{
 const id=sampleBatchId.value||sourceBatchId.value
 return id?(props.samples??[]).filter(sample=>sample.run_id===id):[]
})
const trialJobId=computed(()=>active.value?.kind==='synthesis'&&active.value.status==='succeeded'&&
 !sampleBatchId.value?active.value.id:'')
const trialSamples=ref<{id:string;image:string}[]>([])
const trialState=ref<'idle'|'loading'|'ready'|'error'>('idle')
const trialReload=ref(0)
watch([trialJobId,()=>props.project,trialReload],async([id,project],_previous,onCleanup)=>{
 let current=true
 onCleanup(()=>{current=false})
 trialSamples.value=[]
 trialState.value=id?'loading':'idle'
 if(!id)return
 try{
  const report=await api(`/projects/${encodeURIComponent(project)}/synthesis/jobs/${encodeURIComponent(id)}/result`)
  if(current){trialSamples.value=report.samples??[];trialState.value='ready'}
 }catch{
  if(current)trialState.value='error'
 }
},{immediate:true})
const simulationUrl=computed(()=>active.value?.status==='succeeded'&&active.value.result.simulation_url)
const hasOutput=computed(()=>evaluationUrl.value||detectionUrl.value||hasVideo(active.value)||sampleBatchId.value||sourceBatchId.value||trialJobId.value||hasSampleCount.value||simulationUrl.value||active.value?.result.batch_calibration||active.value?.result.calibration_job_id)
const stages=computed(()=>active.value?jobStages(active.value):[])
const logLines=computed(()=>{
 const raw=String(active.value?.log||'').replace(/\r\n/g,'\n').trimEnd()
 if(!raw)return []
 return raw.split('\n').map((text,idx)=>{
  const lower=text.toLowerCase()
  let tone:'stage'|'error'|'ok'|'normal'='normal'
  if(/^\s*\[[^\]]+\]/.test(text))tone='stage'
  else if(/(traceback|error|exception|failed|失败|异常|中断)/.test(lower))tone='error'
  else if(/(succeeded|completed|完成|已生成|通过)/.test(lower))tone='ok'
  return {no:idx+1,text,tone}
 })
})
watch(()=>active.value?.id,()=>{
 copiedLog.value=false
 logOpen.value=Boolean(canRetry.value||(!isWorking.value&&!hasOutput.value))
},{immediate:true})
watch([query,status],()=>{page.value=1})
watch(pages,n=>{page.value=Math.min(page.value,n)})
watch(()=>`${active.value?.id}:${active.value?.status}`,()=>{
 window.clearInterval(liveTimer);liveTimer=undefined
 videoRequest++;videos.value=[];videoError.value='';videoIndex.value=0;videoLoading.value=false
 if(hasVideo(active.value)){
  void openVideo(false,false)
 }else if(hasLiveFrames.value){
  void openVideo(true,false)
  liveTimer=window.setInterval(()=>{void openVideo(true,true)},2500)
 }
},{immediate:true})
onUnmounted(()=>{window.clearInterval(liveTimer);window.clearTimeout(copyTimer)})
watch(()=>props.selected?.id,id=>{
 if(!id)return
 const index=matching.value.findIndex(j=>j.id===id)
 if(index>=0)page.value=Math.floor(index/8)+1
},{immediate:true})
function editorUrl(j:any){return `/scene-editor/index.html?project=${encodeURIComponent(props.project)}&scene=${encodeURIComponent(j.payload.scene_id)}&job=${j.id}`}
function stageTone(state:string){
 if(state==='完成')return 'done'
 if(state==='执行中')return 'live'
 if(['失败','中断','已取消'].includes(state))return 'bad'
 return 'wait'
}
async function copyLog(){
 const text=String(active.value?.log||'')
 if(!text)return
 try{
  await navigator.clipboard.writeText(text)
  copiedLog.value=true
  window.clearTimeout(copyTimer)
  copyTimer=window.setTimeout(()=>{copiedLog.value=false},2000)
 }catch{}
}
async function openVideo(live=false,quiet=false){
 const id=active.value?.id;if(!id)return
 const request=++videoRequest
 if(!quiet)videoLoading.value=true
 videoError.value=''
 try{
  const report=await api(`/simulation-videos/${id}${live?'?live=1':''}`)
  if(request===videoRequest){
   videos.value=report.videos||[]
   if(videoIndex.value>=videos.value.length)videoIndex.value=0
  }
 }catch(e){
  if(request===videoRequest&&!quiet)videoError.value=(e as Error).message
 }finally{
  if(request===videoRequest&&!quiet)videoLoading.value=false
 }
}
</script>

<template>
 <div v-if="!jobs.length" class="empty-state"><h2>还没有任务</h2><p>在「仿真与合成」或 3D 场景编辑器中配置并开始作业。</p></div>
 <div v-else class="task-center">
  <section class="task-index" aria-label="任务列表">
   <div class="task-filters"><input v-model="query" aria-label="搜索任务" placeholder="搜索任务"><select v-model="status" aria-label="任务状态"><option value="all">全部状态</option><option value="running">运行中</option><option value="queued">排队中</option><option value="succeeded">已完成</option><option value="failed">失败</option><option value="interrupted">已中断</option><option value="cancelled">已取消</option></select></div>
   <div class="task-rows"><button v-for="j in visible" :key="j.id" class="task-row" :class="{active:active?.id===j.id}" :aria-pressed="active?.id===j.id" @click="emit('select',j)"><strong>{{j.payload.name||'未命名任务'}}</strong><span class="badge" :class="j.status">{{sn[j.status]||j.status}}</span><div class="task-row-meta"><span class="kind-tag">{{kindLabels[j.kind]||j.kind}}</span><time>{{time(j.created)}}</time></div></button><p v-if="!visible.length" class="empty-inline">没有符合条件的任务。</p></div>
   <div class="task-pagination"><span>{{matching.length}} 项 · {{page}} / {{pages}} 页</span><button class="secondary small" :disabled="page<=1" @click="page--">上一页</button><button class="secondary small" :disabled="page>=pages" @click="page++">下一页</button></div>
  </section>
  <section v-if="active" class="task-result" aria-label="任务产物与详情">
   <header><div><h2>{{active.payload.name||'任务详情'}}</h2><p class="task-meta"><time>{{time(active.created)}}</time><span v-if="durationLabel(active)">{{durationLabel(active)}}</span></p></div><span class="badge" :class="active.status">{{sn[active.status]||active.status}}</span></header>
   <div v-if="references.length" class="button-row"><span>关联参照</span><a v-for="reference in references" :key="reference.id" class="secondary small" :href="referenceUrl(reference.id)">{{reference.name}}</a></div>
   <ol v-if="isWorking&&stages.length" class="stage-stepper" aria-label="执行阶段">
    <li v-for="(step,i) in stages" :key="step.id" :class="stageTone(step.state)">
     <span class="stage-dot" aria-hidden="true">
      <Check v-if="stageTone(step.state)==='done'" :size="13"/>
      <Loader2 v-else-if="stageTone(step.state)==='live'" :size="13" class="spin"/>
      <XCircle v-else-if="stageTone(step.state)==='bad'" :size="13"/>
      <template v-else>{{i+1}}</template>
     </span>
     <div class="stage-info"><strong>{{step.name}}</strong><span>{{step.state}}</span></div>
    </li>
   </ol>
   <p v-if="active.result.error" class="message error" role="alert">{{active.result.error}}</p>
   <p v-if="!isWorking&&!hasOutput&&!active.result.error" class="task-outcome">
    <template v-if="active.status==='succeeded'">{{isEvaluation?'任务已完成，暂未找到对应的评价记录。':'任务已完成，当前没有可打开的产物。'}}</template>
    <template v-else>{{sn[active.status]||active.status}}，暂无可打开的产物。</template>
   </p>
   <a v-if="active.result.calibration_job_id" class="secondary" :href="jobUrl(active.result.calibration_job_id)">查看对照试渲染</a>
   <BatchCalibrationResult v-if="active.result.batch_calibration" :key="active.id" :project="project" :job="active" :jobs="jobs"/>
   <section v-if="showFramePlayer" class="task-video" aria-label="仿真帧序列回放">
    <div v-if="videoLoading&&!videos.length" class="video-state" role="status">正在读取帧序列…</div>
    <div v-else-if="videoError&&!videos.length" class="video-state"><p role="alert">{{videoError}}</p><button class="secondary small" @click="openVideo(hasLiveFrames,false)">重新读取</button></div>
    <template v-else-if="currentVideo">
     <div v-if="videos.length>1" class="video-toolbar"><label>视角<select v-model.number="videoIndex" aria-label="视角切换"><option v-for="(v,i) in videos" :key="i" :value="i">{{v.weather?v.weather+' · ':''}}{{v.viewpoint||v.camera||'机位 '+(i+1)}}</option></select></label></div>
     <FrameSequencePlayer :video="currentVideo" :job-id="active.id" :view-index="videoIndex" :live="hasLiveFrames" :total-frames="currentVideo.source_frames"/>
    </template>
    <div v-else-if="hasLiveFrames" class="video-state" role="status">正在求解或等待首帧渲染，每完成一帧将实时显示在这里…</div>
    <p v-else class="empty-inline">该任务暂无可回放帧。</p>
   </section>
   <section v-if="hasSampleCount||sampleBatchId||trialJobId||sourceBatchId" class="task-output" aria-labelledby="task-sample-title">
    <h3 id="task-sample-title">{{sourceBatchId?'合成来源批次':trialJobId?'生成样图':'生成样本'}}<span v-if="hasSampleCount">{{active.result.samples}} 张</span><span v-else-if="trialJobId&&trialSamples.length">{{trialSamples.length}} 张</span></h3>
    <p v-if="sourceBatchId" class="context-note">下方预览来自本次评价使用的合成批次。</p>
    <p v-if="trialJobId" class="context-note">样图用于试渲染复核，批量生成后可进入样本审核。</p>
    <div v-if="batchSamples.length||trialSamples.length" class="task-sample-preview">
     <template v-if="trialJobId">
      <a v-for="sample in trialSamples.slice(0,6)" :key="sample.id" :href="sample.image" target="_blank" rel="noopener" :aria-label="`查看原图 ${sample.id}`"><img :src="sample.image" :alt="sample.id" loading="lazy"/></a>
     </template>
     <template v-else>
      <button v-for="sample in batchSamples.slice(0,6)" :key="sample.sample_id" :aria-label="`查看样本 ${sample.sample_id}`" @click="emit('sample',sample)"><img :src="sample.url" :alt="sample.sample_id" loading="lazy"/></button>
     </template>
    </div>
    <p v-else-if="trialState==='loading'" role="status" class="context-note">正在读取本次生成的样图…</p>
    <div v-else-if="trialState==='error'" class="button-row"><p class="context-note" role="status">样图读取失败。</p><button class="secondary small" @click="trialReload++">重新读取</button></div>
    <p v-else class="context-note">暂时没有可预览的图片。</p>
    <div v-if="sampleBatchId||sourceBatchId" class="task-actions">
     <button v-if="sampleBatchId" class="primary" @click="emit('samples',sampleBatchId,true)">审核对应样本</button>
     <button v-else class="secondary" @click="emit('samples',sourceBatchId,false)">查看来源样本</button>
    </div>
   </section>
   <section v-if="evaluationUrl||detectionUrl" class="task-deliverable" aria-label="本次产物">
    <div v-if="evaluationUrl"><h3>评价报告</h3><p>报告已生成，可在效果评价中查看。</p></div>
    <div v-else><h3>批次检测报告</h3><p>报告已生成，可在样本与标注中查看。</p></div>
    <a class="secondary" :href="evaluationUrl||detectionUrl">{{evaluationUrl?'查看本次评价':'查看本次检测'}}</a>
   </section>
   <div v-if="isWorking||canRetry||canEnhanceActive||simulationUrl||(hasVideo(active)&&active.kind==='video')||active.payload.scene_id" class="task-actions">
    <button v-if="isWorking" class="secondary" :disabled="busy" @click="emit('cancel',active)">取消任务</button>
    <button v-if="canRetry" class="primary" :disabled="busy" @click="emit('retry',active)">重试任务</button>
    <button v-if="canEnhanceActive" class="secondary" @click="emit('enhance',active.result.run_id)">发起 SD 扩散增强</button>
    <a v-if="hasVideo(active)&&active.kind==='video'" class="primary" :href="editorUrl(active)+'&tab=synthesis'">用此仿真合成数据</a>
    <a v-if="simulationUrl" class="secondary" :href="simulationUrl" target="_blank" rel="noopener">查看 FDS 求解报告</a>
    <a v-if="trialJobId&&active.payload.scene_id" class="secondary" :href="editorUrl(active)+'&tab=synthesis'">复核样图与参数</a>
    <a v-else-if="active.payload.scene_id" class="secondary" :href="editorUrl(active)">编辑场景</a>
   </div>
   <section class="task-log-card" :class="{open:logOpen}" aria-label="日志与执行阶段">
    <div class="log-card-head">
     <button type="button" class="log-toggle" :aria-expanded="logOpen" @click="logOpen=!logOpen">
      <Terminal :size="15"/>
      <span class="log-title">执行阶段与日志</span>
      <span class="log-count">{{logLines.length?`${logLines.length} 行`:'暂无输出'}}</span>
      <ChevronDown :size="15" class="log-chevron"/>
     </button>
     <button v-if="logLines.length" type="button" class="log-copy" @click="copyLog">
      <Check v-if="copiedLog" :size="13"/><Copy v-else :size="13"/>{{copiedLog?'已复制':'复制日志'}}
     </button>
    </div>
    <div v-if="logOpen" class="log-card-body">
     <ol v-if="!isWorking&&stages.length" class="stage-stepper compact" aria-label="执行阶段">
      <li v-for="(step,i) in stages" :key="step.id" :class="stageTone(step.state)">
       <span class="stage-dot" aria-hidden="true">
        <Check v-if="stageTone(step.state)==='done'" :size="12"/>
        <XCircle v-else-if="stageTone(step.state)==='bad'" :size="12"/>
        <Clock v-else :size="12"/>
       </span>
       <div class="stage-info"><strong>{{step.name}}</strong><span>{{step.state}}</span></div>
      </li>
     </ol>
     <div v-if="logLines.length" class="log-terminal" role="log">
      <div v-for="line in logLines" :key="line.no" class="log-line" :class="line.tone">
       <span class="log-no" aria-hidden="true">{{line.no}}</span>
       <code>{{line.text || ' '}}</code>
      </div>
     </div>
     <div v-else class="log-empty">暂无执行日志输出。</div>
    </div>
   </section>
  </section>
  <section v-else class="task-result" aria-label="任务详情"><h2>没有可显示的任务</h2><p class="context-note">调整搜索词或任务状态后，可在左侧选择任务。</p></section>
 </div>
</template>

<style scoped>
.task-center{display:grid;grid-template-columns:minmax(250px,.65fr) minmax(0,1.6fr);gap:24px;align-items:stretch}
.task-index,.task-result{min-width:0}.task-index{display:flex;flex-direction:column}.task-result{display:flex;flex-direction:column}.task-filters{display:flex;gap:8px;margin-bottom:12px}.task-filters input{width:100%;min-width:0}.task-filters select{max-width:120px}
.task-rows{border-top:1px solid var(--line)}.task-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px 12px;align-items:center;width:100%;text-align:left;padding:14px 12px;background:transparent;color:var(--ink);border-bottom:1px solid var(--line);transition:background var(--t-fast) var(--ease)}.task-row:hover{background:var(--surface-2)}.task-row.active{background:var(--soft);box-shadow:inset 3px 0 0 var(--orange)}.task-row strong{font-size:13.5px;font-weight:500;overflow-wrap:anywhere}.task-row-meta{grid-column:1/-1;display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)}.kind-tag{padding:1px 7px;border-radius:99px;background:var(--surface-2);color:var(--muted);font-size:11px}
.task-pagination{display:flex;align-items:center;justify-content:flex-end;gap:8px;margin-top:auto;padding-top:12px}.task-pagination>span{margin-right:auto;font-size:12.5px;color:var(--muted)}
.task-result{align-self:start;background:var(--surface);border-radius:14px;padding:24px;box-shadow:var(--card-shadow)}.task-result header{display:flex;gap:16px;align-items:start;justify-content:space-between}.task-result h2{overflow-wrap:anywhere}.task-result header .badge{flex-shrink:0}
.task-meta{display:flex;flex-wrap:wrap;gap:4px 14px;margin:6px 0 0;color:var(--muted);font-size:13px}.task-meta time{margin:0}
.task-outcome{margin:18px 0 0;padding:12px 14px;border-radius:8px;background:var(--soft);color:var(--ink)}
.task-deliverable{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px 16px;margin-top:18px;padding:14px 16px;border-radius:8px;background:var(--soft)}
.task-deliverable h3{margin:0 0 4px;font-size:14px}.task-deliverable p{margin:0;color:var(--muted);font-size:13px}
.task-output{margin-top:16px}.task-output h3{font-size:14px;margin:0}.task-output h3 span{margin-inline-start:10px;font-size:13px;color:var(--muted);font-weight:500}

.stage-stepper{list-style:none;margin:18px 0 0;padding:14px 16px;border-radius:10px;background:var(--soft);border:1px solid var(--line);display:flex;flex-wrap:wrap;gap:12px 20px;align-items:center}
.stage-stepper.compact{margin:0 0 12px;padding:11px 14px;background:var(--paper)}
.stage-stepper li{position:relative;display:flex;align-items:center;gap:10px;min-width:0}
.stage-stepper li:not(:last-child)::after{content:'';width:20px;height:1.5px;background:var(--line);margin-left:8px;flex-shrink:0}
.stage-stepper li.done:not(:last-child)::after{background:rgba(63,157,99,.45)}
.stage-dot{width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font-size:11.5px;font-weight:700;flex-shrink:0;background:var(--surface);border:1.5px solid var(--line);color:var(--muted)}
.stage-stepper li.done .stage-dot{background:rgba(63,157,99,.14);border-color:var(--green);color:var(--green)}
.stage-stepper li.live .stage-dot{background:rgba(217,72,15,.14);border-color:var(--orange);color:var(--orange)}
.stage-stepper li.bad .stage-dot{background:rgba(192,57,43,.12);border-color:#c0392b;color:#c0392b}
.stage-info{display:flex;flex-direction:column;gap:1px;line-height:1.3}
.stage-info strong{font-size:13px;font-weight:600;color:var(--ink)}
.stage-info span{font-size:11.5px;color:var(--muted)}
.stage-stepper li.done .stage-info span{color:var(--green);font-weight:500}
.stage-stepper li.live .stage-info strong,.stage-stepper li.live .stage-info span{color:var(--orange);font-weight:600}
.stage-stepper li.bad .stage-info span{color:#b03311;font-weight:600}
.spin{animation:spin 1.1s linear infinite}

.task-log-card{margin-top:20px;border:1px solid var(--line);border-radius:10px;background:var(--paper);overflow:hidden}
.log-card-head{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 10px 6px 6px;background:var(--surface-2)}
.log-toggle{flex:1;display:flex;align-items:center;gap:8px;background:transparent;color:var(--ink);padding:6px 8px;border-radius:6px;text-align:left;font-size:13px;font-weight:600;transition:background var(--t-fast) var(--ease)}
.log-toggle:hover{background:rgba(217,72,15,.07)}
.log-toggle svg:first-child{color:var(--muted)}
.log-count{padding:1px 8px;border-radius:99px;background:var(--surface);border:1px solid var(--line);color:var(--muted);font-size:11.5px;font-weight:500;font-variant-numeric:tabular-nums}
.log-chevron{margin-left:auto;color:var(--muted);transition:transform var(--t-fast) var(--ease)}
.task-log-card.open .log-chevron{transform:rotate(180deg)}
.log-copy{display:inline-flex;align-items:center;gap:5px;padding:5px 10px;border-radius:6px;background:var(--surface);border:1px solid var(--line);color:var(--muted);font-size:12px;font-weight:500;white-space:nowrap;transition:color var(--t-fast) var(--ease),border-color var(--t-fast) var(--ease)}
.log-copy:hover{color:var(--orange);border-color:var(--orange)}
.log-card-body{padding:14px;border-top:1px solid var(--line);background:var(--surface)}
.log-terminal{max-height:360px;overflow:auto;border-radius:8px;background:#241c15;color:#efe3cf;padding:10px 0;font-family:'JetBrains Mono','Cascadia Code','Consolas',ui-monospace,monospace;font-size:12px;line-height:1.65;box-shadow:inset 0 1px 4px rgba(0,0,0,.35)}
.log-line{display:grid;grid-template-columns:42px minmax(0,1fr);gap:10px;padding:1px 14px 1px 0;transition:background 80ms}
.log-line:hover{background:rgba(255,255,255,.04)}
.log-line.stage{background:rgba(240,138,60,.11);color:#ffd29d;font-weight:600}
.log-line.error{background:rgba(217,72,15,.18);color:#ffb3a1}
.log-line.ok{color:#a8e6b8}
.log-no{text-align:right;color:rgba(239,227,207,.35);user-select:none;font-variant-numeric:tabular-nums}
.log-line code{white-space:pre-wrap;overflow-wrap:anywhere;font-family:inherit}
.log-empty{padding:22px 12px;text-align:center;color:var(--muted);font-size:12.5px;border-radius:8px;background:var(--soft)}

.task-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:20px;margin-bottom:0}
.task-video{margin:24px 0}.video-toolbar{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:14px}.video-toolbar label{display:flex;align-items:center;gap:10px;font-size:13px;min-width:0}.task-video select{max-width:100%;min-width:120px}.task-video video{display:block;width:100%;max-height:520px;aspect-ratio:16/9;background:var(--sidebar);border-radius:8px;object-fit:contain}.video-state{min-height:180px;display:flex;align-items:center;justify-content:center;flex-direction:column;gap:14px;background:var(--soft);border-radius:8px;color:var(--muted);font-size:13px}.task-result header time{display:block;margin-top:6px}.task-sample-preview{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:12px 0 0}.task-sample-preview button{padding:0;background:var(--soft);border-radius:8px;overflow:hidden}.task-sample-preview img{display:block;width:100%;aspect-ratio:4/3;object-fit:contain}
.task-sample-preview a{display:block;background:var(--soft);border-radius:8px;overflow:hidden}
.task-output .context-note{margin:8px 0 0}
.task-output .task-actions{margin-top:16px}
.task-result .task-meta time{display:inline;margin:0}
@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:1000px){.task-center{grid-template-columns:1fr}.task-result{padding:18px}}
@media(max-width:550px){.task-sample-preview{grid-template-columns:repeat(2,minmax(0,1fr))}.stage-stepper li:not(:last-child)::after{display:none}}
</style>
