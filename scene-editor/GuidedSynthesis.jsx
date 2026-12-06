import React,{useEffect,useState} from 'react'
import {SceneCoverage} from './SceneCoverage.jsx'

const pending=status=>status==='queued'||status==='running'
const statusText={queued:'样图排队中',running:'正在渲染样图',failed:'样图渲染失败',cancelled:'样图作业已取消',interrupted:'样图作业已中断'}
const weatherNames={clear:'晴',fog:'雾'}
export const aerialBandNames={tiny:'极小火 5–<16 px',small:'小火 16–<48 px'}
export function CoverageSummary({coverage}){
 if(!coverage)return null
 return <section aria-label="多工况覆盖结果">
  <h4>工况覆盖</h4>
  <p>尺寸按图像长边缩放至 640 px 统计。物理实测验证待补，候选框待审核。</p>
  <ul>{coverage.cases.map(item=><li key={item.source_id}>
   {item.scene} · {item.source_id.slice(0,8)} · 场景版本 {item.revision}
   {item.wind_m_s!=null&&` · ${item.wind_m_s===0?'静风':`${item.wind_axis?.toUpperCase()??''} 轴 ${item.wind_m_s} m/s`}`}
   {item.cell_size_m!=null&&` · 网格 ${item.cell_size_m} m`} · {item.fire_sources} 个设定火源 · {item.has_geometry?'有场景实体':'无额外场景实体'}
   <br/>已渲染 {item.rendered}/{item.requested} · 取景通过 {item.size_pass}（极小火 {item.band_counts.tiny}，小火 {item.band_counts.small}）
   {item.positions&&<><br/>主候选框位置 · 左侧 {item.positions.left} · 中间 {item.positions.center} · 右侧 {item.positions.right} · 多框 {item.multi_fire_candidates} 张</>}
  </li>)}</ul>
 </section>
}
function candidateWidthAt640(sample){
 const largest=sample.candidate_boxes?.reduce((best,box)=>{
  const area=([x1,y1,x2,y2])=>(x2-x1)*(y2-y1)
  return !best||area(box)>area(best)?box:best
 },null)
 if(!largest||!sample.image_size)return null
 const [width,height]=sample.image_size
 return Math.round((largest[2]-largest[0])*width*640/Math.max(width,height))
}

