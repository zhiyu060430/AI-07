<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {ArrowRight,ChevronDown,RefreshCw} from 'lucide-vue-next'
import {api,statusNames,time} from '../api'
import roomCover from '../assets/preset-covers/room.jpg'
import forestCover from '../assets/preset-covers/forest.jpg'
import industrialCover from '../assets/preset-covers/industrial.jpg'

type Reference={id:string;name:string;purpose:string;count:number}
const props=defineProps<{project:string;scenes:any[];runs:any[];samples:any[]}>()
const emit=defineEmits<{sample:[sample:any];samples:[run:string]}>()
const covers:Record<string,string>={'房间火灾':roomCover,'林区火灾':forestCover,'工业区火灾':industrialCover}
const query=new URLSearchParams(location.search)
const requestedReference=query.get('reference')
const openReference=Boolean(requestedReference)||query.get('prepare')==='reference'
const manage=ref(openReference),visited=ref(openReference)
const sceneId=ref(query.get('scene')||'room'),sourceId=ref(query.get('job')||'')
const jobs=ref<any[]>([]),refs=ref<Reference[]>([]),inspected=ref<Reference|null>(null)
const jobsLoading=ref(true),error=ref(''),referenceError=ref('')
const autoInput=ref(requestedReference?`reference:${requestedReference}`:''),autoCount=ref(9)
const autoBusy=ref(false),autoError=ref(''),autoJob=ref(''),autoKey=ref('')
const realRuns=computed(()=>props.runs.filter(run=>run.route==='real'))
const scene=computed(()=>props.scenes.find(row=>row.id===sceneId.value))
const sceneJobs=computed(()=>jobs.value.filter(job=>['video','generate','editor','synthesis','detector-inference'].includes(job.kind)&&
 (job.payload.scene_id===sceneId.value||job.payload.scene_ids?.includes(sceneId.value))))
const sources=computed(()=>sceneJobs.value.filter(job=>job.kind==='video'&&job.status==='succeeded'&&
 job.payload.route==='physics'&&job.result.video_url&&job.payload.scene_revision===scene.value?.config.editor_scene?.revision)
 .sort((a,b)=>Number(Boolean(a.payload.real_reference))-Number(Boolean(b.payload.real_reference))))
const source=computed(()=>sources.value.find(job=>job.id===sourceId.value)??sources.value[0])
const frameId=ref('')
const frames=computed(()=>{
 const runId=source.value?.result.run_id
 return runId?props.samples.filter(sample=>sample.run_id===runId&&sample.url):[]
})
const currentFrame=computed(()=>frames.value.find(frame=>frame.sample_id===frameId.value)??
 frames.value.find(frame=>frame.expected_fire)??frames.value[0])
function frameLabel(frame:any){
 const viewpoint=frame.scene_editor?.viewpoint
 const time=frame.physical_volume?.time_s
 const position=Number.isFinite(time)?`${time.toLocaleString('zh-CN',{maximumFractionDigits:2})} 秒`
  :Number.isInteger(frame.frame_index)?`第 ${frame.frame_index+1} 帧`:frame.sample_id
 return viewpoint?`${viewpoint} · ${position}`:position
}
const scenePreview=computed(()=>{
 const frame=currentFrame.value
 if(frame)return {url:frame.url,label:`仿真帧 · ${frameLabel(frame)}`}
 const scenario=scene.value?.config.editor_scene?.scenario
 return covers[scenario]?{url:covers[scenario],label:`${scenario} · 编辑器模板示意`}:null
})
const simulationParameters=computed(()=>{
 const job=source.value
 if(!job)return []
 const config=job.payload.config??{}
 const weather=config.physical_weather||job.payload.generation?.weathers?.join('、')
 const values=[
  {label:'模拟时长',value:config.duration_s,unit:'秒'},
  {label:'网格尺寸',value:config.cell_size_m,unit:'m'},
  {label:'环境温度',value:config.ambient_temperature_c,unit:'°C'},
 ].filter(item=>Number.isFinite(item.value)).map(item=>({label:item.label,value:`${item.value.toLocaleString('zh-CN')} ${item.unit}`}))
 if(typeof weather==='string'&&weather)values.push({label:'物理天气',value:weather})
 return values
})
const batchPreview=computed(()=>{
 const sourceJobId=source.value?.id
 if(!sourceJobId)return null
 for(const job of sceneJobs.value){
  if(!['synthesis','generate'].includes(job.kind)||job.status!=='succeeded'||!job.result.run_id)continue
  const inputs=job.payload.plan?.sources??[]
  if(job.payload.source_simulation_id!==sourceJobId&&!inputs.some((input:{id:string})=>input.id===sourceJobId))continue
  const samples=props.samples.filter(sample=>sample.run_id===job.result.run_id&&sample.url&&
   (inputs.length<=1||sample.source_simulation_id===sourceJobId))
  if(samples.length)return {job,samples}
 }
 return null
})
const solving=computed(()=>sceneJobs.value.find(job=>job.kind==='video'&&['queued','running'].includes(job.status)&&
 job.payload.scene_revision===scene.value?.config.editor_scene?.revision))
