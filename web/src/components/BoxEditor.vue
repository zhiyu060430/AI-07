<script setup lang="ts">
import {nextTick,onMounted,onUnmounted,ref,watch} from 'vue'
import {ArrowLeft,Trash2,RotateCcw,Check,Plus,X} from 'lucide-vue-next'
import {datasetScenes} from './datasetScenes'
type ReviewProgress={index:number;total:number;pending:number;runName?:string}
const props=defineProps<{sample:any;busy:boolean;parent?:any;continuous?:boolean;hasPrevious?:boolean;progress?:ReviewProgress|null}>()
const emit=defineEmits<{save:[boxes:number[][],decision:string,timing?:{active_s:number;mode:string},advance?:boolean,realScene?:string];close:[];previous:[]}>()
const realScene=ref('')
const boxes=ref<number[][]>([]), drawing=ref<number[]|null>(null), svg=ref<SVGSVGElement|null>(null), active=ref(-1)
const activeSeconds=ref(0), startedEmpty=ref(true)
let lastActivity=Date.now()
watch(()=>props.sample,s=>{boxes.value=s?JSON.parse(JSON.stringify(s.boxes)):[];active.value=-1;activeSeconds.value=0;lastActivity=Date.now();startedEmpty.value=boxes.value.length===0;realScene.value=s?.real_scene??''},{immediate:true})
const timer=setInterval(()=>{if(document.visibilityState==='visible'&&Date.now()-lastActivity<15000)activeSeconds.value++},1000)
function onKeydown(event:KeyboardEvent){
 if(event.key==='Escape'){emit('close')}
}
onMounted(()=>window.addEventListener('keydown',onKeydown))
onUnmounted(()=>{clearInterval(timer);window.removeEventListener('keydown',onKeydown)})
function noteActivity(){lastActivity=Date.now()}
function saveTiming(){return{active_s:activeSeconds.value,mode:startedEmpty.value&&boxes.value.length>0?'scratch':'candidate'}}
function save(decision:string,advance=false){
 emit('save',boxes.value,decision,saveTiming(),advance,props.sample.route==='real'?realScene.value:undefined)
}
function point(event:PointerEvent){const r=svg.value!.getBoundingClientRect();return [Math.max(0,Math.min(props.sample.width,(event.clientX-r.left)/r.width*props.sample.width)),Math.max(0,Math.min(props.sample.height,(event.clientY-r.top)/r.height*props.sample.height))]}
function down(event:PointerEvent){if(event.button!==0)return; const p=point(event);drawing.value=[...p,...p];svg.value?.setPointerCapture(event.pointerId)}
function move(event:PointerEvent){if(drawing.value){const p=point(event);drawing.value=[drawing.value[0],drawing.value[1],...p]}}
function up(){if(drawing.value){let[x0,y0,x1,y1]=drawing.value;if(Math.abs(x1-x0)>2&&Math.abs(y1-y0)>2){boxes.value.push([Math.round(Math.min(x0,x1)),Math.round(Math.min(y0,y1)),Math.round(Math.max(x0,x1)),Math.round(Math.max(y0,y1))]);active.value=boxes.value.length-1}drawing.value=null}}
async function addBox(){boxes.value.push([Math.round(props.sample.width*.2),Math.round(props.sample.height*.2),Math.round(props.sample.width*.6),Math.round(props.sample.height*.6)]);active.value=boxes.value.length-1;await nextTick();document.querySelector<HTMLInputElement>('.bbox-card:last-of-type input')?.focus()}
function rect(b:number[]){return{x:Math.min(b[0],b[2]),y:Math.min(b[1],b[3]),width:Math.abs(b[2]-b[0]),height:Math.abs(b[3]-b[1])}}
function boxSizeText(b:number[]){return `${Math.round(Math.abs(b[2]-b[0]))} × ${Math.round(Math.abs(b[3]-b[1]))} px`}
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
    <div class="review-head">
      <div class="review-head-main">
        <div class="review-title-row">
          <h2>检查并修订火焰框</h2>
          <span v-if="progress" class="review-progress-pill">第 {{progress.index}} / {{progress.total}} 张 · 待审核 {{progress.pending}} 张</span>
          <span v-if="progress?.runName" class="review-run-name">{{progress.runName}}</span>
        </div>
        <p>在左侧画面拖动绘制新框；在右侧卡片微调坐标，空列表表示无火样本。</p>
      </div>
      <button type="button" class="secondary small review-close-btn" @click="emit('close')" aria-label="关闭编辑"><X :size="15"/>返回列表 (Esc)</button>
    </div>
    <div v-if="parent" class="comparison-strip"><figure><img :src="parent.url" alt="增强前的原图"><figcaption>原图 · {{parent.sample_id}}</figcaption></figure><figure><img :src="sample.url" alt="当前增强图"><figcaption>增强图 · {{sample.sample_id}}</figcaption></figure></div>
    <div class="review-body">
      <div class="review-canvas-col">
        <div class="image-editor">
          <img :src="sample.url" :alt="sample.sample_id">
          <svg ref="svg" :viewBox="`0 0 ${sample.width} ${sample.height}`" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" aria-label="拖动绘制火焰框">
            <rect v-for="(b,i) in boxes" :key="i" v-bind="rect(b)" :class="{active:i===active}"/>
            <rect v-if="drawing" v-bind="rect(drawing)" class="drawing"/>
          </svg>
        </div>
      </div>
      <div class="editor-controls">
        <div class="controls-top">
          <div class="badge-row">
            <span class="badge neutral">{{sourceLabels[sample.source]||sample.source}}</span>
            <span class="badge" :class="sample.review_status">{{({pending:'待审核',approved:'已通过',rejected:'已剔除'} as Record<string,string>)[sample.review_status]||sample.review_status}}</span>
          </div>
          <h3>{{sample.sample_id}}</h3>
          <p class="sample-meta-line">{{sample.width}} × {{sample.height}} px · {{boxes.length}} 个火焰框</p>
        </div>
        <label v-if="sample.route==='real'" class="scene-select-field">真实场景<select v-model="realScene"><option value="">待归类</option><option v-for="scene in datasetScenes" :key="scene.id" :value="scene.id">{{scene.id==='negative'?'无火干扰':scene.label}}</option></select></label>
        <div class="boxes-header">
          <span>火焰框列表</span>
          <div class="boxes-header-actions">
            <button type="button" class="secondary small" @click="addBox"><Plus :size="13"/>添加火焰框</button>
            <button type="button" class="text-button small-link" @click="boxes=JSON.parse(JSON.stringify(sample.boxes))"><RotateCcw :size="13"/>恢复候选框</button>
          </div>
        </div>
        <div class="boxes-scroll">
          <p v-if="!boxes.length" class="context-note empty-boxes">当前无火焰框（将标记为无火样本），可直接在左侧图片上拖动绘制。</p>
          <article
            v-for="(b,i) in boxes"
            :key="i"
            class="bbox-card"
            :class="{active:i===active}"
            @click="active=i"
            @mouseenter="active=i"
          >
            <div class="bbox-card-head">
              <div class="bbox-title-group">
                <span class="bbox-index">#{{i+1}}</span>
                <span class="bbox-dims">{{boxSizeText(b)}}</span>
              </div>
              <button type="button" class="bbox-del" @click.stop="boxes.splice(i,1);if(active===i)active=-1" aria-label="删除框" title="删除该框"><Trash2 :size="14"/></button>
            </div>
            <div class="bbox-coords">
              <label v-for="(_,k) in b" :key="k" class="bbox-field">
                <span>{{coordLabels[k]}}</span>
                <input type="number" v-model.number="boxes[i][k]" :aria-label="`框${i+1}${coordLabels[k]}`" step="1" @focus="active=i">
              </label>
            </div>
          </article>
        </div>
        <div class="controls-footer">
          <p class="context-note timing-note">本次标注用时 {{activeSeconds}} 秒（{{startedEmpty&&boxes.length>0?'新建标注':'候选修订'}}）</p>
          <div class="button-row">
            <button class="primary" :disabled="busy" @click="save('approved')"><Check :size="16"/>{{continuous?'通过并下一张':'通过审核'}}</button>
            <button v-if="!continuous" type="button" class="secondary" :disabled="busy" @click="save('approved',true)">通过并下一张</button>
            <button type="button" class="secondary" :disabled="busy||!hasPrevious" @click="emit('previous')"><ArrowLeft :size="16"/>上一张</button>
            <button class="secondary danger" :disabled="busy" @click="save('rejected')">剔除样本</button>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
