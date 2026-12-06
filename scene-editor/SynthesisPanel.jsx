import React,{useEffect,useState} from 'react'
import {FramingRecommendation} from './FramingRecommendation.jsx'
import {aerialBandNames,CoverageSummary,GuidedSynthesis} from './GuidedSynthesis.jsx'
import {SceneCoverage} from './SceneCoverage.jsx'

async function request(url,method='GET',body){const r=await fetch(url,{method,credentials:'same-origin',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const d=await r.json();if(r.status===401)window.dispatchEvent(new Event('editor-login-required'));if(!r.ok)throw new Error(typeof d.detail==='string'?d.detail:'请求失败');return d}
const statusNames={queued:'排队中',running:'运行中',succeeded:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已取消'}
const names={clear:'晴',fog:'雾',rain:'雨（视觉）',snow:'雪（视觉）'}
const fixedDefaults={soot_density_gain:800,hrrpuv_emission_gain:.0015,hrrpuv_cutoff_kw_m3:20}
const boxPercent=value=>value==null?'无候选框':(value*100).toFixed(2)+'%'
export function SynthesisPanel({project,sceneId,selectedJob,onOpenRender,onSubmitted}){
 const prefix=`/api/projects/${encodeURIComponent(project)}`
 const [jobs,setJobs]=useState([]),[caps,setCaps]=useState({}),[sources,setSources]=useState([]),[weather,setWeather]=useState(['clear']),[views,setViews]=useState(['侧视']),[timeCount,setTimeCount]=useState(2),[mode,setMode]=useState(''),[variants,setVariants]=useState(1),[controlnet,setControlnet]=useState(false),[profile,setProfile]=useState('visible'),[exposure,setExposure]=useState(.5)
 const [preview,setPreview]=useState(null),[result,setResult]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[filter,setFilter]=useState('all')
 const [focalScale,setFocalScale]=useState(1),[colorMode,setColorMode]=useState('reaction_ramp')
 const [optics,setOptics]=useState(fixedDefaults)
 const renderProfile=profile==='baseline'
  ?{name:'baseline-v1',soot_density_gain:3000,hrrpuv_cutoff_kw_m3:40,hrrpuv_emission_gain:.0015,exposure:0,color_mode:'blackbody'}
  :profile==='fixed'?{name:'fixed-controlled-v1',transfer_mode:'fixed',exposure,color_mode:colorMode,...optics}
  :{exposure,color_mode:colorMode}
 const options={weathers:weather,viewpoints:views,time_count:timeCount,modes:[],profile:{...renderProfile,focal_scale:focalScale}}
 const key=JSON.stringify({source_ids:sources,options})
 const matchingPreview=preview?.key===key?preview.data:null
 useEffect(()=>{let live=true;const load=async()=>{try{const [j,c]=await Promise.all([request(prefix+'/jobs'),request(prefix+'/synthesis/capabilities')]);if(!live)return;setJobs(j);setCaps(c);setSources(old=>old.length?old:[j.find(x=>x.id===(selectedJob||new URLSearchParams(location.search).get('job'))&&x.kind==='video'&&x.status==='succeeded')?.id||j.find(x=>x.kind==='video'&&x.status==='succeeded'&&x.payload.scene_id===sceneId)?.id].filter(Boolean))}catch(e){if(live)setError(e.message)}};load();const timer=setInterval(load,4000);return()=>{live=false;clearInterval(timer)}},[project,sceneId])
 useEffect(()=>{setResult(null);if(!selectedJob||!jobs.some(j=>j.id===selectedJob&&j.kind==='synthesis'))return;let live=true;const load=async()=>{try{const r=await request(prefix+'/synthesis/jobs/'+selectedJob+'/result');if(live)setResult(r)}catch(e){if(live)setError(e.message)}};load();const timer=setInterval(load,4000);return()=>{live=false;clearInterval(timer)}},[selectedJob,jobs.some(j=>j.id===selectedJob&&j.kind==='synthesis')])
 const ready=jobs.filter(j=>j.kind==='video'&&j.status==='succeeded')
 const physicalJobs=jobs.filter(j=>['video','generate'].includes(j.kind)&&j.status==='succeeded'&&j.payload.route==='physics')
 const guidedSources=physicalJobs.filter(j=>j.payload.scene_id===sceneId)
 const outdoorSources=physicalJobs.filter(j=>j.payload.config?.scene_type==='outdoor')
 const guidedJob=jobs.find(j=>j.id===selectedJob&&j.payload.plan?.guided_preview&&(j.payload.scene_id===sceneId||j.payload.plan.coverage))
 const canEnhance=result?.status==='succeeded'&&!result.framing_trial&&!result.guided_preview&&result.requested?.requested_augmented===0
 useEffect(()=>{setMode('')},[result?.id])
 const toggle=(values,set,value)=>set(values.includes(value)?values.filter(v=>v!==value):[...values,value])
 async function inspect(){setBusy(true);setError('');try{setPreview({key,data:await request(prefix+'/synthesis/preview','POST',JSON.parse(key))})}catch(e){setError(e.message)}finally{setBusy(false)}}
 async function start(){if(!matchingPreview)return;setBusy(true);setError('');try{const job=await request(prefix+'/synthesis','POST',{...JSON.parse(key),plan_hash:matchingPreview.plan_hash,idempotency_key:crypto.randomUUID(),name:'基础渲染'});setResult(null);onSubmitted(job)}catch(e){setError(e.message)}finally{setBusy(false)}}
 async function startEnhancement(event){
  event.preventDefault()
  if(!canEnhance||!mode||!caps.inpainting||busy)return
  setBusy(true);setError('')
  try{
   const job=await request(prefix+'/synthesis/jobs/'+result.id+'/enhance','POST',
    {mode,variants,controlnet:controlnet&&Boolean(caps.controlnet_depth),idempotency_key:crypto.randomUUID()})
   setResult(null);onSubmitted(job)
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }
 function applySmallFire(){
  setFocalScale(.7);setProfile('visible');setExposure(.5);setColorMode('reaction_ramp')
 }
 function changeOptics(field,value){setOptics(current=>({...current,[field]:value}))}
 const rows=(result?.samples||[]).filter(s=>filter==='all'||(filter==='raw'?s.source!=='diffusion':s.source==='diffusion'))
 return <section className="synthesis-panel"><h3>合成训练数据</h3><p>先复用 FDS 场生成基础图。查看火焰与候选框后，可从结果发起单独的增强作业。</p>
  {error&&<p role="alert" className="editor-error">{error}</p>}
  <GuidedSynthesis key={`${project}:${sceneId}`} prefix={prefix} targets={caps.guided_targets||[]} sources={guidedSources} outdoorSources={outdoorSources} selectedJob={selectedJob} resumeJob={guidedJob} request={request} onOpenRender={onOpenRender} onSubmitted={onSubmitted}/>
  <details><summary>高级合成设置</summary>
   <fieldset><legend>来源工况（可跨场景选择）</legend>{ready.map(j=><label key={j.id}><input type="checkbox" checked={sources.includes(j.id)} onChange={()=>toggle(sources,setSources,j.id)}/>{j.payload.name} · {j.id.slice(0,6)}</label>)}{!ready.length&&<p>先完成至少一个FDS仿真。</p>}</fieldset>
   <fieldset><legend>视觉天气</legend>{Object.entries(names).map(([id,name])=><label key={id}><input type="checkbox" checked={weather.includes(id)} onChange={()=>toggle(weather,setWeather,id)}/>{name}</label>)}</fieldset>
   <fieldset><legend>机位（保存机位或场景默认机位）</legend>{['侧视','俯视','第一人称'].map(v=><label key={v}><input type="checkbox" checked={views.includes(v)} onChange={()=>toggle(views,setViews,v)}/>{v}</label>)}</fieldset>
   <label>每工况采样时刻数<input type="number" min="1" max="12" value={timeCount} onChange={e=>setTimeCount(Number(e.target.value))}/></label>
   <fieldset className="synthesis-optics">
    <legend>火焰外观与取景</legend>
    <button type="button" className="be-btn" onClick={applySmallFire}>应用远景小火预设</button>
    <label>焦距倍率<input type="number" min="0.5" max="1.5" step=".05" value={focalScale} onChange={e=>setFocalScale(Number(e.target.value))}/></label>
    <p>低于 1 会扩大取景范围。要改变视角或遮挡，从场景相机调整位置。</p>
    <label>基础渲染<select value={profile} onChange={e=>setProfile(e.target.value)}><option value="visible">逐帧峰值映射（未标定）</option><option value="fixed">固定发光映射（可调）</option><option value="baseline">原始黑体映射对照</option></select></label>
    {profile!=='baseline'&&<>
     <label>曝光补偿<input type="number" min="-3" max="3" step=".25" value={exposure} onChange={e=>setExposure(Number(e.target.value))}/></label>
     <label>火焰颜色<select value={colorMode} onChange={e=>setColorMode(e.target.value)}><option value="reaction_ramp">橙红色带</option><option value="blackbody">温度黑体色</option></select></label>
    </>}
    {profile==='fixed'&&<>
     <label>发光阈值（kW/m³）<input type="number" min="0" max="1000" step="1" value={optics.hrrpuv_cutoff_kw_m3} onChange={e=>changeOptics('hrrpuv_cutoff_kw_m3',Number(e.target.value))}/></label>
     <label>火焰发光增益<input type="number" min=".00001" max="1" step=".00001" value={optics.hrrpuv_emission_gain} onChange={e=>changeOptics('hrrpuv_emission_gain',Number(e.target.value))}/></label>
     <label>烟雾消光增益<input type="number" min="0" max="10000" step="1" value={optics.soot_density_gain} onChange={e=>changeOptics('soot_density_gain',Number(e.target.value))}/></label>
     <p>阈值提高时，低热释放区域不再发光。增益过低可能让小火消失，请对照原图和候选框。</p>
    </>}
   </fieldset>
   <button className="be-btn" disabled={busy||!sources.length} onClick={inspect}>预览组合数量</button>
   {matchingPreview&&<><p>复用 {matchingPreview.counts.reused_fds_cases} 个工况 · 基础图 {matchingPreview.counts.raw} 张</p><button className="be-btn primary" disabled={busy} onClick={start}>{busy?'正在提交…':'生成基础渲染'}</button></>}
  </details>
  {result&&<><h3>当前合成作业</h3><p>{statusNames[result.status]||result.status}{!['succeeded','failed','cancelled','interrupted'].includes(result.status)&&' · '+({'synthesis-render':'组合渲染','synthesis-enhance':'受控增强',queued:'等待执行'})[result.stage]}</p>{result.error&&<p role="alert" className="editor-error">{result.error}</p>}
   {!result.guided_preview&&<CoverageSummary coverage={result.coverage}/>}
   {!result.guided_preview&&<SceneCoverage reports={result.scene_coverage}/>}
   {!result.guided_preview&&(result.status==='succeeded'||result.framing_trial)&&<FramingRecommendation key={result.id} prefix={prefix} result={result} request={request} onApply={setFocalScale}/>}
   {result.counts&&<p>原图{result.counts.raw} · 增强{result.counts.augmented} · 拒绝{result.counts.rejected} · 自动筛选通过{result.counts.quality_pass}</p>}
   {result.comparisons?.map(c=><details key={c.sample_id}><summary>同物理帧基础渲染对照</summary><figure>
    <img src={c.baseline} alt="对照渲染"/><figcaption>对照映射{c.baseline_box_fraction!==undefined?' · 最大候选框 '+boxPercent(c.baseline_box_fraction):''}</figcaption>
    <img src={c.current} alt="当前渲染"/><figcaption>当前映射{c.current_box_fraction!==undefined?' · 最大候选框 '+boxPercent(c.current_box_fraction):''}</figcaption>
   </figure></details>)}
   <select aria-label="结果类型" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部</option><option value="raw">原始渲染</option><option value="aug">生成增强</option></select>
   {rows.map(s=><details key={s.id}><summary>{s.scene||''} · {s.source==='diffusion'?(s.mode==='flame'?'火焰增强':'背景增强'):'原图'} · {names[s.weather]} · {s.viewpoint} · {s.time_s.toFixed(2)}s</summary><img loading="lazy" src={s.image} alt="合成结果"/>{s.parent_image&&<><p>增强前</p><img loading="lazy" src={s.parent_image} alt="增强父图"/></>}<p>最大候选框占画面 {boxPercent(s.candidate_box_fraction)}{s.effective_focal_mm!=null?' · 焦距 '+s.effective_focal_mm+' mm':''}</p>{s.coverage_band&&<p>{aerialBandNames[s.coverage_band]}{s.candidate_width_at_640!=null&&` · 实际 ${s.candidate_width_at_640.toFixed(1)} px`}{s.coverage_note&&` · ${s.coverage_note}`}</p>}<p>{s.quality?.auto_screen_pass?'候选通过，待人工审核':'需检查/筛除'}</p><a href={s.mask} target="_blank" rel="noreferrer">候选掩码</a> · <a href={s.depth} target="_blank" rel="noreferrer">深度图</a></details>)}
   {!!result.rejected?.length&&<details><summary>拒绝原因（{result.rejected.length}）</summary>{result.rejected.map(r=><p key={r.sample_id}>{r.reason}</p>)}</details>}
   {canEnhance&&<details><summary>确认基础图后增强</summary>
    <form onSubmit={startEnhancement}>
     <label>增强方式<select value={mode} onChange={e=>setMode(e.target.value)} required>
      <option value="">请选择</option><option value="background">背景增强 · 保留火焰原像素</option><option value="flame">火焰重绘 · 独立实验</option>
     </select></label>
     {mode==='flame'&&<p>重绘会产生新的候选框。请逐图复核可见火焰边界和火点数量。</p>}
     <label>每张基础图的派生数<input type="number" min="1" max="3" value={variants} onChange={e=>setVariants(Number(e.target.value))} required/></label>
     <label><input type="checkbox" checked={controlnet&&Boolean(caps.controlnet_depth)} disabled={!caps.controlnet_depth} onChange={e=>setControlnet(e.target.checked)}/>ControlNet 深度约束</label>
     {!caps.inpainting&&<p>当前环境缺少可用的扩散增强模型。</p>}
     <button className="be-btn primary" disabled={busy||!mode||!caps.inpainting}>确认基础图并开始增强</button>
    </form>
   </details>}
   {result.run_id&&<p><a href={`/?project=${project}&run=${result.run_id}#samples`}>标注与审核</a> · <a href={`/?project=${project}&run=${result.run_id}#versions`}>版本与导出</a></p>}
  </>}
 </section>
}
