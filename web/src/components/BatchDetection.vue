<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {api,statusNames,time} from '../api'

type Box=[number,number,number,number]
type Detection={xyxy:Box;score:number}
type Row={sample_id:string;detections:Detection[]}
type Model={job_id:string;group:string;label:string;name:string;created:number}

const props=defineProps<{
 project:string;runId:string;runs:any[];jobs:any[];samples:any[];busy:boolean
 submit:(data:any)=>Promise<any>
}>()
const models=ref<Model[]>([]),modelKey=ref(''),chosenRun=ref(''),threshold=ref(0.25)
const requestedDetection=new URLSearchParams(location.search).get('detection')??''
const jobId=ref(requestedDetection),report=ref<any>(null),error=ref(''),imageId=ref(''),showReview=ref(false),view=ref('all')
const realRuns=computed(()=>props.runs.filter(run=>run.route==='real'))
const batchId=computed(()=>realRuns.value.some(run=>run.id===props.runId)?props.runId:chosenRun.value)
const batchJobs=computed(()=>props.jobs.filter(job=>job.kind==='detector-inference'&&job.payload.run_id===batchId.value))
const job=computed(()=>batchJobs.value.find(item=>item.id===jobId.value)??batchJobs.value[0])
const model=computed(()=>models.value.find(item=>modelKey.value===item.job_id+':'+item.group))
const rows=computed<Row[]>(()=>report.value?.samples??[])
const visibleRows=computed(()=>rows.value.filter(row=>{
 if(view.value==='all')return true
 if(view.value==='missed'||view.value==='wrong')return !!report.value?.reviewed_outcomes?.[row.sample_id]?.[view.value]?.length
 return (view.value==='detected')===Boolean(row.detections.length)
}))
const row=computed(()=>visibleRows.value.find(item=>item.sample_id===imageId.value)??visibleRows.value[0])
const sample=computed(()=>props.samples.find(item=>item.run_id===batchId.value&&item.sample_id===row.value?.sample_id))
const outcome=computed(()=>report.value?.reviewed_outcomes?.[row.value?.sample_id??''])

async function loadModels(){
 try{
  models.value=await api(`/projects/${props.project}/detection/models`)
  if(!model.value&&models.value.length)modelKey.value=models.value[0].job_id+':'+models.value[0].group
 }catch(e){error.value=(e as Error).message}
}
onMounted(loadModels)
watch(()=>props.jobs.filter(item=>item.kind==='detector-pair'&&item.status==='succeeded').map(item=>item.id).join(','),loadModels)
watch(realRuns,runs=>{if(!runs.some(run=>run.id===chosenRun.value))chosenRun.value=runs[0]?.id??''},{immediate:true})
watch(batchId,()=>{jobId.value='';showReview.value=false})
watch([()=>job.value?.id,()=>job.value?.status],async([id,status],_,onCleanup)=>{
 let active=true
 onCleanup(()=>{active=false})
 report.value=null;imageId.value='';view.value='all'
 if(!id||status!=='succeeded')return
 try{
  const result=await api(`/projects/${props.project}/detection/jobs/${id}`)
  if(active){report.value=result;error.value=''}
 }catch(e){if(active)error.value=(e as Error).message}
},{immediate:true})

async function run(){
 if(!model.value||!batchId.value)return
 error.value=''
 const result=await props.submit({run_id:batchId.value,model_job_id:model.value.job_id,
                                 model_group:model.value.group,threshold:threshold.value})
 if(result?.id)jobId.value=result.id
}
const percent=(value:number|null)=>value===null?'—':(value*100).toFixed(1)+'%'
function rectangle([x,y,x1,y1]:Box){return {x,y,width:x1-x,height:y1-y}}
</script>