<style scoped>
.review-editor{margin:0;padding:22px 24px;display:flex;flex-direction:column;gap:16px;min-height:0}
.review-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;padding-bottom:14px;border-bottom:1px solid var(--line);flex-shrink:0}
.review-head-main{min-width:0}
.review-title-row{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px}
.review-head h2{margin:0;font-size:19px}
.review-head p{margin:4px 0 0;font-size:12.5px;color:var(--muted)}
.review-progress-pill{padding:3px 10px;border-radius:99px;background:var(--soft);color:var(--orange);font-size:12px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap}
.review-run-name{font-size:12px;color:var(--muted);max-width:28ch;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.review-close-btn{flex-shrink:0}

.comparison-strip{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;flex-shrink:0}
.comparison-strip figure{margin:0;background:var(--surface-2);border-radius:10px;padding:8px;overflow:hidden}
.comparison-strip img{display:block;width:100%;max-height:180px;object-fit:contain;border-radius:6px;background:#1a1511}
.comparison-strip figcaption{margin-top:6px;font-size:12px;color:var(--muted)}

.review-body{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(320px,1fr);gap:24px;align-items:start;min-height:0}
.review-canvas-col{display:flex;justify-content:center;align-items:flex-start;min-width:0;background:#1e1712;border-radius:10px;padding:12px}
.review-canvas-col .image-editor{position:relative;width:fit-content;max-width:100%;background:transparent;border-radius:6px;overflow:hidden;line-height:0}
.review-canvas-col .image-editor>img{display:block;width:auto;max-width:100%;max-height:62vh;height:auto}

.editor-controls{display:flex;flex-direction:column;gap:12px;min-width:0}
.controls-top h3{margin:6px 0 2px;font-size:15px;overflow-wrap:anywhere}
.sample-meta-line{margin:0;font-size:12.5px;color:var(--muted)}
.scene-select-field{font-size:13px}
.boxes-header{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;padding-top:10px;border-top:1px solid var(--line)}
.boxes-header>span{font-size:13px;font-weight:650;color:var(--ink)}
.boxes-header-actions{display:flex;align-items:center;gap:10px}
.small-link{font-size:12px}
.boxes-scroll{display:flex;flex-direction:column;gap:8px;max-height:29vh;overflow-y:auto;padding:2px 2px 4px}
.empty-boxes{margin:0;font-size:12.5px;padding:12px;border-radius:8px;background:var(--surface-2)}
.badge-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}

.bbox-card{display:flex;flex-direction:column;gap:8px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--paper);transition:border-color var(--t-fast) var(--ease),box-shadow var(--t-fast) var(--ease),background var(--t-fast) var(--ease)}
.bbox-card:hover{border-color:#d8b892}
.bbox-card.active{border-color:var(--orange);background:#fffaf4;box-shadow:0 0 0 2.5px rgba(217,72,15,.12)}
.bbox-card-head{display:flex;align-items:center;justify-content:space-between;gap:8px}
.bbox-title-group{display:flex;align-items:center;gap:8px}
.bbox-index{display:inline-flex;align-items:center;justify-content:center;min-width:26px;height:20px;padding:0 6px;border-radius:99px;background:var(--soft);color:var(--orange);font-size:11.5px;font-weight:700;font-variant-numeric:tabular-nums}
.bbox-card.active .bbox-index{background:var(--orange);color:#fff}
.bbox-dims{font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.bbox-del{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:6px;background:transparent;color:var(--muted);transition:background var(--t-fast) var(--ease),color var(--t-fast) var(--ease)}
.bbox-del:hover{background:#fbe3dc;color:#b03311}

.bbox-coords{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.bbox-field{display:flex;flex-direction:column;gap:3px;margin:0;min-width:0}
.bbox-field span{font-size:11px;font-weight:600;color:var(--muted);letter-spacing:.03em;padding-left:2px}
.bbox-field input{width:100%;min-width:0;min-height:32px;margin:0;padding:4px 6px;border:1px solid var(--line);border-radius:6px;background:#fff;color:var(--ink);font-size:12.5px;font-weight:600;font-variant-numeric:tabular-nums;text-align:center;transition:border-color var(--t-fast) var(--ease),box-shadow var(--t-fast) var(--ease)}
.bbox-field input:hover{background:#fff;border-color:#d4bfa4}
.bbox-field input:focus{border-color:var(--orange);background:#fff;box-shadow:0 0 0 2.5px rgba(217,72,15,.14)}

.controls-footer{display:flex;flex-direction:column;gap:10px;padding-top:12px;border-top:1px solid var(--line)}
.timing-note{margin:0;font-size:12.5px;font-variant-numeric:tabular-nums}

@media(max-width:960px){
 .review-body{grid-template-columns:1fr;gap:16px}
 .review-canvas-col .image-editor>img{max-height:48vh}
 .boxes-scroll{max-height:none}
}
</style>
