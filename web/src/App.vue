<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,ref,watch} from 'vue'
import {Flame,LayoutDashboard,Images,GitBranch,ChartNoAxesCombined,ShieldCheck,ArrowUpRight,ArrowRight,Plus,Play,Search,RefreshCw,ChevronRight,LogOut,Menu,X,Layers,Box,Activity,Download,CheckCircle2,AlertCircle,Upload,Users,UserPlus,Settings2,ScanLine,Zap,Eye} from 'lucide-vue-next'
import {api,time,statusNames as sn} from './api'
import BoxEditor from './components/BoxEditor.vue'
import BatchWorkflow from './components/BatchWorkflow.vue'
import EvaluationWorkbench from './components/EvaluationWorkbench.vue'
import JobCenter from './components/JobCenter.vue'
import FlameWorkbench from './components/FlameWorkbench.vue'
import SceneEditorPage from './components/SceneEditorPage.vue'

const nav=[
 {id:'overview',name:'工作台',icon:LayoutDashboard},
 {id:'simulation',name:'仿真与合成',icon:Flame},
 {id:'jobs',name:'任务中心',icon:Activity},
 {id:'samples',name:'样本与标注',icon:Images},
 {id:'versions',name:'版本与导出',icon:GitBranch},
 {id:'evaluation',name:'效果评价',icon:ChartNoAxesCombined},
 {id:'engineering',name:'系统与验收',icon:ShieldCheck}
]
const page=ref(location.hash.slice(1)||'overview')
const project=ref(new URLSearchParams(location.search).get('project')||'ai07')
const projects=ref<any[]>([])
const auth=ref<any>({user:null,setup_required:false,require_login:true,registration_open:true})
const authReady=ref(false)
const overview=ref<any>(null),samples=ref<any[]>([]),jobs=ref<any[]>([]),versions=ref<any[]>([]),experiments=ref<any[]>([]),scenes=ref<any[]>([]),events=ref<any[]>([]),settings=ref<any>(null),engineering=ref<any>(null)
const loading=ref(true),busy=ref(false),error=ref(''),toast=ref(''),sidebarOpen=ref(false),search=ref(''),source=ref('all'),reviewFilter=ref('all'),qualityFilter=ref('all'),runFilter=ref(new URLSearchParams(location.search).get('run')||'all'),selected=ref<any>(null),selectedJob=ref<any>(null)
const loginForm=ref({username:'',password:''}),authError=ref(''),newUser=ref({username:'',password:'',role:'researcher'}),members=ref<any[]>([]),membersLoading=ref(false),membersError=ref('')
const authTab=ref<'login'|'register'>('login'),registerForm=ref({username:'',password:'',role:'researcher'})
const roleNames:Record<string,string>={admin:'管理员',researcher:'研究员',reviewer:'审核员'}
const selfRegisterRoles:Record<string,string>={researcher:'研究员（场景 / 仿真 / 审核）',reviewer:'审核员（标注与审核）'}
const canManageUsers=computed(()=>auth.value.user?.role==='admin')
const canBuild=computed(()=>['admin','researcher'].includes(auth.value.user?.role||''))
const needsLogin=computed(()=>authReady.value&&auth.value.require_login!==false&&!auth.value.user)
const visibleNav=computed(()=>canManageUsers.value?[...nav,{id:'members',name:'成员管理',icon:Users}]:nav)
const config=ref<any>({scene_id:'room_demo',scene_type:'indoor',room_size_m:[4,4,3],cell_size_m:.2,fire_center_m:[2,2],fire_size_m:[.8,.8],peak_hrr_kw:100,duration_s:5,ramp_up_s:2,ambient_temperature_c:20,wind_m_s:0,seed:42,width:384,height:384,camera_angles_deg:[25,65],weather:['clear','fog'],plume_steps:45,particles_per_step:10})
const versionForm=ref({run_id:new URLSearchParams(location.search).get('run')||'',name:'v0.1.0',research_snapshot:false}),labelForm=ref({url:'http://127.0.0.1:8080',token:'',auth_type:'Token'})
const continuousReview=ref(false),labelState=ref<any>(null),labelBusy=ref(false),labelError=ref('')
const uploadFile=ref<File|null>(null),sourceUrl=ref(''),license=ref(''),showImport=ref(false)

