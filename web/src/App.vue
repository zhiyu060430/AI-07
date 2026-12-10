<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,reactive,ref,shallowRef,watch} from 'vue'
import {Flame,FolderKanban,LayoutDashboard,Images,GitBranch,ChartNoAxesCombined,ShieldCheck,ArrowUpRight,ArrowRight,Plus,Play,Search,RefreshCw,ChevronRight,LogIn,LogOut,Menu,X,Layers,Box,Activity,Download,CheckCircle2,AlertCircle,Upload,Users,UserPlus,Settings2,ScanLine,Zap,Eye,EyeOff,Copy,Trash2} from 'lucide-vue-next'
import {api,uploadChunkedZip,type UploadProgressState,time,statusNames as sn} from './api'
import {formatBytes,formatLimitMb,validateUploadFile} from './components/uploadValidation'
import BoxEditor from './components/BoxEditor.vue'
import BatchWorkflow from './components/BatchWorkflow.vue'
import EvaluationWorkbench from './components/EvaluationWorkbench.vue'
import JobCenter from './components/JobCenter.vue'
import FlameWorkbench from './components/FlameWorkbench.vue'
import SceneEditorPage from './components/SceneEditorPage.vue'
import RealReferences from './components/RealReferences.vue'
import BatchDetection from './components/BatchDetection.vue'
import DiffusionEnhancement from './components/DiffusionEnhancement.vue'
import DatasetScenes from './components/DatasetScenes.vue'
import {datasetScene,datasetScenes} from './components/datasetScenes'

const nav=[
 {id:'overview',name:'工作台',icon:LayoutDashboard},
 {id:'simulation',name:'仿真与合成',icon:Flame},
 {id:'jobs',name:'任务中心',icon:Activity},
 {id:'samples',name:'样本与标注',icon:Images},
 {id:'versions',name:'版本与导出',icon:GitBranch},
 {id:'evaluation',name:'效果评价',icon:ChartNoAxesCombined},
 {id:'engineering',name:'系统状态',icon:ShieldCheck}
]
function hashPage(){const id=location.hash.slice(1)||'overview';return id==='generate'?'simulation':id==='evaluation/detector'?'evaluation':id}
const page=ref(hashPage())
const project=ref(new URLSearchParams(location.search).get('project')||'ai07')
const projects=ref<any[]>([])
const auth=ref<any>({user:null,setup_required:false,require_login:true,registration_open:true})
const authReady=ref(false)
const overview=shallowRef<any>(null),samples=shallowRef<any[]>([]),jobs=shallowRef<any[]>([]),versions=shallowRef<any[]>([]),experiments=shallowRef<any[]>([]),scenes=shallowRef<any[]>([]),events=shallowRef<any[]>([]),settings=shallowRef<any>(null)
const resources={overview,samples,jobs,versions,experiments,scenes,events,settings}
type Resource=keyof typeof resources
const pageResources:Record<string,Resource[]>={
 overview:['overview','events','scenes'], simulation:['scenes','jobs','samples','overview'],
 jobs:['jobs','experiments','versions','samples'], samples:['samples','overview','jobs','scenes'],
 versions:['versions','overview'], evaluation:['experiments','overview','versions','jobs','samples'],
 engineering:['settings'],
}
const loadedResources=reactive(new Set<Resource>())
const pageReady=computed(()=>{
 const first=pageResources[page.value]?.[0]
 return !first||loadedResources.has(first)
})
const loading=ref(true),busy=ref(false),error=ref(''),toast=ref(''),sidebarOpen=ref(false),search=ref(''),source=ref('all'),reviewFilter=ref('all'),qualityFilter=ref('all'),samplePage=ref(1),runFilter=ref(new URLSearchParams(location.search).get('run')||'all'),selected=ref<any>(null),selectedJob=ref<any>(null)
function syncFromHash(){const id=hashPage();if(id===page.value)return;page.value=id;selected.value=null;selectedJob.value=null;sidebarOpen.value=false;error.value=''}
const loginForm=ref({username:'',password:''}),authError=ref(''),newUser=ref({username:'',password:'',role:'researcher'}),members=ref<any[]>([]),membersLoading=ref(false),membersError=ref('')
const authTab=ref<'login'|'register'>('login'),registerForm=ref({username:'',password:'',role:'researcher'}),showAuthDialog=ref(false)
function openAuthModal(tab?:'login'|'register'){authError.value='';authTab.value=auth.value.setup_required?'register':(tab||'login');showAuthDialog.value=true}
const roleNames:Record<string,string>={admin:'管理员',researcher:'研究员',reviewer:'审核员'}
const selfRegisterRoles:Record<string,string>={researcher:'研究员（场景 / 仿真 / 审核）',reviewer:'审核员（标注与审核）'}
const canManageUsers=computed(()=>auth.value.user?.role==='admin')
const canBuild=computed(()=>['admin','researcher'].includes(auth.value.user?.role||''))
const needsLogin=computed(()=>authReady.value&&auth.value.require_login!==false&&!auth.value.user)
const localTools=['localhost','127.0.0.1','::1','[::1]'].includes(location.hostname)
const visibleNav=computed(()=>canManageUsers.value?[...nav,{id:'members',name:'成员管理',icon:Users}]:nav)
const versionForm=ref({run_id:new URLSearchParams(location.search).get('run')||'',name:'v0.1.0',research_snapshot:true}),labelForm=ref({url:'http://127.0.0.1:8080',token:'',auth_type:'Token'})
const continuousReview=ref(false),labelState=ref<any>(null),labelBusy=ref(false),labelError=ref(''),showLsSecrets=ref(false),lsCredentials=ref<{username:string;password:string;token:string}|null>(null)
async function toggleLsSecrets(){
 if(showLsSecrets.value){showLsSecrets.value=false;return}
 if(!lsCredentials.value){
  try{lsCredentials.value=await api('/settings/label-studio/credentials')}catch(e){error.value=(e as Error).message;return}
 }
 showLsSecrets.value=true
}
async function copyText(text:string,label:string){
 if(!text)return
 try{await navigator.clipboard.writeText(text);notify(`已复制${label}`)}catch{error.value=`无法复制${label}，请手动选择复制`}
}
async function copyLsSecret(field:'password'|'token',label:string){
 if(!lsCredentials.value){
  try{lsCredentials.value=await api('/settings/label-studio/credentials')}catch(e){error.value=(e as Error).message;return}
 }
 await copyText(lsCredentials.value?.[field]||'',label)
}
const uploadFile=ref<File|null>(null),sourceUrl=ref(''),license=ref(''),importScene=ref(''),showImport=ref(false)
const showCreateProject=ref(false),newProjectName=ref(''),projectBusy=ref(false),projectError=ref('')
const enhancePanelRequested=ref(new URLSearchParams(location.search).get('enhance')==='1')
const currentProjectName=computed(()=>projects.value.find(p=>p.id===project.value)?.name||project.value)

const titles:Record<string,string>={members:'成员管理','scene-editor':'3D 场景编辑',simulation:'仿真与合成',overview:'焰序工作台',generate:'从场景开始，生成可追溯的数据',jobs:'任务中心',samples:'样本与标注',versions:'版本与导出',evaluation:'效果评价',engineering:'系统状态'}

const sceneFilter=ref('all'),batchRealScene=ref('')
const versionScope=ref('batch'),versionScene=ref('aerial'),versionPreview=ref<any>(null),versionPreviewError=ref('')
const versionPreviewRefresh=ref(0)
let requestedSample=new URLSearchParams(location.search).get('sample')
const reviewSampleLink=(run:string,sample:string)=>`/?${new URLSearchParams({project:project.value,run,sample})}#samples`
const versionSceneName=(id:string)=>datasetScenes.find(scene=>scene.id===id)?.label??id
const realSceneLabel=(id?:string)=>id==='negative'?'无火干扰':(datasetScenes.find(scene=>scene.id===id)?.label??'待归类')
const runTargets=computed(()=>new Map(jobs.value.filter(job=>job.result?.run_id).map(job=>[job.result.run_id,job.payload.plan?.guided_from?.target])))
const sceneFor=(sample:any)=>datasetScene(sample,runTargets.value.get(sample.run_id))
const sceneSamples=computed(()=>sceneFilter.value==='all'?samples.value:samples.value.filter(s=>
 (source.value==='all'||source.value===s.route) &&
 (sceneFilter.value==='unclassified'?s.route==='real'&&sceneFor(s)===null:sceneFor(s)===sceneFilter.value)))