const history=computed(()=>sceneJobs.value.slice(0,3))
const tuningReferences=computed(()=>refs.value.filter(row=>row.purpose==='calibration'))
const selectedReference=computed(()=>tuningReferences.value.find(row=>autoInput.value===`reference:${row.id}`))
const physicalLink=computed(()=>editorUrl('reference',selectedReference.value?{reference:selectedReference.value.id}:{}))
const evaluationLink=computed(()=>pageUrl('evaluation',inspected.value?{reference:inspected.value.id}:{}))

function pageUrl(page:string,options:Record<string,string>={}){
 return `/?${new URLSearchParams({project:props.project,...options})}#${page}`
}
function jobLink(id:string){return pageUrl('jobs',{job:id})}
function editorUrl(tab:string|null,options:Record<string,string>={}){
 return `/scene-editor/?${new URLSearchParams({project:props.project,scene:sceneId.value,...(tab?{tab}:{}),...options})}`
}
function chooseReference(row:Reference|null){
 inspected.value=row
 if(row&&!refs.value.some(r=>r.id===row.id))refs.value=[row,...refs.value]
 if(row?.purpose==='holdout'&&autoInput.value===`reference:${row.id}`)autoInput.value=''
}
function toggleManagement(event:Event){
 manage.value=(event.target as HTMLDetailsElement).open
 if(manage.value)visited.value=true
}
watch(()=>props.scenes,rows=>{
 if(rows.length&&!rows.some(row=>row.id===sceneId.value))sceneId.value=rows[0].id
},{immediate:true})
watch(sources,rows=>{
 if(!rows.some(job=>job.id===sourceId.value))sourceId.value=rows[0]?.id??''
})
watch(()=>source.value?.id,()=>{frameId.value=''})
watch([autoInput,autoCount,()=>source.value?.id],()=>{autoKey.value='';autoJob.value='';autoError.value=''})

async function startCalibration(){
 if(!source.value||!autoInput.value||autoBusy.value)return
 autoBusy.value=true;autoError.value=''
 autoKey.value ||= crypto.randomUUID()
 const selectedKey=autoKey.value
 try{
  const input=selectedReference.value?{reference_id:selectedReference.value.id}:{run_id:autoInput.value}
  const job=await api(`/projects/${props.project}/synthesis/batch-calibration`,'POST',{
   ...input,source_id:source.value.id,production_count:autoCount.value,idempotency_key:selectedKey,
  })
  if(autoKey.value===selectedKey)autoJob.value=job.id
  void refresh()
 }catch(e){if(autoKey.value===selectedKey)autoError.value=(e as Error).message}
 finally{autoBusy.value=false}
}
let active=true,timer:number|undefined
async function refresh(){
 try{
  const result=await api(`/projects/${props.project}/jobs`)
  if(active){jobs.value=result;error.value=''}
 }catch(e){if(active)error.value=(e as Error).message}
 finally{if(active)jobsLoading.value=false}
}
async function loadReferences(){
 try{
  const rows:Reference[]=await api(`/projects/${props.project}/references`)
  if(active){refs.value=[...rows,...refs.value.filter(row=>!rows.some(r=>r.id===row.id))];referenceError.value=''}
 }catch(e){if(active)referenceError.value=(e as Error).message}
}
onMounted(()=>{void refresh();void loadReferences();timer=window.setInterval(refresh,5000)})
onUnmounted(()=>{active=false;window.clearInterval(timer)})
</script>

