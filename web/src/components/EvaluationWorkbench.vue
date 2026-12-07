<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {ArrowRight,Flame,Scan} from 'lucide-vue-next'
import {api,time,statusNames} from '../api'
import FlameMotionEvidence from './FlameMotionEvidence.vue'
import {detectorVerdict,distributionDelta,evaluationResultPages,fidBatchSelections,type FidSelection} from './experimentSummary'
const props=defineProps<{project:string;runs:any[];versions:any[];experiments:any[];jobs:any[];samples?:any[];busy:boolean;execute:(path:string,data:any)=>Promise<any>}>()
const emit=defineEmits<{import:[];review:[];job:[id:string];versions:[runId?:string]}>()
const tab=ref(location.hash==='#evaluation/detector'?'detector':'distribution'),synthetic=ref(''),selection=ref<FidSelection|''>('')
const query=new URLSearchParams(location.search)
const focusedExperiment=ref(query.get('experiment')??'')
const references=ref<any[]>([]),realInputId=ref(query.get('reference')||''),referenceDetail=ref<any>(null)
const loadingReferences=ref(true),referenceError=ref('')
const caps=ref<any>({weights:[]})
const developmentExclusions=computed(()=>({
 hashes:new Set<string>(caps.value.fid_development_exclusions?.hashes??[]),
 groups:new Set<string>(caps.value.fid_development_exclusions?.groups??[]),
}))
const eligibleReferences=computed(()=>references.value.filter(r=>r.count>=2&&(
 r.purpose==='holdout'||!(r.image_sha256??[]).some((hash:string)=>developmentExclusions.value.hashes.has(hash))
  &&!(r.groups??[]).some((group:string)=>developmentExclusions.value.groups.has(group))
)))
const holdoutReferences=computed(()=>eligibleReferences.value.filter(r=>r.purpose==='holdout'))
const calibrationReferences=computed(()=>eligibleReferences.value.filter(r=>r.purpose==='calibration'))
const selectedReference=computed(()=>eligibleReferences.value.find(r=>r.id===realInputId.value))
const realBatches=computed(()=>{
 const hashes=new Set<string>(references.value.filter(r=>r.purpose==='holdout').flatMap(r=>r.image_sha256??[]))
 const groups=new Set<string>(references.value.filter(r=>r.purpose==='holdout').flatMap(r=>r.groups??[]))
 const detector=developmentExclusions.value
 return props.runs.filter(run=>run.route==='real').flatMap(run=>{
  const images=(props.samples??[]).filter(s=>s.run_id===run.id&&s.review_status==='approved'&&s.boxes?.length
   &&!detector.hashes.has(s.sha256)&&!detector.groups.has(s.group_id))
  if(images.some(image=>groups.has(image.group_id))||!fidBatchSelections(images,hashes).length)return []
  return [{id:run.id,name:run.name,count:images.length,images}]
 })
})
const selectedRealBatch=computed(()=>realBatches.value.find(r=>r.id===realInputId.value))
const selectedInput=computed(()=>selectedReference.value??selectedRealBatch.value)
const hasRealInput=computed(()=>eligibleReferences.value.length>0||realBatches.value.length>0)
const realReady=computed(()=>Boolean(selectedReference.value?referenceDetail.value:selectedRealBatch.value))
const realPreviewImages=computed(()=>(referenceDetail.value?.samples??selectedRealBatch.value?.images??[]).slice(0,4))
const intent=computed(()=>selectedReference.value?.purpose==='holdout'?'acceptance':'calibration')
const referenceSetupUrl=computed(()=>`/?${new URLSearchParams({project:props.project,prepare:'reference'})}#simulation`)
const referenceSyntheticImages=computed(()=>(props.samples||[]).filter(s=>s.run_id===synthetic.value&&s.review_status==='approved'&&s.boxes.length&&(selection.value==='all'||(selection.value==='enhanced'?s.source==='diffusion':s.source!=='diffusion'))).slice(0,4))
watch(()=>selectedReference.value?.id,async(id,_previous,onCleanup)=>{
 let active=true
 onCleanup(()=>{active=false})
 referenceDetail.value=null
 referenceError.value=''
 if(!id)return
 try{const detail=await api(`/projects/${props.project}/references/${id}`);if(active)referenceDetail.value=detail}
 catch(e){if(active)referenceError.value=(e as Error).message}
},{immediate:true})
const realVersion=ref(query.get('real_version')??''),syntheticVersion=ref(query.get('synthetic_version')??''),epochs=ref(5),weights=ref('yolo11n.pt'),physical=ref<any>({}),fileError=ref(''),timing=ref<any>(null)
const realFraction=ref(query.get('real_fraction')==='1'?1:.25),syntheticFraction=ref<number|null>(.1),trainingSeed=ref(42)
const detectionSize=ref(384)
const evaluationSplit=ref('val')
const comparisonGroups=[{id:'baseline',label:'A'},{id:'augmented',label:'B'}]
const syntheticSelection=ref('raw')
const syntheticModes:Record<string,string>={raw:'基础渲染',all:'全部已审核合成图',background:'基础渲染＋背景增强',flame:'基础渲染＋火焰重绘'}
const modeLabels:Record<string,string>={tuned:'调参后合成',trial:'调参或合成预览',other:'其他合成'}
const modeFor=(id:string)=>caps.value.synthetic_modes?.[id]??'other'
const syntheticRuns=computed(()=>{
 const hashes=new Set<string>(selectedReference.value?.image_sha256??selectedRealBatch.value?.images.map((image:any)=>image.sha256)??[])
 const byRun=new Map<string,any[]>()
 for(const sample of props.samples??[]){
  if(!byRun.has(sample.run_id))byRun.set(sample.run_id,[])
  byRun.get(sample.run_id)!.push(sample)
 }
 const versions=(caps.value.fid_versions??[]).map((v:any)=>({...v,frozen:true,choices:fidBatchSelections(v.images,hashes)}))
 const batches=props.runs.filter(r=>r.route==='physics'&&modeFor(r.id)!=='trial')
  .map(r=>({...r,frozen:false,choices:fidBatchSelections(byRun.get(r.id)??[],hashes)}))
 return [...versions,...batches].filter(r=>r.choices.length)
})
watch(syntheticRuns,rows=>{
 if(rows.some(row=>row.id===synthetic.value))return
 const requested=rows.find(row=>row.id===query.get('synthetic_version'))
 synthetic.value=requested?.id??(rows.length===1?rows[0].id:'')
},{immediate:true})
const selectedSyntheticRun=computed(()=>syntheticRuns.value.find(r=>r.id===synthetic.value))
const batchChoices=computed(()=>selectedSyntheticRun.value?.choices??[])
const frozenFid=computed(()=>selectedSyntheticRun.value?.frozen)
watch(()=>[synthetic.value,batchChoices.value] as const,([id,choices],previous)=>{
 if(id!==previous?.[0]||!choices.some((choice:any)=>choice.id===selection.value)){
  const fullVersion=frozenFid.value&&choices.find((choice:any)=>choice.id==='all')
  selection.value=(fullVersion||choices[0])?.id??''
 }
},{immediate:true})
const currentChoice=computed(()=>batchChoices.value.find((choice:any)=>choice.id===selection.value))
const dims=computed(()=>Math.min(selectedInput.value?.count??0,currentChoice.value?.count??0)>2048?2048:64)
const isSelectedFid=(snapshot:any)=>Boolean(realInputId.value&&synthetic.value&&
 (snapshot?.real_reference?.id??snapshot?.real_run)===realInputId.value&&
 (snapshot?.synthetic_version?.id??snapshot?.synthetic_run)===synthetic.value&&snapshot?.selection===selection.value)