const filtered=computed(()=>sceneSamples.value.filter(s=>(!search.value||`${s.sample_id} ${s.run_name}`.toLowerCase().includes(search.value.toLowerCase()))&&(source.value==='all'||s.route===source.value)&&(reviewFilter.value==='all'||s.review_status===reviewFilter.value)&&(runFilter.value==='all'||s.run_id===runFilter.value)&&(qualityFilter.value==='all'||(qualityFilter.value==='pass'?s.quality?.auto_screen_pass===true:s.quality?.auto_screen_pass===false))))
const pagedSamples=computed(()=>filtered.value.slice(0,samplePage.value*60))
const filteredRealSamples=computed(()=>filtered.value.filter(s=>s.route==='real'))
const realTotalCount=computed(()=>samples.value.filter(s=>s.route==='real').length)
const unclassifiedRealCount=computed(()=>samples.value.filter(s=>s.route==='real'&&sceneFor(s)===null).length)
watch([search,source,reviewFilter,qualityFilter,runFilter,sceneFilter],()=>{samplePage.value=1})
const runs=computed(()=>overview.value?.runs||[])
const sceneRuns=computed(()=>{
 if(sceneFilter.value==='all')return runs.value
 const ids=new Set(sceneSamples.value.map(s=>s.run_id))
 return runs.value.filter((run:any)=>ids.has(run.id))
})
function selectDatasetScene(type:string,route='all'){
 sceneFilter.value=type;runFilter.value='all';source.value=route;reviewFilter.value='all'
 qualityFilter.value='all';search.value='';selected.value=null;continuousReview.value=false
}
const referenceBatchLink=computed(()=>{
 if(!samples.value.some(s=>s.run_id===runFilter.value&&s.route==='real'&&s.review_status==='approved'&&s.boxes.length))return ''
 return `/?${new URLSearchParams({project:project.value,run:runFilter.value,prepare:'reference'})}#simulation`
})
const featured=computed(()=>overview.value?.featured?.slice(0,4)??[])
const curvePath=computed(()=>{const c=overview.value?.curve||[];if(!c.length)return ''; const maxX=Math.max(...c.map((p:any)=>p.time),1),maxY=Math.max(...c.map((p:any)=>p.hrr),1);return c.map((p:any,i:number)=>`${i?'L':'M'}${36+p.time/maxX*514},${150-p.hrr/maxY*116}`).join(' ')})
const curveAreaPath=computed(()=>curvePath.value?curvePath.value+' L550,150 L36,150 Z':'')
const editorUrl=computed(()=>`/scene-editor/index.html?project=${encodeURIComponent(project.value)}&scene=${encodeURIComponent(scenes.value[0]?.id||'room')}`)

function eventIcon(action:string){const a=action||'';if(a.includes('注册')||a.includes('成员'))return UserPlus;if(a.includes('结束')||a.includes('完成')||a.includes('成功'))return CheckCircle2;if(a.includes('失败')||a.includes('中断')||a.includes('取消'))return AlertCircle;if(a.includes('审核')||a.includes('质检')||a.includes('标注'))return ScanLine;if(a.includes('发布')||a.includes('版本')||a.includes('快照'))return GitBranch;if(a.includes('任务'))return Play;return Activity}
function evidenceText(v:unknown):string{if(v===null||v===undefined)return '—';if(typeof v!=='object')return String(v);const o=v as Record<string,unknown>;const parts=Object.entries(o).filter(([,x])=>x===null||typeof x!=='object').map(([k,x])=>`${k} ${x}`);const groups=Object.values(o).filter(x=>x&&typeof x==='object').length;if(groups)parts.push(`另有 ${groups} 组分项记录`);return parts.join(' · ')||`${Object.keys(o).length} 项记录`}
const revealObserver=window.matchMedia('(prefers-reduced-motion: reduce)').matches?null:new IntersectionObserver(entries=>{for(const e of entries){if(e.isIntersecting){e.target.classList.add('in-view');revealObserver?.unobserve(e.target)}}},{threshold:.12})
const vReveal={mounted(el:HTMLElement){if(!revealObserver){el.classList.add('reveal','in-view');return}el.classList.add('reveal');revealObserver.observe(el)},unmounted(el:HTMLElement){revealObserver?.unobserve(el)}}
function fmtNum(n:number){return n.toLocaleString('en-US')}
function animNum(el:HTMLElement,from:number,to:number){const reduce=window.matchMedia('(prefers-reduced-motion: reduce)').matches;if(reduce||!isFinite(to)){el.textContent=fmtNum(to);return}const dur=700,t0=performance.now();const tick=(t:number)=>{const k=Math.min(Math.max((t-t0)/dur,0),1);el.textContent=fmtNum(Math.round(from+(to-from)*(1-Math.pow(1-k,3))));if(k<1)requestAnimationFrame(tick)};requestAnimationFrame(tick)}
const vCountup={mounted(el:HTMLElement,binding:{value:number}){el.dataset.v=String(binding.value??0);animNum(el,0,binding.value??0)},updated(el:HTMLElement,binding:{value:number,oldValue:number}){if(binding.value===binding.oldValue)return;const from=Number((el.textContent||'0').replace(/,/g,''))||0;el.dataset.v=String(binding.value??0);animNum(el,from,binding.value??0)}}

let timer:ReturnType<typeof setInterval>|undefined,toastTimer:ReturnType<typeof setTimeout>|undefined
function go(id:string){if(id==='generate')id='simulation';page.value=id;location.hash=id;sidebarOpen.value=false;selected.value=null;error.value='';window.scrollTo({top:0,behavior:'instant'})}
function notify(message:string){toast.value=message;clearTimeout(toastTimer);toastTimer=setTimeout(()=>toast.value='',4000)}
function safeRedirect(){const raw=new URLSearchParams(location.search).get('redirect');if(raw&&raw.startsWith('/')&&!raw.startsWith('//')){location.assign(raw);return true}return false}

const fetchedAt=new Map<Resource,number>()
const pendingResources=new Map<Resource,Promise<void>>()
let dataGeneration=0,refreshSequence=0,polling=false
let jobRevision:string|undefined,completedRevision:string|undefined

function invalidateResources(){
 dataGeneration++
 fetchedAt.clear()
 pendingResources.clear()
 jobRevision=undefined
 completedRevision=undefined
}

function resetResources(){
 invalidateResources()
 loadedResources.clear()
 overview.value=null;settings.value=null
 samples.value=[];jobs.value=[];versions.value=[];experiments.value=[];scenes.value=[];events.value=[]
 selectedJob.value=null
}

function loadResource(key:Resource,maxAge:number):Promise<void>{
 const pending=pendingResources.get(key)
 if(pending)return pending
 const fetched=fetchedAt.get(key)
 if(fetched!==undefined&&Date.now()-fetched<maxAge)return Promise.resolve()
 const generation=dataGeneration
 const path=key==='settings'?'/settings':`/projects/${encodeURIComponent(project.value)}/${key==='overview'?'overview?include_jobs=false':key}`
 const request:Promise<void>=api(path).then(result=>{
  if(generation!==dataGeneration)return
  resources[key].value=result
  fetchedAt.set(key,Date.now())
  loadedResources.add(key)
  if(key==='overview'&&!versionForm.value.run_id&&result.runs.length)versionForm.value.run_id=result.runs[0].id
  if(key==='jobs'){
   const id=selectedJob.value?.id??new URLSearchParams(location.search).get('job')
   selectedJob.value=result.find((job:any)=>job.id===id)??selectedJob.value
  }
 }).finally(()=>{
  if(pendingResources.get(key)===request)pendingResources.delete(key)
 })
 pendingResources.set(key,request)
 return request
}

async function refresh(quiet=false,maxAge=0){
 if(!authReady.value||needsLogin.value){loading.value=false;return}
 const sequence=quiet?refreshSequence:++refreshSequence
 const generation=dataGeneration
 if(!quiet){loading.value=true;error.value=''}
 const keys=new Set<Resource>([...(pageResources[page.value]??[]),'settings'])
 try{
  await Promise.all([...keys].map(key=>loadResource(key,maxAge)))
 }catch(e){
  if(generation!==dataGeneration)return
  const msg=(e as Error).message
  if(msg.includes('登录')){resetResources();auth.value={...auth.value,user:null}}
  else if(!quiet&&sequence===refreshSequence)error.value=msg
 }finally{if(!quiet&&sequence===refreshSequence)loading.value=false}
}

async function pollProject(){
 if(polling||document.hidden||busy.value||needsLogin.value||!authReady.value)return
 polling=true
 const generation=dataGeneration
 try{
  const {revision,completed_revision}=await api(`/projects/${encodeURIComponent(project.value)}/jobs/revision`)
  if(generation!==dataGeneration)return
  if(jobRevision&&revision!==jobRevision)fetchedAt.delete('jobs')
  if(completedRevision&&completed_revision!==completedRevision){
   for(const key of ['overview','samples','experiments','events','versions'] as const)fetchedAt.delete(key)
  }
  jobRevision=revision;completedRevision=completed_revision
  await refresh(true,60_000)
 }catch(e){
  if(generation===dataGeneration&&(e as Error).message.includes('登录')){
   resetResources();auth.value={...auth.value,user:null}
  }
 }finally{polling=false}
}

watch(project,resetResources,{flush:'sync'})
watch(page,()=>{if(authReady.value&&!needsLogin.value)void refresh(false,30_000)})
watch([page,samples],()=>{
 if(page.value!=='samples'||!requestedSample)return
 const hit=samples.value.find(item=>item.run_id===runFilter.value&&item.sample_id===requestedSample)
 if(hit){requestedSample=null;openSample(hit)}
})

async function act(action:()=>Promise<any>,success='操作已完成'){
 if(!auth.value.user){auth.value={...auth.value,user:null};if(!needsLogin.value){openAuthModal();authError.value='请先登录工作台后再执行操作'}return}
 busy.value=true;error.value=''
 try{const result=await action();notify(success);invalidateResources();await refresh(true);return result}catch(e){error.value=(e as Error).message}finally{busy.value=false}
}

async function authenticate(){
 busy.value=true;authError.value=''
 try{
  const user=await api('/login','POST',loginForm.value)
  auth.value={...auth.value,user,setup_required:false}
  loginForm.value={username:'',password:''}
  showAuthDialog.value=false
  if(safeRedirect())return
  projects.value=await api('/projects');await refresh();notify('已登录工作台')
 }catch(e){authError.value=(e as Error).message}finally{busy.value=false}
}

