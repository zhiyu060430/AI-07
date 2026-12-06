export function detectorVerdict(experiment:any){
 const delta=experiment?.result?.delta_pp?.mAP50
 if(typeof delta!=='number')return {visible:false,up:false,sentence:''}
 return {visible:true,up:delta>=0,sentence:`加入合成数据后，mAP50 ${delta>=0?'提升':'下降'} ${Math.abs(delta).toFixed(2)} 个百分点`}
}

export function distributionDelta(baseline:any, candidate:any){
 const a=baseline?.result,b=candidate?.result
 const left=a?.evaluation_snapshot,right=b?.evaluation_snapshot
 if(!left?.real_reference?.sha256||!right?.real_reference?.sha256||baseline.id===candidate.id
    ||left.synthetic_snapshot_sha256===right.synthetic_snapshot_sha256
    ||left.real_reference.sha256!==right.real_reference.sha256
    ||left.view!==right.view||left.selection!==right.selection||left.intent!==right.intent
    ||left.crop_policy!==right.crop_policy||left.crop_padding_fraction!==right.crop_padding_fraction
    ||a.metric!==b.metric||a.real_count!==b.real_count||a.synthetic_count!==b.synthetic_count
    ||left.source_groups?.synthetic!==right.source_groups?.synthetic
    ||!Number.isFinite(a.value)||!Number.isFinite(b.value)) return null
 return b.value-a.value
}

function canonicalResult(value:unknown){
 return JSON.stringify(value,(_key,item)=>item&&typeof item==='object'&&!Array.isArray(item)
  ? Object.fromEntries(Object.keys(item).sort().map(key=>[key,item[key]])) : item)
}

export function evaluationReportForJob<T extends {id:string;kind:string;result:unknown}>(
 job:{id:string;kind:string;status:string;result:unknown}|undefined,records:readonly T[]){
 if(job?.status!=='succeeded')return undefined
 if(job.kind==='detector-pair')return records.find(record=>record.kind===job.kind&&record.id===job.id)
 if(job.kind!=='fid'||!job.result)return undefined
 // FID archives store the same report on the job and experiment, with separate IDs.
 const result=canonicalResult(job.result)
 const matches=records.filter(record=>record.kind==='fid'&&canonicalResult(record.result)===result)
 return matches.length===1?matches[0]:undefined
}

export function evaluationResultPages<T extends {id:string;kind:string;result:any}>(records:readonly T[]){
 const pages:{id:string;records:T[]}[]=[]
 const distributionPages=new Map<string,{id:string;records:T[]}>()
 for(const record of records){
  const {metric,evaluation_snapshot:snapshot}=record.result
  const view=snapshot?.view
  if(record.kind==='fid'&&typeof metric==='string'&&metric.startsWith('FID-')&&
     snapshot?.real_snapshot_sha256&&snapshot.synthetic_snapshot_sha256&&['whole','flame'].includes(view)){
   // Match the submission's frozen inputs and settings, omitting its per-view setting.
   const key=JSON.stringify([snapshot.real_run,snapshot.real_reference?.id,snapshot.synthetic_run,
    snapshot.real_snapshot_sha256,snapshot.synthetic_snapshot_sha256,snapshot.selection,
    snapshot.synthetic_mode,snapshot.positive_only,metric])
   const page=distributionPages.get(key)
   if(!page){
    const next={id:`fid:${key}`,records:[record]}
    distributionPages.set(key,next)
    pages.push(next)
    continue
   }
   if(page.records[0].result.evaluation_snapshot.view!==view&&page.records.length===1){
    if(view==='whole')page.records.unshift(record)
    else page.records.push(record)
    continue
   }
  }
  pages.push({id:record.id,records:[record]})
 }
 return pages
}

export type FidSelection = 'raw' | 'enhanced' | 'all'

export function fidBatchSelections(samples:any[], referenceHashes:ReadonlySet<string>){
 const approved=samples.filter(sample=>sample.review_status==='approved'&&sample.boxes?.length)
 const choices:{id:FidSelection;count:number}[]=[]
 for(const id of ['raw','enhanced','all'] as const){
  const rows=approved.filter(sample=>id==='all'||(id==='enhanced'?sample.source==='diffusion':sample.source!=='diffusion'))
  if(rows.length<2||rows.some(sample=>!sample.sha256||referenceHashes.has(sample.sha256)||
     (sample.review&&sample.review.image_sha256!==sample.sha256))||new Set(rows.map(sample=>sample.sha256)).size!==rows.length)continue
  if(id==='all'&&(rows.every(sample=>sample.source==='diffusion')||rows.every(sample=>sample.source!=='diffusion')))continue
  choices.push({id,count:rows.length})
 }
 return choices
}