const titles:Record<string,string>={members:'成员管理','scene-editor':'3D 场景编辑',simulation:'仿真与合成',overview:'焰序工作台',jobs:'任务中心',samples:'样本与标注',versions:'版本与导出',evaluation:'效果评价',engineering:'系统与验收'}
const kickers:Record<string,string>={members:'TEAM',simulation:'SIMULATION',jobs:'JOBS',samples:'SAMPLES',versions:'RELEASES',evaluation:'EVALUATION',engineering:'SYSTEM','scene-editor':'3D STUDIO'}
const subtitles:Record<string,string>={members:'管理项目成员与角色权限。','scene-editor':'配置 3D 场景与火源，直接进入写实渲染。',simulation:'在 3D 编辑器完成布景与仿真，在此管理数据批次。',jobs:'查看任务队列、实时阶段与执行日志。',samples:'检查候选框、人工审核并同步标注平台。',versions:'将已审核样本冻结为不可变 DVC 快照。',evaluation:'对比真实参照数据，量化分布与检测增益。',engineering:'查看运行状态、外部集成与验收指标。'}

const filtered=computed(()=>samples.value.filter(s=>(!search.value||`${s.sample_id} ${s.run_name}`.toLowerCase().includes(search.value.toLowerCase()))&&(source.value==='all'||s.route===source.value)&&(reviewFilter.value==='all'||s.review_status===reviewFilter.value)&&(runFilter.value==='all'||s.run_id===runFilter.value)&&(qualityFilter.value==='all'||(qualityFilter.value==='pass'?s.quality?.auto_screen_pass===true:s.quality?.auto_screen_pass===false))))
const runs=computed(()=>overview.value?.runs||[])
const featured=computed(()=>[...samples.value].sort((a,b)=>Number(b.expected_fire)-Number(a.expected_fire)||Number(a.route==='preview')-Number(b.route==='preview')).slice(0,4))
const curvePath=computed(()=>{const c=overview.value?.curve||[];if(!c.length)return ''; const maxX=Math.max(...c.map((p:any)=>p.time),1),maxY=Math.max(...c.map((p:any)=>p.hrr),1);return c.map((p:any,i:number)=>`${i?'L':'M'}${36+p.time/maxX*514},${150-p.hrr/maxY*116}`).join(' ')})
const curveAreaPath=computed(()=>curvePath.value?curvePath.value+' L550,150 L36,150 Z':'')
const editorUrl=computed(()=>`/scene-editor/index.html?project=${encodeURIComponent(project.value)}&scene=room`)

