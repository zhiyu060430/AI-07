import React,{useEffect,useMemo,useRef,useState} from 'react'

const MODES=[
 {id:'smooth8',label:'流畅 8fps',fps:8},
 {id:'smooth12',label:'流畅 12fps',fps:12},
 {id:'realtime',label:'1:1 实时',fps:null},
]

export function FrameSequencePlayer({video,index,onIndexChange,jobId,viewIndex=0}){
 const timeline=video?.timeline||[]
 const [playing,setPlaying]=useState(false)
 const [mode,setMode]=useState('smooth8')
 const [showMask,setShowMask]=useState(false)
 const [maskBroken,setMaskBroken]=useState(false)
 const [loadedCount,setLoadedCount]=useState(0)
 const [exporting,setExporting]=useState(false)
 const [exportError,setExportError]=useState('')
 const timerRef=useRef(null)
 const safeIndex=timeline.length?Math.min(Math.max(0,index),timeline.length-1):0
 const current=timeline[safeIndex]

 useEffect(()=>{
  setPlaying(false)
  setMaskBroken(false)
  setExportError('')
  setLoadedCount(0)
  if(!timeline.length)return
  let alive=true
  let done=0
  timeline.forEach(item=>{
   if(!item?.image_url)return
   const img=new Image()
   const tick=()=>{done+=1;if(alive)setLoadedCount(done)}
   img.onload=tick
   img.onerror=tick
   img.src=item.image_url
  })
  return()=>{alive=false}
 },[video?.url,timeline.length])

 useEffect(()=>{
  setMaskBroken(false)
 },[current?.mask_url])

 useEffect(()=>{
  if(!playing||timeline.length<2)return
  const preset=MODES.find(m=>m.id===mode)||MODES[0]
  let delayMs=125
  if(preset.fps){
   delayMs=Math.round(1000/preset.fps)
  }else{
   const curT=Number(timeline[safeIndex]?.time_s??0)
   const nextIdx=(safeIndex+1)%timeline.length
   const nextT=Number(timeline[nextIdx]?.time_s??curT)
   const dt=nextIdx>safeIndex?Math.max(0.08,nextT-curT):0.6
   delayMs=Math.round(dt*1000)
  }
  timerRef.current=window.setTimeout(()=>{
   onIndexChange((safeIndex+1)%timeline.length)
  },delayMs)
  return()=>{if(timerRef.current)window.clearTimeout(timerRef.current)}
 },[playing,mode,safeIndex,timeline,onIndexChange])

 const step=delta=>{
  if(!timeline.length)return
  setPlaying(false)
  onIndexChange((safeIndex+delta+timeline.length)%timeline.length)
 }

 const onKeyDown=event=>{
  if(event.key==='ArrowLeft'){event.preventDefault();step(-1)}
  else if(event.key==='ArrowRight'){event.preventDefault();step(1)}
  else if(event.key===' '){event.preventDefault();setPlaying(p=>!p)}
 }

 const downloadMp4=async()=>{
  if(!video?.url||exporting)return
  setExporting(true);setExportError('')
  try{
   const res=await fetch(video.url,{credentials:'same-origin'})
   if(!res.ok){
    const text=await res.text()
    let detail='生成 MP4 失败'
    try{detail=JSON.parse(text).detail||detail}catch{}
    throw new Error(detail)
   }
   const blob=await res.blob()
   const href=URL.createObjectURL(blob)
   const a=document.createElement('a')
   a.href=href
   a.download=`${jobId||'simulation'}-${viewIndex}.mp4`
   document.body.appendChild(a)
   a.click()
   a.remove()
   URL.revokeObjectURL(href)
  }catch(err){
   setExportError(err.message||'导出失败')
  }finally{
   setExporting(false)
  }
 }

 const timeLabel=useMemo(()=>{
  if(!current)return ''
  return `${Number(current.time_s||0).toFixed(2)} s`
 },[current])

 if(!timeline.length)return null

 return <div className="frame-player" tabIndex={0} onKeyDown={onKeyDown} aria-label="帧序列播放器">
  <div className="frame-stage">
   <img className="frame-rgb" src={current.image_url} alt={`第 ${safeIndex+1} 帧`} />
   {showMask&&current.mask_url&&!maskBroken&&<img className="frame-mask" src={current.mask_url} alt="火焰掩码叠加" onError={()=>setMaskBroken(true)} />}
   <span className="frame-hud">第 {safeIndex+1}/{timeline.length} 帧 · {timeLabel}</span>
   {loadedCount<timeline.length&&<span className="frame-preload">缓存 {loadedCount}/{timeline.length}</span>}
  </div>
  <div className="frame-controls">
   <button type="button" className="be-btn" onClick={()=>step(-1)} title="上一帧 (←)">◀</button>
   <button type="button" className="be-btn primary" onClick={()=>setPlaying(p=>!p)}>{playing?'暂停':'播放'}</button>
   <button type="button" className="be-btn" onClick={()=>step(1)} title="下一帧 (→)">▶</button>
   <select aria-label="播放节奏" value={mode} onChange={e=>setMode(e.target.value)}>
    {MODES.map(m=><option key={m.id} value={m.id}>{m.label}</option>)}
   </select>
   <label className="frame-mask-toggle"><input type="checkbox" checked={showMask} onChange={e=>setShowMask(e.target.checked)} />掩码</label>
  </div>
  <input className="frame-scrubber" aria-label="帧进度条" type="range" min="0" max={timeline.length-1} value={safeIndex} onChange={e=>{setPlaying(false);onIndexChange(Number(e.target.value))}} />
  <div className="frame-footer">
   <span>时段 {Number(video.start_s||0).toFixed(1)}–{Number(video.end_s||0).toFixed(1)} s · 共 {timeline.length} 帧</span>
   <button type="button" className="be-btn" disabled={exporting} onClick={downloadMp4}>{exporting?'生成 MP4 中…':(video.mp4_ready?'下载 MP4':'按需导出 MP4')}</button>
  </div>
  {exportError&&<p className="editor-error" role="alert">{exportError}</p>}
 </div>
}
