<script setup lang="ts">
import {computed,onUnmounted,ref,watch} from 'vue'
import {api,time} from '../api'

const props=defineProps<{
 project:string; reference:any; intent:string; jobs:any[]; experiments:any[]; busy:boolean
 execute:(path:string,data:any)=>Promise<any>
}>()
const group=ref(''),job=ref(''),viewpoint=ref(''),views=ref<any[]>([]),maxGap=ref(0.5)
const realTrack=ref<any>(null),syntheticTrack=ref<any>(null),error=ref('')
const realVideoUrl=ref(''),realVideo=ref<HTMLVideoElement>(),syntheticVideo=ref<HTMLVideoElement>()
const selected=ref(''),fireId=ref(''),cursor=ref(0),variable=ref('tilt_deg')
const videos=computed(()=>props.jobs.filter(item=>item.kind==='video'&&item.status==='succeeded'))
const records=computed(()=>props.experiments.filter(item=>item.kind==='flame-motion'&&item.result.reference_id===props.reference?.id))
const record=computed(()=>records.value.find(item=>item.id===selected.value)?.result??records.value[0]?.result)
const fires=computed(()=>Object.keys(record.value?.tracks??{}))
const result=computed(()=>fires.value.length
 ?{...record.value,...(record.value.tracks[fireId.value]??record.value.tracks[fires.value[0]])}
 :record.value)
const names:Record<string,string>={tilt_deg:'偏转角（°）',height_norm:'归一化高度',centroid_x_norm:'重心 X',centroid_y_norm:'重心 Y',area_norm:'可见火焰面积占比'}
const seriesNames=computed(()=>Object.entries(names).filter(([key])=>key in (result.value?.series.real??{})))
const activeTime=computed(()=>result.value?.time_s[cursor.value]??0)

watch(()=>props.reference?.id,()=>{group.value='';realTrack.value=null;selected.value='';clearRealVideo()})
watch(group,()=>{realTrack.value=null;clearRealVideo()})
watch(viewpoint,()=>{syntheticTrack.value=null})
watch(fires,ids=>{if(!ids.includes(fireId.value))fireId.value=ids[0]??''})
watch(result,(current,previous)=>{
 if(current?.group_id!==previous?.group_id)clearRealVideo()
 if(current&&!current.series.real[variable.value])variable.value=Object.keys(current.series.real)[0]??'height_norm'
 cursor.value=0
 seek()
})
watch(cursor,seek)
watch(job,async(id,_,onCleanup)=>{
 let active=true
 onCleanup(()=>{active=false})
 views.value=[];viewpoint.value='';syntheticTrack.value=null;error.value=''
 if(!id)return
 try{
  const report=await api('/simulation-videos/'+encodeURIComponent(id))
  if(active)views.value=report.videos
 }catch(e){if(active)error.value=(e as Error).message}
})

function clearRealVideo(){
 if(realVideoUrl.value)URL.revokeObjectURL(realVideoUrl.value)
 realVideoUrl.value=''
}
onUnmounted(clearRealVideo)

function loadVideo(event:Event){
 const file=(event.target as HTMLInputElement).files?.[0]
 clearRealVideo()
 if(file)realVideoUrl.value=URL.createObjectURL(file)
}

async function readTrack(event:Event,side:'real'|'synthetic'){
 const target=side==='real'?realTrack:syntheticTrack
 const file=(event.target as HTMLInputElement).files?.[0]
 target.value=null
 if(!file)return
 try{
  if(file.size>400_000)throw new Error('单份走势标注限 400 KB')
  target.value=JSON.parse(await file.text())
  error.value=''
 }catch(e){error.value='无法读取走势 JSON。'+(e as Error).message}
}

async function submit(){
 if(!props.reference||!realTrack.value||!syntheticTrack.value)return
 const record=await props.execute(`/projects/${props.project}/experiments`,{
  kind:'flame-motion',reference_id:props.reference.id,intent:props.intent,group_id:group.value,
  job_id:job.value,viewpoint:viewpoint.value,max_gap_s:maxGap.value,
  real_track:realTrack.value,synthetic_track:syntheticTrack.value
 })
 if(record?.id)selected.value=record.id
}

function seek(){
 const offsets=result.value?.video_start_s
 if(!offsets)return
 for(const [element,offset] of [[realVideo.value,offsets.real],[syntheticVideo.value,offsets.synthetic]] as const){
  if(element&&Number.isFinite(element.duration)){
   element.pause()
   element.currentTime=Math.min(element.duration,offset+activeTime.value)
  }
 }
}

function plot(domain:'real'|'synthetic'){
 const row=result.value
 if(!row?.series[domain][variable.value])return ''
 const values:number[]=row.series[domain][variable.value],times:number[]=row.time_s
 const start=times[0],duration=Math.max(1e-6,times[times.length-1]-start)
 const points=values.map((value,index)=>{
  const relative=variable.value==='tilt_deg'?(value+180)/360:value
  return `${(8+584*(times[index]-start)/duration).toFixed(2)},${(140-128*relative).toFixed(2)}`
 })
 return points.join(' ')
}
</script>

