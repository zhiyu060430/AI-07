<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {ArrowRight,Box,ChevronDown,Layers,Plus,RefreshCw,SlidersHorizontal,Sparkles,X} from 'lucide-vue-next'
import {api,statusNames,time} from '../api'
import roomCover from '../assets/preset-covers/room.jpg'
import forestCover from '../assets/preset-covers/forest.jpg'
import industrialCover from '../assets/preset-covers/industrial.jpg'

type Reference={id:string;name:string;purpose:string;count:number}
type SceneTemplate={id:string;name:string;base_scenario:string;description:string;domain_m:number[];cell_size_m:number;cells:number}
const props=withDefaults(defineProps<{project:string;scenes:any[];runs:any[];samples:any[];canBuild?:boolean}>(),{canBuild:true})
const emit=defineEmits<{sample:[sample:any];samples:[run:string];sceneCreated:[scene:any]}>()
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
const showTemplateModal=ref(false),templates=ref<SceneTemplate[]>([]),templatesLoading=ref(false),templatesError=ref('')
const templateCategory=ref('all'),creatingTemplateId=ref(''),templateCreateError=ref('')
const realRuns=computed(()=>props.runs.filter(run=>run.route==='real'))
const scene=computed(()=>props.scenes.find(row=>row.id===sceneId.value))
const templateCategories=computed(()=>{
 const set=new Set(templates.value.map(t=>t.base_scenario).filter(Boolean))
 return ['all',...set]
})
const filteredTemplates=computed(()=>templateCategory.value==='all'?templates.value:templates.value.filter(t=>t.base_scenario===templateCategory.value))
const sceneJobs=computed(()=>jobs.value.filter(job=>['video','generate','editor','synthesis','detector-inference'].includes(job.kind)&&
 (job.payload.scene_id===sceneId.value||job.payload.scene_ids?.includes(sceneId.value))))