<template>
 <div class="dataset-workflow">
  <div class="workbench-panels">
   <section class="workbench-panel" aria-labelledby="condition-heading">
    <div class="panel-heading"><h2 id="condition-heading">场景仿真</h2><span v-if="scene?.config.editor_scene">第 {{scene.config.editor_scene.revision}} 版</span></div>
    <div class="operation-body" :class="{'with-preview':scenePreview||source}">
     <div class="scene-controls">
     <label class="workbench-field">
      <span>选择场景</span>
      <select v-model="sceneId" :disabled="!scenes.length">
       <option v-if="!scenes.length" value="">暂无场景</option>
       <option v-for="row in scenes" :key="row.id" :value="row.id">{{row.name}}</option>
      </select>
     </label>
     <div class="actions">
      <a v-if="scene" class="primary editor-launch" :href="editorUrl(null,{reference_mode:'independent'})">进入场景编辑器 <ArrowRight :size="16"/></a>
      <button v-else type="button" class="primary editor-launch" disabled>进入场景编辑器</button>
      <a v-if="scene" class="text-button" :href="editorUrl('render',{reference_mode:'independent'})">仿真设置</a>
     </div>
     <section v-if="simulationParameters.length" class="simulation-parameters" aria-labelledby="simulation-parameters-heading">
      <h3 id="simulation-parameters-heading">所选工况参数</h3>
      <dl>
       <div v-for="item in simulationParameters" :key="item.label"><dt>{{item.label}}</dt><dd>{{item.value}}</dd></div>
      </dl>
     </section>
     </div>
     <div v-if="scenePreview||source" class="simulation-result-preview">
      <figure v-if="scenePreview" class="scene-preview">
       <img :src="scenePreview.url" :alt="scenePreview.label">
       <figcaption>{{scenePreview.label}}</figcaption>
      </figure>
      <div v-if="frames.length>1||source" class="preview-controls">
       <label v-if="frames.length>1">预览画面
        <select :value="currentFrame?.sample_id" @change="frameId=($event.target as HTMLSelectElement).value">
         <option v-for="frame in frames" :key="frame.sample_id" :value="frame.sample_id">{{frameLabel(frame)}}</option>
        </select>
       </label>
       <a v-if="source" class="text-button" :href="jobLink(source.id)">查看仿真视频 <ArrowRight :size="14"/></a>
      </div>
     </div>
    </div>
   </section>

   <section class="workbench-panel" aria-labelledby="synthesis-heading">
    <div class="panel-heading"><h2 id="synthesis-heading">数据合成</h2></div>
    <div class="operation-body" :class="{'with-preview':source}">
     <div class="synthesis-controls">
    <label class="workbench-field">
     <span>来源工况</span>
     <select v-model="sourceId" :disabled="!sources.length">
      <option v-if="!sources.length" value="">{{jobsLoading?'正在读取工况…':error?'工况读取失败':solving?'仿真正在运行':'暂无可用的 FDS 工况'}}</option>
      <option v-for="job in sources" :key="job.id" :value="job.id">{{job.payload.name}} · {{time(job.created)}}</option>
     </select>
    </label>
    <div class="actions">
     <a v-if="source" class="secondary synthesis-launch" :href="editorUrl('synthesis',{reference_mode:'independent',job:source.id})">进入数据合成 <ArrowRight :size="16"/></a>
     <button v-else type="button" class="secondary synthesis-launch" disabled>进入数据合成</button>
     <a v-if="!source&&solving" class="text-button" :href="jobLink(solving.id)">查看仿真进度</a>
     <button v-else-if="!source&&error" type="button" class="text-button" @click="refresh">重试读取工况</button>
     <p v-else-if="!source&&!jobsLoading&&scene" class="context-note">完成当前场景的 FDS 仿真后可用。</p>
    </div>
     </div>

    <section v-if="source" class="batch-preview" aria-label="此工况的合成样本">
     <div class="batch-preview-heading">
      <h3>合成样本</h3>
      <button v-if="batchPreview" type="button" class="text-button" @click="emit('samples',batchPreview.job.result.run_id)">查看批次 <ArrowRight :size="14"/></button>
     </div>
     <template v-if="batchPreview">
      <div class="sample-strip">
       <button v-for="sample in batchPreview.samples.slice(0,3)" :key="sample.sample_id" type="button" :aria-label="`查看样本 ${sample.sample_id}`" @click="emit('sample',sample)"><img :src="sample.url" alt="" loading="lazy"></button>
      </div>
      <p class="context-note batch-caption">{{batchPreview.job.payload.name}}<span>{{batchPreview.samples.length}} 张</span></p>
     </template>
     <p v-else class="context-note">此工况还没有可预览的合成样本。</p>
    </section>
    </div>

   <details class="calibration-option" :open="openReference">
    <summary><span>按真实数据调参 <small>可选</small></span><ChevronDown :size="16" aria-hidden="true"/></summary>
    <div class="mode-panel">
    <p class="context-note">对照真实图的火焰框分布，自动试调焦距和发光映射。达标后提交批量合成。</p>
    <form class="auto-form" @submit.prevent="startCalibration">
     <label>用于对照的真实数据
      <select v-model="autoInput" required :disabled="autoBusy">
       <option value="">选择真实批次或已冻结参照</option>
       <optgroup v-if="realRuns.length" label="真实批次"><option v-for="run in realRuns" :key="run.id" :value="run.id">{{run.name}} · {{run.count}} 张</option></optgroup>
       <optgroup v-if="tuningReferences.length" label="已冻结调参参照"><option v-for="row in tuningReferences" :key="row.id" :value="`reference:${row.id}`">{{row.name}} · {{row.count}} 张</option></optgroup>
      </select>
     </label>
     <label>计划输出时刻数<input v-model.number="autoCount" type="number" min="3" max="12" :disabled="autoBusy" required></label>
     <button class="secondary" :disabled="!source||!autoInput||(autoInput.startsWith('reference:')&&!selectedReference)||autoBusy||!!autoJob">{{autoBusy?'正在提交…':'开始自动调参'}}</button>
    </form>
    <p v-if="!realRuns.length&&!tuningReferences.length&&!referenceError" class="context-note">请先在「样本与标注」导入真实数据。</p>
    <p v-if="autoError||referenceError" class="message error" role="alert">{{autoError||referenceError}}</p>
    <a v-if="autoJob" :href="jobLink(autoJob)" class="secondary">查看自动调参任务 <ArrowRight :size="14"/></a>
    <a v-if="scene" class="text-button" :href="physicalLink">在编辑器按真实条件调整仿真 <ArrowRight :size="14"/></a>
    <details class="reference-tools" :open="manage" @toggle="toggleManagement">
     <summary>管理已冻结的真实参照</summary>
     <div v-if="visited" class="reference-content">
      <slot :choose-reference="chooseReference"/>
      <a v-if="inspected" :href="evaluationLink" class="text-button">用该参照进行效果评价 <ArrowRight :size="14"/></a>
     </div>
    </details>
    </div>
   </details>
   </section>
  </div>

  <details class="recent-jobs">
   <summary>当前场景的近期作业</summary>
   <div class="job-heading"><a class="text-button" :href="pageUrl('jobs')">查看全部作业 <ArrowRight :size="14"/></a><button class="icon-button" aria-label="刷新作业" @click="refresh"><RefreshCw :size="16"/></button></div>
   <p v-if="error" class="message error" role="alert">{{error}}</p>
   <p v-else-if="!history.length" class="context-note">{{jobsLoading?'正在读取作业…':'当前场景暂无作业。'}}</p>
   <ul v-else class="job-list"><li v-for="job in history" :key="job.id"><a :href="jobLink(job.id)">{{job.payload.name||'作业'}}</a><span class="badge" :class="job.status">{{statusNames[job.status]||job.status}}</span></li></ul>
  </details>
 </div>