<template>
 <details class="integration-details batch-detector" :open="Boolean(requestedDetection)">
  <summary>真实批次 · 自动框火</summary>
  <p v-if="!realRuns.length" class="context-note">先导入真实图片批次。</p>
  <p v-else-if="!models.length" class="context-note">需要一组已完成检测训练且含模型文件的作业。</p>
  <form v-else class="form-grid" @submit.prevent="run">
   <label>真实批次<select :value="batchId" :disabled="batchId===runId" @change="chosenRun=($event.target as HTMLSelectElement).value">
    <option v-for="item in realRuns" :key="item.id" :value="item.id">{{item.name}}</option>
   </select></label>
   <label>训练模型<select v-model="modelKey">
    <option v-for="item in models" :key="item.job_id+':'+item.group" :value="item.job_id+':'+item.group">{{item.label}} · {{item.job_id.slice(0,8)}} · {{time(item.created)}}</option>
   </select></label>
   <label>置信度阈值<input v-model.number="threshold" type="number" min="0.01" max="0.99" step="0.01" required></label>
   <button class="primary" :disabled="busy||!model">运行检测</button>
  </form>
  <p v-if="error" role="alert" class="message error">{{error}}</p>
  <section v-if="job" class="detection-results" aria-label="检测结果">
   <label>检测记录<select v-model="jobId">
    <option value="">最近记录</option>
    <option v-for="item in batchJobs" :key="item.id" :value="item.id">{{item.payload.model_group==='baseline'?'仅真实':'真实＋合成'}} · {{time(item.created)}} · {{statusNames[item.status]||item.status}}</option>
   </select></label>
   <p v-if="job.status!=='succeeded'" role="status">{{statusNames[job.status]||job.status}}<span v-if="job.result.error"> · {{job.result.error}}</span></p>
   <template v-if="report">
    <p class="detection-count">检测 {{rows.length}} 张 · {{report.detected_images}} 张有检出 · 阈值 {{report.threshold}} · 权重 {{report.model_sha256.slice(0,12)}}</p>
    <p v-if="report.reviewed_metrics" class="context-note">
     当前已审核 {{report.reviewed_metrics.images}} 张 · 正确框 {{report.reviewed_metrics.tp}} · 误框 {{report.reviewed_metrics.fp}} · 漏框 {{report.reviewed_metrics.fn}}
     · 召回 {{percent(report.reviewed_metrics.recall)}} · 无火图误报 {{percent(report.reviewed_metrics.negative_image_false_positive_rate)}}
    </p>
    <p v-if="report.reviewed_metrics?.small_fire" class="context-note">小火检出
     · 框占图 &lt;1% {{report.reviewed_metrics.small_fire.under_1pct.matched}}/{{report.reviewed_metrics.small_fire.under_1pct.total}}
     · 1% 至 &lt;5% {{report.reviewed_metrics.small_fire.from_1_to_5pct.matched}}/{{report.reviewed_metrics.small_fire.from_1_to_5pct.total}}
    </p>
    <div class="form-grid">
     <label>检出筛选<select v-model="view"><option value="all">全部</option><option value="detected">有检出</option><option value="empty">无检出</option><option v-if="report.reviewed_metrics" value="missed">漏框</option><option v-if="report.reviewed_metrics" value="wrong">误框</option></select></label>
     <label>结果图片<select v-model="imageId"><option value="">首张结果</option><option v-for="entry in visibleRows" :key="entry.sample_id" :value="entry.sample_id">{{entry.sample_id}} · {{entry.detections.length}} 框</option></select></label>
    </div>
    <p v-if="!row" class="context-note">没有符合筛选的图片。</p>
    <template v-if="sample&&row">
     <label v-if="sample.review_status==='approved'" class="checkbox-label"><input v-model="showReview" type="checkbox">叠加已审核人工框（虚线）</label>
     <div class="detection-image" :style="{aspectRatio:sample.width+'/'+sample.height}">
      <img :src="sample.url" :alt="sample.sample_id">
      <svg :viewBox="`0 0 ${sample.width} ${sample.height}`" aria-label="模型检测框" role="img">
       <rect v-for="(box,index) in row.detections" :key="index" v-bind="rectangle(box.xyxy)"><title>{{percent(box.score)}}</title></rect>
       <template v-if="showReview&&sample.review_status==='approved'">
        <rect v-for="(box,index) in sample.boxes" :key="'review'+index" class="review-outline" v-bind="rectangle(box)"/>
       </template>
      </svg>
     </div>
     <p>{{row.detections.length ? '检出 '+row.detections.length+' 处 · 置信度 '+row.detections.map(box=>percent(box.score)).join('、') : '当前阈值下无检出'}}</p>
     <p v-if="outcome" class="context-note">对照人工框 · 正确 {{outcome.true_count}} · 漏框 {{outcome.missed.length}} · 误框 {{outcome.wrong.length}}</p>
    </template>
   </template>
  </section>
 </details>
</template>

<style scoped>
.batch-detector{margin-bottom:16px}
.batch-detector .form-grid{margin:12px 0;align-items:end}
.detection-results{display:grid;gap:8px;margin:14px 0}
.detection-results p{margin:0}
.detection-count{font-variant-numeric:tabular-nums;font-weight:600}
.detection-image{position:relative;width:min(100%,720px);background:#191919}
.detection-image img,.detection-image svg{position:absolute;width:100%;height:100%;inset:0;object-fit:contain}
.detection-image rect{fill:none;stroke:#ff8567;stroke-width:2.5;vector-effect:non-scaling-stroke}
.detection-image .review-outline{stroke:#31e5b2;stroke-dasharray:5 3}
</style>
