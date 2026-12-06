import React,{useEffect,useRef,useState} from 'react'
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
 const [tuning,setTuning]=useState(null)
 const [primaryRamp,setPrimaryRamp]=useState(''),[secondaryRamp,setSecondaryRamp]=useState('')
 const [independent,setIndependent]=useState(()=>new URLSearchParams(location.search).get('reference_mode')==='independent')
 const [loadError,setLoadError]=useState(''),[submitError,setSubmitError]=useState(''),[mesh,setMesh]=useState('auto')
 const previousSettings=useRef(null)
 const wideSmallFlame=scene?.config?.scene_id==='tpl_forest_wide_small_flame'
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
 useEffect(()=>{
  if(!scene)return
  setTuning(null);setPrimaryRamp('');setSecondaryRamp('')
  if(wideSmallFlame){
   previousSettings.current??={engine,mesh,duration,generation}
   const saved=scene.config
   setEngine('fds');setMesh(String(saved.cell_size_m));setDuration(saved.duration_s)
   setGeneration({...INITIAL_GENERATION,temperature:saved.ambient_temperature_c,humidity:saved.ambient_relative_humidity_pct,
    wind_speed:Math.abs(saved.wind_m_s),wind_axis:`${saved.wind_m_s<0?'-':'+'}${saved.wind_axis}`,
    seed:saved.seed,frame_count:saved.output_frames,viewpoints:['侧视'],weathers:[saved.physical_weather]})
  }else if(previousSettings.current){
   const saved=previousSettings.current
   previousSettings.current=null
   setEngine(saved.engine);setMesh(saved.mesh);setDuration(saved.duration);setGeneration({...saved.generation,wind_axis:'+x'})
  }else setGeneration(g=>({...g,wind_axis:'+x'}))
  setOpen(new URLSearchParams(location.search).get('job'));refresh()
  const timer=setInterval(refresh,3000);return()=>clearInterval(timer)
 },[scene?.id])

 const submit=async()=>{
  if(submitting)return
  setSubmitting(true);setSubmitError('');fail('')
  try{
   const frames=Number(generation.frame_count)
   if(engine==='fds'){
    if(!Number.isInteger(frames)||frames<2||frames>48)throw new Error('FDS 模式下每视角帧数需在 2 至 48 之间')
    if(!Number.isFinite(duration)||duration<3||duration>60)throw new Error('求解时长需在 3 至 60 秒之间')
    if(mesh==='auto'&&!recommendation)throw new Error(meshError||'正在计算网格推荐，请稍候')
   }else if(!Number.isInteger(frames)||frames<1||frames>48){
    throw new Error('每视角帧数需在 1 至 48 之间')
   }
   const row=dirty||!scene.config.editor_scene?await save():scene
   if(!row)return
   const cleanGeneration=engine==='fds'
    ?{...generation,weathers:generation.weathers.filter(w=>w!=='雪'),augmentations:[]}
    :generation
   if(!cleanGeneration.weathers.length)throw new Error('请至少选择一个天气条件')
   const job=await api(prefix+'/scene-editor/generate','POST',{
    scene_id:scene.id,
    scene_revision:row.config.editor_scene.revision,
    reference_mode:independent?'independent':'linked',
    generation:{
     ...cleanGeneration,
     engine,
     ...(engine==='fds'?{
      duration_s:duration,
      cell_size_m:cellSize,
      mesh_policy:mesh==='auto'?'auto':'manual',
      ...(primaryRamp?{ramp_up_s:Number(primaryRamp)}:{}),
      ...(secondaryRamp?{secondary_ramp_up_s:Number(secondaryRamp)}:{})
     }:{})
    },
    ...(engine==='fds'&&tuning?.scene_id===scene.id?{tuning}:{}),
    idempotency_key:crypto.randomUUID()
   })
   await refresh();setOpen(job.id);setTab('jobs')
   notify((job.batch_jobs?.length>1?'已创建'+job.batch_jobs.length+'个独立FDS工况；':'')+'已提交 '+(engine==='blender'?'写实 Blender':'FDS 物理场')+' 仿真任务')
  }catch(e){setSubmitError(e.message);fail(e.message);setTab('render')}finally{setSubmitting(false)}
 }

 const send=async ids=>{try{await originalApi('/api/v1/review-queue',{method:'POST',body:JSON.stringify({samples:ids})});notify('已送入主平台待审核队列；尚未批准或发布');return true}catch(e){fail(e.message);return false}}
 const catalog={weathers:['晴','雨','雪'],viewpoints:['侧视','俯视','第一人称'],augmentations:['噪声','模糊','光照变化'],frame_count:{max:48}}
 const applyReferenceConditions=facts=>{const patch={};if(facts.temperature_c?.value!=null)patch.temperature=facts.temperature_c.value;if(facts.humidity_pct?.value!=null)patch.humidity=facts.humidity_pct.value;if(['晴','雨'].includes(facts.weather?.value))patch.weathers=[facts.weather.value];setGeneration(g=>({...g,...patch}));notify(Object.keys(patch).length?'已填入参照中记录的温湿度或晴雨设置；请核对来源，风速风向仍需手动设置':'参照没有可直接填入的已知条件，请手动核对工况')}
 const applyTuning=({input,report})=>{
  setGeneration(g=>({...g,...Object.fromEntries(report.suggestions.map(item=>[item.field,item.value]))}))
  if(input.reference_id)setIndependent(false)
  setTuning(input);setEngine('fds');setTab('render');notify('已填入 FDS 参数，请核对后提交作业')
 }
 function setReferenceBinding(linked){setIndependent(!linked);setTuning(null)}

 const activeJob=jobs.find(j=>j.job_id===open)
 return {submit,submitting,setReferenceBinding,applyReferenceConditions,applyTuning,generation,viewpoints:generation.viewpoints,tabs:[
  {id:'render',label:'渲染',icon:Camera,content:<>
   {submitError&&<p className="editor-error" role="alert">{submitError}</p>}
   <div className="original-route">
    <div className="engine-switch" role="radiogroup" aria-label="仿真引擎">
     <button type="button" className={engine==='blender'?'active':''} onClick={()=>setEngine('blender')}>写实 Blender（推荐）</button>
     <button type="button" className={engine==='fds'?'active':''} onClick={()=>{setEngine('fds');setGeneration(g=>({...g,frame_count:Math.max(2,Number(g.frame_count)||24),weathers:g.weathers.filter(w=>w!=='雪').length?g.weathers.filter(w=>w!=='雪'):['晴'],augmentations:[]}))}}>FDS 物理场</button>
    </div>
    <p className="engine-hint">{engine==='blender'?'Mantaflow 流体 + 物理黑体火焰渲染，默认推荐。':'FDS 三维物理场求解后交由 Blender 体积渲染。'}</p>
    {engine==='fds'&&<details className="fds-advanced" open>
     <summary>FDS 求解参数</summary>
     <label>网格尺寸
      <select aria-label="FDS网格尺寸" value={mesh} onChange={e=>setMesh(e.target.value)}>
       <option value="auto">自动推荐 · {recommended?recommended+' m':'计算中…'}</option>
       {[.05,.0625,.075,.1,.125,.15,.2,.25,.3,.4,.5,.6,.625,.75,.8,1,1.25,1.5,2].map(dx=><option key={dx} value={dx}>{dx} m</option>)}
      </select>
     </label>
     <p className="mesh-meta">计算域 {domain.join('×')} m · 约 {cells?.toLocaleString()||'—'} 网格{cells>120000?'（超出上限）':''}</p>
     {meshError&&<p className="editor-error" role="alert">{meshError}</p>}
     {recommendation&&<><p className="mesh-meta">特征火径 {recommendation.characteristic_fire_diameter_m.toFixed(2)} m · 网格解析度 {(recommendation.characteristic_fire_diameter_m/(cellSize||1)).toFixed(1)}（推荐 ≥ 4）</p>{mesh==='auto'&&recommendation.warnings.map(w=><p key={w} role="status">{w}</p>)}</>}
     {draft?.scenario!=='房间火灾'&&<label>来流方向<select value={generation.wind_axis??'+x'} onChange={e=>setGeneration(g=>({...g,wind_axis:e.target.value}))}><option value="+x">沿 +X 方向（自西向东）</option><option value="-x">沿 -X 方向（自东向西）</option><option value="+y">沿 +Y 方向（自南向北）</option><option value="-y">沿 -Y 方向（自北向南）</option></select></label>}
     {tuning&&<button type="button" className="be-btn" onClick={()=>setTuning(null)}>清除参考调参建议</button>}
     <label>求解时长（秒）<input type="number" min="3" max="60" value={duration} onChange={e=>{const v=e.target.value;if(v!=='')setDuration(Number(v))}}/></label>
     {generation.weathers.includes('雨')&&<>
      <label>降雨强度（mm/h）<input type="number" min="0.1" max="50" step="0.5" value={generation.rain_mm_h??5} onChange={e=>{const v=e.target.value;if(v!=='')setGeneration(g=>({...g,rain_mm_h:Number(v)}))}}/></label>
      <label>雨滴直径（μm）<input type="number" min="100" max="3000" step="100" value={generation.rain_diameter_um??1000} onChange={e=>{const v=e.target.value;if(v!=='')setGeneration(g=>({...g,rain_diameter_um:Number(v)}))}}/></label>
     </>}
     <details>
      <summary>火源增长时间</summary>
      <label>主起火点增长（秒）<input type="number" min="0.1" max={Math.max(0.5,duration-0.1)} step="0.1" placeholder={String(scene?.config?.ramp_up_s??2)} value={primaryRamp} onChange={e=>setPrimaryRamp(e.target.value)}/></label>
      <label>附加火点增长（秒）<input type="number" min="0.1" max={Math.max(0.5,duration-0.1)} step="0.1" placeholder={scene?.config?.secondary_ramp_up_s==null?'与主起火点相同':String(scene.config.secondary_ramp_up_s)} value={secondaryRamp} onChange={e=>setSecondaryRamp(e.target.value)}/></label>
      <p>达到设定热释放率所需时间，须短于求解时长（{duration} 秒）。</p>
     </details>
    </details>}
   </div>
   <GenerationSettings physicalMode={engine==='fds'} duration={duration} catalog={catalog} environment={draft?.scenario==='房间火灾'?'室内':'室外'} form={generation} setForm={setGeneration} submitting={submitting} blocked={engine==='fds'&&cells>120000?'网格数超出本机上限，请调大网格尺寸或缩小计算域':''} onSubmit={submit} notify={notify}/>
  </>},
  {id:'synthesis',label:'数据合成',icon:Sparkles,content:<SynthesisPanel project={project} sceneId={scene?.id} selectedJob={open} onOpenRender={()=>{setEngine('fds');setTab('render')}} onSubmitted={job=>{setOpen(job.id);refresh();notify('合成作业已提交')}}/>},
  {id:'jobs',label:'作业',icon:ListChecks,badge:jobs.some(j=>['running','queued'].includes(j.state)),content:<>
   {loadError&&<p className="editor-error" role="alert">{loadError}</p>}
   <div className="original-route">
    <label className="job-picker-label">当前作业
     <select aria-label="当前作业" value={open||''} onChange={e=>setOpen(e.target.value)}>{jobs.map(j=><option key={j.job_id} value={j.job_id}>{j.request?.[0]?.name||j.job_id.slice(0,8)} · {new Date(j.created_at).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})} · {({queued:'排队中',running:'运行中',succeeded:'已完成',failed:'失败',cancelled:'已取消'})[j.state]||j.state}</option>)}</select>
    </label>
   </div>
   <PhysicalPlayback job={open} project={project}/>
   <div className="original-route"><SceneRuns sceneJobs={jobs} openJob={open} setOpenJob={setOpen} admit={send} datasetId={project} fail={e=>fail(e.message||String(e))} notify={notify} refreshJobs={refresh}/></div>
   <p className="original-route job-footer-links"><a href={`/?project=${encodeURIComponent(project)}${activeJob?.run_id?`&run=${encodeURIComponent(activeJob.run_id)}`:''}#samples`}>进入样本审核</a> · <a href={`/?project=${encodeURIComponent(project)}#versions`}>数据版本导出</a></p>
  </>}
 ]}
}