async function register(){
 busy.value=true;authError.value=''
 try{
  const user=await api(auth.value.setup_required?'/setup':'/register','POST',registerForm.value)
  auth.value={...auth.value,user,setup_required:false}
  registerForm.value={username:'',password:'',role:'researcher'}
  showAuthDialog.value=false
  if(safeRedirect())return
  projects.value=await api('/projects');await refresh();notify('账户已创建')
 }catch(e){authError.value=(e as Error).message}finally{busy.value=false}
}

async function logout(){
 await api('/logout','POST')
 auth.value=await api('/auth')
 project.value='ai07'
 resetResources()
 projects.value=[];selected.value=null;members.value=[];membersError.value=''
 if(!needsLogin.value){projects.value=await api('/projects');await refresh()}
}

function openSample(s:any){runFilter.value=s.run_id;showImport.value=false;selected.value=s}
async function openTaskSamples(run:string,review=false){
 go('samples');selectDatasetScene('all');runFilter.value=run;showImport.value=false
 if(!review)return
 if(!loadedResources.has('samples')){
  try{await loadResource('samples',30_000)}catch{return}
  if(page.value!=='samples'||runFilter.value!==run)return
 }
 if(samples.value.some(sample=>sample.run_id===run&&sample.review_status==='pending'))reviewNext()
 else notify('本批次没有待审核样本')
}
function openSamplesForEnhance(run:string){
 enhancePanelRequested.value=true
 openTaskSamples(run,false)
}
function openTaskSample(sample:any){openTaskSamples(sample.run_id);openSample(sample)}
const previousSample=computed(()=>{
 const current=selected.value
 if(!current)return null
 const batch=sceneSamples.value.filter(row=>row.run_id===current.run_id)
 const index=batch.findIndex(row=>row.sample_id===current.sample_id)
 return index>0?batch[index-1]:null
})
const reviewProgress=computed(()=>{
 const current=selected.value
 if(!current)return null
 const batch=sceneSamples.value.filter(row=>row.run_id===current.run_id)
 const index=batch.findIndex(row=>row.sample_id===current.sample_id)
 const pending=batch.filter(row=>row.review_status==='pending').length
 const runName=(runs.value as any[]).find(r=>r.id===current.run_id)?.name||current.run_name||''
 return {index:index>=0?index+1:1,total:batch.length||1,pending,runName}
})
function reviewPrevious(){if(previousSample.value)openSample(previousSample.value)}
async function loadLabel(){if(runFilter.value==='all'||needsLogin.value){labelState.value=null;return}try{labelState.value=await api(`/runs/${runFilter.value}/label-studio`)}catch(e){labelError.value=(e as Error).message}}
watch(runFilter,()=>{labelError.value='';loadLabel()},{immediate:true})
function reviewNext(){if(runFilter.value==='all'){error.value='请先选择一个批次';return}continuousReview.value=true;const next=sceneSamples.value.find(s=>s.run_id===runFilter.value&&s.review_status==='pending');if(next)openSample(next);else notify('当前筛选没有待审核样本')}
async function syncLabels(){if(labelBusy.value||!auth.value.user)return;labelBusy.value=true;labelError.value='';try{labelState.value=await api(`/runs/${runFilter.value}/label-studio/push`,'POST')}catch(e){labelError.value='审核已保存在平台。'+(e as Error).message}finally{labelBusy.value=false;await loadLabel()}}
async function saveReview(boxes:number[][],decision:string,timing?:{active_s:number;mode:string},advance=false,realScene?:string){
 const sample=selected.value
 const result=await act(()=>api(`/runs/${sample.run_id}/review`,'POST',{
  sample_id:sample.sample_id,boxes,decision,...(timing?{timing}:{}),real_scene:realScene,
 }),'审核记录已保存')
 if(!result)return
 labelState.value=result.label_studio
 const inBatch=(row:any)=>row.run_id===sample.run_id
 if(advance||continuousReview.value){
  const next=sceneSamples.value.find(row=>inBatch(row)&&row.sample_id!==sample.sample_id&&row.review_status==='pending')
  selected.value=next||samples.value.find(row=>inBatch(row)&&row.sample_id===sample.sample_id)||sample
  if(!next){
   continuousReview.value=false
   notify('当前筛选没有待审核样本')
  }
 }else{
  selected.value=samples.value.find(row=>inBatch(row)&&row.sample_id===sample.sample_id)
 }
 if(result.label_studio?.connected)void syncLabels()
}
async function labelAction(action:string){await act(()=>api(`/runs/${runFilter.value}/label-studio/${action}`,'POST'),action==='pull'?'人工标签已导入':'候选任务已同步');await loadLabel()}
async function applyBatchRealScene(){
 if(!batchRealScene.value||!filteredRealSamples.value.length)return
 const byRun=new Map<string,string[]>()
 for(const s of filteredRealSamples.value){
  if(!byRun.has(s.run_id))byRun.set(s.run_id,[])
  byRun.get(s.run_id)!.push(s.sample_id)
 }
 const target=batchRealScene.value
 const count=filteredRealSamples.value.length
 await act(async()=>{
  for(const [runId,sampleIds] of byRun){
   await api(`/runs/${runId}/real-scene`,'POST',{sample_ids:sampleIds,real_scene:target})
  }
  return true
 },`已将 ${count} 张真实样本归类为「${realSceneLabel(target)}」`)
}
async function evaluationAction(path:string,data:any){return await act(()=>api(path,'POST',data),'评价作业已提交，结果完成后自动显示')}
watch([page,project,versionScope,versionScene,()=>versionForm.value.run_id,versionPreviewRefresh],async ([current,id,scope,scene,run],_,onCleanup)=>{
 let active=true
 onCleanup(()=>{active=false})
 versionPreview.value=null;versionPreviewError.value=''
 if(current!=='versions'||(scope==='batch'&&!run))return
 try{
  const selection=scope==='batch'?{run_id:run}:{scene,route:scope}
  const result=await api(`/projects/${id}/versions`,'POST',{preview:true,...selection})
  if(active)versionPreview.value=result
 }catch(e){if(active)versionPreviewError.value=(e as Error).message}
},{immediate:true})
async function createVersion(){
 if(!versionPreview.value?.splits)return
 const data={...versionForm.value}
 if(versionScope.value!=='batch'){
  if(!versionPreview.value?.count)return
  Object.assign(data,{scene:versionScene.value,route:versionScope.value,expected_count:versionPreview.value.count})
 }
 await act(()=>api(`/projects/${project.value}/versions`,'POST',data),'数据版本已发布')
}
function openSceneVersions(){
 if(datasetScenes.some(scene=>scene.id===sceneFilter.value)){
  versionScope.value=source.value==='real'?'real':'physics'
  versionScene.value=sceneFilter.value
 }else versionScope.value='batch'
 go('versions')
}
function openRealVersions(runId?:string){
 versionScope.value='batch'
 const publishedRuns=new Set(versions.value.filter(v=>v.status==='published').map(v=>v.run_id))
 const realRuns=(runs.value as {id:string;route:string;approved:number}[]).filter(r=>r.route==='real'&&r.approved>0)
 versionForm.value.run_id=(realRuns.find(r=>r.id===runId)??realRuns.find(r=>!publishedRuns.has(r.id))??realRuns[0])?.id??''
 go('versions')
}
const uploadLimits=computed(()=>settings.value?.upload_limits??{local_zip_mb:2048,remote_zip_mb:95,coco_zip_mb:2048,chunk_mb:8})
const maxUploadMb=computed(()=>localTools?uploadLimits.value.local_zip_mb:uploadLimits.value.remote_zip_mb)
const uploadValidation=computed(()=>validateUploadFile(uploadFile.value,maxUploadMb.value,uploadLimits.value.chunk_mb))
const uploadProgress=ref<UploadProgressState|null>(null)
const uploadRemoteBusy=ref(false)
let uploadAbort:AbortController|null=null
const uploadProgressLabel=computed(()=>{
 const p=uploadProgress.value
 if(!p)return ''
 if(p.phase==='init')return '正在初始化分片上传会话…'
 if(p.phase==='processing')return '所有分片已上传，服务端正在合并并解压导入样本，请勿关闭页面…'
 const retry=p.retryAttempt>0?` · 第 ${p.retryingChunk||p.currentChunk} 片第 ${p.retryAttempt}/3 次重传中…`:''
 const speed=p.speedBps>0?` · ${formatBytes(p.speedBps)}/s`:''
 return `分片 ${p.currentChunk}/${p.totalChunks} · ${formatBytes(p.loadedBytes)} / ${formatBytes(p.totalBytes)}${speed}${retry}`
})
function cancelUpload(){uploadAbort?.abort()}
async function upload(){
 if(!uploadFile.value&&!sourceUrl.value.trim()){error.value='请选择 ZIP 或填写可下载的数据集链接';return}
 if(uploadFile.value&&!uploadValidation.value.valid){error.value=uploadValidation.value.error;return}
 const chosenScene=importScene.value
 const msg=chosenScene?`真实数据已导入到「${realSceneLabel(chosenScene)}」，仍需人工确认标签`:'真实数据已导入，可在「待归类真实图」中查看并归类'
 let result:any=null
 if(uploadFile.value){
  const file=uploadFile.value
  const controller=new AbortController()
  uploadAbort=controller
  uploadProgress.value={phase:'init',loadedBytes:0,totalBytes:file.size,percent:0,speedBps:0,currentChunk:0,totalChunks:uploadValidation.value.totalChunks,retryAttempt:0}
  try{
   result=await act(()=>uploadChunkedZip({
    project:project.value,
    file,
    sourceUrl:sourceUrl.value,
    licenseNote:license.value,
    realScene:chosenScene,
    chunkMb:uploadLimits.value.chunk_mb,
    signal:controller.signal,
    onProgress:(state)=>{uploadProgress.value=state},
   }),msg)
  }finally{
   uploadAbort=null
   uploadProgress.value=null
  }
 }else{
  const form=new FormData()
  form.append('source_url',sourceUrl.value)
  form.append('license_note',license.value)
  if(chosenScene)form.append('real_scene',chosenScene)
  uploadRemoteBusy.value=true
  try{
   result=await act(()=>api(`/projects/${project.value}/import-coco`,'POST',form),msg)
  }finally{
   uploadRemoteBusy.value=false
  }
 }
 if(result){showImport.value=false;uploadFile.value=null;sourceUrl.value='';license.value='';importScene.value='';selectDatasetScene(chosenScene||'unclassified','real');runFilter.value=result.id}
}
async function loadMembers(){
 members.value=[];membersError.value=''
 if(!canManageUsers.value)return
 const p=project.value;membersLoading.value=true
 try{const result=await api(`/projects/${p}/users`);if(p===project.value&&canManageUsers.value)members.value=result}catch(e){if(p===project.value)membersError.value=(e as Error).message}finally{if(p===project.value)membersLoading.value=false}
}
async function addUser(){
 if(busy.value||!canManageUsers.value)return
 busy.value=true;membersError.value=''
 try{await api(`/projects/${project.value}/users`,'POST',newUser.value);newUser.value={username:'',password:'',role:'researcher'};notify('成员已创建');await loadMembers()}catch(e){membersError.value=(e as Error).message}finally{busy.value=false}
}
async function createProject(){
 const name=newProjectName.value.trim()
 if(!name||projectBusy.value||!canManageUsers.value)return
 projectBusy.value=true;projectError.value=''
 try{
  const created=await api('/projects','POST',{name})
  projects.value=[...projects.value,created]
  project.value=created.id
  newProjectName.value='';showCreateProject.value=false
  selectDatasetScene('all')
  await refresh()
  notify(`项目「${created.name}」已创建`)
 }catch(e){projectError.value=(e as Error).message}
 finally{projectBusy.value=false}
}
function onSceneCreated(created:any){
 if(created&&!scenes.value.some(s=>s.id===created.id))scenes.value=[...scenes.value,{...created,updated_at:Date.now()/1000}]
 notify(`已从预设新建场景「${created?.name||'新场景'}」`)
 void refresh(true)
}
function onSceneDeleted(deleted:any){
 if(deleted)scenes.value=scenes.value.filter(s=>s.id!==deleted.id)
 notify(`已删除场景「${deleted?.name||'场景'}」`)
 void refresh(true)
}
type DeleteDialog={kind:'run'|'version';id:string;title:string;message:string}
const deleteDialog=ref<DeleteDialog|null>(null),deleteDialogBusy=ref(false),deleteDialogError=ref('')
function askDeleteRun(runId:string){
 const target=(runs.value as any[]).find(r=>r.id===runId)
 deleteDialogError.value=''
 deleteDialog.value={
  kind:'run',
  id:runId,
  title:'删除数据批次',
  message:`确定删除批次「${target?.name||runId}」及其全部 ${target?.count??0} 张样本吗？若该批次已被数据版本或真实参照引用，需先删除对应版本或参照。`,
 }
}
function askDeleteVersion(v:any){
 deleteDialogError.value=''
 deleteDialog.value={
  kind:'version',
  id:v.id,
  title:'删除数据集版本',
  message:`确定删除数据版本「${v.name}」及其导出的归档包吗？该操作不可恢复。`,
 }
}
async function confirmDeleteDialog(){
 if(!deleteDialog.value||deleteDialogBusy.value)return
 const target=deleteDialog.value
 deleteDialogBusy.value=true;deleteDialogError.value=''
 try{
  if(target.kind==='run'){
   await api(`/runs/${encodeURIComponent(target.id)}`,'DELETE')
   if(runFilter.value===target.id)runFilter.value='all'
   if(selected.value?.run_id===target.id)selected.value=null
   notify('已删除数据批次')
  }else{
   await api(`/versions/${encodeURIComponent(target.id)}`,'DELETE')
   notify('已删除数据版本')
   versionPreviewRefresh.value++
  }
  deleteDialog.value=null
  await refresh(true)
 }catch(e){deleteDialogError.value=(e as Error).message}
 finally{deleteDialogBusy.value=false}
}
watch([page,project,()=>auth.value.user?.id],()=>{if(page.value==='members')loadMembers()},{immediate:true})
onMounted(async()=>{
 window.addEventListener('hashchange',syncFromHash)
 try{
  auth.value=await api('/auth')
  authReady.value=true
  if(auth.value.setup_required)authTab.value='register'
  if(!needsLogin.value){
   projects.value=await api('/projects')
   await refresh()
  }else{
   loading.value=false
  }
 }catch(e){authReady.value=true;error.value=(e as Error).message;loading.value=false}
 timer=setInterval(pollProject,7000)
})
onUnmounted(()=>{window.removeEventListener('hashchange',syncFromHash);clearInterval(timer);clearTimeout(toastTimer)})
</script>