function eventIcon(action:string){const a=action||'';if(a.includes('注册')||a.includes('成员'))return UserPlus;if(a.includes('结束')||a.includes('完成')||a.includes('成功'))return CheckCircle2;if(a.includes('失败')||a.includes('中断')||a.includes('取消'))return AlertCircle;if(a.includes('审核')||a.includes('质检')||a.includes('标注'))return ScanLine;if(a.includes('发布')||a.includes('版本')||a.includes('快照'))return GitBranch;if(a.includes('任务'))return Play;return Activity}
const revealObserver=window.matchMedia('(prefers-reduced-motion: reduce)').matches?null:new IntersectionObserver(entries=>{for(const e of entries){if(e.isIntersecting){e.target.classList.add('in-view');revealObserver?.unobserve(e.target)}}},{threshold:.12})
const vReveal={mounted(el:HTMLElement){if(!revealObserver){el.classList.add('reveal','in-view');return}el.classList.add('reveal');revealObserver.observe(el)},unmounted(el:HTMLElement){revealObserver?.unobserve(el)}}
function fmtNum(n:number){return n.toLocaleString('en-US')}
function animNum(el:HTMLElement,from:number,to:number){const reduce=window.matchMedia('(prefers-reduced-motion: reduce)').matches;if(reduce||!isFinite(to)){el.textContent=fmtNum(to);return}const dur=700,t0=performance.now();const tick=(t:number)=>{const k=Math.min(Math.max((t-t0)/dur,0),1);el.textContent=fmtNum(Math.round(from+(to-from)*(1-Math.pow(1-k,3))));if(k<1)requestAnimationFrame(tick)};requestAnimationFrame(tick)}
const vCountup={mounted(el:HTMLElement,binding:{value:number}){el.dataset.v=String(binding.value??0);animNum(el,0,binding.value??0)},updated(el:HTMLElement,binding:{value:number,oldValue:number}){if(binding.value===binding.oldValue)return;const from=Number((el.textContent||'0').replace(/,/g,''))||0;el.dataset.v=String(binding.value??0);animNum(el,from,binding.value??0)}}

let timer:ReturnType<typeof setInterval>|undefined,toastTimer:ReturnType<typeof setTimeout>|undefined
function go(id:string){if(id==='generate')id='simulation';page.value=id;location.hash=id;sidebarOpen.value=false;selected.value=null;error.value='';window.scrollTo({top:0,behavior:'instant'})}
function notify(message:string){toast.value=message;clearTimeout(toastTimer);toastTimer=setTimeout(()=>toast.value='',4000)}
function safeRedirect(){const raw=new URLSearchParams(location.search).get('redirect');if(raw&&raw.startsWith('/')&&!raw.startsWith('//')){location.assign(raw);return true}return false}

async function refresh(quiet=false){
 if(needsLogin.value){loading.value=false;return}
 if(!quiet)loading.value=true
 try{
  const p=project.value
  const [o,s,j,v,e,t,g,a,c]=await Promise.all([api(`/projects/${p}/overview`),api(`/projects/${p}/samples`),api(`/projects/${p}/jobs`),api(`/projects/${p}/versions`),api(`/projects/${p}/experiments`),api('/settings'),api(`/projects/${p}/engineering`),api(`/projects/${p}/events`),api(`/projects/${p}/scenes`)])
  overview.value=o;samples.value=s;jobs.value=j;versions.value=v;experiments.value=e;settings.value=t;engineering.value=g;events.value=a;scenes.value=c
  if(!versionForm.value.run_id&&o.runs.length)versionForm.value.run_id=o.runs[0].id
  if(selectedJob.value)selectedJob.value=j.find((job:any)=>job.id===selectedJob.value.id)||selectedJob.value
  else selectedJob.value=j.find((job:any)=>job.id===new URLSearchParams(location.search).get('job'))||null
  if(!quiet)error.value=''
 }catch(e){
  const msg=(e as Error).message
  if(msg.includes('登录')){auth.value={...auth.value,user:null};return}
  if(!quiet)error.value=msg
 }finally{loading.value=false}
}

async function act(action:()=>Promise<any>,success='操作已完成'){
 if(!auth.value.user){auth.value={...auth.value,user:null};return}
 busy.value=true;error.value=''
 try{const result=await action();notify(success);await refresh(true);return result}catch(e){error.value=(e as Error).message}finally{busy.value=false}
}

async function authenticate(){
 busy.value=true;authError.value=''
 try{
  const user=await api('/login','POST',loginForm.value)
  auth.value={...auth.value,user,setup_required:false}
  loginForm.value={username:'',password:''}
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
  if(safeRedirect())return
  projects.value=await api('/projects');await refresh();notify('账户已创建')
 }catch(e){authError.value=(e as Error).message}finally{busy.value=false}
}

