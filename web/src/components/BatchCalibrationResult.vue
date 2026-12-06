<script setup lang="ts">
import {computed,ref} from 'vue'
import {api} from '../api'

const props=defineProps<{project:string;job:any;jobs:any[]}>()
const busy=ref(false),error=ref(''),submitted=ref('')
const result=computed(()=>props.job.result.batch_calibration)
const production=computed(()=>submitted.value||result.value.production_job_id||
 props.jobs.find(row=>row.payload.plan?.calibrated_from?.trial_id===props.job.id)?.id)
const names:Record<string,string>={baseline:'原方案',wider:'较远取景',closer:'较近取景',fixed:'固定发光映射'}
const percent=(n:number|null)=>n==null?'—':new Intl.NumberFormat('zh-CN',{style:'percent',maximumFractionDigits:1}).format(n)
const aspect=(n:number|null)=>n==null?'—':n.toFixed(2)
function taskLink(id:string){return `/?${new URLSearchParams({project:props.project,job:id})}#jobs`}
function image(id:string){return `/api/projects/${encodeURIComponent(props.project)}/synthesis/jobs/${props.job.id}/files/images/${id}.png`}
async function confirm(candidate:string){
 busy.value=true;error.value=''
 try{
  const job=await api(`/projects/${props.project}/synthesis/batch-calibration/${props.job.id}/confirm`,'POST',{candidate})
  submitted.value=job.id
 }catch(e){error.value=(e as Error).message}
 finally{busy.value=false}
}
</script>

<template>
 <section class="calibration-result" aria-label="自动调参结果">
  <h3>{{production ? '已提交批量合成' : '试渲染完成，待复核'}}</h3>
  <p>{{result.evidence.origin==='detector_estimate'?'含模型估计':'来自人工审核'}} · {{result.target.positives}} 张有火图 · {{result.target.groups}} 个事件组</p>
  <ul v-if="!production&&result.reasons.length"><li v-for="reason in result.reasons" :key="reason">{{reason}}</li></ul>
  <div class="calibration-table">
   <table>
    <thead><tr><th scope="col">方案</th><th scope="col">最大框面积中位数</th><th scope="col">宽／高中位数</th><th scope="col">宽高比中位数</th><th scope="col">小火帧比例</th><th scope="col">多火点帧比例</th><th scope="col">样图</th></tr></thead>
    <tbody>
     <tr><th scope="row">真实批次</th><td>{{percent(result.target.area)}}</td><td>{{percent(result.target.width)}} ／ {{percent(result.target.height)}}</td><td>{{aspect(result.target.aspect)}}</td><td>{{percent(result.target.small_share)}}</td><td>{{percent(result.target.multi_share)}}</td><td>—</td></tr>
     <tr v-for="trial in result.trials" :key="trial.key">
      <th scope="row">{{names[trial.key]}}<span v-if="result.selected?.key===trial.key"> · {{result.state==='accepted'?'达标':'待复核'}}</span></th><td>{{percent(trial.features.area)}}</td><td>{{percent(trial.features.width)}} ／ {{percent(trial.features.height)}}</td><td>{{aspect(trial.features.aspect)}}</td><td>{{percent(trial.features.small_share)}}</td><td>{{percent(trial.features.multi_share)}}</td>
      <td><a v-for="(id,i) in trial.sample_ids" :key="id" :href="image(id)" target="_blank" rel="noopener" :aria-label="`${names[trial.key]}样图 ${i+1}`">{{i+1}}</a></td>
     </tr>
    </tbody>
   </table>
  </div>
  <a v-if="production" class="primary" :href="taskLink(production)">查看批量合成</a>
  <template v-else-if="result.selected">
   <button class="secondary" :disabled="busy" @click="confirm(result.selected.key)">采用{{names[result.selected.key]}}并批量合成</button>
  </template>
  <p v-if="error" class="message error" role="alert">{{error}}</p>
 </section>
</template>

<style scoped>
.calibration-result{margin:18px 0;padding:16px 0;border-block:1px solid var(--line)}
.calibration-result h3{margin:0;font-size:16px}.calibration-result p,.calibration-result li{color:var(--muted);font-size:13px}
.calibration-table{overflow-x:auto;margin:12px 0}.calibration-table table{width:100%;border-collapse:collapse;font-size:13px;white-space:nowrap;font-variant-numeric:tabular-nums}
.calibration-table th,.calibration-table td{padding:8px 10px;text-align:left;border-bottom:1px solid var(--line)}
.calibration-table td a{padding:4px 6px}
</style>
