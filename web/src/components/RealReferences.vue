<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {Plus} from 'lucide-vue-next'
import {api} from '../api'
const props=defineProps<{project:string;runs:any[];samples:any[];runId:string}>()
const emit=defineEmits<{select:[reference:{id:string;name:string;purpose:string;count:number}|null]}>()
const references=ref<any[]>([]),run=ref(''),group=ref(''),name=ref(''),purpose=ref('calibration'),note=ref(''),error=ref(''),message=ref(''),busy=ref(false),open=ref(false)
const fields=[{key:'scenario',label:'场景类型',type:'text'},{key:'fuel',label:'燃料类型',type:'text'},{key:'lighting',label:'光照／昼夜',type:'text'},{key:'weather',label:'天气',type:'text'},{key:'wind_m_s',label:'风速（m/s）',type:'number'},{key:'wind_direction',label:'风向及坐标依据',type:'text'},{key:'temperature_c',label:'环境温度（℃）',type:'number'},{key:'humidity_pct',label:'相对湿度（%）',type:'number'}]
const facts=ref<Record<string,any>>(Object.fromEntries(fields.map(f=>[f.key,{provenance:'unknown',value:'',note:''}])))
const realRuns=computed(()=>props.runs.filter(r=>r.route==='real'))
const incomingRun=computed(()=>realRuns.value.some(r=>r.id===props.runId)?props.runId:'')
const eligible=computed(()=>props.samples.filter(s=>s.run_id===run.value&&s.route==='real'&&s.review_status==='approved'&&s.boxes.length))
const groups=computed(()=>[...new Set(eligible.value.map(s=>s.group_id))].sort())
const selected=computed(()=>eligible.value.filter(s=>!group.value||s.group_id===group.value))
const detail=ref<any>(null)
let selectionRequest=0
async function refresh(){try{references.value=await api(`/projects/${props.project}/references`)}catch(e){error.value=(e as Error).message}}
watch(incomingRun,value=>{if(value)run.value=value},{immediate:true})
watch(run,()=>{group.value=''})
onMounted(async()=>{
 const query=new URLSearchParams(location.search)
 open.value=query.get('prepare')==='reference'
 await refresh()
 const requested=query.get('reference')
 const initial=references.value.find(row=>row.id===requested)
  ??(!open.value&&!requested?(references.value.find(row=>row.purpose==='calibration')??references.value[0]):null)
 if(initial)await inspect(initial.id)
})
async function submit(){busy.value=true;error.value='';message.value='';try{
 const conditions=Object.fromEntries(fields.map(f=>{const x=facts.value[f.key];return[f.key,{...x,value:x.provenance==='unknown'?null:f.type==='number'?(x.value===''?null:Number(x.value)):x.value}]}))
 const row=await api(`/projects/${props.project}/references`,'POST',{run_id:run.value,name:name.value,purpose:purpose.value,note:note.value,conditions,sample_ids:selected.value.map(s=>s.sample_id)})
 await refresh();await inspect(row.id);message.value='真实参照已冻结。';open.value=false
}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function inspect(id:string){
 const request=++selectionRequest
 error.value=''
 if(!id){detail.value=null;emit('select',null);return}
 try{
  const row=await api(`/projects/${props.project}/references/${id}`)
  if(request===selectionRequest){detail.value=row;emit('select',row)}
 }catch(e){if(request===selectionRequest)error.value=(e as Error).message}
}
</script>
<template><section id="real-references" class="real-references" aria-label="真实参照">
 <div class="reference-toolbar"><span v-if="!references.length&&!open" class="reference-empty">暂无参照</span><button class="secondary small" :aria-expanded="open" aria-controls="real-reference-form" @click="open=!open"><Plus v-if="!open" :size="15" aria-hidden="true"/>{{open?'收起表单':'建立真实参照'}}</button></div>
 <p v-if="error" class="message error" role="alert">{{error}}</p><p v-if="message" role="status">{{message}}</p>
 <form v-if="open" id="real-reference-form" class="reference-form" @submit.prevent="submit">
  <div class="form-grid"><label>真实批次<select v-model="run" required><option disabled value="">请选择</option><option v-for="r in realRuns" :key="r.id" :value="r.id">{{r.name}}</option></select></label>
  <label>事件来源组<select v-model="group"><option value="">全部已审核有火图（参照集合）</option><option v-for="g in groups" :key="g" :value="g">{{g}}</option></select></label>
  <label>参照名称<input v-model="name" maxlength="80" required placeholder="如：林缘横风小火 · 事件01"></label>
  <label>用途<select v-model="purpose"><option value="calibration">仿真调参参照</option><option value="holdout">独立验收参照</option></select></label></div>
  <p class="context-note">{{selected.length}} 张已审核有火图。不同事件分别建参照；同一事件不跨调参与验收用途。FID 每组至少 2 张。</p>
  <details class="reference-conditions"><summary>拍摄与环境条件</summary>
  <div class="fact-row" v-for="f in fields" :key="f.key"><label>{{f.label}}<select v-model="facts[f.key].provenance"><option value="unknown">未知</option><option value="measured">实测</option><option value="provided">资料提供</option><option value="estimated">估计</option></select></label>
   <label v-if="facts[f.key].provenance!=='unknown'">数值／描述<input v-model="facts[f.key].value" :type="f.type" step="any" required></label>
   <label v-if="facts[f.key].provenance!=='unknown'">依据<input v-model="facts[f.key].note" maxlength="300" required placeholder="测量记录、资料出处或估计范围"></label></div>
  </details>
  <label>参照备注<textarea v-model="note" maxlength="1000" rows="2" placeholder="视频时间范围、拍摄条件或资料局限"></textarea></label>
  <button class="primary" :disabled="busy||!selected.length">{{busy?'正在冻结…':`冻结 ${selected.length} 张真实参照`}}</button>
 </form>
 <label v-if="references.length" class="reference-list">已冻结参照<select :value="detail?.id||''" @change="inspect(($event.target as HTMLSelectElement).value)"><option value="">暂不选择参照</option><option v-for="r in references" :key="r.id" :value="r.id">{{r.name}} · {{r.purpose==='holdout'?'独立验收':'仿真调参'}} · {{r.count}} 张</option></select></label>
 <div v-if="detail" class="reference-detail"><div class="reference-images"><img v-for="s in detail.samples.slice(0,6)" :key="s.sample_id" :src="s.url" :alt="s.sample_id" loading="lazy"></div></div>
</section></template>
<style scoped>
.real-references{padding:0 0 18px;margin:0 0 22px;border-bottom:1px solid var(--line)}.reference-toolbar{display:flex;align-items:center;gap:24px;flex-wrap:wrap;min-height:36px}.reference-empty{color:var(--muted);font-size:13px}.reference-list{display:grid;gap:5px;width:min(100%,560px);margin-top:12px;font-size:13px}.reference-list select{width:100%}.reference-conditions{margin:18px 0}.reference-conditions summary{cursor:pointer;color:var(--muted);font-size:13px}.reference-form{width:100%;min-width:0;padding-top:22px}.reference-form>.form-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.reference-form label{display:flex;flex-direction:column;gap:5px;font-size:13px}.reference-form input,.reference-form select,.reference-form textarea{width:100%}.fact-row{display:grid;grid-template-columns:1fr 1fr 1.5fr;gap:14px;padding:10px 0;border-top:1px solid var(--line);align-items:end}.reference-form>.primary{margin-top:14px}.reference-images{display:flex;gap:10px;overflow:auto}.reference-images img{width:120px;height:100px;object-fit:contain;background:var(--soft);border-radius:5px}.reference-detail{margin-top:18px}@media(max-width:760px){.reference-form>.form-grid,.fact-row{grid-template-columns:1fr}}
</style>
