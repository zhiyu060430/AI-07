import React,{useEffect,useState} from 'react'

const terminal=['succeeded','failed','cancelled','interrupted']
const percent=fraction=>fraction==null?'无完整框':(fraction*100).toFixed(2)+'%'

export function FramingRecommendation({prefix,result,request,onApply}){
 const [references,setReferences]=useState([]),[reference,setReference]=useState(''),[sample,setSample]=useState('')
 const [jobId,setJobId]=useState(''),[trial,setTrial]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('')
 const stored=Boolean(result.framing_trial)
 const baselineRows=result.samples.filter(row=>row.source==='fds_openvdb_volume'&&row.candidate_box_fraction>0)
 const base=baselineRows.find(row=>row.id===sample)??baselineRows[0]
 const report=stored?result:trial
 const framing=report?.framing_trial

 useEffect(()=>{
  if(stored)return
  let active=true
  request(prefix+'/references').then(rows=>{
   if(active)setReferences(rows.filter(row=>row.purpose==='calibration'))
  }).catch(e=>{if(active)setError(e.message)})
  return()=>{active=false}
 },[prefix,stored])
 useEffect(()=>{
  if(!jobId||stored)return
  let active=true
  const load=async()=>{
   try{
    const outcome=await request(prefix+'/synthesis/jobs/'+jobId+'/result')
    if(!active)return
    setTrial(outcome)
    if(terminal.includes(outcome.status))clearInterval(timer)
   }catch(e){if(active)setError(e.message)}
  }
  const timer=setInterval(load,3500)
  load()
  return()=>{active=false;clearInterval(timer)}
 },[jobId,prefix,stored])

 async function start(event){
  event.preventDefault()
  if(!base||!reference)return
  setBusy(true);setError('')
  try{
   const job=await request(prefix+'/synthesis/framing-trial','POST',
    {reference_id:reference,baseline_job_id:result.id,sample_id:base.id})
   setTrial(null);setJobId(job.id)
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }

 return <details open={stored||undefined}>
  <summary>真实参照 · 自动推荐焦距</summary>
  {!stored&&<form onSubmit={start}>
   <p>选择机位和画面条件相近的已审核调参参照。只试三个焦距，沿用同一物理帧、机位和光学设置。</p>
   <label>真实调参参照<select value={reference} required onChange={event=>setReference(event.target.value)}>
    <option value="">选择调参参照</option>{references.map(row=><option value={row.id} key={row.id}>{row.name}</option>)}
   </select></label>
   {!references.length&&<p>请先在「仿真与合成」建立冻结调参参照。</p>}
   <label>合成基线<select value={base?.id??''} required onChange={event=>setSample(event.target.value)}>
    {!baselineRows.length&&<option value="">需要有候选框的基础渲染帧</option>}
    {baselineRows.map(row=><option value={row.id} key={row.id}>{row.scene} · {row.viewpoint} · {row.time_s.toFixed(2)} 秒 · 候选框 {percent(row.candidate_box_fraction)}</option>)}
   </select></label>
   <button type="submit" className="be-btn" disabled={busy||!base||!reference||Boolean(jobId&&(!trial||!terminal.includes(trial.status)))}>推荐并试渲染</button>
   {jobId&&!trial&&<p role="status">{error?'':'正在查询试渲染作业…'}</p>}
  </form>}
  {error&&<p className="editor-error" role="alert">{error}</p>}
  {framing&&<>
   <p>{framing.reference_name} · {framing.reference_images} 张／{framing.reference_groups} 组 · 目标框占比 {percent(framing.target)}</p>
   <p>基线 {framing.baseline_scale} 倍 · {percent(framing.baseline_fraction)} → 初估 {framing.estimate.toFixed(2)} 倍</p>
   {!terminal.includes(report.status)&&<p role="status">试渲染已提交 · 候选 {framing.scales.join('／')} 倍</p>}
   {report.error&&<p className="editor-error" role="alert">{report.error}</p>}
   {report.status==='succeeded'&&<>
    {!framing.best&&<p>本轮没有完整火焰框且比基线更接近的候选。</p>}
    <div className="framing-candidates">{framing.ranked.map(candidate=>{
     const row=report.samples.find(item=>item.id===candidate.sample_id)
     const best=framing.best?.sample_id===candidate.sample_id
     return <figure key={candidate.sample_id}>
      {row&&<img src={row.image} alt={candidate.focal_scale+' 倍焦距试渲染'}/>}
      <figcaption>{candidate.focal_scale} 倍 · {percent(candidate.fraction)}{best?' · 推荐':''}</figcaption>
      {best&&<button className="be-btn primary" onClick={()=>onApply(candidate.focal_scale)}>填入合成焦距</button>}
     </figure>
    })}</div>
    <p>排序依据为完整候选框的尺度。请同时查看火焰边界、遮挡和机位。</p>
   </>}
  </>}
 </details>
}