async function logout(){
 await api('/logout','POST')
 auth.value=await api('/auth')
 project.value='ai07'
 projects.value=[];overview.value=null;samples.value=[];jobs.value=[];versions.value=[];experiments.value=[];scenes.value=[];events.value=[];settings.value=null;engineering.value=null;selected.value=null;selectedJob.value=null;members.value=[];membersError.value=''
 if(!needsLogin.value){projects.value=await api('/projects');await refresh()}
}

function openSample(s:any){runFilter.value=s.run_id;selected.value=s;window.scrollTo({top:0,behavior:'smooth'})}
async function loadLabel(){if(runFilter.value==='all'||needsLogin.value){labelState.value=null;return}try{labelState.value=await api(`/runs/${runFilter.value}/label-studio`)}catch(e){labelError.value=(e as Error).message}}
watch(runFilter,()=>{labelError.value='';loadLabel()},{immediate:true})
function reviewNext(){if(runFilter.value==='all'){error.value='请先选择一个批次';return}continuousReview.value=true;const next=samples.value.find(s=>s.run_id===runFilter.value&&s.review_status==='pending');if(next)openSample(next);else notify('当前批次无待审核样本')}
async function syncLabels(){if(labelBusy.value||!auth.value.user)return;labelBusy.value=true;labelError.value='';try{labelState.value=await api(`/runs/${runFilter.value}/label-studio/push`,'POST')}catch(e){labelError.value=(e as Error).message}finally{labelBusy.value=false;await loadLabel()}}
async function saveReview(boxes:number[][],decision:string,timing?:{active_s:number;mode:string}){const s=selected.value;const result=await act(()=>api(`/runs/${s.run_id}/review`,'POST',{sample_id:s.sample_id,boxes,decision,...(timing?{timing}:{})}),'审核已保存');if(!result)return;labelState.value=result.label_studio;if(continuousReview.value){const next=samples.value.find(x=>x.run_id===s.run_id&&x.review_status==='pending');selected.value=next||null;if(!next)notify('本批审核完成')}else selected.value=samples.value.find(x=>x.run_id===s.run_id&&x.sample_id===s.sample_id);if(result.label_studio?.connected)void syncLabels()}
async function labelAction(action:string){await act(()=>api(`/runs/${runFilter.value}/label-studio/${action}`,'POST'),action==='pull'?'已导入外部标签':'已同步至 Label Studio');await loadLabel()}
async function evaluationAction(path:string,data:any){return await act(()=>api(path,'POST',data),'评价任务已提交')}
async function createVersion(){await act(()=>api(`/projects/${project.value}/versions`,'POST',versionForm.value),'DVC 快照已发布')}
async function upload(){if(!uploadFile.value&&!sourceUrl.value.trim()){error.value='请上传 COCO ZIP 或填写数据集链接';return}const form=new FormData();if(uploadFile.value)form.append('file',uploadFile.value);form.append('source_url',sourceUrl.value);form.append('license_note',license.value);const result=await act(()=>api(`/projects/${project.value}/import-coco`,'POST',form),'真实数据已导入');if(result){showImport.value=false;uploadFile.value=null}}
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
watch([page,project,()=>auth.value.user?.id],()=>{if(page.value==='members')loadMembers()},{immediate:true})
watch(()=>auth.value.setup_required,val=>{if(val)authTab.value='register'})

