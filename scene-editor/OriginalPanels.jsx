import React,{useEffect,useState} from 'react'
import {Camera,ListChecks,Sparkles} from 'lucide-react'
import {GenerationSettings,SceneRuns,INITIAL_GENERATION} from 'original-editor-panels'
import {originalApi} from './original-api.js'
import {PhysicalPlayback} from './PhysicalPlayback.jsx'
import {SynthesisPanel} from './SynthesisPanel.jsx'

export function useOriginalPanels({api,prefix,project,scene,draft,dirty,save,notify,fail,setTab}){
 // 默认使用高拟真 Blender Mantaflow 引擎，同时保留 FDS 物理场作为可选路线
 const [generation,setGeneration]=useState({...INITIAL_GENERATION,viewpoints:['侧视'],frame_count:24})
 const [jobs,setJobs]=useState([]),[open,setOpen]=useState(null),[submitting,setSubmitting]=useState(false)
 const [engine,setEngine]=useState('blender'),[duration,setDuration]=useState(12)
 const [loadError,setLoadError]=useState(''),[submitError,setSubmitError]=useState(''),[mesh,setMesh]=useState('auto')
 const domain=draft?.domain||scene?.config?.editor_scene?.domain||(draft?.scenario==='林区火灾'?[40,40,20]:[8,6,3])
 const countCells=dx=>domain.reduce((n,d)=>n*Math.round(d/dx),1)
 const [recommendation,setRecommendation]=useState(null),[meshError,setMeshError]=useState('')

 useEffect(()=>{
  let active=true;setRecommendation(null);setMeshError('')
  if(!scene||!draft||engine!=='fds')return
  const timer=setTimeout(()=>{
   api(prefix+'/scene-editor/grid-recommendation','POST',{scene_id:scene.id,editor_scene:draft,temperature:generation.temperature})
    .then(v=>{if(active)setRecommendation(v)})
    .catch(e=>{if(active)setMeshError(e.message)})
  },350)
  return()=>{active=false;clearTimeout(timer)}
 },[scene?.id,JSON.stringify(draft),generation.temperature,engine])

 const recommended=recommendation?.recommended?.cell_size_m
 const cellSize=mesh==='auto'?recommended:Number(mesh),cells=cellSize?countCells(cellSize):null
 const refresh=async()=>{try{const value=await originalApi('/api/v1/jobs?scene='+encodeURIComponent(scene?.id||''));setJobs(value.jobs);setOpen(id=>id||value.jobs[0]?.job_id);setLoadError('')}catch(e){setLoadError(e.message)}}
 useEffect(()=>{if(!scene)return;setOpen(new URLSearchParams(location.search).get('job'));refresh();const timer=setInterval(refresh,3000);return()=>clearInterval(timer)},[scene?.id])

 const submit=async()=>{
  if(submitting)return
  setSubmitting(true);setSubmitError('');fail('')
  try{
   if(engine==='fds'&&mesh==='auto'&&!recommendation)throw new Error(meshError||'正在计算网格推荐，请稍候')
   const row=dirty||!scene.config.editor_scene?await save():scene
   if(!row)return
   const job=await api(prefix+'/scene-editor/generate','POST',{
    scene_id:scene.id,
    scene_revision:row.config.editor_scene.revision,
    generation:{...generation,engine,...(engine==='fds'?{duration_s:duration,cell_size_m:cellSize,mesh_policy:mesh==='auto'?'auto':'manual'}:{})},
    idempotency_key:crypto.randomUUID()
   })
   await refresh();setOpen(job.id);setTab('jobs')
   notify('已提交 '+(engine==='blender'?'写实 Blender':'FDS 物理场')+' 仿真任务')
  }catch(e){setSubmitError(e.message);fail(e.message);setTab('render')}finally{setSubmitting(false)}
 }

 const send=async ids=>{try{await originalApi('/api/v1/review-queue',{method:'POST',body:JSON.stringify({samples:ids})});notify('已送入样本审核队列');return true}catch(e){fail(e.message);return false}}
 const catalog={weathers:['晴','雨','雪'],viewpoints:['侧视','俯视','第一人称'],augmentations:['噪声','模糊','光照变化'],frame_count:{max:48}}

 return {submit,submitting,viewpoints:generation.viewpoints,tabs:[
  {id:'render',label:'渲染',icon:Camera,content:<>
   {submitError&&<p className="editor-error" role="alert">{submitError}</p>}
   <div className="original-route">
    <div className="engine-switch" role="radiogroup" aria-label="仿真引擎">
     <button type="button" className={engine==='blender'?'active':''} onClick={()=>setEngine('blender')}>写实 Blender（推荐）</button>
     <button type="button" className={engine==='fds'?'active':''} onClick={()=>setEngine('fds')}>FDS 物理场</button>
    </div>
    <p className="engine-hint">{engine==='blender'?'Mantaflow 高细节流体 + 物理黑体火焰渲染，默认推荐。':'FDS 三维 CFD 物理场求解后交由 Blender 体积渲染。'}</p>
    {engine==='fds'&&<details className="fds-advanced" open>
     <summary>FDS 求解参数</summary>
     <label>网格尺寸
      <select aria-label="FDS网格尺寸" value={mesh} onChange={e=>setMesh(e.target.value)}>
       <option value="auto">自动推荐 · {recommended?recommended+' m':'计算中…'}</option>
       {[.05,.075,.1,.15,.2,.25,.3,.4,.5,.75,1].map(dx=><option key={dx} value={dx}>{dx} m</option>)}
      </select>
     </label>
     <p className="mesh-meta">计算域 {domain.join('×')} m · 约 {cells?.toLocaleString()||'—'} 网格{cells>120000?'（超出上限）':''}</p>
     {meshError&&<p className="editor-error" role="alert">{meshError}</p>}
     <label>求解时长（秒）<input type="number" min="3" max="60" value={duration} onChange={e=>setDuration(Number(e.target.value))}/></label>
     {generation.weathers.includes('雨')&&<>
      <label>降雨强度（mm/h）<input type="number" min="0.1" max="50" step="0.5" value={generation.rain_mm_h??5} onChange={e=>setGeneration(g=>({...g,rain_mm_h:Number(e.target.value)}))}/></label>
      <label>雨滴直径（μm）<input type="number" min="100" max="3000" step="100" value={generation.rain_diameter_um??1000} onChange={e=>setGeneration(g=>({...g,rain_diameter_um:Number(e.target.value)}))}/></label>
     </>}
    </details>}
   </div>
   <GenerationSettings physicalMode={engine==='fds'} catalog={catalog} environment={draft?.scenario==='房间火灾'?'室内':'室外'} form={generation} setForm={setGeneration} submitting={submitting} blocked="" onSubmit={submit} notify={notify}/>
  </>},
  {id:'synthesis',label:'合成',icon:Sparkles,content:<SynthesisPanel project={project} sceneId={scene?.id} selectedJob={open} onSubmitted={job=>{setOpen(job.id);refresh();notify('合成任务已提交')}}/>},
  {id:'jobs',label:'作业',icon:ListChecks,badge:jobs.some(j=>['running','queued'].includes(j.state)),content:<>
   <div className="original-route job-actions"><button className="be-btn primary" disabled={submitting} onClick={submit}>{submitting?'提交中…':'开始新作业'}</button><button className="be-btn" onClick={()=>setTab('render')}>参数</button><button className="be-btn" onClick={()=>setTab('synthesis')}>合成</button></div>
   {loadError&&<p className="editor-error" role="alert">{loadError}</p>}
   <label className="original-route">当前作业<select aria-label="当前作业" value={open||''} onChange={e=>setOpen(e.target.value)}>{jobs.map(j=><option key={j.job_id} value={j.job_id}>{j.request?.[0]?.name||j.job_id} · {({queued:'排队中',running:'运行中',succeeded:'已完成',failed:'失败',cancelled:'已取消'})[j.state]||j.state}</option>)}</select></label>
   <PhysicalPlayback job={open} project={project}/>
   <details className="original-route"><summary>帧序列与送审</summary><SceneRuns sceneJobs={jobs} openJob={open} setOpenJob={setOpen} admit={send} datasetId={project} fail={e=>fail(e.message||String(e))} notify={notify} refreshJobs={refresh}/></details>
   <p className="original-route"><a href={`/?project=${project}&run=${open||''}#samples`}>样本审核</a> · <a href={`/?project=${project}&run=${open||''}#versions`}>版本导出</a></p>
  </>}
 ]}
}
