<script setup lang="ts">
import {computed} from 'vue'
const props=defineProps<{runs:any[];runId:string;samples:any[]}>()
const run=computed(()=>props.runs.find(r=>r.id===props.runId))
const rows=computed(()=>props.samples.filter(s=>s.run_id===props.runId))
const valid=computed(()=>rows.value.filter(s=>s.quality?.auto_screen_pass).length)
const seg=computed(()=>{const c=run.value?.count||0;const a=run.value?.approved||0,r=run.value?.rejected||0,p=Math.max(c-a-r,0);return {a,r,p,c}})
</script>
<template>
 <section v-if="run" class="batch-workflow" aria-label="批次审核进度">
  <div class="batch-progress">
   <div class="seg-bar" role="img" :aria-label="`本批${seg.c}张：已通过${run.approved}，已剔除${run.rejected}，待审核${seg.p}`">
    <span class="seg approved" :style="{width:(seg.c?seg.a/seg.c*100:0)+'%'}"></span>
    <span class="seg rejected" :style="{width:(seg.c?seg.r/seg.c*100:0)+'%'}"></span>
    <span class="seg pending" :style="{width:(seg.c?seg.p/seg.c*100:0)+'%'}"></span>
   </div>
   <div class="seg-legend">
    <span><i class="seg-dot total"></i>本批 {{seg.c}} 张</span>
    <span><i class="seg-dot approved"></i>已通过 {{run.approved}}</span>
    <span><i class="seg-dot rejected"></i>已剔除 {{run.rejected}}</span>
    <span><i class="seg-dot pending"></i>待审核 {{seg.p}}</span>
    <span><i class="seg-dot pass"></i>自动质检通过 {{valid}}<em>·仍需人工确认</em></span>
   </div>
  </div>
 </section>
</template>
<style scoped>
.batch-workflow{padding:0 0 24px;border-bottom:1px solid var(--line);margin-bottom:24px}
.batch-progress{margin-top:22px}
.seg-bar{display:flex;height:10px;border-radius:99px;overflow:hidden;background:var(--surface-2);max-width:560px}
.seg{transition:width var(--t-slow) var(--ease)}
.seg.approved{background:#5bb37f}
.seg.rejected{background:#e2694a}
.seg.pending{background:#eeb25c}
.seg-legend{display:flex;gap:18px;flex-wrap:wrap;margin-top:12px;font-size:12.5px;color:var(--muted)}
.seg-legend em{font-style:normal;color:var(--faint)}
.seg-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:1px}
.seg-dot.total{background:var(--faint)}
.seg-dot.approved{background:#5bb37f}
.seg-dot.rejected{background:#e2694a}
.seg-dot.pending{background:#eeb25c}
.seg-dot.pass{background:#c98a4b}
</style>
