import React,{useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {useOriginalPanels} from './OriginalPanels.jsx'
import {Save,ArrowLeft,Play,Images} from 'lucide-react'
import {ReferencePanel} from './ReferencePanel.jsx'
import {captureAndSaveSceneThumbnail,hasSceneThumbnail} from './sceneThumbnails.js'
import {SceneWorkstation,assetRecord,defaultPlacements,liveLayout,placeAsset,placeAssetAt,placementsWithSize} from '../integrations/firephantom/web/src/scene-editor.jsx'
import '../integrations/firephantom/web/src/app.css'
import './style.css'

const query=new URLSearchParams(location.search),project=query.get('project')||'ai07'
const prefix=`/api/projects/${encodeURIComponent(project)}`

function redirectToLogin(){
 const target='/?redirect='+encodeURIComponent(location.pathname+location.search)
 if(window.parent!==window)window.parent.location.assign(target)
 else location.assign(target)
}

async function api(url,method='GET',body){
 const response=await fetch(url,{method,credentials:'same-origin',headers:body instanceof FormData?{}:{'Content-Type':'application/json'},body:body===undefined?undefined:body instanceof FormData?body:JSON.stringify(body)})
 const value=await response.json().catch(()=>({}))
 if(response.status===401){redirectToLogin();throw new Error('请先登录工作台')}
 if(!response.ok)throw new Error(typeof value.detail==='string'?value.detail:'请求失败，请检查场景参数')
 return value
}

function preset(catalog,scenario){
 return {schema:'ai07.editor-scene.v1',revision:0,scenario,origin_fuel:'木材',placements:defaultPlacements(catalog,scenario),origin:null,cameras:{},gas_domain:null,simulation:null,structures:null,domain:null,lights:null,viewpoints:['侧视','俯视','第一人称']}
}

function Editor(){
 const [catalog,setCatalog]=useState(null),[scenes,setScenes]=useState([]),[id,setId]=useState(query.get('scene')||'room')
 const [draft,setDraft]=useState(null),[name,setName]=useState(''),[preview,setPreview]=useState(null),[selected,setSelected]=useState({kind:'origin'})
 const [tool,setTool]=useState('translate'),[tab,setTab]=useState(['synthesis','render','jobs','reference'].includes(query.get('tab'))?query.get('tab'):query.get('job')?'jobs':'object')
 const [error,setError]=useState(''),[message,setMessage]=useState(''),[saving,setSaving]=useState(false),[dirty,setDirty]=useState(false)
 const catalogRef=useRef(null),revision=useRef(0),loaded=useRef(''),uploadInput=useRef(null)

 useEffect(()=>{if(!message)return;const t=setTimeout(()=>setMessage(''),4000);return()=>clearTimeout(t)},[message])
 useEffect(()=>{
  window.addEventListener('editor-login-required',redirectToLogin)
  return()=>window.removeEventListener('editor-login-required',redirectToLogin)
 },[])

 const panels=useOriginalPanels({api,prefix,project,scene:scenes.find(s=>s.id===id),draft,dirty,save,notify:setMessage,fail:setError,setTab,revision:revision.current})

 async function loadInitial(){
  try{
   const auth=await api('/api/auth')
   if(auth.require_login!==false&&!auth.user){redirectToLogin();return}
   const [c,s]=await Promise.all([api(prefix+'/scene-editor/catalog'),api(prefix+'/scenes')])
   setCatalog(c);catalogRef.current=c;setScenes(s)
  }catch(e){setError(e.message)}
 }
 useEffect(()=>{loadInitial()},[])

 useEffect(()=>{
  if(!catalog||!scenes.length||loaded.current===id)return
  const scene=scenes.find(s=>s.id===id)||scenes[0]
  setId(scene.id);loaded.current=scene.id;setName(scene.name)
  const raw=scene.config.editor_scene||preset(catalog,scene.config.scene_type==='indoor'?'房间火灾':'林区火灾')
  revision.current=raw.revision||0;setDraft(raw);setDirty(false);setSelected({kind:'origin'})
 },[catalog,scenes,id])

 const edit=patch=>{setDraft(d=>({...d,...patch}));setDirty(true);setMessage('')}
 const layoutKey=draft?JSON.stringify({...draft,viewpoints:panels.viewpoints}):''
 useEffect(()=>{
  if(!layoutKey)return
  const controller=new AbortController()
  const timer=setTimeout(()=>{
   fetch(prefix+'/scene-editor/preview',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:layoutKey,signal:controller.signal})
    .then(async r=>{if(r.status===401){redirectToLogin();return null}const v=await r.json();if(!r.ok)throw new Error(v.detail);return v})
    .then(v=>{if(v)setPreview(v)})
    .catch(e=>{if(e.name!=='AbortError')setError(e.message)})
  },250)
  return()=>{clearTimeout(timer);controller.abort()}
 },[layoutKey])

 useEffect(()=>{const warn=e=>{if(dirty){e.preventDefault();e.returnValue=''}};window.addEventListener('beforeunload',warn);return()=>window.removeEventListener('beforeunload',warn)},[dirty])
 useEffect(()=>{
  if(!draft||!id)return
  if(hasSceneThumbnail(project,id,revision.current))return
  const timer=window.setTimeout(()=>{captureAndSaveSceneThumbnail(project,id,revision.current)},1200)
  return()=>window.clearTimeout(timer)
 },[id,Boolean(draft)])

 async function save(){
  if(!draft||saving)return
  setSaving(true);setError('')
  try{
   const row=await api(prefix+'/scenes/'+encodeURIComponent(id),'PUT',{name,editor_scene:{...draft,viewpoints:panels.viewpoints},expected_revision:revision.current})
   revision.current=row.config.editor_scene.revision;setDraft(row.config.editor_scene)
   setScenes(s=>s.map(x=>x.id===id?row:x));setDirty(false);setMessage('已保存 v'+revision.current)
   captureAndSaveSceneThumbnail(project,id,revision.current)
   return row
  }catch(e){setError(e.message)}finally{setSaving(false)}
 }

 const back=async()=>{
  if(dirty&&!await save())return
  captureAndSaveSceneThumbnail(project,id,revision.current)
  const url=new URL('/',location.origin)
  url.searchParams.set('scene',id);url.searchParams.set('project',project);url.hash='simulation'
  if(window.parent!==window)window.parent.location.assign(url.href);else location.assign(url.href)
 }

 if(!catalog||!draft){
  return <div className="editor-loading"><h1>3D 场景编辑器</h1><p>{error||'正在载入场景与 3D 资产…'}</p>{error&&<button className="be-btn" onClick={()=>location.reload()}>重试</button>}</div>
 }

 const shell=catalog.shells[draft.scenario],assets=[...(catalog.assets||[]),...(catalog.uploads||[])],items=placementsWithSize(draft.placements||[],assets)
 const live=liveLayout(shell,{structures:draft.structures,domain:draft.domain,origin:draft.origin})
 function add(asset,point){const value=point?placeAssetAt(live,items,asset,catalog.max_placements,point.x,point.y):placeAsset(live,items,asset,catalog.max_placements);if(value.error){setError(value.error);return value.error}setError('');edit({placements:[...items,value.item]});setSelected({kind:'piece',index:items.length});return ''}
 function duplicate(index){const row=items[index];if(!row)return '';return add({...assetRecord(assets,row),fuel_type:row.fuel_type,size:row.size})}
 async function upload(file){const body=new FormData();body.append('file',file);const asset=await api(prefix+'/scene-assets','POST',body);setCatalog(c=>({...c,uploads:[asset,...(c.uploads||[]).filter(a=>a.asset_id!==asset.asset_id)]}));return asset}
 async function createTemplate(templateId){if(!templateId)return;try{if(dirty&&!await save())return;const row=await api(prefix+'/scene-editor/templates/'+encodeURIComponent(templateId),'POST');setScenes(rows=>[...rows,row]);loaded.current='';setId(row.id);setMessage('已从模板新建场景')}catch(e){setError(e.message)}}

 const header=<div className="embedded-heading"><button className="be-btn" onClick={back}><ArrowLeft size={14}/>返回工作台</button><select value={id} aria-label="编辑场景" onChange={async e=>{const value=e.target.value;if(dirty&&!await save())return;captureAndSaveSceneThumbnail(project,id,revision.current);loaded.current='';setId(value)}}>{scenes.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</select><select aria-label="从模板新建" value="" onChange={e=>createTemplate(e.target.value)}><option value="">＋模板</option>{(catalog.templates||[]).map(t=><option key={t.id} value={t.id}>{t.name}</option>)}</select><input aria-label="场景名称" value={name} onChange={e=>{setName(e.target.value);setDirty(true)}}/><span className="version-pill">{dirty?'未保存':'v'+revision.current}</span></div>
 const end=<><button className="be-btn" onClick={save} disabled={saving}><Save size={14}/>{saving?'保存中':'保存'}</button><button className="be-btn primary" disabled={saving||panels.submitting} onClick={panels.submit}><Play size={14}/>{panels.submitting?'提交中…':'开始仿真'}</button></>

 return <div className="editor-shell" onClickCapture={e=>{if(e.target.closest('a[href="#/library"]')){e.preventDefault();uploadInput.current?.click()}}}>
  <input type="file" ref={uploadInput} accept=".glb" hidden onChange={async e=>{const file=e.target.files?.[0];if(!file)return;try{await upload(file);setMessage('模型已上传至“我的上传”')}catch(err){setError(err.message)}e.target.value=''}}/>
  {(error||message)&&<div className={`embedded-alert ${error?'is-error':''}`} role="status"><span>{error||message}</span><button className="alert-close" onClick={()=>{setError('');setMessage('')}}>×</button></div>}
  <SceneWorkstation scenario={draft.scenario} scenarios={catalog.scenarios} shell={shell} items={items} assets={assets} fuels={catalog.fuels} selected={selected} tool={tool} domainCap={catalog.domain_cap_m} maxPlacements={catalog.max_placements} originFuel={draft.origin_fuel} originOverride={draft.origin} cameraOverrides={draft.cameras} gasOverride={draft.gas_domain} preview={preview} viewpoints={panels.viewpoints} header={header} headerEnd={end}
   lights={draft.lights} automaticLights={preview?.automatic_lights||[]} maxLights={catalog.max_lights} gasLimits={catalog.gas_limits} simulation={draft.simulation} onSimulation={v=>edit({simulation:v})} structures={draft.structures} domainOverride={draft.domain} maxStructures={catalog.max_structures}
   tabs={[...panels.tabs,{id:'reference',label:'真实参照',icon:Images,content:<ReferencePanel key={id} generation={panels.generation} onApplyTuning={panels.applyTuning} onReferenceBinding={panels.setReferenceBinding} api={api} prefix={prefix} scene={scenes.find(s=>s.id===id)} dirty={dirty} save={save} notify={setMessage} onApply={facts=>{panels.applyReferenceConditions(facts);setTab('render')}}/>}]} activeTab={tab} onTab={setTab}
   onApplyPreset={value=>{edit({...preset(catalog,value),revision:revision.current});setSelected({kind:'origin'})}} onStructures={v=>edit({structures:v})} onDomain={v=>edit({domain:v})} onOriginFuel={v=>edit({origin_fuel:v})} onOrigin={v=>edit({origin:v})} onCameras={v=>edit({cameras:v})} onGas={v=>edit({gas_domain:v})} onLights={v=>edit({lights:v})} onTool={setTool} onSelect={setSelected} onCommit={(index,patch)=>edit({placements:items.map((v,i)=>i===index?{...v,...patch}:v)})} onAdd={add} onRemove={index=>{edit({placements:items.filter((_,i)=>i!==index)});setSelected(null)}} onDuplicate={duplicate} onUpload={upload} onRestore={()=>edit({placements:defaultPlacements(catalog,draft.scenario)})} onSave={save}/>
 </div>
}
createRoot(document.getElementById('root')).render(<Editor/>)