const published=computed(()=>props.versions.filter(v=>v.status==='published'))
const publishedRealVersions=computed(()=>published.value.filter(v=>props.runs.find(r=>r.id===v.run_id)?.route==='real'))
const realVersions=computed(()=>publishedRealVersions.value.filter(v=>{
 const splits=v.result?.splits
 return splits?.train>0&&splits?.val>0&&splits?.test>0
}))
const unpublishedRealBatches=computed(()=>{
 const versioned=new Set(publishedRealVersions.value.flatMap(v=>[v.run_id,...(v.result?.scene_selection?.source_run_ids??[])]))
 const approved=new Map<string,{count:number;groups:Set<string>}>()
 for(const sample of props.samples??[]){
  if(sample.source!=='real'||sample.review_status!=='approved'||versioned.has(sample.run_id))continue
  const batch=approved.get(sample.run_id)??{count:0,groups:new Set<string>()}
  batch.count++
  batch.groups.add(sample.group_id)
  approved.set(sample.run_id,batch)
 }
 return props.runs.flatMap(run=>{
  const batch=approved.get(run.id)
  return batch?[{id:run.id,name:run.name,count:batch.count,groupCount:batch.groups.size}]:[]
 })
})
const syntheticVersions=computed(()=>published.value.filter(v=>!v.result.superseded_by&&props.runs.find(r=>r.id===v.run_id)?.route==='physics'))
const selectedRealVersion=computed(()=>realVersions.value.find(v=>v.id===realVersion.value))
const selectedSyntheticVersion=computed(()=>syntheticVersions.value.find(v=>v.id===syntheticVersion.value))
const realSplits=computed(()=>selectedRealVersion.value?.result.splits)
const detectorPath=computed(()=>`/projects/${props.project}/evaluations/detector-comparisons`)
const detectorRequest=computed(()=>({real_version:realVersion.value,synthetic_version:syntheticVersion.value,
 weights:weights.value,epochs:epochs.value,batch:4,imgsz:detectionSize.value,seed:trainingSeed.value,
 real_fraction:realFraction.value,synthetic_fraction:syntheticFraction.value,
 synthetic_selection:syntheticSelection.value,evaluation_split:evaluationSplit.value}))
const trainingPreview=ref<any>(null), trainingPreviewError=ref(''), trainingPreviewBusy=ref(false)
watch(detectorRequest,async (request,_,onCleanup)=>{
 let current=true
 onCleanup(()=>{current=false})
 trainingPreview.value=null
 trainingPreviewError.value=''
 trainingPreviewBusy.value=false
 if(!request.real_version||!request.synthetic_version)return
 trainingPreviewBusy.value=true
 try{
  const result=await api(detectorPath.value,'POST',{...request,preview:true})
  if(current)trainingPreview.value=result
 }catch(e){if(current)trainingPreviewError.value=(e as Error).message}
 finally{if(current)trainingPreviewBusy.value=false}
})
function groupName(id:string){return props.jobs.find(j=>j.id===id)?.payload?.name||id.slice(0,12)}
function detectorVersion(record:any,side:'real'|'synthetic'){
 const lineage=record.result.lineage
 const payload=props.jobs.find(job=>job.id===record.id)?.payload
 const submitted=record.data_versions?.[side]
 const id=submitted?.id??lineage?.[`${side}_version`]??payload?.[`${side}_version`]
 const digest=lineage?.[`${side}_version_sha256`]
 return submitted?.name||props.versions.find(version=>version.id===id)?.name
  ||(digest&&props.versions.find(version=>version.result?.manifest_sha256===digest)?.name)
  ||id||'历史记录未保存版本'
}
function detectorScoringSet(record:any){
 const split=record.result.spec?.evaluation_split
 if(split!=='val'&&split!=='test')return '历史记录未保存评分集'
 const count=record.result.lineage?.counts?.[split]
 return `${split==='val'?'开发验证集':'独立测试集'}${typeof count==='number'?` · ${count} 张`:''}`
}
function fidBatchName(snapshot:any,side:'real'|'synthetic'){
 const id=snapshot?.[`${side}_run`]
 return snapshot?.[`${side}_run_name`]||props.runs.find(run=>run.id===id)?.name||id||'历史记录未保存来源'
}
// The experiments API returns the newest records first.
const results=computed(()=>props.experiments.filter(e=>tab.value==='distribution'?e.kind==='fid':tab.value==='detector'?['detector-pair','detection'].includes(e.kind):e.kind==='physical'))
function matchesDetectorVersions(record:any){
 const realHash=selectedRealVersion.value?.result?.manifest_sha256
 const syntheticHash=selectedSyntheticVersion.value?.result?.manifest_sha256
 return Boolean(realHash&&syntheticHash&&record.result.lineage?.real_version_sha256===realHash&&record.result.lineage?.synthetic_version_sha256===syntheticHash)
}
const resultPages=computed(()=>evaluationResultPages(results.value))
const resultPage=ref(1)
const currentResultPage=computed(()=>resultPages.value[resultPage.value-1])
const currentResults=computed(()=>currentResultPage.value?.records??[])
const focusedResultIndex=computed(()=>focusedExperiment.value
 ? resultPages.value.findIndex(page=>page.records.some(record=>record.id===focusedExperiment.value)) : -1)
