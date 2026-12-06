import React,{useEffect,useState} from 'react'
import {originalApi} from './original-api.js'
import {FrameSequencePlayer} from './FrameSequencePlayer.jsx'

export function PhysicalPlayback({job,project}){
 const [report,setReport]=useState(null),[videos,setVideos]=useState([]),[error,setError]=useState(''),[index,setIndex]=useState(0),[view,setView]=useState(0)
 useEffect(()=>{
  setReport(null);setVideos([]);setIndex(0);setView(0);setError('')
  if(!job)return
  let alive=true
  const load=async()=>{
   try{
    const r=await originalApi(`/api/v1/jobs/${job}/trajectory`)
    if(alive){setReport(r);setError('')}
    const response=await originalApi(`/api/v1/jobs/${job}`)
    if(response.state==='succeeded'&&['editor','video'].includes(response.kind)){
     const v=await fetch(`/api/simulation-videos/${job}`,{credentials:'same-origin'})
     if(v.ok){
      const data=await v.json()
      if(alive)setVideos(data.videos||[])
     }
    }
   }catch(e){if(alive)setError(e.message)}
  }
  load()
  const timer=setInterval(load,5000)
  return()=>{alive=false;clearInterval(timer)}
 },[job])

 if(!job)return null
 const frames=report?.frames||[]
 const video=videos[view]
 const timeline=video?.timeline||[]
 const activeTime=timeline[index]?.time_s
 const physicsIndex=frames.length
  ?(activeTime!=null
   ?frames.reduce((best,item,idx)=>Math.abs(item.time_s-activeTime)<Math.abs(frames[best].time_s-activeTime)?idx:best,0)
   :Math.min(index,frames.length-1))
  :0
 const row=frames[physicsIndex]
 const prediction=row?.fds_next
 const fmt=v=>v===undefined||v===null?'—':Number(v).toFixed(2)
 const xyz=v=>v?v.map(fmt).join(', ')+' m':'未检测到燃烧区域'
 const bounds=report?.bounds_m
 const point=p=>bounds?`${20+(p[0]-bounds[0][0])/Math.max(.01,bounds[0][1]-bounds[0][0])*240},${160-(p[1]-bounds[1][0])/Math.max(.01,bounds[1][1]-bounds[1][0])*140}`:''
 const history=frames.slice(0,physicsIndex+1).filter(f=>f.centroid_m).map(f=>point(f.centroid_m)).join(' ')

 return <section className="physical-playback" aria-label="仿真回放与物理时序">
  <h3>序列回放{row?'与物理时序':''}</h3>
  {error&&<p className="editor-error" role="alert">{error}</p>}
  {!!videos.length&&<>
   {videos.length>1&&<label className="playback-view-select">视角
    <select aria-label="播放机位" value={view} onChange={e=>{setView(Number(e.target.value));setIndex(0)}}>
     {videos.map((v,i)=><option key={i} value={i}>{v.weather?v.weather+' · ':''}{v.viewpoint||'机位'+(i+1)}</option>)}
    </select>
   </label>}
   <FrameSequencePlayer video={video} index={index} onIndexChange={setIndex} jobId={job} viewIndex={view} />
  </>}
  {row&&<>
   {!videos.length&&<label className="physical-time">求解时刻 {fmt(row.time_s)} s<input aria-label="物理时间轴" type="range" min="0" max={frames.length-1} value={physicsIndex} onChange={e=>setIndex(Number(e.target.value))}/></label>}
   <dl>
    <dt>燃烧重心</dt><dd>{xyz(row.centroid_m)}</dd>
    <dt>最高温度</dt><dd>{fmt(row.max_temperature_c)} °C</dd>
    <dt>反应区体积</dt><dd>{fmt(row.reaction_volume_m3)} m³</dd>
    <dt>峰值热释放密度</dt><dd>{fmt(row.max_hrrpuv_kw_m3)} kW/m³</dd>
   </dl>
   <svg viewBox="0 0 280 180" role="img" aria-label="燃烧重心俯视轨迹"><rect x="20" y="20" width="240" height="140" fill="none" stroke="#666"/><polyline points={history} fill="none" stroke="#e5a05b" strokeWidth="2"/>{row.centroid_m&&<circle cx={point(row.centroid_m).split(',')[0]} cy={point(row.centroid_m).split(',')[1]} r="4" fill="#ffd6a0"/>}{prediction?.available&&row.centroid_m&&prediction.centroid_m&&<polyline points={point(row.centroid_m)+' '+point(prediction.centroid_m)} fill="none" stroke="#9ecff4" strokeWidth="2" strokeDasharray="5 3"/>}<text x="22" y="175" fill="#bbb" fontSize="10">俯视轨迹 (X / Y · 米)</text></svg>
   <div className="playback-links">
    <a href={`/api/projects/${encodeURIComponent(project)}/scene-editor/compat/jobs/${job}/trajectory?download=true`}>导出时序数据</a>
    <details><summary>指标说明</summary><p>重心按热释放率加权计算（Z 轴向上，反应区阈值 1 kW/m³），数值直接来自 FDS 物理场。</p></details>
   </div>
  </>}
 </section>
}
