<script setup lang="ts">
import {computed} from 'vue'
import {datasetScenes} from './datasetScenes'

const props=defineProps<{samples:any[],sceneFor:(sample:any)=>string|null,active:string}>()
const emit=defineEmits<{select:[type:string,source?:string],versions:[]}>()
const unclassifiedRealCount=computed(()=>props.samples.filter(s=>s.route==='real'&&props.sceneFor(s)===null).length)
const cards=computed(()=>{
 const groups=new Map<string,any[]>()
 for(const sample of props.samples){
  const scene=props.sceneFor(sample)
  if(scene===null)continue
  if(!groups.has(scene))groups.set(scene,[])
  groups.get(scene)!.push(sample)
 }
 return datasetScenes.map(scene=>{
  const collection=groups.get(scene.id)??[]
  const all=collection.filter(sample=>sample.route==='physics')
  const realAll=collection.filter(sample=>sample.route==='real')
  const real=realAll.filter(sample=>sample.review_status==='approved')
  const realTotal=new Set(realAll.map(sample=>sample.source_file_sha256||sample.sha256)).size
  const realCount=new Set(real.map(sample=>sample.source_file_sha256||sample.sha256)).size
  const realPending=Math.max(realTotal-realCount,0)
  const approved=all.filter(sample=>sample.review_status==='approved')
  const pending=all.filter(sample=>sample.review_status==='pending')
  return {...scene,total:all.length,pending:pending.length,approved:approved.length,realTotal,realCount,realPending,
          realGroups:new Set(realAll.map(sample=>sample.group_id).filter(Boolean)).size,
          batches:new Set(all.map(sample=>sample.run_id)).size,image:(approved[0]??pending[0]??realAll[0])?.url}
 })
})
</script>

<template>
 <section class="scene-library" aria-label="按火情类型筛选">
  <header>
   <div class="scene-library-title">
    <h2>按火情类型筛选</h2>
    <p>系统根据场景位置、机位视角与火点数量自动归类，点击卡片可快速筛选对应样本。</p>
   </div>
   <div class="button-row">
    <button v-if="active!=='all'" type="button" class="text-button" @click="emit('select','all')">清除筛选</button>
    <button type="button" class="unclassified-pill" :class="{has:unclassifiedRealCount>0}" :aria-pressed="active==='unclassified'" @click="emit('select','unclassified','real')">待归类真实图 ({{unclassifiedRealCount}})</button>
    <button type="button" class="text-button" @click="emit('versions')">查看已发布版本</button>
   </div>
  </header>
  <div class="scene-library-grid">
   <article v-for="card in cards" :key="card.id" :class="{'is-empty':!card.total&&!card.realTotal}">
    <button type="button" :aria-pressed="active===card.id" @click="emit('select',card.id,'physics')">
    <img v-if="card.image" :src="card.image" alt="" loading="lazy">
    <span class="scene-library-caption">
     <strong>{{card.label}}</strong>
     <small v-if="card.total">{{card.batches}} 批 · {{card.total}} 张</small>
     <small v-else>暂无合成样本</small>
     <small v-if="card.total">已通过 {{card.approved}} · 待审核 {{card.pending}}<template v-if="card.total-card.approved-card.pending>0"> · 已剔除 {{card.total-card.approved-card.pending}}</template></small>
    </span>
    </button>
    <button type="button" class="scene-library-real" @click="emit('select',card.id,'real')">
     <strong>真实样本 {{card.realTotal}} 张</strong>
     <small v-if="card.realPending">已通过 {{card.realCount}} · 待审 {{card.realPending}}</small>
     <small v-else>{{card.realGroups}} 个来源组</small>
    </button>
   </article>
  </div>
  <p v-if="active==='negative'" class="context-note">已有无火候选主要来自仿真起火前的帧，审核时请确认画面无可见火焰。</p>
 </section>
</template>

<style scoped>
.scene-library{margin-bottom:28px}
header{display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:10px 16px;margin-bottom:14px}
.scene-library-title h2{margin:0;font-size:18px}
.scene-library-title p{margin:3px 0 0;font-size:12.5px;color:var(--muted);line-height:1.5}
.scene-library-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr));gap:12px}
.scene-library-grid button{background:var(--surface);border:1px solid var(--line);border-radius:10px;color:var(--ink);padding:0;text-align:left;overflow:hidden;align-self:stretch;display:flex;flex-direction:column;transition:border-color var(--t-fast) var(--ease),background var(--t-fast) var(--ease),opacity var(--t-fast) var(--ease)}
.scene-library-grid button:hover{border-color:#d8b892}
.scene-library-grid article{display:grid;grid-template-rows:1fr auto;gap:5px}
.scene-library-grid article.is-empty>button{opacity:.68;background:var(--paper)}
.scene-library-grid article.is-empty>button:hover,.scene-library-grid article.is-empty>button[aria-pressed=true]{opacity:1}
.scene-library-grid .scene-library-real{padding:7px 12px;gap:3px}
.scene-library-grid button[aria-pressed=true]{border-color:var(--orange);background:var(--soft);box-shadow:0 0 0 1px rgba(217,72,15,.15)}
.unclassified-pill{background:var(--surface);border:1px solid var(--line);border-radius:99px;padding:5px 12px;font-size:12.5px;color:var(--muted);transition:border-color var(--t-fast) var(--ease),background var(--t-fast) var(--ease),color var(--t-fast) var(--ease)}
.unclassified-pill.has{border-color:#d8b892;color:var(--ink);font-weight:500}
.unclassified-pill[aria-pressed=true]{border-color:var(--orange);background:var(--soft);color:var(--orange);font-weight:600}
.scene-library-grid img{width:100%;height:88px;object-fit:cover;display:block}
.scene-library-caption{display:grid;gap:3px;padding:10px 12px}
small{color:var(--muted);font-variant-numeric:tabular-nums}
</style>