<template>
 <details class="adv motion-evidence">
  <summary>火焰走势对照</summary>
  <p class="context-note">使用同一事件时钟配对真实和仿真视频。多个火点使用相同的火点 ID，可分别查看各自的变化。</p>
  <p v-if="!reference" class="context-note">先选择已冻结真实参照。</p>
  <form v-else class="stacked-form" @submit.prevent="submit">
   <label>真实事件<select v-model="group" required><option value="" disabled>选择已冻结事件</option><option v-for="item in reference.groups" :key="item">{{item}}</option></select></label>
   <label>FDS 视频作业<select v-model="job" required><option value="" disabled>选择已完成作业</option><option v-for="item in videos" :key="item.id" :value="item.id">{{item.payload.name}} · {{time(item.created)}}</option></select></label>
   <label>仿真机位<select v-model="viewpoint" required><option disabled value="">选择机位</option><option v-for="item in views" :key="item.viewpoint">{{item.viewpoint}}</option></select></label>
   <details><summary>标注文件格式</summary><p class="context-note">两组共用事件时钟，time_s 以对齐起点为 0。video_start_s 是该起点在各自 MP4 的偏移秒数。角度从竖直方向量起，右倾为正。高度除以画面高度，重心坐标从画面左上角归一化。每组至少 3 个严格递增帧。</p><pre>{"video_start_s":0,"frames":[
 {"time_s":0,"tilt_deg":0,"height_norm":0.35,
  "centroid_x_norm":0.5,"centroid_y_norm":0.55}
]}</pre><p class="context-note">多火点格式在顶层保留 video_start_s，把各火点的 frames 放入 tracks，例如 tracks.center.frames。能辨认方向时，两侧填写 tilt_deg。面积 area_norm 以画面为分母；出现时间 onset_time_s 填在对应火点下。</p></details>
   <label>真实标注 JSON<input :key="group" type="file" accept=".json" required @change="readTrack($event,'real')"></label>
   <label>仿真标注 JSON<input :key="job+viewpoint" type="file" accept=".json" required @change="readTrack($event,'synthetic')"></label>
   <label>仿真标注最大插值间隔（秒）<input v-model.number="maxGap" type="number" min=".01" max="10" step=".01" required></label>
   <p v-if="error" role="alert" class="message error">{{error}}</p>
   <button class="secondary" :disabled="busy||!group||!viewpoint||!realTrack||!syntheticTrack">计算走势误差</button>
  </form>
  <p v-if="reference&&!result" class="context-note">走势待验证。提交配对标注后显示结果。</p>
  <article v-if="result" class="motion-result">
   <h3>走势结果</h3>
   <label>评价记录<select v-model="selected"><option value="">最新记录</option><option v-for="item in records" :key="item.id" :value="item.id">{{item.result.group_id}} · {{item.result.viewpoint}} · {{time(item.created)}}</option></select></label>
   <label v-if="fires.length">火点<select v-model="fireId"><option v-for="id in fires" :key="id">{{id}}</option></select></label>
   <p>{{result.group_id}} · {{result.viewpoint}} · 覆盖 {{result.sample_count}} / {{result.real_count}} 个真实标注时刻</p>
   <dl>
    <div v-if="result.mae.tilt_deg!=null"><dt>偏转角平均绝对误差</dt><dd>{{result.mae.tilt_deg.toFixed(2)}}°</dd></div>
    <div><dt>高度平均绝对误差</dt><dd>{{(result.mae.height_norm*100).toFixed(2)}}% 画面高度</dd></div>
    <div><dt>归一化重心平均距离</dt><dd>{{result.mae.centroid_norm.toFixed(3)}}</dd></div>
    <div v-if="result.mae.area_norm!=null"><dt>面积平均绝对误差</dt><dd>{{(result.mae.area_norm*100).toFixed(2)}} 个百分点</dd></div>
    <div v-if="result.onset_time_s"><dt>出现时间差（仿真减真实）</dt><dd>{{result.onset_time_s.signed_error.toFixed(2)}} 秒</dd></div>
   </dl>
   <label>曲线指标<select v-model="variable"><option v-for="[key,name] in seriesNames" :key="key" :value="key">{{name}}</option></select></label>
   <svg viewBox="0 0 600 152" role="img" aria-label="真实与仿真走势折线图">
    <polyline class="motion-real" :points="plot('real')"/>
    <polyline class="motion-synthetic" :points="plot('synthetic')"/>
   </svg>
   <p class="context-note">实线为真实，虚线为仿真。横轴 {{result.time_s[0].toFixed(2)}} 至 {{result.time_s.at(-1).toFixed(2)}} 秒。</p>
   <label>加载该事件真实视频（仅在当前浏览器播放）<input :key="result.group_id" type="file" accept="video/*" @change="loadVideo"></label>
   <div class="motion-videos">
    <video v-if="realVideoUrl" ref="realVideo" :src="realVideoUrl" controls preload="metadata" aria-label="真实火焰视频" @loadedmetadata="seek"/>
    <video :key="result.video_url" ref="syntheticVideo" :src="result.video_url" controls preload="metadata" aria-label="仿真火焰视频" @loadedmetadata="seek"/>
   </div>
   <label>同步定位 {{activeTime.toFixed(2)}} 秒<input v-model.number="cursor" type="range" min="0" :max="result.time_s.length-1" step="1"></label>
  </article>
 </details>
</template>

<style scoped>
.motion-evidence{border-top:1px dashed var(--line);padding-top:12px;margin-top:14px}
.motion-evidence>summary{cursor:pointer;font-size:13px;color:var(--muted);padding:4px 0 8px}
.motion-evidence .stacked-form{margin-top:10px}
.motion-result{display:grid;gap:10px;margin-top:14px}
.motion-result dl{display:flex;gap:12px;flex-wrap:wrap;margin:0}
.motion-result dd{margin:0;font-weight:600;font-variant-numeric:tabular-nums}
.motion-result svg{width:100%;background:var(--soft);border-radius:8px}
.motion-result polyline{fill:none;stroke-width:2}
.motion-real{stroke:currentColor}
.motion-synthetic{stroke:var(--orange);stroke-dasharray:6 3}
.motion-videos{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.motion-videos video{width:100%;border-radius:8px;background:var(--sidebar)}
.motion-evidence pre{white-space:pre-wrap;font-size:12px}
@media(max-width:620px){.motion-videos{grid-template-columns:1fr}}
</style>