<template>
 <!-- 首次进入：独立全屏登录 / 初始化门户 -->
 <div v-if="!authReady" class="auth-gate"><div class="auth-boot"><Flame :size="30"/><p>正在连接工作台…</p></div></div>

 <div v-else-if="needsLogin" class="auth-gate">
  <div class="auth-card">
   <div class="auth-card-brand">
    <div class="auth-logo"><span class="auth-brand-mark"><Flame :size="24" :stroke-width="1.9"/></span><div><strong>焰序</strong><span>FLAME WORKBENCH</span></div></div>
    <h1>高拟真火焰仿真<br><em class="grad-text">与合成数据平台</em></h1>
    <p>3D 场景布景、写实火焰渲染、标注审核与版本导出，一站协作。</p>
    <ul class="auth-points">
     <li><CheckCircle2 :size="15"/>三维场景搭建与高拟真火焰、烟雾仿真</li>
     <li><CheckCircle2 :size="15"/>帧序列在线回放、掩码叠加与人工标注审核</li>
     <li><CheckCircle2 :size="15"/>可追溯数据版本管理与 COCO / YOLO 一键导出</li>
    </ul>
   </div>
   <div class="auth-card-form">
    <div v-if="!auth.setup_required" class="auth-tabs" role="tablist">
     <button type="button" role="tab" :aria-selected="authTab==='login'" :class="{active:authTab==='login'}" @click="authTab='login';authError=''">登录</button>
     <button v-if="auth.registration_open!==false" type="button" role="tab" :aria-selected="authTab==='register'" :class="{active:authTab==='register'}" @click="authTab='register';authError=''">注册</button>
    </div>
    <template v-if="authTab==='login'&&!auth.setup_required">
     <h2>登录工作台</h2>
     <p class="auth-desc">验证身份后进入项目空间。</p>
     <form class="stacked-form" @submit.prevent="authenticate">
      <label>用户名<input v-model="loginForm.username" required minlength="3" maxlength="32" autocomplete="username" autofocus placeholder="输入用户名"></label>
      <label>密码<input v-model="loginForm.password" type="password" required minlength="10" maxlength="256" autocomplete="current-password" placeholder="至少 10 位密码"></label>
      <div v-if="authError" class="message error">{{authError}}</div>
      <button class="primary" :disabled="busy">{{busy?'验证中…':'登录'}}</button>
     </form>
    </template>
    <template v-else>
     <h2>{{auth.setup_required?'初始化管理员':'注册账户'}}</h2>
     <p class="auth-desc">{{auth.setup_required?'首次使用：设置管理员账号以启动工作台。':'创建个人账号并选择工作角色。'}}</p>
     <form class="stacked-form" @submit.prevent="register">
      <label>用户名<input v-model="registerForm.username" required minlength="3" maxlength="32" autocomplete="username" autofocus placeholder="3–32 位字母、数字或下划线"></label>
      <label>密码<input v-model="registerForm.password" type="password" required minlength="10" maxlength="256" autocomplete="new-password" placeholder="至少 10 位密码"></label>
      <label v-if="!auth.setup_required">角色<select v-model="registerForm.role"><option v-for="(name,id) in selfRegisterRoles" :key="id" :value="id">{{name}}</option></select></label>
      <div v-if="authError" class="message error">{{authError}}</div>
      <button class="primary" :disabled="busy">{{busy?'创建中…':auth.setup_required?'创建管理员并进入':'注册并进入'}}</button>
     </form>
    </template>
   </div>
  </div>
 </div>

 <!-- 已登录主工作台 -->
 <div v-else class="app-shell">
  <aside class="sidebar" :class="{open:sidebarOpen}">
   <a class="brand" href="#overview" @click.prevent="go('overview')"><span class="brand-mark"><Flame :size="24" :stroke-width="1.8"/></span><span>焰序<span class="brand-en">FLAME WORKBENCH</span></span></a>
   <nav aria-label="主导航"><button v-for="n in visibleNav" :key="n.id" :class="{selected:page===n.id}" :aria-current="page===n.id?'page':undefined" @click="go(n.id)"><component :is="n.icon" :size="18"/><span>{{n.name}}</span><ChevronRight v-if="page===n.id" :size="14"/></button></nav>
   <div class="sidebar-bottom"><div class="local-state"><span class="status-dot" :class="{online:settings?.worker.online}"></span>{{settings?.worker.online?'渲染引擎在线':'渲染引擎离线'}}</div></div>
  </aside>
  <div v-if="sidebarOpen" class="sidebar-scrim" @click="sidebarOpen=false"></div>
  <main class="main-shell">
   <header class="topbar">
    <div class="topbar-left">
     <button class="icon-button mobile-menu" aria-label="打开导航" @click="sidebarOpen=true"><Menu :size="20"/></button>
     <div class="project-switcher" title="当前项目空间">
      <FolderKanban :size="15" class="project-icon" aria-hidden="true"/>
      <select v-if="projects.length>1" aria-label="切换项目" v-model="project" @change="selectDatasetScene('all');refresh()"><option v-for="p in projects" :value="p.id" :key="p.id">{{p.name}}</option></select>
      <span v-else class="project-badge">{{currentProjectName}}</span>
      <button v-if="canManageUsers" type="button" class="icon-button project-add" aria-label="新建项目" title="新建项目" @click="showCreateProject=true;projectError=''"><Plus :size="15"/></button>
     </div>
    </div>
    <div class="topbar-right">
     <a v-if="canBuild" class="secondary small" :href="editorUrl"><Box :size="15"/>3D 编辑器</a>
     <button class="icon-button refresh-button" @click="refresh()" aria-label="刷新"><RefreshCw :size="16" :class="{spinning:loading}"/></button>
     <div v-if="auth.user" class="user-pill">
      <span class="user-avatar">{{auth.user.username.slice(0,1).toUpperCase()}}</span>
      <span class="user-label">{{auth.user.username}}<small>{{roleNames[auth.user.role]||auth.user.role}}</small></span>
      <button class="icon-button" aria-label="退出登录" title="退出登录" @click="logout"><LogOut :size="15"/></button>
     </div>
     <button v-else type="button" class="primary small" @click="openAuthModal()"><LogIn :size="15"/>{{auth.setup_required?'初始化管理员':'登录'}}</button>
    </div>
   </header>

   <div class="page-content">
    <div v-if="page!=='overview'" class="page-heading">
     <h1>{{titles[page]||titles.overview}}</h1>
     <div class="page-heading-actions">
      <button v-if="page==='samples'&&canBuild" class="secondary" @click="showImport=!showImport"><Upload :size="15"/>导入真实数据</button>
     </div>
    </div>
    <div v-if="error" class="message error" role="alert"><AlertCircle :size="17"/><span>{{error}}</span><button class="icon-button" @click="error=''" aria-label="关闭"><X :size="15"/></button></div>
    <div v-if="loading&&!pageReady" class="loading-state"><div v-for="i in 4" :key="i" class="skeleton"></div></div>

    <div v-else class="page-view" :key="page">
    <template v-if="page==='overview'&&overview">
     <section class="hero-block compact-hero">
      <span class="kicker">FLAME WORKBENCH</span>
      <h1 class="display-xl">真实火焰仿真，<em class="grad-text">开箱即用</em></h1>
      <p class="hero-sub">3D 场景布景、火焰物理与写实渲染、人工标注审核与版本导出。</p>
      <div class="hero-actions">
       <a v-if="canBuild" class="primary" :href="editorUrl"><Plus :size="17"/>打开 3D 编辑器</a>
       <button class="secondary" @click="go('samples')">样本审核</button>
      </div>
     </section>
     <div class="overview-strip reveal-stagger" v-reveal>
      <div><span>全部样本</span><strong><span v-countup="overview.samples">{{overview.samples}}</span><small>张</small></strong></div>
      <div><span>待审核</span><strong><span v-countup="overview.pending">{{overview.pending}}</span><small>张</small></strong></div>
      <div><span>已通过</span><strong><span v-countup="overview.approved">{{overview.approved}}</span><small>张</small></strong></div>
      <div><span>扩散增强</span><strong><span v-countup="overview.enhanced">{{overview.enhanced}}</span><small>张</small></strong></div>
      <div><span>真实参照</span><strong><span v-countup="overview.real||0">{{overview.real||0}}</span><small>张</small></strong></div>
     </div>
     <section class="pipeline-section" v-reveal>
      <div class="section-heading"><h2>核心链路</h2></div>
      <div class="pipeline"><button v-for="(s,i) in (settings?.stacks||[]).slice(0,6)" :key="s.name" @click="go(i<3?'simulation':i===3?'samples':i===4?'versions':'engineering')"><span class="pipeline-num">{{String(i+1).padStart(2,'0')}}</span><span class="pipeline-glyph"><component :is="[Activity,Box,Zap,ScanLine,GitBranch,Layers][i%6]" :size="20"/></span><strong>{{s.name}}</strong><small>{{s.purpose}}</small></button></div>
     </section>
     <div class="section-heading gallery-heading" v-reveal><h2>近期样本</h2><button class="text-button" @click="go('samples')">全部样本 <ArrowUpRight :size="15"/></button></div>
     <div v-if="featured.length" class="sample-gallery overview-gallery reveal-stagger" v-reveal><article v-for="s in featured" :key="s.run_id+s.sample_id" class="sample-tile"><button class="sample-visual" @click="go('samples');openSample(s)"><img :src="s.url" :alt="s.sample_id" loading="lazy"><span class="image-badge">{{s.source==='diffusion'?'SD增强':sn[s.route]}}</span><span class="image-action"><Eye :size="15"/>查看</span></button><div class="sample-caption"><div><strong>{{s.sample_id}}</strong><span>{{s.width}}×{{s.height}}</span></div><span class="badge" :class="s.review_status">{{sn[s.review_status]}}</span></div></article></div>
     <p v-else class="empty-inline">暂无已生成样本，前往 3D 编辑器或样本页导入数据。</p>
     <div class="overview-bottom" v-reveal>
      <section class="activity-panel">
       <div class="section-heading"><h2>最近动态</h2><button class="text-button" @click="go('jobs')">任务中心 <ArrowUpRight :size="14"/></button></div>
       <div v-if="!events.length" class="first-step"><span class="line-icon"><Play :size="20"/></span><div><h3>暂无运行记录</h3><p>前往 3D 编辑器提交第一项仿真任务。</p></div></div>
       <div v-for="e in events.slice(0,5)" :key="e.id" class="activity-row"><span class="activity-ico"><component :is="eventIcon(e.action)" :size="13"/></span><div><strong>{{e.action}}</strong><small>{{e.actor}}</small></div><time>{{time(e.created)}}</time></div>
      </section>
      <section class="curve-panel">
       <div class="section-heading"><h2>HRR 热释放曲线</h2><span class="badge neutral">FDS</span></div>
       <svg v-if="curvePath" class="curve-chart" viewBox="0 0 580 178" role="img" aria-label="HRR曲线"><defs><linearGradient id="hrrArea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f08a3c" stop-opacity=".28"/><stop offset="1" stop-color="#f08a3c" stop-opacity="0"/></linearGradient></defs><path class="chart-grid" d="M36 40H550 M36 95H550 M36 150H550"/><text x="6" y="24">kW</text><text x="36" y="172">0 s</text><text x="520" y="172">{{overview.curve.at(-1)?.time.toFixed(1)}} s</text><path :d="curveAreaPath" class="chart-area" fill="url(#hrrArea)"/><path :d="curvePath" class="chart-line"/></svg>
       <p v-else class="empty-inline">运行 FDS 物理场任务后在此显示 HRR 曲线。</p>
      </section>
     </div>
    </template>

    <template v-else-if="page==='scene-editor'"><SceneEditorPage :project="project"/></template>
    <template v-else-if="page==='simulation'||page==='generate'">
     <FlameWorkbench :key="project" :project="project" :scenes="scenes" :runs="runs" :samples="samples" :jobs="jobs" :jobs-loading="!loadedResources.has('jobs')&&loading" :can-build="canBuild" @samples="openTaskSamples" @sample="openTaskSample" @enhance="openSamplesForEnhance" @scene-created="onSceneCreated" @scene-deleted="onSceneDeleted" @jobs-changed="refresh(true)">
      <template #default="{chooseReference}">
       <RealReferences :project="project" :runs="runs" :samples="samples" :run-id="runFilter" @select="chooseReference"/>
      </template>
     </FlameWorkbench>
    </template>

    <template v-else-if="page==='jobs'">
     <JobCenter :samples="samples" :jobs="jobs" :experiments="experiments" :versions="versions" :selected="selectedJob" :busy="busy" :project="project" @select="selectedJob=$event" @cancel="j=>act(()=>api(`/jobs/${j.id}/cancel`,'POST'),'取消请求已提交')" @retry="async j=>{const result=await act(()=>api(`/jobs/${j.id}/retry`,'POST'),'已创建重试任务');if(result)selectedJob=result}" @samples="openTaskSamples" @sample="openTaskSample" @enhance="openSamplesForEnhance"/>
    </template>

    <template v-else-if="page==='samples'">
     <DatasetScenes :samples="samples" :scene-for="sceneFor" :active="sceneFilter" @select="selectDatasetScene" @versions="openSceneVersions"/>
     <DiffusionEnhancement :key="`sd-${project}`" :project="project" :run-id="runFilter" :jobs="jobs" :busy="busy" :can-build="canBuild" :open-requested="enhancePanelRequested" :submit="(jobId,data)=>act(()=>api(`/projects/${project}/synthesis/jobs/${jobId}/enhance`,'POST',data),'SD 扩散增强任务已排队')" @open-run="id=>openTaskSamples(id)" @open-job="job=>{selectedJob=job;go('jobs')}"/>
     <BatchDetection :key="project" :project="project" :run-id="runFilter" :runs="runs" :jobs="jobs" :samples="samples" :busy="busy" :submit="data=>act(()=>api(`/projects/${project}/detection/jobs`,'POST',data),'真实批次检测已排队')"/>
     <BatchWorkflow :runs="runs" :run-id="runFilter" :samples="samples"/>
     <div v-if="referenceBatchLink" class="button-row"><a class="secondary small" :href="referenceBatchLink">用此批次建立真实参照 <ArrowRight :size="14"/></a></div>
     <section v-if="showImport" class="import-panel">
      <div class="section-heading">
       <div><h2>导入真实数据</h2><p>{{localTools?`本地图片 ZIP 与 COCO ZIP 均采用 ${uploadLimits.chunk_mb} MB 分片上传（支持自动重传与断点续传），单包最大 ${formatLimitMb(maxUploadMb)}。`:`私有图片 ZIP 请在本机平台导入。支持 COCO ZIP（最大 ${formatLimitMb(maxUploadMb)}）`}}和数据集链接。</p></div>
       <button class="icon-button" :disabled="Boolean(uploadProgress)" @click="showImport=false;uploadFile=null" aria-label="关闭导入"><X :size="18"/></button>
      </div>
      <form class="form-grid import-form" @submit.prevent="upload">
       <label>{{localTools?'图片 ZIP 或 COCO ZIP':'COCO ZIP'}}<input type="file" accept=".zip,application/zip" :disabled="busy" @change="uploadFile=($event.target as HTMLInputElement).files?.[0]||null"></label>
       <label>归属火情场景<select v-model="importScene" :disabled="busy"><option value="">暂不归类（导入后再分）</option><option v-for="scene in datasetScenes" :key="scene.id" :value="scene.id">{{scene.id==='negative'?'无火干扰':scene.label}}</option></select></label>
       <label>原始来源链接<input v-model="sourceUrl" type="url" :disabled="busy" :required="!uploadFile" placeholder="COCO ZIP 必填；本地图片 ZIP 可留空"></label>
       <label>授权或许可证说明<input v-model="license" :disabled="busy" placeholder="COCO ZIP 必填；图片 ZIP 或链接可留空"></label>
       <p v-if="uploadFile&&!uploadValidation.valid" class="message error import-feedback" role="alert">{{uploadValidation.error}}</p>
       <p v-else-if="uploadFile&&!uploadProgress" class="context-note import-feedback">已选：<strong>{{uploadFile.name}}</strong> · {{uploadValidation.sizeLabel}}（将拆分为 {{uploadValidation.totalChunks}} 个 {{uploadLimits.chunk_mb}} MB 分片上传）</p>
       <div v-if="uploadProgress" class="upload-progress import-feedback" role="status" aria-live="polite">
        <div class="upload-progress-head">
         <span>{{uploadProgressLabel}}</span>
         <strong>{{uploadProgress.percent}}%</strong>
        </div>
        <div class="upload-progress-track"><div class="upload-progress-fill" :class="{processing:uploadProgress.phase==='processing'}" :style="{width:`${uploadProgress.percent}%`}"></div></div>
        <div v-if="uploadProgress.phase==='uploading'" class="upload-progress-actions">
         <button type="button" class="secondary small" @click="cancelUpload">取消上传</button>
        </div>
       </div>
       <p v-else-if="uploadRemoteBusy" class="context-note import-feedback" role="status">正在从远程链接下载并抽样导入，请勿关闭页面…</p>
       <button class="primary" :disabled="busy||Boolean(uploadFile&&!uploadValidation.valid)"><Upload :size="16"/>{{uploadProgress?(uploadProgress.phase==='processing'?'正在合并与解压…':`正在上传 ${uploadProgress.percent}%`):uploadRemoteBusy?'正在远程导入…':uploadFile?'分片上传并导入':'从链接下载并导入'}}</button>
      </form>
     </section>
     <div v-if="selected" class="review-modal-backdrop" role="dialog" aria-modal="true" aria-label="样本审核" @click.self="selected=null;continuousReview=false">
      <div class="review-modal-dialog">
       <BoxEditor :sample="selected" :busy="busy" :continuous="continuousReview" :has-previous="Boolean(previousSample)" :progress="reviewProgress" :parent="samples.find(s=>s.run_id===selected.run_id&&s.sample_id===selected.parent_id)" @save="saveReview" @previous="reviewPrevious" @close="selected=null;continuousReview=false"/>
      </div>
     </div>
     <div class="button-row" style="margin-bottom:10px">
      <button type="button" class="secondary small" :aria-pressed="sceneFilter==='all'&&source==='all'&&runFilter==='all'" @click="selectDatasetScene('all')">全部样本 ({{samples.length}})</button>
      <button type="button" class="secondary small" :aria-pressed="sceneFilter==='all'&&source==='real'&&runFilter==='all'" @click="selectDatasetScene('all','real')">真实导入 ({{realTotalCount}})</button>
      <button v-if="unclassifiedRealCount>0" type="button" class="secondary small" :aria-pressed="sceneFilter==='unclassified'" @click="selectDatasetScene('unclassified','real')">待归类真实图 ({{unclassifiedRealCount}})</button>
     </div>
     <div class="filter-bar"><label class="search-field"><Search :size="17"/><input v-model="search" aria-label="搜索样本" placeholder="搜索样本或批次"></label><select v-model="runFilter" aria-label="批次筛选"><option value="all">全部批次</option><option v-for="r in sceneRuns" :key="r.id" :value="r.id">{{r.name}}</option></select><select v-model="source" aria-label="来源筛选"><option value="all">全部来源</option><option value="physics">物理生成</option><option value="preview">程序预览</option><option value="real">真实导入</option></select><select v-model="reviewFilter" aria-label="审核筛选"><option value="all">全部审核状态</option><option value="pending">待审核</option><option value="approved">已通过</option><option value="rejected">已剔除</option></select><select v-model="qualityFilter" aria-label="质量筛选"><option value="all">全部质量状态</option><option value="pass">自动筛选通过</option><option value="issue">需检查质量</option></select><span class="result-count">{{filtered.length}}张样本</span></div>
     <div v-if="filteredRealSamples.length" class="run-toolbar"><span><Layers :size="16"/>真实样本批量归类</span><select v-model="batchRealScene" aria-label="选择真实场景分类"><option value="" disabled>选择目标场景…</option><option v-for="scene in datasetScenes" :key="scene.id" :value="scene.id">{{scene.id==='negative'?'无火干扰':scene.label}}</option></select><button type="button" class="secondary small" :disabled="busy||!batchRealScene" @click="applyBatchRealScene">应用到当前 {{filteredRealSamples.length}} 张真实图</button></div>
     <div v-if="runFilter!=='all'" class="run-toolbar"><span><ScanLine :size="17"/>批次操作</span><button class="text-button" :disabled="busy" @click="act(()=>api(`/runs/${runFilter}/quality`,'POST'),'结构质检已重新计算')">重新质检</button><button class="text-button" :disabled="busy" @click="reviewNext">页内连续审核</button><button class="text-button" :disabled="labelBusy" @click="syncLabels">{{labelBusy?'后台同步中…':labelState?.connected?'重试/同步Label Studio':'连接并同步Label Studio'}}</button><button class="text-button" :disabled="busy||labelBusy||!labelState?.connected" @click="labelAction('pull')">回导外部人工标签</button><button v-if="canBuild" class="text-button danger-link" :disabled="busy" @click="askDeleteRun(runFilter)"><Trash2 :size="14"/>删除批次</button></div>
     <details v-if="runFilter!=='all'" class="integration-details"><summary>Label Studio 同步状态</summary><p class="context-note">直接在本页框选、修订并审核，只需平台登录。{{labelState?.connected?'Label Studio已连接；待同步 '+labelState.pending_sync+' 条审核记录。':'连接后，页内审核将通过后台接口同步到Label Studio。'}}<a v-if="localTools" :href="`/api/label-studio/launch?run_id=${encodeURIComponent(runFilter)}`" target="_blank" rel="noreferrer">免密打开 Label Studio（自动以服务账号登录） <ArrowUpRight :size="14"/></a><span v-else>完整 Label Studio 只监听本机，远程成员请用本页审核；同步由后台完成，不影响审核结果。</span></p></details><p v-if="labelError" class="message error" role="alert">{{labelError}}</p>
     <div class="sample-gallery"><article class="sample-tile" v-for="s in pagedSamples" :key="s.run_id+s.sample_id"><button class="sample-visual" @click="openSample(s)"><img :src="s.url" :alt="s.sample_id" loading="lazy"><svg :viewBox="`0 0 ${s.width} ${s.height}`" class="candidate-overlay" aria-hidden="true"><rect v-for="(b,i) in s.boxes" :key="i" :x="b[0]" :y="b[1]" :width="b[2]-b[0]" :height="b[3]-b[1]"/></svg><span class="image-badge">{{s.source==='diffusion'?'SD增强':sn[s.route]}}</span><span class="image-action"><ScanLine :size="16"/>检查与编辑</span></button><div class="sample-caption"><div><strong>{{s.sample_id}}</strong><span>{{s.width}} × {{s.height}} · {{s.boxes.length}}个候选框</span></div><span class="badge" :class="s.review_status">{{sn[s.review_status]}}</span></div><div class="sample-id"><span class="quality-dot" :class="{pass:s.quality?.auto_screen_pass}"></span>{{s.quality?(s.quality.auto_screen_pass===false?'需检查质量或候选框':s.quality.structural_pass?'结构质检通过':'结构质检有问题'):'尚无质检记录'}}<template v-if="s.route==='real'"> · {{realSceneLabel(s.real_scene)}}</template></div></article></div><div v-if="pagedSamples.length<filtered.length" class="gallery-more"><button class="secondary" @click="samplePage++">加载更多（已显示 {{pagedSamples.length}} / {{filtered.length}} 张）</button></div><div v-if="!filtered.length" class="empty-state"><Images :size="36"/><h2>暂无符合条件的样本</h2><p>调整筛选条件或导入数据。</p></div>
    </template>

    <template v-else-if="page==='versions'">
     <div class="version-layout"><section class="form-panel snapshot-panel"><div class="section-heading"><div><h2>发布数据版本</h2></div><GitBranch :size="20"/></div><form @submit.prevent="createVersion" class="snapshot-form"><label>发布范围<select v-model="versionScope"><option value="batch">单个批次</option><option value="physics">场景合成数据</option><option value="real">场景真实数据</option></select></label><label v-if="versionScope==='batch'">来源批次<select v-model="versionForm.run_id" required><option value="" disabled>选择已审核批次</option><option v-for="r in runs" :key="r.id" :value="r.id">{{r.name}} · 已通过 {{r.approved}}/{{r.count}}</option></select></label><template v-if="versionScope!=='batch'"><label>场景<select v-model="versionScene"><option v-for="scene in datasetScenes" :key="scene.id" :value="scene.id">{{scene.label}}</option></select></label></template><p v-if="versionPreview?.source_run_ids" class="context-note">{{versionPreview.source_run_ids.length}} 个源批次 · {{versionPreview.approved}} 张已审核 · {{versionPreview.count}} 张可发布<template v-if="versionPreview.duplicates"> · 去重 {{versionPreview.duplicates}} 张</template></p><div v-if="versionPreview?.conflicts?.length" class="context-note"><p class="message error" role="alert">{{versionPreview.split_error}}</p><details v-for="(conflict,index) in versionPreview.conflicts" :key="conflict.sha256" open><summary>重复图 {{Number(index)+1}}</summary><div class="conflict-previews"><figure v-for="record in conflict.samples" :key="record.run_id+record.sample_id"><div class="conflict-picture" :style="{aspectRatio:record.width+'/'+record.height}"><img :src="record.image" :alt="record.sample_id"><svg :viewBox="`0 0 ${record.width} ${record.height}`" aria-hidden="true"><rect v-for="(box,k) in record.boxes" :key="k" :x="box[0]" :y="box[1]" :width="box[2]-box[0]" :height="box[3]-box[1]"/></svg></div><figcaption><a :href="reviewSampleLink(record.run_id,record.sample_id)" target="_blank" rel="noopener">{{record.run_name}} · 打开审核</a></figcaption></figure></div></details><button type="button" class="secondary small" @click="versionPreviewRefresh++">重新检查</button></div><p v-else-if="versionPreview?.split_error" class="message error" role="alert">{{versionPreview.split_error}}</p><p v-else-if="versionPreview?.splits" class="context-note">训练 {{versionPreview.splits.train}} / 验证 {{versionPreview.splits.val}} / 测试 {{versionPreview.splits.test}} · 同源组不跨集合</p><p v-else-if="versionPreviewError" class="message error" role="alert">{{versionPreviewError}}</p><p v-else-if="versionScope==='batch'&&!versionForm.run_id" class="context-note">请先选择包含已审核样本的批次。</p><p v-else class="context-note" role="status">正在核对可发布样本…</p><label>版本名称<input v-model="versionForm.name" required pattern="[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"></label><button class="primary" :disabled="busy||!versionPreview?.splits||!canBuild"><GitBranch :size="16"/>{{busy?'正在冻结并打包…':'发布数据版本'}}</button></form><div class="snapshot-foot"><p class="context-note">仅纳入人工审核通过的样本，发布后版本不可覆盖，支持导出标准 COCO / YOLO 数据集。</p><ol class="compact-steps"><li>校验审核状态、结构完整性与重复图像</li><li>按同源组划分训练 / 验证 / 测试集</li><li>生成不可变版本记录并完成本地归档</li><li>开放 COCO / YOLO 数据包下载</li></ol></div></section><section class="version-history"><div class="section-heading"><div><h2>版本记录</h2></div><span class="quiet-label">{{versions.length}} 个版本</span></div><div v-if="!versions.length" class="empty-state"><GitBranch :size="36"/><h3>先审核，再发布</h3><p>完成样本审核后，即可在此冻结并导出数据集版本。</p><button class="text-button" @click="go('samples')">去审核样本 <ArrowRight :size="16"/></button></div><div v-else class="version-grid"><article v-for="v in versions" :key="v.id" class="version-row"><div class="section-heading"><h3>{{v.name}}</h3><span class="badge" :class="v.status">{{v.result.superseded_by?'已替代':sn[v.status]}}</span></div><p v-if="v.status==='published'">{{v.result.count}} 张已审核样本 · COCO / YOLO</p><p v-if="v.result.scene_selection" class="context-note">{{versionSceneName(v.result.scene_selection.scene)}} · {{v.result.scene_selection.route==='real'?'真实':'合成'}} · {{v.result.scene_selection.source_run_ids.length}} 个源批次</p><p class="context-note">{{time(v.created)}}</p><p v-if="v.result.superseded_by" class="context-note">已由 {{v.result.superseded_by.name}} 替代。</p><p v-else-if="v.result.splits" class="context-note">训练 {{v.result.splits.train}} / 验证 {{v.result.splits.val}} / 测试 {{v.result.splits.test}}</p><p v-if="v.result.split_policy==='training_only'" class="context-note">合成训练包 · 验证与测试使用配套真实数据</p><p v-if="v.result.legacy_synthetic_holdout&&!v.result.superseded_by" class="context-note">历史划分含合成验证或测试图，重新发布后可下载。</p><p v-if="v.result.error" class="message error">{{v.result.error}}</p><div class="version-actions"><a v-if="v.status==='published'&&!v.result.superseded_by&&!v.result.legacy_synthetic_holdout" class="secondary small" :href="`/api/versions/${v.id}/download`"><Download :size="15"/>下载数据集</a><button v-if="canBuild&&v.status!=='staging'" type="button" class="secondary small danger" :disabled="busy" @click="askDeleteVersion(v)"><Trash2 :size="14"/>删除版本</button></div></article></div></section></div>
    </template>

    <template v-else-if="page==='evaluation'">
     <EvaluationWorkbench :key="project" :project="project" :runs="runs" :versions="versions" :experiments="experiments" :jobs="jobs" :samples="samples" :busy="busy" :execute="evaluationAction" @import="go('samples');showImport=true" @review="go('samples');selectDatasetScene('all');source='physics';reviewFilter='pending';qualityFilter='all';search=''" @versions="openRealVersions" @job="id=>{selectedJob=jobs.find(j=>j.id===id);go('jobs')}"/>
    </template>

    <template v-else-if="page==='members'">
     <section v-if="!canManageUsers" class="form-panel"><h2>需要管理员权限</h2><p>仅管理员可管理项目成员。</p></section>
     <section v-else class="form-panel user-management" aria-label="成员管理" :aria-busy="membersLoading">
      <div class="section-heading"><h2>项目成员</h2><button class="text-button" :disabled="membersLoading||busy" @click="loadMembers"><RefreshCw :size="14"/>刷新</button></div>
      <div v-if="membersError" class="message error" role="alert">{{membersError}}</div>
      <div v-else class="member-list"><span v-for="m in members" :key="m.id">{{m.username}} <small>{{roleNames[m.role]||m.role}}</small></span><p v-if="!members.length&&!membersError">暂无成员</p></div>
      <h3>添加成员</h3>
      <form class="form-grid" @submit.prevent="addUser">
       <label>用户名<input v-model="newUser.username" required minlength="3" maxlength="32" pattern="[A-Za-z0-9_-]{3,32}" autocomplete="off" placeholder="3–32 位字母数字"></label>
       <label>初始密码<input v-model="newUser.password" type="password" required minlength="10" autocomplete="new-password" placeholder="至少 10 位"></label>
       <label>角色<select v-model="newUser.role"><option v-for="(name,id) in roleNames" :key="id" :value="id">{{name}}</option></select></label>
       <button class="primary" :disabled="busy||membersLoading">{{busy?'添加中…':'添加成员'}}</button>
      </form>
     </section>
    </template>

    <template v-else-if="page==='engineering'">
     <div v-if="settings" class="engineering-top" v-reveal>
      <section class="runtime-panel">
       <div class="section-heading"><div><span class="sec-kicker">RUNTIME</span><h2>计算引擎与服务状态</h2></div><span class="badge" :class="settings.worker?.online?'approved':'pending'">{{settings.worker?.online?'渲染引擎在线':'渲染引擎离线'}}</span></div>
       <div class="integration-list"><div v-for="(s,i) in settings.stacks||[]" :key="s.name"><span class="integration-glyph"><component :is="[Activity,Box,Zap,ScanLine,GitBranch,Layers][i%6]" :size="16"/></span><strong>{{s.name}}</strong><span>{{s.purpose}}</span><span class="badge" :class="s.status==='ready'||s.status==='worker'?'approved':'pending'">{{s.status==='ready'?'就绪':s.status==='worker'?'在线':s.status==='configure'?'待配置':'离线'}}</span></div></div>
       <details class="integration-details dev-links">
        <summary>开发者与运维入口</summary>
        <div class="button-row external-tools"><a v-if="localTools&&settings.label_studio?.configured" href="/api/label-studio/launch" target="_blank" rel="noreferrer" class="text-button">Label Studio（免密登录）<ArrowUpRight :size="14"/></a><a href="/docs" target="_blank" class="text-button">OpenAPI 文档 <ArrowUpRight :size="14"/></a><a v-if="localTools" href="http://localhost:9090" target="_blank" class="text-button">Prometheus <ArrowUpRight :size="14"/></a><a v-if="localTools" href="http://localhost:3001" target="_blank" class="text-button">Grafana <ArrowUpRight :size="14"/></a><a v-if="localTools" href="http://localhost:9000" target="_blank" class="text-button">SonarQube <ArrowUpRight :size="14"/></a></div>
       </details>
      </section>
      <section v-if="canManageUsers" class="form-panel">
       <div class="section-heading"><div><span class="sec-kicker">INTEGRATION</span><h2>Label Studio 标注同步</h2></div><Settings2 :size="17"/></div>
       <div v-if="settings.label_studio" class="stacked-form">
        <p class="context-note">外部地址：<code>{{settings.label_studio.public_url||settings.label_studio.url}}</code> <a v-if="localTools&&settings.label_studio.configured" href="/api/label-studio/launch" target="_blank" rel="noreferrer" class="secondary small">免密打开 Label Studio <ArrowUpRight :size="14"/></a></p>
        <div class="integration-details">
         <p class="context-note">服务邮箱：<code>{{settings.label_studio.service_username||'ai07-service@localhost'}}</code> <button type="button" class="text-button" @click="copyText(settings.label_studio.service_username||'ai07-service@localhost','服务邮箱')"><Copy :size="13"/>复制</button></p>
         <p class="context-note">服务密码：<code>{{showLsSecrets?(lsCredentials?.password||'未配置'):'••••••••••••••••'}}</code> <button type="button" class="text-button" @click="toggleLsSecrets"><component :is="showLsSecrets?EyeOff:Eye" :size="13"/>{{showLsSecrets?'隐藏':'显示'}}</button> <button type="button" class="text-button" @click="copyLsSecret('password','服务密码')"><Copy :size="13"/>复制</button></p>
         <p class="context-note">API Token：<code>{{showLsSecrets?(lsCredentials?.token||'未配置'):'••••••••••••••••'}}</code> <button type="button" class="text-button" @click="copyLsSecret('token','API Token')"><Copy :size="13"/>复制</button></p>
        </div>
       </div>
       <form class="stacked-form" @submit.prevent="act(()=>api('/settings/label-studio','POST',labelForm),'配置已保存')">
        <label>服务地址<input v-model="labelForm.url" placeholder="http://127.0.0.1:8080" required></label>
        <div class="form-grid"><label>认证方式<select v-model="labelForm.auth_type"><option value="Token">Legacy Token</option><option value="Bearer">Bearer Token</option></select></label><label>访问令牌<input type="password" v-model="labelForm.token" autocomplete="off" required></label></div>
        <button class="secondary" :disabled="busy">保存配置</button>
       </form>
      </section>
     </div>
     <div v-else class="empty-state"><Activity :size="36"/><h2>正在获取系统状态…</h2><p>请稍候或点击右上角刷新。</p></div>
    </template>
    </div>
   </div>
  </main>
  <div v-if="showCreateProject" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="create-project-title" @click.self="showCreateProject=false">
   <div class="modal-card">
    <div class="modal-head">
     <div>
      <h2 id="create-project-title">新建项目空间</h2>
      <p>不同项目之间的场景、任务、样本与数据版本相互隔离。</p>
     </div>
     <button type="button" class="icon-button" aria-label="关闭" @click="showCreateProject=false"><X :size="18"/></button>
    </div>
    <form class="stacked-form" @submit.prevent="createProject">
     <label>项目名称<input v-model="newProjectName" required maxlength="80" autofocus placeholder="例如：林区无人机火情检测"></label>
     <p v-if="projectError" class="message error" role="alert">{{projectError}}</p>
     <div class="modal-actions">
      <button type="button" class="secondary" @click="showCreateProject=false">取消</button>
      <button class="primary" :disabled="projectBusy||!newProjectName.trim()">{{projectBusy?'创建中…':'创建并切换'}}</button>
     </div>
    </form>
   </div>
  </div>
  <div v-if="showAuthDialog" class="dialog-backdrop" role="dialog" aria-modal="true" aria-label="登录工作台" @click.self="showAuthDialog=false">
   <div class="auth-dialog">
    <button type="button" class="icon-button dialog-close" aria-label="关闭" @click="showAuthDialog=false"><X :size="18"/></button>
    <div class="auth-visual">
     <div class="auth-brand-mark"><Flame :size="22" :stroke-width="1.9"/></div>
     <h2>焰序</h2>
     <p class="auth-tagline">高拟真火焰仿真与合成数据平台，支持 3D 场景布景、帧序列审核与版本导出。</p>
     <ul class="auth-points">
      <li><CheckCircle2 :size="14"/>三维场景搭建与写实火焰渲染</li>
      <li><CheckCircle2 :size="14"/>帧序列回放与人工标注审核</li>
      <li><CheckCircle2 :size="14"/>可追溯版本冻结与数据集导出</li>
     </ul>
     <div class="auth-status"><span class="status-dot" :class="{online:settings?.worker.online}"></span>{{settings?.worker.online?'渲染引擎在线':'渲染引擎离线'}}</div>
    </div>
    <div class="auth-side">
     <div v-if="!auth.setup_required" class="auth-tabs" role="tablist">
      <button type="button" role="tab" :aria-selected="authTab==='login'" :class="{active:authTab==='login'}" @click="authTab='login';authError=''">登录</button>
      <button v-if="auth.registration_open!==false" type="button" role="tab" :aria-selected="authTab==='register'" :class="{active:authTab==='register'}" @click="authTab='register';authError=''">注册</button>
     </div>
     <template v-if="authTab==='login'&&!auth.setup_required">
      <h3>登录工作台</h3>
      <p class="auth-desc">验证身份后进入完整协作功能。</p>
      <form class="stacked-form" @submit.prevent="authenticate">
       <label>用户名<input v-model="loginForm.username" required minlength="3" maxlength="32" autocomplete="username" autofocus placeholder="输入用户名"></label>
       <label>密码<input v-model="loginForm.password" type="password" required minlength="10" maxlength="256" autocomplete="current-password" placeholder="至少 10 位密码"></label>
       <div v-if="authError" class="message error">{{authError}}</div>
       <button class="primary" :disabled="busy">{{busy?'验证中…':'登录'}}</button>
      </form>
     </template>
     <template v-else>
      <h3>{{auth.setup_required?'初始化管理员':'注册账户'}}</h3>
      <p class="auth-desc">{{auth.setup_required?'首次使用：设置管理员账号以管理工作台。':'创建个人账号并选择工作角色。'}}</p>
      <form class="stacked-form" @submit.prevent="register">
       <label>用户名<input v-model="registerForm.username" required minlength="3" maxlength="32" autocomplete="username" autofocus placeholder="3–32 位字母、数字或下划线"></label>
       <label>密码<input v-model="registerForm.password" type="password" required minlength="10" maxlength="256" autocomplete="new-password" placeholder="至少 10 位密码"></label>
       <label v-if="!auth.setup_required">角色<select v-model="registerForm.role"><option v-for="(name,id) in selfRegisterRoles" :key="id" :value="id">{{name}}</option></select></label>
       <div v-if="authError" class="message error">{{authError}}</div>
       <button class="primary" :disabled="busy">{{busy?'创建中…':auth.setup_required?'创建管理员并进入':'注册并进入'}}</button>
      </form>
     </template>
    </div>
   </div>
  </div>
  <div v-if="deleteDialog" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="delete-confirm-title" @click.self="deleteDialog=null">
   <div class="modal-card">
    <div class="modal-head">
     <div>
      <h2 id="delete-confirm-title">{{deleteDialog.title}}</h2>
      <p>{{deleteDialog.message}}</p>
     </div>
     <button type="button" class="icon-button" aria-label="关闭" @click="deleteDialog=null"><X :size="18"/></button>
    </div>
    <p v-if="deleteDialogError" class="message error" role="alert">{{deleteDialogError}}</p>
    <div class="modal-actions">
     <button type="button" class="secondary" :disabled="deleteDialogBusy" @click="deleteDialog=null">取消</button>
     <button type="button" class="primary danger-btn" :disabled="deleteDialogBusy" @click="confirmDeleteDialog">{{deleteDialogBusy?'删除中…':'确认删除'}}</button>
    </div>
   </div>
  </div>
  <Transition name="toast"><div v-if="toast" class="toast" role="status"><CheckCircle2 :size="17"/>{{toast}}</div></Transition>
 </div>
</template>