</template>

<style scoped>
.dataset-workflow{display:grid;gap:16px}
.workbench-panels{display:grid;gap:16px;min-width:0}
.workbench-panel{display:grid;gap:16px;min-width:0;padding:clamp(16px,2vw,26px);border:1px solid var(--line);border-radius:10px;background:var(--surface)}
.panel-heading{display:flex;align-items:baseline;justify-content:space-between;gap:12px}
.panel-heading h2{margin:0;font-size:21px;line-height:1.3}
.panel-heading span{color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
.operation-body{display:grid;gap:16px;min-width:0}
.operation-body.with-preview{grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:clamp(18px,3vw,38px);align-items:start}
.scene-controls,.synthesis-controls{display:grid;align-content:start;gap:12px;min-width:0;max-width:560px}
.simulation-parameters{padding-top:12px;border-top:1px solid var(--line)}
.simulation-parameters h3{margin:0 0 8px;font-size:14px;font-weight:650}
.simulation-parameters dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(105px,1fr));gap:8px 12px;margin:0}
.simulation-parameters dt{color:var(--muted);font-size:12px}
.simulation-parameters dd{margin:2px 0 0;font-size:14px;font-weight:600;font-variant-numeric:tabular-nums}
.simulation-result-preview{display:grid;gap:10px;min-width:0}
.preview-controls,.preview-controls label{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px;min-width:0;font-size:13px}
.preview-controls{justify-content:space-between}
.preview-controls select{min-height:32px;padding-block:4px;min-width:0;max-width:100%}
.scene-preview{position:relative;min-width:0;margin:0;border-radius:7px;overflow:hidden;background:var(--sidebar)}
.scene-preview img{display:block;width:100%;height:clamp(160px,16vw,224px);object-fit:cover}
.scene-preview figcaption{position:absolute;inset:auto auto 9px 10px;max-width:calc(100% - 20px);padding:4px 8px;border-radius:4px;background:rgba(32,24,19,.84);color:#fff;font-size:11.5px}
.workbench-field,.auto-form label{display:grid;min-width:0;gap:6px;font-size:13px}
.workbench-field>span{font-weight:600}
.workbench-field select,.auto-form select,.auto-form input{width:100%;min-width:0}
.editor-launch{background:var(--orange-hover);box-shadow:none}
.editor-launch:hover:not(:disabled){background:var(--orange-hover);box-shadow:none}
.synthesis-launch:not(:disabled){background:var(--ink);color:var(--surface)}
.synthesis-launch:hover:not(:disabled){background:var(--sidebar);transform:none}
.synthesis-launch:not(:disabled):active{opacity:.88}
.batch-preview{display:grid;gap:9px;min-width:0}
.batch-preview-heading,.batch-caption{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:6px 12px}
.batch-preview h3{margin:0;font-size:14px;font-weight:650}
.batch-preview .context-note{margin:0;overflow-wrap:anywhere}
.batch-caption span{white-space:nowrap;font-variant-numeric:tabular-nums}
.sample-strip{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}
.sample-strip button{padding:0;border-radius:6px;overflow:hidden;background:var(--soft)}
.sample-strip img{display:block;width:100%;aspect-ratio:4/3;max-height:135px;object-fit:contain}
.sample-strip button:hover{outline:2px solid var(--orange);outline-offset:1px}
.actions .context-note,.mode-panel .context-note{margin:0}
.mode-panel{display:grid;justify-items:start;gap:12px;padding-bottom:4px}
.actions,.job-heading{display:flex;align-items:center;flex-wrap:wrap;gap:10px 14px}
.job-heading{justify-content:space-between}
.calibration-option{border-top:1px solid var(--line);min-width:0}
.calibration-option>summary{display:flex;align-items:center;justify-content:space-between;gap:12px;list-style:none;padding:12px 0 0;font-size:13px;font-weight:600;cursor:pointer}
.calibration-option>summary::-webkit-details-marker{display:none}
.calibration-option>summary:focus-visible,.recent-jobs>summary:focus-visible{outline:2px solid var(--orange);outline-offset:3px;border-radius:4px}
.calibration-option>summary small{margin-inline-start:8px;font-weight:400;color:var(--muted)}
.calibration-option>summary svg{flex:none;color:var(--muted)}
.calibration-option[open]>summary svg{transform:rotate(180deg)}
.calibration-option[open]>summary{margin-bottom:12px}
.auto-form{width:min(100%,850px);display:grid;grid-template-columns:minmax(0,1fr) minmax(100px,140px) auto;align-items:end;gap:12px}
.reference-tools{width:100%;border-top:1px solid var(--line);padding-top:10px}.reference-tools summary{width:fit-content;cursor:pointer;color:var(--muted);font-size:13px}
.reference-content{padding-top:12px}.reference-content :deep(.real-references){margin:0 0 10px;border:0;padding:0}
.recent-jobs{min-width:0;padding:6px 0}
.recent-jobs summary{width:fit-content;cursor:pointer;color:var(--muted);font-size:13px}
.recent-jobs .job-heading{margin-top:8px}
.job-list{list-style:none;margin:0;padding:0}.job-list li{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 0;border-bottom:1px solid var(--line)}.job-list a{overflow-wrap:anywhere}.job-list .badge{flex-shrink:0}
@media(max-width:1100px){.auto-form{grid-template-columns:minmax(0,1fr) minmax(92px,auto)}.auto-form button{grid-column:1/-1;justify-self:start}}
@media(max-width:850px){.operation-body.with-preview{grid-template-columns:1fr;gap:14px}.scene-preview img{height:auto;aspect-ratio:16/9}}
@media(max-width:420px){.auto-form{grid-template-columns:1fr}}
</style>