const distributionResults=ref<HTMLElement|null>(null)
watch([tab,()=>resultPages.value[0]?.id,focusedResultIndex],([nextTab,nextFirst,focused],previous)=>{
 if(focused>=0)resultPage.value=focused+1
 else if(nextTab!==previous?.[0]||nextFirst!==previous?.[1])resultPage.value=1
},{immediate:true})
watch(()=>resultPages.value.length,count=>{resultPage.value=Math.min(resultPage.value,Math.max(1,count))})
watch(()=>currentResultPage.value?.id,()=>{distributionResults.value?.scrollTo(0,0)},{flush:'post'})
function selectTab(nextTab:string){
 if(tab.value===nextTab)return
 focusedExperiment.value=''
 tab.value=nextTab
}
function changeResultPage(offset:number){
 focusedExperiment.value=''
 resultPage.value+=offset
}
const baselineId=ref(''),candidateId=ref('')
const fidRecords=computed(()=>props.experiments.filter(e=>e.kind==='fid'&&
 String(e.result.metric).startsWith('FID-')&&e.result.evaluation_snapshot?.real_reference?.sha256&&
 (!realInputId.value||e.result.evaluation_snapshot.real_reference.id===realInputId.value)))
const baseline=computed(()=>fidRecords.value.find(e=>e.id===baselineId.value))
const candidate=computed(()=>fidRecords.value.find(e=>e.id===candidateId.value))
const baselineRecords=computed(()=>fidRecords.value.filter(e=>fidRecords.value.some(other=>distributionDelta(e,other)!==null)))
const candidateRecords=computed(()=>fidRecords.value.filter(e=>distributionDelta(baseline.value,e)!==null))
const fidDelta=computed(()=>distributionDelta(baseline.value,candidate.value))
watch(realInputId,()=>{baselineId.value='';candidateId.value=''})
watch(baselineId,()=>{candidateId.value=''})
const relevant=computed(()=>props.jobs.filter(j=>j.kind==='detector-pair').slice(0,3))
const fidJobs=computed(()=>props.jobs.filter(j=>j.kind==='fid'&&['queued','running','succeeded'].includes(j.status)).slice(0,3))
const metrics=[{key:'mAP50',name:'mAP50',hint:'框住火且重叠过半才算对——最常用的检出精度'},{key:'mAP50_95',name:'mAP50–95',hint:'定位更严：框要贴得更准才算对'},{key:'precision',name:'Precision 查准',hint:'模型喊"有火"时真是火的比例（误报越少越高）'},{key:'recall',name:'Recall 查全',hint:'真实的火被发现的比例（漏检越少越高）'}]
const tabs=[{id:'distribution',q:'分布相似度'},{id:'detector',q:'检测收益'},{id:'physical',q:'物理误差'}]
async function loadCapabilities(){try{caps.value=await api(`/projects/${props.project}/evaluations/capabilities`)}catch(e){fileError.value=(e as Error).message}}
watch(()=>[props.runs.map(run=>run.id).join(','),props.versions.map(v=>v.id+':'+v.status+':'+(v.result?.superseded_by?.id??'')).join(',')],loadCapabilities,{immediate:true})
onMounted(async()=>{try{timing.value=await api(`/projects/${props.project}/timing`)}catch{timing.value=null}})
onMounted(async()=>{
 try{
  references.value=await api(`/projects/${props.project}/references`)
 }catch(e){referenceError.value=(e as Error).message}
 finally{
  if(!selectedInput.value){
   const choices=[...eligibleReferences.value,...realBatches.value]
   realInputId.value=choices.length===1?choices[0].id:''
  }
  loadingReferences.value=false
 }
})
async function submit(){
 if(tab.value==='distribution'){
  if(!realReady.value||!currentChoice.value)return
  const real=selectedReference.value?{reference_id:selectedReference.value.id}:{real_run:selectedRealBatch.value?.id}
  await props.execute(`/projects/${props.project}/evaluations/distribution`,{...real,intent:intent.value,positive_only:true,
   ...(frozenFid.value?{synthetic_version:synthetic.value}:{synthetic_run:synthetic.value}),selection:currentChoice.value.id,dims:dims.value,metric:'fid',views:['whole','flame']})
 }else if(tab.value==='detector'){
  if(detBlocked.value||!trainingPreview.value)return
  await props.execute(detectorPath.value,detectorRequest.value)
 }
 else await props.execute(`/projects/${props.project}/experiments`,{kind:'physical',...physical.value})
}
async function read(event:Event,key:string){try{const f=(event.target as HTMLInputElement).files?.[0];if(f)physical.value[key]=JSON.parse(await f.text());fileError.value=''}catch{fileError.value='JSON文件格式不正确'}}
async function singleEvaluation(){await props.execute(`/projects/${props.project}/experiments`,{kind:'detection',truth:physical.value.truth,predictions:physical.value.predictions})}
const percent=(x:number)=>`${(x*100).toFixed(2)}%`
const delta=(x:number)=>`${x>0?'+':''}${x.toFixed(2)} 个百分点`
const selectionNames:Record<string,string>={raw:'基础渲染图',enhanced:'扩散增强图',all:'原图＋增强图'}
const fidImageSourceNames:Record<string,string>={
 fds_openvdb_volume:'FDS 三维场',original_mantaflow_not_fds:'Blender Mantaflow',
 fds_hrr_driven_mantaflow_proxy:'FDS 热释放率代理',diffusion:'扩散增强',
 blender:'Blender 渲染',classical_photometric:'图像增强'
}
function fidImageSources(counts:Record<string,number>){
 return Object.entries(counts).map(([source,count])=>`${fidImageSourceNames[source]??source} ${count} 张`).join(' · ')
}
function fidLabel(e:any){
 const snapshot=e.result.evaluation_snapshot
 return `${snapshot.real_reference.name} · ${snapshot.view==='flame'?'火焰区域':'整图'} · ${e.result.metric} ${e.result.value.toFixed(2)} · ${time(e.created)}`
}
const detBlocked=computed(()=>{
 if(!selectedRealVersion.value)return realVersions.value.length?'请选择真实数据版本':'请先发布一个真实数据版本。'
 if(!syntheticVersions.value.some(v=>v.id===syntheticVersion.value))return syntheticVersions.value.length?'请选择合成数据版本':'请先发布一个合成数据版本。'
 if(realSplits.value?.train===0)return '所选真实版本的训练集为空。'
 if(realSplits.value?.[evaluationSplit.value]===0)return '所选真实版本在这个评分集合中没有样本。'
 return caps.value.weights.includes(weights.value)?'':'请选择已安装的检测初始权重。'
})
</script>
<template>
 <section v-if="timing&&(timing.scratch||timing.candidate)" class="timing-card" aria-label="标注成本对照">
  <div class="section-heading"><h2>标注工时</h2><span class="quiet-label">样本页框选审核时自动计时</span></div>
  <div class="timing-rows">
   <div v-if="timing.scratch" class="timing-row"><span class="timing-mode">从零手画</span><strong>{{timing.scratch.mean_active_s_per_sample}} 秒/张</strong><small>{{timing.scratch.count}} 张 · 合计 {{Math.round(timing.scratch.total_active_s/60)}} 分钟</small></div>
   <div v-if="timing.candidate" class="timing-row"><span class="timing-mode">修订自动候选框</span><strong>{{timing.candidate.mean_active_s_per_sample}} 秒/张</strong><small>{{timing.candidate.count}} 张 · 合计 {{Math.round(timing.candidate.total_active_s/60)}} 分钟</small></div>
  </div>
  <p class="context-note">记录每次标注审核的实际有效操作时长（超过 15 秒无操作自动暂停）。</p>
 </section>
 <div class="tabs" role="group" aria-label="评价类型"><button v-for="t in tabs" :key="t.id" :aria-pressed="tab===t.id" :class="{active:tab===t.id}" @click="selectTab(t.id)"><span class="tab-q">{{t.q}}</span></button></div>
 <div class="evaluation-layout" :class="{'distribution-layout':tab==='distribution'}">
  <section class="form-panel">
   <template v-if="tab==='distribution'">
    <h2>图像分布 FID 对比</h2>
    <p class="plain-note">对比真实与合成有火图在整图与火焰局部的特征分布差异。</p>
    <form class="stacked-form" @submit.prevent="submit">
     <label v-if="hasRealInput">真实数据
      <select v-model="realInputId" required>
       <option disabled value="">选择真实数据</option>
       <optgroup v-if="holdoutReferences.length" label="独立验收"><option v-for="r in holdoutReferences" :key="r.id" :value="r.id">{{r.name}} · {{r.count}} 张</option></optgroup>
       <optgroup v-if="calibrationReferences.length" label="开发参照"><option v-for="r in calibrationReferences" :key="r.id" :value="r.id">{{r.name}} · {{r.count}} 张</option></optgroup>
       <optgroup v-if="realBatches.length" label="已审核批次 · 开发对比"><option v-for="r in realBatches" :key="r.id" :value="r.id">{{r.name}} · {{r.count}} 张有火图</option></optgroup>
      </select>
     </label>
     <p v-else-if="loadingReferences" class="context-note" role="status">正在读取真实参照…</p>
     <div v-if="!loadingReferences&&!hasRealInput" class="blocked-hint">
      先导入真实图并审核至少 2 张有火图。
      <button type="button" class="text-button" @click="emit('import')">导入真实数据 <ArrowRight :size="14"/></button>
     </div>
     <p v-else-if="!loadingReferences&&!referenceError&&!holdoutReferences.length" class="context-note">
      开发对比自动排除已发布检测版本的验证、测试来源。独立验收需<a :href="referenceSetupUrl">冻结独立真实参照</a>。
     </p>
     <label v-if="syntheticRuns.length">合成数据
      <select v-model="synthetic" required>
       <option disabled value="">选择合成版本或批次</option>
       <option v-for="run in syntheticRuns" :key="run.id" :value="run.id">{{run.name}}{{run.frozen?' · 已发布版本':modeFor(run.id)==='tuned'?' · 调参后':''}} · {{run.choices.at(-1)?.count}} 张可用</option>
      </select>
     </label>
     <div v-else class="blocked-hint">所选参照的对比批次需要至少 2 张已审核、与真实参照无重复的合成有火图。<button type="button" class="text-button" @click="emit('review')">去审核合成样本 <ArrowRight :size="14"/></button></div>
     <label v-if="batchChoices.length>1">参与对比的合成图
      <select v-model="selection"><option v-for="choice in batchChoices" :value="choice.id" :key="choice.id">{{selectionNames[choice.id]}} · {{choice.count}} 张</option></select>
     </label>
     <p v-if="selectedInput&&currentChoice" class="context-note">
      {{intent==='acceptance'?'独立验收':'开发对比'}} · 真实 {{selectedInput.count}} 张 · {{selectionNames[currentChoice.id]}} {{currentChoice.count}} 张 · FID-{{dims}}
      <template v-if="dims===64"> · 小样本结果用于诊断</template>
     </p>
     <p v-if="referenceError" role="alert" class="message error">{{referenceError}}</p>
     <button v-if="hasRealInput&&syntheticRuns.length" class="primary" :disabled="busy||!realReady||!currentChoice">{{busy?'正在准备评价样本…':'计算 FID'}}</button>
    </form>
    <div v-if="realReady&&currentChoice" class="reference-pair"><div><h3>真实样本</h3><img v-for="s in realPreviewImages" :key="s.sample_id" :src="s.url" :alt="s.sample_id"></div><div v-if="frozenFid"><h3>合成版本</h3><p class="context-note">使用冻结版本中的 {{currentChoice.count}} 张已审核图片。</p></div><div v-else><h3>已审核合成样本</h3><img v-for="s in referenceSyntheticImages" :key="s.sample_id" :src="s.url" :alt="s.sample_id"></div></div>
    <FlameMotionEvidence v-if="selectedReference&&jobs.some(job=>job.kind==='video'&&job.status==='succeeded')" :key="project" :project="project" :reference="selectedReference" :intent="intent" :jobs="jobs" :experiments="experiments" :busy="busy" :execute="execute"/>
    <details v-if="baselineRecords.length" class="adv fid-comparison">
     <summary>FID 基线 / 改进版</summary>
     <div class="stacked-form">
      <label>基线 A<select v-model="baselineId"><option value="">选择基线记录</option><option v-for="e in baselineRecords" :key="e.id" :value="e.id">{{fidLabel(e)}}</option></select></label>
      <label v-if="candidateRecords.length">改进版 B<select v-model="candidateId"><option value="">选择同口径记录</option><option v-for="e in candidateRecords" :key="e.id" :value="e.id">{{fidLabel(e)}}</option></select></label>
      <p v-if="fidDelta!==null" class="fid-delta">A {{baseline.result.value.toFixed(2)}} · B {{candidate.result.value.toFixed(2)}} · B − A {{fidDelta>0?'+':''}}{{fidDelta.toFixed(2)}}</p>
     </div>
    </details>
    <button v-for="j in fidJobs" :key="j.id" class="evaluation-job" @click="emit('job',j.id)">{{j.payload.name}} · {{statusNames[j.status]||j.status}}</button>
   </template>
   <template v-else-if="tab==='detector'">
    <h2>真实 / 真实＋合成</h2>
    <p class="plain-note">两组使用相同训练预算，在同一真实数据切分上评分。</p>
    <form class="stacked-form" @submit.prevent="submit">
     <label>真实数据版本<select v-model="realVersion" required><option disabled value="">{{realVersions.length?'选择真实数据版本':'还没有真实数据版本'}}</option><option v-for="v in realVersions" :key="v.id" :value="v.id">{{v.name}} · {{v.result.count}}张</option></select></label>
     <p class="context-note">请选择已发布且包含训练、开发验证和独立测试集的真实版本。<button type="button" class="text-button" @click="emit('versions')">去版本与导出 <ArrowRight :size="14"/></button></p>
     <details v-if="unpublishedRealBatches.length" class="adv">
      <summary>待发布真实批次 · {{unpublishedRealBatches[0].name}} · {{unpublishedRealBatches[0].count}} 张已审核</summary>
      <ul>
       <li v-for="batch in unpublishedRealBatches" :key="batch.id">
        <strong>{{batch.name}}</strong> · {{batch.count}} 张 · {{batch.groupCount}} 个来源组
        <p class="context-note">{{batch.groupCount<3?'需补齐独立来源，三套划分至少需要 3 组。':'可前往预检训练、开发验证和独立测试的划分。'}}</p>
        <button type="button" class="text-button" @click="emit('versions',batch.id)">查看发布预检 <ArrowRight :size="14"/></button>
       </li>
      </ul>
     </details>
     <p v-if="realSplits" class="context-note">训练 {{realSplits.train}} 张 · 开发验证 {{realSplits.val}} 张 · 独立测试 {{realSplits.test}} 张</p>
     <label>合成数据版本<select v-model="syntheticVersion" required><option disabled value="">选择合成数据版本</option><option v-for="v in syntheticVersions" :key="v.id" :value="v.id">{{v.name}} · {{v.result.count}}张</option></select></label>
     <label>B 组合成样本<select v-model="syntheticSelection"><option v-for="(label,key) in syntheticModes" :key="key" :value="key">{{label}}</option></select></label>
     <label>评分数据<select v-model="evaluationSplit"><option value="val" :disabled="realSplits?.val===0">开发验证集</option><option value="test" :disabled="realSplits?.test===0">独立测试集</option></select></label>
     <p v-if="evaluationSplit==='test'" class="context-note">请使用已冻结的真实版本与已确定的训练设置。测试事件需与训练、开发验证事件分开。</p>
     <details class="adv"><summary>计算设置</summary>
      <label>初始权重<select v-model="weights" required><option v-for="w in caps.weights" :key="w" :value="w">{{w}}</option></select></label>
      <label>训练轮数<input v-model.number="epochs" type="number" min="1" max="50" required></label>
      <label>真实训练事件预算<select v-model.number="realFraction"><option :value=".25">约 25%</option><option :value="1">全部</option></select></label>
      <label>B 组训练配比<select v-model.number="syntheticFraction"><option :value=".1">替换 10% 的真实曝光</option><option :value=".3">替换 30% 的真实曝光</option><option :value="null">保留真实样本，再加入合成图</option></select></label>
      <p v-if="syntheticFraction===null" class="context-note">B 组保留选中的全部真实样本。A 组在相同训练步数下复用部分真实样本。</p>
      <label>训练种子<select v-model.number="trainingSeed"><option :value="42">42</option><option :value="84">84</option><option :value="126">126</option></select></label>
      <label>训练与评分输入尺寸<select v-model.number="detectionSize"><option :value="384">384 px</option><option :value="640">640 px</option></select></label>
      <p class="context-note">两组共用输入尺寸、轮数、批量和随机种子。用 A 组在开发验证集定置信度，两组评分时共用该值。</p>
     </details>
     <p v-if="trainingPreviewBusy" class="context-note" role="status">正在核对 B 组工况与样本</p>
     <p v-if="trainingPreviewError" class="message error" role="alert">{{trainingPreviewError}}</p>
     <div v-if="trainingPreview" class="context-note">
      <p v-if="trainingPreview.synthetic_image_sources">B 组合成样本池 · {{trainingPreview.counts.synthetic_train}} 张 · {{fidImageSources(trainingPreview.synthetic_image_sources)}}</p>
      <template v-if="trainingPreview.coverage">
       <p>评分数据 {{trainingPreview.coverage.scoring.groups}} 个来源组 · {{trainingPreview.coverage.scoring.negative}} 张无火图</p>
       <p>最大火焰框占画面比例（&lt;1% / 1–10% / 10–30% / ≥30%）</p>
       <p>真实训练 {{trainingPreview.coverage.real_train.scale_counts.join(' / ')}} · B 组合成曝光 {{trainingPreview.coverage.synthetic_train.scale_counts.join(' / ')}}</p>
      </template>
      <strong>B 组每轮的合成样本</strong>
      <ul><li v-for="g in trainingPreview.synthetic_groups" :key="g.group_id">{{groupName(g.group_id)}} · 可用 {{g.available}} 张 · 实抽 {{g.unique}} 张（{{g.exposures}} 次）</li></ul>
     </div>
     <p v-if="fileError" role="alert" class="message error">{{fileError}}</p>
     <button class="primary" :disabled="busy||!!detBlocked||!trainingPreview">{{busy?'正在提交…':'开始 A/B 对照训练'}}</button>
     <p v-if="detBlocked" class="blocked-hint">暂不可用：{{detBlocked}}</p>
    </form>
    <details v-if="tab==='detector'" class="adv"><summary>单次检测评分</summary>
     <form class="stacked-form" @submit.prevent="singleEvaluation"><label>人工真值 JSON<input type="file" accept=".json" required @change="read($event,'truth')"></label><label>预测结果 JSON<input type="file" accept=".json" required @change="read($event,'predictions')"></label><button class="secondary" :disabled="busy||!physical.truth||!physical.predictions">计算单次指标</button></form>
    </details>
    <button v-for="j in relevant" :key="j.id" class="evaluation-job" @click="emit('job',j.id)">{{j.payload.name}} · {{statusNames[j.status]||j.status}}<span v-if="j.result.error">{{j.result.error}}</span></button>
   </template>
   <template v-else>
    <h2>独立物理参照对比</h2>
    <p class="plain-note">上传两份 JSON（独立参照 + 仿真预测，含 quantity/unit/time_s/values），逐项给出误差。<b>不能用同一份仿真结果充当参照。</b></p>
    <form class="stacked-form" @submit.prevent="submit">
     <label>独立参照 JSON<input type="file" accept=".json" required @change="read($event,'reference')"></label>
     <label>仿真预测 JSON<input type="file" accept=".json" required @change="read($event,'prediction')"></label>
     <p v-if="fileError" role="alert" class="message error">{{fileError}}</p>
     <button class="primary" :disabled="busy||!physical.reference||!physical.prediction">计算物理误差</button>
    </form>
   </template>
  </section>
  <section class="result-side">
   <h2>结果</h2>
   <p v-if="focusedExperiment&&focusedResultIndex<0" class="context-note" role="status">未找到链接指向的评价记录。</p>
   <template v-if="tab==='detector'">
    <p v-if="!results.length" class="empty-inline">暂无检测评价结果。</p>
    <p v-else-if="selectedRealVersion&&selectedSyntheticVersion&&!results.some(matchesDetectorVersions)" class="context-note">所选真实与合成版本暂无对照结果。下方为已有记录。</p>
    <template v-for="e in currentResults" :key="e.id">
    <article v-if="e.kind==='detection'" class="experiment-record"><p class="quiet-label">{{time(e.created)}} · 单次检测评分 · 上传的真值与预测标注</p><p>AP50：{{e.result.AP50==null?'—':percent(e.result.AP50)}}；AP50–95：{{e.result.AP50_95==null?'—':percent(e.result.AP50_95)}}</p></article>
    <article v-else class="experiment-record">
     <div v-if="detectorVerdict(e).visible" class="verdict" :class="e.result.delta_pp.mAP50===0?'neutral':detectorVerdict(e).up?'up':'down'"><span class="verdict-word">mAP50</span><span class="verdict-sentence">{{e.result.delta_pp.mAP50===0?'两组持平':delta(e.result.delta_pp.mAP50)}}</span></div>
     <p v-if="typeof e.result.relative_gain==='number'" class="context-note">较仅真实组的 mAP50 相对变化 {{e.result.relative_gain>0?'+':''}}{{percent(e.result.relative_gain)}}</p>
     <dl class="result-inputs">
      <dt>真实版本</dt><dd>{{detectorVersion(e,'real')}}</dd>
      <dt>合成版本</dt><dd>{{detectorVersion(e,'synthetic')}}</dd>
      <dt>评分数据</dt><dd>{{detectorScoringSet(e)}}</dd>
     </dl>
     <p v-if="e.result.lineage?.coverage" class="context-note">评分数据 {{e.result.lineage.coverage.scoring.groups}} 个来源组 · {{e.result.lineage.coverage.scoring.negative}} 张无火图</p>
     <p class="quiet-label">{{time(e.created)}} · {{matchesDetectorVersions(e)?'所选数据版本':'历史记录'}} · A组=仅真实 {{e.result.lineage?.counts?.train??'—'}} 张 ／ B组=真实＋合成</p>
     <p v-if="syntheticModes[e.result.lineage?.synthetic_selection]" class="context-note">B 组合成样本 · {{syntheticModes[e.result.lineage.synthetic_selection]}}</p>
     <p v-if="e.result.lineage?.synthetic_image_sources" class="context-note">{{fidImageSources(e.result.lineage.synthetic_image_sources)}}</p>
     <ul v-if="e.result.lineage?.synthetic_groups?.length" class="context-note"><li v-for="g in e.result.lineage.synthetic_groups" :key="g.group_id">{{groupName(g.group_id)}} · 每轮 {{g.unique}} 张（{{g.exposures}} 次）</li></ul>
     <template v-if="e.result.operating_point">
      <p class="context-note">共用置信度 {{e.result.operating_point.confidence}} · A 组在开发验证集确定 · {{e.result.spec.imgsz}} px</p>
      <p class="context-note">极小火召回（框面积低于画面的 1%）<template v-for="group in comparisonGroups" :key="group.id"> · {{group.label}} {{e.result.groups[group.id].operating_point.tiny.matched}}/{{e.result.groups[group.id].operating_point.tiny.total}}</template></p>
      <p class="context-note" v-if="e.result.groups.baseline.operating_point.negative_images">整图无火误报<template v-for="group in comparisonGroups" :key="group.id"> · {{group.label}} {{e.result.groups[group.id].operating_point.false_alarm_images}}/{{e.result.groups[group.id].operating_point.negative_images}}</template></p>
      <p v-else class="context-note">本次评分数据没有无火图，整图误报率暂无结果。</p>
     </template>
     <p v-else class="context-note">历史记录中的查准率与召回率按各组自身最佳 F1 点统计。</p>
     <template v-if="e.result.groups.baseline.development_calibrated&&e.result.groups.augmented.development_calibrated">
      <strong>各模型自动定阈值</strong>
      <p class="context-note">各组只用开发验证集选阈值，在当次评分集报告查准率、召回率和无火误报。</p>
      <p v-for="group in comparisonGroups" :key="group.id" class="context-note">
       {{group.label}} 组 · 阈值 {{e.result.groups[group.id].development_calibrated.confidence}}
       · 查准 {{percent(e.result.groups[group.id].development_calibrated.precision)}}
       · 召回 {{percent(e.result.groups[group.id].development_calibrated.recall)}}
       <template v-if="e.result.groups[group.id].development_calibrated.negative_images">
        · 无火误报 {{e.result.groups[group.id].development_calibrated.false_alarm_images}}/{{e.result.groups[group.id].development_calibrated.negative_images}}
       </template>
      </p>
     </template>
     <p v-if="e.result.lineage?.exposures_per_epoch" class="context-note">A 组每轮真实 {{e.result.lineage.exposures_per_epoch.baseline?.real??'—'}} 次 · B 组每轮真实 {{e.result.lineage.exposures_per_epoch.augmented?.real??'—'}} 次／合成 {{e.result.lineage.exposures_per_epoch.augmented?.synthetic??'—'}} 次</p>
     <div v-for="m in metrics" :key="m.key" class="comparison-metric">
      <div class="metric-title"><strong>{{m.name}}</strong><span class="delta-chip" :class="e.result.delta_pp[m.key]>0?'up':e.result.delta_pp[m.key]<0?'down':''">{{delta(e.result.delta_pp[m.key])}}</span></div>
      <div class="bar-row"><span class="bar-tag">A 仅真实</span><meter min="0" max="1" :value="e.result.groups.baseline[m.key]" :aria-label="'仅真实 '+m.name"/><b>{{percent(e.result.groups.baseline[m.key])}}</b></div>
      <div class="bar-row augmented"><span class="bar-tag">B ＋合成</span><meter min="0" max="1" :value="e.result.groups.augmented[m.key]" :aria-label="'真实加合成 '+m.name"/><b>{{percent(e.result.groups.augmented[m.key])}}</b></div>
      <p class="metric-hint">{{m.hint}}</p>
     </div>
     <p v-if="e.result.groups.baseline.train_iterations!=null" class="context-note">两组各 {{e.result.groups.baseline.train_iterations}} 次训练更新。</p>
    </article>
    </template>
   </template>
   <div v-else-if="tab==='distribution'" ref="distributionResults" class="distribution-results" role="region" aria-label="分布相似度结果" tabindex="0">
    <p v-if="!results.length" class="empty-inline">暂无分布对比结果。</p>
    <p v-else-if="selectedInput&&currentChoice&&!results.some(e=>isSelectedFid(e.result.evaluation_snapshot))" class="context-note">当前组合暂无结果。下方显示已有记录。</p>
    <article v-if="currentResultPage" :key="currentResultPage.id" class="experiment-record">
     <section v-for="e in currentResults" :key="e.id" class="distribution-view">
      <div class="distribution-view-head">
       <div class="distribution-tags">
        <span
         v-if="e.result.evaluation_snapshot?.view"
         class="view-tag"
         :class="e.result.evaluation_snapshot.view==='flame'?'flame':'whole'"
        >
         <Flame v-if="e.result.evaluation_snapshot.view==='flame'" :size="14" />
         <Scan v-else :size="14" />
         {{e.result.evaluation_snapshot.view==='flame'?'火焰区域':'整图'}}
        </span>
        <span
         v-if="selectedInput&&currentChoice"
         class="scope-tag"
         :class="{matched:isSelectedFid(e.result.evaluation_snapshot)}"
        >
         {{isSelectedFid(e.result.evaluation_snapshot)?'当前数据组合':'其他数据组合'}}
        </span>
       </div>
       <span class="quiet-label">{{time(e.created)}}</span>
      </div>
     <div class="verdict neutral"><span class="verdict-word">{{String(e.result.metric).toLowerCase().startsWith('fid')?e.result.metric:'颜色JS'}} {{e.result.value?.toFixed(2)??'—'}}</span><span class="verdict-sentence">{{String(e.result.metric).toLowerCase().startsWith('fid')?'越低越像；小样本只能验证流程':'颜色分布快查，非FID'}}</span></div>
     <dl class="result-inputs">
      <dt>{{e.result.evaluation_snapshot?.real_reference?'真实参照':'真实批次'}}</dt>
      <dd>{{e.result.evaluation_snapshot?.real_reference?.name||fidBatchName(e.result.evaluation_snapshot,'real')}}</dd>
      <dt>{{e.result.evaluation_snapshot?.synthetic_version?'合成版本':'合成批次'}}</dt>
      <dd>{{e.result.evaluation_snapshot?.synthetic_version?.name||fidBatchName(e.result.evaluation_snapshot,'synthetic')}}</dd>
      <template v-if="e.result.evaluation_snapshot?.intent">
       <dt>评价用途</dt><dd>{{e.result.evaluation_snapshot.intent==='acceptance'?'独立验收':'开发对比'}}</dd>
      </template>
     </dl>
     <p v-if="e.result.evaluation_snapshot?.synthetic_version?.image_sources" class="context-note">{{fidImageSources(e.result.evaluation_snapshot.synthetic_version.image_sources)}}</p>
     <p>真实 {{e.result.real_count}} 张 ↔ 合成 {{e.result.synthetic_count}} 张（{{selectionNames[e.result.evaluation_snapshot?.selection]||'历史记录'}}）<template v-if="e.result.evaluation_snapshot?.synthetic_mode"> · {{modeLabels[e.result.evaluation_snapshot.synthetic_mode]}}</template></p>
     <p v-if="e.result.evaluation_snapshot?.source_groups||e.result.evaluation_snapshot?.conditions" class="context-note">
      <template v-if="e.result.evaluation_snapshot.source_groups">真实事件 {{e.result.evaluation_snapshot.source_groups.real}} 组 · 合成来源 {{e.result.evaluation_snapshot.source_groups.synthetic}} 组</template>
      <template v-if="e.result.evaluation_snapshot.conditions"> · {{e.result.evaluation_snapshot.conditions.scenario?.value??'场景未知'}} · {{e.result.evaluation_snapshot.conditions.weather?.value??'天气未知'}}</template>
     </p>
     <p class="context-note">FID 与颜色JS不可混比；该值不等于标签准确率，也不等于检测收益。</p>
     <details v-if="e.result.evaluation_snapshot?.real_reference"><summary>场景与工况来源</summary><p v-if="e.result.evaluation_snapshot.lineage_status==='legacy_unlinked'">历史批次未记录真实参照关联，不能声称按该参照重建。</p><p v-else-if="e.result.evaluation_snapshot.lineage_status==='reference_mismatch'">来源任务关联了其他参照，本次为跨参照对比。</p><p v-for="(s,i) in e.result.evaluation_snapshot.synthetic_provenance" :key="i">场景 {{s.scene_id||'未知'}} · 第 {{s.scene_revision??'未知'}} 版 · 网格 {{s.config?.cell_size_m??'未知'}} m · 来风 {{s.config?.wind_m_s??'未知'}} m/s · 温度 {{s.config?.ambient_temperature_c??'未知'}} ℃ · 参照 {{s.real_reference?.name||'未关联'}}</p></details>
     </section>
    </article>
   </div>
   <template v-else>
    <p v-if="!results.length" class="empty-inline">暂无物理误差结果。</p>
    <article v-for="e in currentResults" :key="e.id" class="experiment-record">
     <p class="quiet-label">{{time(e.created)}}</p>
     <dl class="result-inputs">
      <template v-for="(v,k) in e.result" :key="k">
       <dt>{{({mae:'平均绝对误差',rmse:'均方根误差',relative_error:'相对误差',peak_hrr_error:'峰值热释放误差',temperature_error:'温度误差',status:'状态'} as Record<string,string>)[String(k)]||k}}</dt>
       <dd>{{typeof v==='number'?v.toFixed(4):typeof v==='object'&&v!==null?JSON.stringify(v):v}}</dd>
      </template>
     </dl>
    </article>
   </template>
   <nav v-if="resultPages.length>1" class="result-pagination" aria-label="结果分页">
    <button type="button" class="secondary small" :disabled="resultPage===1" @click="changeResultPage(-1)">上一页</button>
    <span role="status">{{resultPage}} / {{resultPages.length}} 页</span>
    <button type="button" class="secondary small" :disabled="resultPage===resultPages.length" @click="changeResultPage(1)">下一页</button>
   </nav>
  </section>
 </div>