const hasNonFdsSuccess=computed(()=>sceneJobs.value.some(job=>job.status==='succeeded'&&(job.kind==='editor'||(job.kind==='video'&&job.payload.route!=='physics'))))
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
function editorUrl(tab:string|null,options:Record<string,string>={},targetSceneId=sceneId.value){
 return `/scene-editor/?${new URLSearchParams({project:props.project,scene:targetSceneId,...(tab?{tab}:{}),...options})}`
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
async function loadTemplates(){
 if(templates.value.length||templatesLoading.value)return
 templatesLoading.value=true;templatesError.value=''
 try{
  const catalog=await api(`/projects/${props.project}/scene-editor/catalog`)
  if(active)templates.value=catalog.templates??[]
 }catch(e){if(active)templatesError.value=(e as Error).message}
 finally{if(active)templatesLoading.value=false}
}
function openTemplateModal(){
 showTemplateModal.value=true
 templateCreateError.value=''
 void loadTemplates()
}
async function createFromTemplate(template:SceneTemplate,openEditor:boolean){
 if(creatingTemplateId.value)return
 creatingTemplateId.value=template.id;templateCreateError.value=''
 try{
  const created=await api(`/projects/${props.project}/scene-editor/templates/${encodeURIComponent(template.id)}`,'POST')
  emit('sceneCreated',created)
  sceneId.value=created.id
  showTemplateModal.value=false
  if(openEditor){
   location.assign(editorUrl(null,{reference_mode:'independent'},created.id))
  }
 }catch(e){templateCreateError.value=(e as Error).message}
 finally{creatingTemplateId.value=''}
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
    <div class="panel-heading">
     <div class="panel-title-group">
      <span class="step-pill">STEP 01</span>
      <div>
       <h2 id="condition-heading">场景搭建与物理仿真</h2>
       <p class="panel-desc">选择已有场景或从预设模板新建，在 3D 编辑器中完成布景、火源放置与物理仿真求解。</p>
      </div>
     </div>
     <div class="panel-heading-right">
      <span v-if="scene?.config.editor_scene" class="rev-tag">第 {{scene.config.editor_scene.revision}} 版</span>
      <button v-if="canBuild" type="button" class="secondary small" @click="openTemplateModal"><Plus :size="14"/>从预设新建场景</button>
     </div>
    </div>
    <div class="operation-body" :class="{'with-preview':scenePreview||source}">
     <div class="scene-controls">
     <label class="workbench-field">
      <span>当前场景</span>
      <select v-model="sceneId" :disabled="!scenes.length">
       <option v-if="!scenes.length" value="">暂无场景，请先从预设新建</option>
       <option v-for="row in scenes" :key="row.id" :value="row.id">{{row.name}}</option>
      </select>
     </label>
     <div class="actions">
      <a v-if="scene" class="primary editor-launch" :href="editorUrl(null,{reference_mode:'independent'})"><Box :size="15"/>进入 3D 场景编辑器 <ArrowRight :size="15"/></a>
      <button v-else type="button" class="primary editor-launch" disabled><Box :size="15"/>进入 3D 场景编辑器</button>
      <a v-if="scene" class="secondary" :href="editorUrl('render',{reference_mode:'independent'})"><SlidersHorizontal :size="14"/>配置仿真参数</a>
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
       <a v-if="source" class="text-button" :href="jobLink(source.id)">查看仿真回放 <ArrowRight :size="14"/></a>
      </div>
     </div>
    </div>
   </section>

   <section class="workbench-panel" aria-labelledby="synthesis-heading">
    <div class="panel-heading">
     <div class="panel-title-group">
      <span class="step-pill">STEP 02</span>
      <div>
       <h2 id="synthesis-heading">复用物理场批量合成</h2>
       <p class="panel-desc">复用步骤 01 已完成的 FDS 物理场工况，无需重算物理场即可组合天气、机位、曝光与扩散增强，批量产出带框训练数据。</p>
      </div>
     </div>
    </div>
    <div class="operation-body" :class="{'with-preview':source}">
     <div class="synthesis-controls">
    <label class="workbench-field">
     <span>来源 FDS 工况</span>
     <select v-model="sourceId" :disabled="!sources.length">
      <option v-if="!sources.length" value="">{{jobsLoading?'正在读取工况…':error?'工况读取失败':solving?'FDS 仿真正在运行…':'暂无可用的 FDS 物理场工况'}}</option>
      <option v-for="job in sources" :key="job.id" :value="job.id">{{job.payload.name}} · {{time(job.created)}}</option>
     </select>
    </label>
    <div class="actions">
     <a v-if="source" class="secondary synthesis-launch" :href="editorUrl('synthesis',{reference_mode:'independent',job:source.id})"><Sparkles :size="15"/>去编辑器配置合成批次 <ArrowRight :size="15"/></a>
     <button v-else type="button" class="secondary synthesis-launch" disabled><Sparkles :size="15"/>去编辑器配置合成批次</button>
     <a v-if="!source&&solving" class="text-button" :href="jobLink(solving.id)">查看仿真进度 <ArrowRight :size="14"/></a>
     <button v-else-if="!source&&error" type="button" class="text-button" @click="refresh">重试读取工况</button>
    </div>
    <p v-if="!source&&!jobsLoading&&!solving&&scene" class="context-note fds-tip">
     <template v-if="hasNonFdsSuccess">当前场景已有写实 Blender 渲染结果，但多条件批量合成需复用 FDS 物理场。请在「配置仿真参数」中选择「FDS 物理场」运行一次仿真。</template>
     <template v-else>完成当前场景的 FDS 物理场仿真后，即可在此复用物理场批量合成训练数据。</template>
    </p>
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

  <div v-if="showTemplateModal" class="template-backdrop" role="dialog" aria-modal="true" aria-labelledby="template-modal-title" @click.self="showTemplateModal=false">
   <div class="template-modal">
    <header class="template-modal-head">
     <div>
      <h2 id="template-modal-title"><Layers :size="18"/>从预设模板新建场景</h2>
      <p>选择一个基础场景模板创建副本，创建后可在 3D 编辑器中自由增删物体、移动火源与调整机位。</p>
     </div>
     <button type="button" class="icon-button" aria-label="关闭弹窗" @click="showTemplateModal=false"><X :size="18"/></button>
    </header>
    <div class="template-filter-bar" role="tablist" aria-label="模板分类">
     <button v-for="cat in templateCategories" :key="cat" type="button" role="tab" :aria-selected="templateCategory===cat" :class="{active:templateCategory===cat}" @click="templateCategory=cat">{{cat==='all'?'全部预设':cat}}</button>
    </div>
    <p v-if="templatesError||templateCreateError" class="message error" role="alert">{{templatesError||templateCreateError}}</p>
    <div v-if="templatesLoading" class="template-loading" role="status">正在加载预设场景模板…</div>
    <div v-else class="template-grid">
     <article v-for="tpl in filteredTemplates" :key="tpl.id" class="template-card">
      <div class="template-cover">
       <img v-if="covers[tpl.base_scenario]" :src="covers[tpl.base_scenario]" :alt="tpl.name" loading="lazy">
       <span class="template-badge">{{tpl.base_scenario}}</span>
      </div>
      <div class="template-body">
       <h3>{{tpl.name}}</h3>
       <p>{{tpl.description}}</p>
       <div class="template-meta">
        <span>计算域 {{tpl.domain_m.join('×')}} m</span>
        <span>推荐网格 {{tpl.cell_size_m}} m</span>
       </div>
       <div class="template-actions">
        <button type="button" class="primary small" :disabled="Boolean(creatingTemplateId)" @click="createFromTemplate(tpl,true)">{{creatingTemplateId===tpl.id?'创建中…':'创建并编辑'}}</button>
        <button type="button" class="secondary small" :disabled="Boolean(creatingTemplateId)" @click="createFromTemplate(tpl,false)">仅创建</button>
       </div>
      </div>
     </article>
    </div>
   </div>
  </div>
 </div>
</template>

<style scoped>
.dataset-workflow{display:grid;gap:16px}
.workbench-panels{display:grid;gap:18px;min-width:0}
.workbench-panel{display:grid;gap:18px;min-width:0;padding:clamp(18px,2.2vw,28px);border:1px solid var(--line-2);border-radius:14px;background:var(--surface);box-shadow:var(--card-shadow)}
.panel-heading{display:flex;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;gap:12px 16px}
.panel-title-group{display:flex;align-items:flex-start;gap:12px;min-width:0;flex:1}
.step-pill{display:inline-flex;align-items:center;justify-content:center;padding:4px 9px;border-radius:6px;background:var(--soft);color:var(--orange);font-size:11px;font-weight:700;letter-spacing:.08em;white-space:nowrap;margin-top:3px}
.panel-heading h2{margin:0;font-size:19px;line-height:1.35}
.panel-desc{margin:4px 0 0;font-size:13px;color:var(--muted);line-height:1.55;max-width:68ch}
.panel-heading-right{display:flex;align-items:center;gap:10px;flex-shrink:0}
.rev-tag{padding:3px 9px;border-radius:99px;background:var(--surface-2);color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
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
.scene-preview{position:relative;min-width:0;margin:0;border-radius:9px;overflow:hidden;background:var(--sidebar)}
.scene-preview img{display:block;width:100%;height:clamp(160px,16vw,224px);object-fit:cover}
.scene-preview figcaption{position:absolute;inset:auto auto 9px 10px;max-width:calc(100% - 20px);padding:4px 8px;border-radius:4px;background:rgba(32,24,19,.84);color:#fff;font-size:11.5px}
.workbench-field,.auto-form label{display:grid;min-width:0;gap:6px;font-size:13px}
.workbench-field>span{font-weight:600;color:var(--ink)}
.workbench-field select,.auto-form select,.auto-form input{width:100%;min-width:0}
.editor-launch{background:var(--grad);color:#fff}
.editor-launch:hover:not(:disabled){filter:brightness(1.05)}
.synthesis-launch:not(:disabled){background:var(--surface-2);color:var(--ink);border:1px solid var(--line)}
.synthesis-launch:hover:not(:disabled){background:#efe0ca;border-color:#d8c4a6}
.fds-tip{margin:0;padding:10px 12px;border-radius:8px;background:var(--soft);color:var(--muted);font-size:12.5px;line-height:1.6}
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
.actions,.job-heading{display:flex;align-items:center;flex-wrap:wrap;gap:10px 12px}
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

.template-backdrop{position:fixed;inset:0;z-index:80;background:rgba(36,26,18,.52);backdrop-filter:blur(4px);display:grid;place-items:center;padding:24px}
.template-modal{width:min(960px,100%);max-height:min(84vh,780px);display:flex;flex-direction:column;gap:16px;padding:24px;border-radius:16px;background:var(--surface);box-shadow:0 24px 64px rgba(32,20,10,.32);overflow:hidden}
.template-modal-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px}
.template-modal-head h2{display:flex;align-items:center;gap:8px;margin:0;font-size:19px}
.template-modal-head p{margin:4px 0 0;font-size:13px;color:var(--muted)}
.template-filter-bar{display:flex;flex-wrap:wrap;gap:8px;border-bottom:1px solid var(--line);padding-bottom:12px}
.template-filter-bar button{padding:6px 13px;border-radius:99px;background:var(--surface-2);color:var(--muted);font-size:12.5px;font-weight:600;transition:background var(--t-fast) var(--ease),color var(--t-fast) var(--ease)}
.template-filter-bar button:hover{color:var(--ink)}
.template-filter-bar button.active{background:var(--orange);color:#fff}
.template-loading{padding:40px 16px;text-align:center;color:var(--muted);font-size:13.5px}
.template-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;overflow-y:auto;padding-right:4px}
.template-card{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:12px;background:var(--paper);overflow:hidden;transition:border-color var(--t-fast) var(--ease),box-shadow var(--t-fast) var(--ease)}
.template-card:hover{border-color:#d8b892;box-shadow:0 8px 20px rgba(150,90,40,.12)}
.template-cover{position:relative;height:112px;background:var(--sidebar);overflow:hidden}
.template-cover img{width:100%;height:100%;object-fit:cover;display:block}
.template-badge{position:absolute;top:8px;left:8px;padding:3px 8px;border-radius:99px;background:rgba(32,24,19,.8);color:#fff;font-size:11px;font-weight:600}
.template-body{display:flex;flex-direction:column;gap:8px;padding:14px;flex:1}
.template-body h3{margin:0;font-size:14.5px;font-weight:650;color:var(--ink)}
.template-body p{margin:0;font-size:12.5px;color:var(--muted);line-height:1.55;flex:1}
.template-meta{display:flex;flex-wrap:wrap;gap:6px 12px;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums;padding-top:4px;border-top:1px dashed var(--line)}
.template-actions{display:flex;gap:8px;margin-top:4px}
.template-actions .primary{flex:1}

@media(max-width:1100px){.auto-form{grid-template-columns:minmax(0,1fr) minmax(92px,auto)}.auto-form button{grid-column:1/-1;justify-self:start}}
@media(max-width:850px){.operation-body.with-preview{grid-template-columns:1fr;gap:14px}.scene-preview img{height:auto;aspect-ratio:16/9}.template-backdrop{padding:12px}.template-modal{padding:18px}}
@media(max-width:420px){.auto-form{grid-template-columns:1fr}}
</style>