onMounted(async()=>{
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
 timer=setInterval(()=>{if(!busy.value&&!needsLogin.value&&authReady.value)refresh(true)},7000)
})
onUnmounted(()=>{clearInterval(timer);clearTimeout(toastTimer)})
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
     <li><CheckCircle2 :size="15"/>默认写实 Blender Mantaflow，可选 FDS 物理场</li>
     <li><CheckCircle2 :size="15"/>161 套内置 CC0 3D 场景资产开箱即用</li>
     <li><CheckCircle2 :size="15"/>人工审核闭环与 DVC 快照导出</li>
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
   <nav aria-label="主导航"><button v-for="n in visibleNav" :key="n.id" :class="{selected:page===n.id}" @click="go(n.id)"><component :is="n.icon" :size="18"/><span>{{n.name}}</span><ChevronRight v-if="page===n.id" :size="14"/></button></nav>
   <div class="sidebar-bottom"><div class="local-state"><span class="status-dot" :class="{online:settings?.worker.online}"></span>{{settings?.worker.online?'渲染引擎在线':'渲染引擎离线'}}</div></div>
  </aside>
  <div v-if="sidebarOpen" class="sidebar-scrim" @click="sidebarOpen=false"></div>
  <main class="main-shell">
   <header class="topbar">
    <div class="topbar-left">
     <button class="icon-button mobile-menu" aria-label="打开导航" @click="sidebarOpen=true"><Menu :size="20"/></button>
     <select aria-label="选择项目" v-model="project" @change="refresh()"><option v-for="p in projects" :value="p.id" :key="p.id">{{p.name}}</option></select>
    </div>
    <div class="topbar-right">
     <a v-if="canBuild" class="secondary small" :href="editorUrl"><Box :size="15"/>3D 编辑器</a>
     <button class="icon-button refresh-button" @click="refresh()" aria-label="刷新"><RefreshCw :size="16" :class="{spinning:loading}"/></button>
     <div v-if="auth.user" class="user-pill">
      <span class="user-avatar">{{auth.user.username.slice(0,1).toUpperCase()}}</span>
      <span class="user-label">{{auth.user.username}}<small>{{roleNames[auth.user.role]||auth.user.role}}</small></span>
      <button class="icon-button" aria-label="退出登录" title="退出登录" @click="logout"><LogOut :size="15"/></button>
     </div>
    </div>
   </header>

   <div class="page-content">
    <div v-if="page!=='overview'" class="page-heading">
     <div><span class="kicker">{{kickers[page]||'WORKBENCH'}}</span><h1>{{titles[page]||titles.overview}}</h1><p>{{subtitles[page]||''}}</p></div>
     <div class="page-heading-actions">
      <a v-if="page==='jobs'&&canBuild" class="primary" :href="editorUrl"><Plus :size="16"/>新建 3D 仿真</a>
      <button v-if="page==='samples'&&canBuild" class="secondary" @click="showImport=!showImport"><Upload :size="15"/>导入真实数据</button>
     </div>
    </div>
    <div v-if="error" class="message error" role="alert"><AlertCircle :size="17"/><span>{{error}}</span><button class="icon-button" @click="error=''" aria-label="关闭"><X :size="15"/></button></div>
    <div v-if="loading&&!overview" class="loading-state"><div v-for="i in 4" :key="i" class="skeleton"></div></div>

    <div class="page-view" :key="page">
    <template v-if="page==='overview'&&overview">
     <section class="hero-block compact-hero">
      <span class="kicker">AI-07 · FLAME WORKBENCH</span>
      <h1 class="display-xl">真实火焰仿真，<em class="grad-text">开箱即用</em></h1>
      <p class="hero-sub">3D 场景布景、写实 Blender 火焰渲染、人工标注审核与版本导出。</p>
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
      <div><span>真实参照</span><strong>{{overview.real||'0'}}<small>张</small></strong></div>
     </div>
     <section class="pipeline-section" v-reveal>
      <div class="section-heading"><h2>核心链路</h2></div>
      <div class="pipeline"><button v-for="(s,i) in settings?.stacks||[]" :key="s.name" @click="go(i<3?'simulation':i===3?'samples':i===4?'versions':'engineering')"><span class="pipeline-num">{{String(i+1).padStart(2,'0')}}</span><span class="pipeline-glyph"><component :is="[Activity,Box,Zap,ScanLine,GitBranch,Layers][i]" :size="20"/></span><strong>{{s.name}}</strong><small>{{s.purpose}}</small></button></div>
     </section>
     <div class="section-heading gallery-heading" v-reveal><h2>近期样本</h2><button class="text-button" @click="go('samples')">全部样本 <ArrowUpRight :size="15"/></button></div>
     <div class="sample-gallery overview-gallery reveal-stagger" v-reveal><article v-for="s in featured" :key="s.run_id+s.sample_id" class="sample-tile"><button class="sample-visual" @click="go('samples');selected=s"><img :src="s.url" :alt="s.sample_id" loading="lazy"><span class="image-badge">{{s.source==='diffusion'?'SD增强':sn[s.route]}}</span><span class="image-action"><Eye :size="15"/>查看</span></button><div class="sample-caption"><div><strong>{{s.sample_id}}</strong><span>{{s.width}}×{{s.height}}</span></div><span class="badge" :class="s.review_status">{{sn[s.review_status]}}</span></div></article></div>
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
     <FlameWorkbench :key="project" :project="project" :config="config" :scenes="scenes" :submit="data=>act(()=>api(`/projects/${project}/jobs`,'POST',data),'任务已排队')" :simulate="data=>act(()=>api(`/projects/${project}/simulations`,'POST',data),'仿真已排队')" @navigate="(target,run)=>{go(target);if(run){runFilter=run;versionForm.run_id=run}}"/>
    </template>

    <template v-else-if="page==='jobs'">
     <JobCenter :jobs="jobs" :selected="selectedJob" :busy="busy" :project="project" @select="selectedJob=$event" @cancel="j=>act(()=>api(`/jobs/${j.id}/cancel`,'POST'),'已提交取消请求')" @retry="async j=>{const result=await act(()=>api(`/jobs/${j.id}/retry`,'POST'),'已重试任务');if(result)selectedJob=result}" @samples="run=>{go('samples');runFilter=run}"/>
    </template>

    <template v-else-if="page==='samples'">
     <BatchWorkflow :runs="runs" :run-id="runFilter" :scenes="scenes" :samples="samples" @navigate="id=>{if(id==='versions'&&runFilter!=='all')versionForm.run_id=runFilter;go(id)}" @review="reviewNext"/>
     <section v-if="showImport" class="import-panel">
      <div class="section-heading"><div><h2>导入真实数据</h2><p>上传 COCO ZIP（≤50MB）或粘贴数据集直链。</p></div><button class="icon-button" @click="showImport=false" aria-label="关闭"><X :size="17"/></button></div>
      <form class="form-grid import-form" @submit.prevent="upload">
       <label>COCO ZIP（可选）<input type="file" accept=".zip" @change="uploadFile=($event.target as HTMLInputElement).files?.[0]||null"></label>
       <label>来源链接<input v-model="sourceUrl" type="url" required placeholder="https://…"></label>
       <label>许可说明<input v-model="license" placeholder="如 CC0 / MIT"></label>
       <button class="primary" :disabled="busy"><Upload :size="15"/>导入</button>
      </form>
     </section>
     <BoxEditor v-if="selected" :sample="selected" :busy="busy" :continuous="continuousReview" :parent="samples.find(s=>s.run_id===selected.run_id&&s.sample_id===selected.parent_id)" @save="saveReview" @close="selected=null;continuousReview=false"/>
     <div class="filter-bar">
      <label class="search-field"><Search :size="16"/><input v-model="search" aria-label="搜索样本" placeholder="搜索样本或批次"></label>
      <select v-model="runFilter" aria-label="批次"><option value="all">全部批次</option><option v-for="r in runs" :key="r.id" :value="r.id">{{r.name}}</option></select>
      <select v-model="source" aria-label="来源"><option value="all">全部来源</option><option value="physics">仿真生成</option><option value="preview">程序预览</option><option value="real">真实导入</option></select>
      <select v-model="reviewFilter" aria-label="审核状态"><option value="all">全部状态</option><option value="pending">待审核</option><option value="approved">已通过</option><option value="rejected">已剔除</option></select>
      <select v-model="qualityFilter" aria-label="质检"><option value="all">全部质检</option><option value="pass">质检通过</option><option value="issue">需复核</option></select>
      <span class="result-count">{{filtered.length}} 张</span>
     </div>
     <div v-if="runFilter!=='all'" class="run-toolbar">
      <span><ScanLine :size="16"/>批次操作</span>
      <button class="text-button" :disabled="busy" @click="act(()=>api(`/runs/${runFilter}/quality`,'POST'),'质检完成')">重新质检</button>
      <button class="text-button" :disabled="busy" @click="reviewNext">连续审核</button>
      <button class="text-button" :disabled="labelBusy" @click="syncLabels">{{labelBusy?'同步中…':'同步 Label Studio'}}</button>
      <button class="text-button" :disabled="busy||labelBusy||!labelState?.connected" @click="labelAction('pull')">回导标签</button>
     </div>
     <p v-if="labelError" class="message error" role="alert">{{labelError}}</p>
     <div class="sample-gallery">
      <article class="sample-tile" v-for="s in filtered" :key="s.run_id+s.sample_id">
       <button class="sample-visual" @click="openSample(s)"><img :src="s.url" :alt="s.sample_id" loading="lazy"><svg :viewBox="`0 0 ${s.width} ${s.height}`" class="candidate-overlay" aria-hidden="true"><rect v-for="(b,i) in s.boxes" :key="i" :x="b[0]" :y="b[1]" :width="b[2]-b[0]" :height="b[3]-b[1]"/></svg><span class="image-badge">{{s.source==='diffusion'?'SD增强':sn[s.route]}}</span><span class="image-action"><ScanLine :size="15"/>审核</span></button>
       <div class="sample-caption"><div><strong>{{s.sample_id}}</strong><span>{{s.width}}×{{s.height}} · {{s.boxes.length}} 框</span></div><span class="badge" :class="s.review_status">{{sn[s.review_status]}}</span></div>
      </article>
     </div>
     <div v-if="!filtered.length" class="empty-state"><Images :size="34"/><h2>暂无匹配样本</h2><p>调整筛选条件，或前往 3D 编辑器生成新批次。</p></div>
    </template>

    <template v-else-if="page==='versions'">
     <div class="version-layout">
      <section class="form-panel">
       <div class="section-heading"><h2>发布快照</h2><GitBranch :size="18"/></div>
       <form @submit.prevent="createVersion" class="stacked-form">
        <label>来源批次<select v-model="versionForm.run_id" required><option value="" disabled>选择批次</option><option v-for="r in runs" :key="r.id" :value="r.id">{{r.name}}（已通过 {{r.approved}}/{{r.count}}）</option></select></label>
        <label>版本号<input v-model="versionForm.name" required pattern="[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"></label>
        <label class="checkbox-label"><input v-model="versionForm.research_snapshot" type="checkbox" required>确认冻结当前已审核样本为不可变快照</label>
        <button class="primary" :disabled="busy||!canBuild"><GitBranch :size="15"/>{{busy?'发布中…':'发布 DVC 快照'}}</button>
       </form>
      </section>
      <section class="version-history">
       <div class="section-heading"><h2>历史版本</h2><span class="quiet-label">{{versions.length}} 个</span></div>
       <div v-if="!versions.length" class="empty-state"><GitBranch :size="34"/><h3>暂无发布版本</h3><p>审核通过样本后即可冻结并导出 COCO / YOLO 数据集。</p><button class="text-button" @click="go('samples')">前往审核 <ArrowRight :size="15"/></button></div>
       <article v-for="v in versions" :key="v.id" class="version-row">
        <div class="section-heading"><h3>{{v.name}}</h3><span class="badge" :class="v.status">{{sn[v.status]}}</span></div>
        <p v-if="v.status==='published'">{{v.result.count}} 张样本 · {{time(v.created)}}</p>
        <p v-if="v.result.splits" class="context-note">训练 {{v.result.splits.train}} / 验证 {{v.result.splits.val}} / 测试 {{v.result.splits.test}}</p>
        <a v-if="v.status==='published'" class="secondary small" :href="`/api/versions/${v.id}/download`"><Download :size="14"/>下载 COCO / YOLO</a>
       </article>
      </section>
     </div>
    </template>

    <template v-else-if="page==='evaluation'">
     <EvaluationWorkbench :key="project" :project="project" :runs="runs" :versions="versions" :experiments="experiments" :jobs="jobs" :busy="busy" :execute="evaluationAction" @import="go('samples');showImport=true" @review="go('samples')" @job="id=>{selectedJob=jobs.find(j=>j.id===id);go('jobs')}"/>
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

    <template v-else-if="page==='engineering'&&engineering">
     <div class="engineering-top" v-reveal>
      <section class="runtime-panel">
       <div class="section-heading"><div><span class="sec-kicker">RUNTIME</span><h2>服务状态</h2></div><span class="badge neutral">{{settings?.database}}</span></div>
       <div class="integration-list"><div v-for="s in settings?.stacks||[]" :key="s.name"><span class="integration-glyph"><component :is="[Activity,Box,Zap,ScanLine,GitBranch,Layers][settings?.stacks.indexOf(s)]" :size="16"/></span><strong>{{s.name}}</strong><span>{{s.purpose}}</span><span class="badge" :class="s.status==='ready'||s.status==='worker'?'approved':'pending'">{{s.status==='ready'?'就绪':s.status==='worker'?'在线':s.status==='configure'?'待配置':'离线'}}</span></div></div>
       <div class="button-row external-tools"><a href="/docs" target="_blank" class="text-button">OpenAPI <ArrowUpRight :size="14"/></a><a href="http://localhost:9090" target="_blank" class="text-button">Prometheus <ArrowUpRight :size="14"/></a><a href="http://localhost:3001" target="_blank" class="text-button">Grafana <ArrowUpRight :size="14"/></a></div>
      </section>
      <section v-if="canManageUsers" class="form-panel">
       <div class="section-heading"><div><span class="sec-kicker">INTEGRATION</span><h2>Label Studio</h2></div><Settings2 :size="17"/></div>
       <form class="stacked-form" @submit.prevent="act(()=>api('/settings/label-studio','POST',labelForm),'配置已保存')">
        <label>服务地址<input v-model="labelForm.url" placeholder="http://127.0.0.1:8080" required></label>
        <div class="form-grid"><label>认证方式<select v-model="labelForm.auth_type"><option value="Token">Legacy Token</option><option value="Bearer">Bearer Token</option></select></label><label>访问令牌<input type="password" v-model="labelForm.token" autocomplete="off" required></label></div>
        <button class="secondary" :disabled="busy">保存配置</button>
       </form>
      </section>
     </div>
     <section class="criteria-section" v-reveal>
      <div class="section-heading"><div><span class="sec-kicker">ACCEPTANCE</span><h2>验收指标</h2></div></div>
      <div class="data-table-wrap"><table><thead><tr><th>指标</th><th>目标</th><th>当前状态</th><th>结论</th></tr></thead><tbody><tr v-for="c in engineering.criteria" :key="c.id"><td><strong>{{c.name}}</strong><small>{{c.id}}</small></td><td>{{c.target}}</td><td>{{typeof c.actual==='string'?c.actual:JSON.stringify(c.actual)}}</td><td><span class="badge pending">{{c.status}}</span></td></tr></tbody></table></div>
     </section>
    </template>
    </div>
   </div>
  </main>
  <Transition name="toast"><div v-if="toast" class="toast" role="status"><CheckCircle2 :size="17"/>{{toast}}</div></Transition>
 </div>
</template>
