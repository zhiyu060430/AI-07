<script setup lang="ts">
import {nextTick,onUnmounted,ref,watch} from 'vue'
import {ArrowLeft,Trash2,RotateCcw,Check, X} from 'lucide-vue-next'
import {datasetScenes} from './datasetScenes'
const props=defineProps<{sample:any;busy:boolean;parent?:any;continuous?:boolean;hasPrevious?:boolean}>()
const emit=defineEmits<{save:[boxes:number[][],decision:string,timing?:{active_s:number;mode:string},advance?:boolean,realScene?:string];close:[];previous:[]}>()
const realScene=ref('')
const boxes=ref<number[][]>([]), drawing=ref<number[]|null>(null), svg=ref<SVGSVGElement|null>(null), active=ref(-1)
const activeSeconds=ref(0), startedEmpty=ref(true)
let lastActivity=Date.now()
watch(()=>props.sample,s=>{boxes.value=s?JSON.parse(JSON.stringify(s.boxes)):[];active.value=-1;activeSeconds.value=0;lastActivity=Date.now();startedEmpty.value=boxes.value.length===0;realScene.value=s?.real_scene??''},{immediate:true})
const timer=setInterval(()=>{if(document.visibilityState==='visible'&&Date.now()-lastActivity<15000)activeSeconds.value++},1000)
onUnmounted(()=>clearInterval(timer))
function noteActivity(){lastActivity=Date.now()}
function saveTiming(){return{active_s:activeSeconds.value,mode:startedEmpty.value&&boxes.value.length>0?'scratch':'candidate'}}
function save(decision:string,advance=false){
 emit('save',boxes.value,decision,saveTiming(),advance,props.sample.route==='real'?realScene.value:undefined)
}
function point(event:PointerEvent){const r=svg.value!.getBoundingClientRect();return [Math.max(0,Math.min(props.sample.width,(event.clientX-r.left)/r.width*props.sample.width)),Math.max(0,Math.min(props.sample.height,(event.clientY-r.top)/r.height*props.sample.height))]}
function down(event:PointerEvent){if(event.button!==0)return; const p=point(event);drawing.value=[...p,...p];svg.value?.setPointerCapture(event.pointerId)}
function move(event:PointerEvent){if(drawing.value){const p=point(event);drawing.value=[drawing.value[0],drawing.value[1],...p]}}
function up(){if(drawing.value){let[x0,y0,x1,y1]=drawing.value;if(Math.abs(x1-x0)>2&&Math.abs(y1-y0)>2){boxes.value.push([Math.min(x0,x1),Math.min(y0,y1),Math.max(x0,x1),Math.max(y0,y1)]);active.value=boxes.value.length-1}drawing.value=null}}
async function addBox(){boxes.value.push([Math.round(props.sample.width*.2),Math.round(props.sample.height*.2),Math.round(props.sample.width*.6),Math.round(props.sample.height*.6)]);active.value=boxes.value.length-1;await nextTick();document.querySelector<HTMLInputElement>('.box-row:last-of-type input')?.focus()}
function rect(b:number[]){return{x:Math.min(b[0],b[2]),y:Math.min(b[1],b[3]),width:Math.abs(b[2]-b[0]),height:Math.abs(b[3]-b[1])}}
const sourceLabels:Record<string,string>={
  physics:'物理仿真',
  fds_openvdb_volume:'FDS 体积渲染',
  fds_guided_mantaflow:'FDS 引导渲染',
  original_mantaflow_not_fds:'Blender 流体渲染',
  diffusion:'扩散增强',
  classical_photometric:'光学增强',
  real:'真实数据',
  preview:'程序预览',
}
const coordLabels=['X1','Y1','X2','Y2']
</script>
<template>
  <section class="review-editor" aria-label="样本标注编辑" @pointerdown="noteActivity" @pointermove="noteActivity" @keydown="noteActivity">
    <div class="section-heading"><div><h2>检查并修订火焰框</h2><p>拖动绘制新框；选择下方的框编辑坐标。空标签表示无火。</p></div><button class="icon-button" @click="emit('close')" aria-label="关闭编辑"><X :size="20"/></button></div>
    <div v-if="parent" class="comparison-strip"><figure><img :src="parent.url" alt="增强前的原图"><figcaption>原图 · {{parent.sample_id}}</figcaption></figure><figure><img :src="sample.url" alt="当前增强图"><figcaption>增强图 · {{sample.sample_id}}</figcaption></figure></div>
    <button type="button" class="secondary small add-box-button" @click="addBox">添加火焰框</button>
    <div class="editor-grid"><div class="image-editor"><img :src="sample.url" :alt="sample.sample_id"><svg ref="svg" :viewBox="`0 0 ${sample.width} ${sample.height}`" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" aria-label="拖动绘制火焰框"><rect v-for="(b,i) in boxes" :key="i" v-bind="rect(b)" :class="{active:i===active}"/><rect v-if="drawing" v-bind="rect(drawing)" class="drawing"/></svg></div>
    <div class="editor-controls"><label v-if="sample.route==='real'">真实场景<select v-model="realScene"><option value="">待归类</option><option v-for="scene in datasetScenes" :key="scene.id" :value="scene.id">{{scene.id==='negative'?'无火干扰':scene.label}}</option></select></label><div class="badge-row"><span class="badge neutral">{{sourceLabels[sample.source]||sample.source}}</span><span class="badge" :class="sample.review_status">{{({pending:'待审核',approved:'已通过',rejected:'已剔除'} as Record<string,string>)[sample.review_status]||sample.review_status}}</span></div><h3>{{sample.sample_id}}</h3><p>{{sample.width}} × {{sample.height}} px · {{boxes.length}} 个框</p><div v-for="(b,i) in boxes" :key="i" class="box-row" :class="{active:i===active}" @click="active=i"><span>框 {{i+1}}</span><label v-for="(_,k) in b" :key="k" class="coord-field"><small>{{coordLabels[k]}}</small><input type="number" v-model.number="boxes[i][k]" :aria-label="`框${i+1}${coordLabels[k]}`" step="1"></label><button class="icon-button" @click.stop="boxes.splice(i,1)" aria-label="删除框"><Trash2 :size="16"/></button></div><button class="text-button" @click="boxes=JSON.parse(JSON.stringify(sample.boxes))"><RotateCcw :size="15"/>恢复候选框</button><p class="context-note timing-note">本次标注用时 {{activeSeconds}} 秒（{{startedEmpty&&boxes.length>0?'新建标注':'候选修订'}}）</p><div class="button-row"><button class="primary" :disabled="busy" @click="save('approved')"><Check :size="16"/>{{continuous?'通过并下一张':'通过审核'}}</button>
    <button v-if="!continuous" type="button" class="secondary" :disabled="busy" @click="save('approved',true)">通过并下一张</button>
    <button type="button" class="secondary" :disabled="busy||!hasPrevious" @click="emit('previous')"><ArrowLeft :size="16"/>上一张</button>
    <button class="secondary danger" :disabled="busy" @click="save('rejected')">剔除样本</button></div></div></div>
  </section>
</template>
<style scoped>
.comparison-strip{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-bottom:14px}
.comparison-strip figure{margin:0;background:var(--surface-2);border-radius:10px;padding:8px;overflow:hidden}
.comparison-strip img{display:block;width:100%;max-height:220px;object-fit:contain;border-radius:6px;background:#1a1511}
.comparison-strip figcaption{margin-top:6px;font-size:12px;color:var(--muted)}
.add-box-button{margin-bottom:12px}
.badge-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:4px}
.box-row{display:grid;grid-template-columns:44px repeat(4,minmax(0,1fr)) auto;gap:6px;align-items:end;padding:6px 8px;border-radius:8px;background:var(--surface-2)}
.box-row.active{outline:1.5px solid var(--orange)}
.coord-field{display:flex;flex-direction:column;gap:2px;margin:0}
.coord-field small{font-size:11px;color:var(--muted)}
.coord-field input{padding:4px 6px;font-size:12.5px}
.timing-note{font-variant-numeric:tabular-nums}
</style>