</template>
<style scoped>
.fid-comparison summary{cursor:pointer}.fid-comparison .stacked-form{margin-top:12px}.fid-delta{font-variant-numeric:tabular-nums;font-weight:600}
.reference-pair{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:20px}.reference-pair h3{font-size:13px;margin-bottom:8px}.reference-pair img{width:84px;height:72px;object-fit:cover;border-radius:6px;background:var(--soft);margin:0 6px 6px 0}.experiment-record details{font-size:12px;color:var(--muted)}@media(max-width:650px){.reference-pair{grid-template-columns:1fr}}
.eval-intro{background:var(--surface);border-radius:12px;padding:24px 26px;margin-bottom:22px;box-shadow:var(--card-shadow)}
.eval-intro h2{font-size:21px;margin-bottom:8px}
.eval-intro p{max-width:88ch;font-size:13.5px}
.eval-intro b{color:var(--ink)}
.eval-intro-chips{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0 4px}
.stat-chip{display:inline-flex;align-items:center;gap:7px;background:var(--soft);border-radius:99px;padding:7px 14px;font-size:12.5px;color:var(--muted)}
.stat-chip b{font-size:14px;color:var(--ink);font-weight:700;font-variant-numeric:tabular-nums}
.tabs{display:flex;gap:12px;border-bottom:1px solid var(--line);margin:0 0 24px}
.tabs>button{display:flex;flex-direction:column;gap:3px;align-items:flex-start;background:transparent;color:var(--muted);padding:12px 18px 12px 2px;border-bottom:2px solid transparent}
.tab-q{font-size:14px;font-weight:600}
.tab-s{font-size:12px}
.tabs>button.active{color:var(--orange);border-bottom-color:var(--orange)}
.plain-note{font-size:13.5px;line-height:1.8;margin-bottom:18px}
.plain-note b{color:var(--ink)}
.adv{border-top:1px dashed var(--line);padding-top:12px;margin:6px 0}
.adv summary{cursor:pointer;font-size:12.5px;color:var(--muted);padding:4px 0 10px}
.adv .stacked-form{margin-top:10px}
.blocked-hint{background:var(--soft);border-radius:8px;padding:12px 14px;font-size:12.5px;color:#8a6a45;line-height:1.7;display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.result-side h2{margin-bottom:14px}
.result-pagination{display:flex;align-items:center;justify-content:flex-end;gap:8px;padding-top:12px;font-size:12.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.verdict{display:flex;align-items:center;gap:14px;border-radius:10px;padding:14px 16px;margin:12px 0}
.verdict.up{background:#e2f0e4;color:#2f7d4d}
.verdict.down{background:#fbe3dc;color:#b03311}
.verdict.neutral{background:var(--soft);color:#7a4a1e}
.verdict-word{font-size:22px;font-weight:750;flex-shrink:0}
.verdict-sentence{font-size:14px;font-weight:600;line-height:1.5}
.metric-title{display:flex;justify-content:space-between;align-items:center;gap:16px;font-size:13.5px;margin-bottom:10px}
.delta-chip{font-size:12.5px;font-weight:700;padding:3px 10px;border-radius:99px;background:var(--surface-2);color:var(--muted)}
.delta-chip.up{background:#e2f0e4;color:#2f7d4d}
.delta-chip.down{background:#fbe3dc;color:#b03311}
.metric-hint{font-size:12px;color:var(--muted);margin:2px 0 4px}
.bar-tag{width:70px;flex-shrink:0;font-size:12px;color:var(--muted)}
.timing-card{background:var(--soft);border-radius:12px;padding:20px 24px;margin-bottom:22px}
.timing-rows{display:flex;gap:32px;flex-wrap:wrap;margin:6px 0 4px}
.timing-row{display:flex;flex-direction:column;gap:6px}
.timing-row strong{font-size:26px;font-weight:650;font-variant-numeric:tabular-nums}
.timing-mode{font-size:12.5px;color:var(--muted);font-weight:600}
.timing-row small{font-size:12.5px;color:var(--muted)}
.evaluation-empty{color:var(--muted);line-height:1.8;padding:24px 0}
.evaluation-job{display:block;width:100%;text-align:left;padding:14px 0;border-bottom:1px solid var(--line);font-size:13.5px;background:transparent}
.evaluation-job span{display:block;color:var(--orange);margin-top:8px;overflow-wrap:anywhere}
.distribution-score{font-size:32px;margin:20px 0}
.experiment-record{border-top:1px solid var(--line);padding:18px 0;overflow-wrap:anywhere}
.result-inputs{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 14px;margin:14px 0;line-height:1.45}
.result-inputs dt{color:var(--muted)}
.result-inputs dd{margin:0;font-weight:600}
.distribution-view + .distribution-view{border-top:1px solid var(--line);margin-top:18px;padding-top:18px}
.distribution-view-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:4px}
.distribution-tags{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.view-tag{display:inline-flex;align-items:center;gap:5px;font-size:12.5px;font-weight:700;padding:4px 10px;border-radius:99px;line-height:1.4}
.view-tag.whole{background:#e3ecf5;color:#2c5282;border:1px solid rgba(44,82,130,.2)}
.view-tag.flame{background:#fde8dc;color:var(--orange);border:1px solid rgba(217,72,15,.28)}
.scope-tag{display:inline-flex;align-items:center;font-size:11.5px;font-weight:600;padding:3px 9px;border-radius:99px;background:var(--soft);color:var(--muted);line-height:1.4}
.scope-tag.matched{background:#e2f0e4;color:#2f7d4d}
.comparison-metric{padding:16px 0;border-bottom:1px solid var(--line)}
.bar-row{display:flex;align-items:center;gap:10px;margin:8px 0;font-size:12.5px}
.bar-row meter{flex:1;min-width:50px;height:16px;accent-color:var(--muted)}
.bar-row.augmented meter{accent-color:var(--green)}
.bar-row b{width:62px;text-align:right;font-weight:500}
.evaluation-layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.1fr);gap:30px;align-items:stretch}
@media(min-width:951px){
 .distribution-layout>.result-side{display:flex;flex-direction:column}
 .distribution-results{flex:1;min-height:260px;max-height:78vh;overflow:auto;scrollbar-gutter:stable;padding-right:8px}
}
@media(max-width:950px){.evaluation-layout{grid-template-columns:1fr}.tabs{flex-wrap:wrap}}
</style>