export function GuidedSynthesis({prefix,targets,sources,outdoorSources,selectedJob,resumeJob,request,onOpenRender,onSubmitted}){
 const [target,setTarget]=useState('standard')
 const [productionTimes,setProductionTimes]=useState('')
 const [selectedSource,setSelectedSource]=useState('')
 const [selectedCases,setSelectedCases]=useState([])
 const [preview,setPreview]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const [confirmed,setConfirmed]=useState(false)
 const source=sources.find(job=>job.id===selectedSource)||sources.find(job=>job.id===selectedJob)||sources[0]
 const wideSmallFlame=source?.payload.config?.scene_id==='tpl_forest_wide_small_flame'
 const activeTarget=target==='wide_small_flame'&&!wideSmallFlame?'standard':target
 const multi=activeTarget==='aerial_coverage'
 const maxTimes=multi?Math.floor(8/Math.max(2,selectedCases.length)):12
 const caseIds=selectedCases.filter(id=>outdoorSources.some(job=>job.id===id))
 const previewId=preview?.id
 const waiting=pending(preview?.status)
 const resumeId=resumeJob?.id
 const resumePlan=resumeJob?.payload.plan
 const resumeTarget=resumePlan?.guided_preview.target
 const resumeSource=resumePlan?.sources[0]?.id
 const resumeCases=resumePlan?.sources.map(item=>item.id).join(',')
 const resumeTimes=resumePlan?.guided_preview.production_times
 useEffect(()=>{
  if(!resumeId)return
  setTarget(resumeTarget);setSelectedSource(resumeSource);setProductionTimes(resumeTimes??'');setConfirmed(false);setError('')
  if(resumeTarget==='aerial_coverage')setSelectedCases(resumeCases.split(','))
  setPreview({id:resumeId,status:'queued'})
 },[resumeId,resumeTarget,resumeSource,resumeCases,resumeTimes])
 useEffect(()=>{
  if(!previewId||!waiting)return
  let active=true,timer
  async function poll(){
   try{
    const result=await request(`${prefix}/synthesis/jobs/${previewId}/result`)
    if(!active)return
    setPreview(result);setError('')
    if(!pending(result.status))return
   }catch(e){if(active)setError(e.message)}
   if(active)timer=setTimeout(poll,3000)
  }
  poll()
  return()=>{active=false;clearTimeout(timer)}
 },[prefix,previewId,waiting,request])

 function reset(){setPreview(null);setError('');setConfirmed(false)}
 async function start(){
  reset();setBusy(true)
  try{
   const job=await request(prefix+'/synthesis/guide/preview','POST',{
    ...(multi?{source_ids:caseIds}:{source_id:source.id}),target:activeTarget,idempotency_key:crypto.randomUUID(),
    ...(productionTimes===''?{}:{production_times:Number(productionTimes)}),
   })
   if(!multi)setSelectedSource(source.id)
   setPreview({id:job.id,status:'queued'})
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }
 async function confirm(){
  setError('');setBusy(true)
  try{
   const job=await request(prefix+'/synthesis/guide/confirm','POST',{preview_id:previewId})
   setConfirmed(true);onSubmitted(job)
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }

 const samples=preview?.status==='succeeded'?preview.samples:[]
 const minimumBoxes=preview?.guided_preview?.minimum_boxes??1
 const production=preview?.guided_production
 const canConfirm=production?.batch_count>0
 const targetInfo=targets.find(item=>item.id===activeTarget)
 const invalidTimes=productionTimes!==''&&(!Number.isInteger(Number(productionTimes))||Number(productionTimes)<1||Number(productionTimes)>maxTimes)
 return <section className="guided-synthesis" aria-label="场景合成方案">
  <h4>场景合成方案</h4>
  <label>合成方案<select value={activeTarget} disabled={busy||waiting} onChange={e=>{reset();setTarget(e.target.value)}}>
   <option value="standard">常规可见火焰</option>
   {targets.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}
   <option value="small_flame">远景小火</option>
   {wideSmallFlame&&<option value="wide_small_flame">横向小火 · 对照设置</option>}
  </select></label>
  <p>{targetInfo?.description??(activeTarget==='wide_small_flame'?'使用固定发光映射和 1.17 倍焦距，复用横向小火工况。':activeTarget==='small_flame'?'自动扩大取景范围，让火焰在画面中占比更小。':'采用场景侧视机位，生成常规火焰样图。')}</p>
  {targetInfo&&<p>雾改变画面能见度；风、温湿度和火源沿用已完成的 FDS 工况。</p>}
  {multi?<>
   <fieldset><legend>已完成的室外 FDS 工况（选 2–4 个）</legend>
    {outdoorSources.map(job=><label key={job.id}><input type="checkbox" checked={caseIds.includes(job.id)}
     disabled={busy||waiting||(!caseIds.includes(job.id)&&caseIds.length>=4)} onChange={()=>{reset();setSelectedCases(caseIds.includes(job.id)?caseIds.filter(id=>id!==job.id):[...caseIds,job.id])}}/>
     {job.payload.name||'FDS 工况'} · {job.id.slice(0,8)} · {job.payload.config.editor_scene?.scenario??'室外'}</label>)}
   </fieldset>
   {outdoorSources.length<2&&<button type="button" className="be-btn" onClick={onOpenRender}>前往 FDS 渲染</button>}
   <label>每工况的批量时刻数<input type="number" min="1" max={maxTimes} step="1" placeholder="默认最多 2 个" value={productionTimes}
    disabled={busy||waiting} onChange={e=>{reset();setProductionTimes(e.target.value)}}/></label>
   <button type="button" className="be-btn primary" disabled={busy||waiting||caseIds.length<2||invalidTimes} onClick={start}>生成预览样图</button>
  </>:source?<>
   <label>复用当前场景的 FDS 工况<select disabled={busy||waiting} value={source.id} onChange={e=>{reset();setSelectedSource(e.target.value)}}>
    {sources.map(job=><option key={job.id} value={job.id}>{job.payload.name||'FDS 工况'} · {job.id.slice(0,6)}</option>)}
   </select></label>
   <label>批量时刻数<input type="number" min="1" max="12" step="1" placeholder="默认最多 3 个" value={productionTimes}
    disabled={busy||waiting} onChange={e=>{reset();setProductionTimes(e.target.value)}}/></label>
   <button type="button" className="be-btn primary" disabled={busy||waiting||invalidTimes} onClick={start}>生成预览样图</button>
  </>:<>
   <p>当前场景需要先完成一次 FDS 仿真。已有工况在完成后会自动出现。</p>
   <button type="button" className="be-btn" onClick={onOpenRender}>前往 FDS 渲染</button>
  </>}
  {statusText[preview?.status]&&<p role="status">{statusText[preview.status]}{preview.error?' · '+preview.error:''}</p>}
  {error&&<p role="alert" className="editor-error">{error}</p>}
  <CoverageSummary coverage={preview?.coverage}/>
  <SceneCoverage reports={preview?.scene_coverage}/>
  {!!samples.length&&<>
   <div className="guided-preview-grid">
   {samples.map(sample=><figure key={sample.id}>
    <div className="guided-sample"><img src={sample.image} alt={`${sample.viewpoint}火焰样图`}/>
     {sample.candidate_boxes?.map(([x1,y1,x2,y2],index)=><span key={index} aria-hidden="true" style={{left:`${100*x1}%`,top:`${100*y1}%`,width:`${100*(x2-x1)}%`,height:`${100*(y2-y1)}%`}}/>)}
    </div>
    <figcaption>{sample.viewpoint} · {weatherNames[sample.weather]??sample.weather} · {sample.time_s.toFixed(2)} s
     <br/>{sample.candidate_box_fraction?`${sample.candidate_boxes?.length??0} 个候选框 · 最大占画面 ${(100*sample.candidate_box_fraction).toFixed(2)}%`:'没有可见火焰候选框'}
     {activeTarget==='aerial_small'&&candidateWidthAt640(sample)!==null&&<><br/>按 640 px 输入估算，最大框约 {candidateWidthAt640(sample)} px 宽</>}
     {multi&&<><br/>{sample.source_id?.slice(0,8)} · {aerialBandNames[sample.coverage_band]}</>}
     {(multi?production?.excluded[sample.id]:production?.excluded[sample.viewpoint])&&<><br/>暂不扩批 · {multi?production.excluded[sample.id]:production.excluded[sample.viewpoint]}</>}
    </figcaption>
   </figure>)}
   </div>
   {canConfirm?<>
    <p>{multi?`将按 ${production.source_count} 个工况中通过的取景组合扩批。`:`确认后按${production.viewpoints.join('、')}机位批量生成。`}请在审核时核对小火、被挡火焰和独立火点。</p>
    <button type="button" className="be-btn primary" disabled={busy||confirmed} onClick={confirm}>
     {confirmed?'已提交基础图作业':`确认生成 ${production.batch_count} 张基础图`}
    </button>
   </>:<p>{multi?'扩批需要至少两个工况通过筛选，并覆盖两档火焰尺度。偏置取景方案还需覆盖画面左右侧。':minimumBoxes>1?'没有同时满足火点数量和取景要求的机位。':'暂时没有通过样图检查的机位。'}可调整场景机位或更换工况后再试。</p>}
  </>}
 </section>
}
