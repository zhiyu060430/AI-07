import React,{useEffect,useState} from 'react'

const provenance={unknown:'未知',measured:'实测',provided:'资料提供',estimated:'估计'}
const labels={scenario:'场景',fuel:'燃料',lighting:'光照',weather:'天气',wind_m_s:'风速（m/s）',wind_direction:'风向',temperature_c:'环境温度（℃）',humidity_pct:'相对湿度（%）'}

export function ReferencePanel({api,prefix,scene,dirty,save,onApply,notify,generation,onApplyTuning,onReferenceBinding}){
 const [references,setReferences]=useState([]),[selected,setSelected]=useState(''),[binding,setBinding]=useState(null),[detail,setDetail]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const [keywords,setKeywords]=useState(''),[suggestion,setSuggestion]=useState(null),[analyzing,setAnalyzing]=useState(false)
 async function analyze(event){
  event.preventDefault()
  setAnalyzing(true);setSuggestion(null);setError('')
  try{
   const input={scene_id:scene.id,reference_id:binding?.reference.id??null,keywords,temperature:Number(generation.temperature)}
   const report=await api(prefix+'/scene-editor/tuning-suggestions','POST',input)
   setSuggestion({input,report})
  }catch(e){setError(e.message)}finally{setAnalyzing(false)}
 }
 useEffect(()=>{let active=true;setError('');Promise.all([api(prefix+'/references'),api(prefix+'/scenes/'+encodeURIComponent(scene.id)+'/reference')]).then(([rows,link])=>{if(active){const allowed=rows.filter(r=>r.purpose==='calibration');const requested=new URLSearchParams(location.search).get('reference');setReferences(allowed);setBinding(link);setSelected(allowed.some(r=>r.id===requested)?requested:link?.reference.id||'')}}).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[scene.id,scene.config.editor_scene?.revision])
 useEffect(()=>{let active=true;setDetail(null);if(selected)api(prefix+'/references/'+selected).then(v=>{if(active)setDetail(v)}).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[selected])
 async function bind(referenceId){setBusy(true);setError('');try{const saved=dirty||!scene.config.editor_scene?await save():scene;if(!saved)return;const link=await api(prefix+'/scenes/'+encodeURIComponent(scene.id)+'/reference','POST',{reference_id:referenceId,expected_revision:saved.config.editor_scene.revision});setBinding(link);onReferenceBinding?.(Boolean(referenceId));if(!referenceId)setSelected('');notify(referenceId?'已关联真实参照与当前场景版本':'已取消场景参照关联')}catch(e){setError(e.message)}finally{setBusy(false)}}
 return <div className="reference-panel"><h3>真实参照</h3><p>在“样本与标注”审核真实图片，再到“仿真与合成”建立参照。在这里对照图片布景，独立验收参照不会出现在调参列表。</p>
 <a href={'/?project='+encodeURIComponent(prefix.split('/')[3])+'#simulation'}>打开仿真与合成中的真实参照</a>
 {error&&<p className="editor-error" role="alert">{error}</p>}
 <label>调参参照<select value={selected} onChange={e=>setSelected(e.target.value)}><option value="">请选择已冻结参照</option>{references.map(r=><option key={r.id} value={r.id}>{r.name} · {r.count}张</option>)}</select></label>
 {binding&&<p role="status">当前关联：{binding.reference.name} · 场景第{binding.scene_revision}版{binding.stale?'。场景已改变，请保存并重新关联。':''}</p>}
 <div className="reference-actions"><button className="be-btn primary" disabled={!selected||busy} onClick={()=>bind(selected)}>{busy?'正在关联…':'保存场景并关联参照'}</button>{binding&&<button className="be-btn" disabled={busy} onClick={()=>bind(null)}>取消关联</button>}</div>
 {detail&&<><div className="reference-thumbnails">{detail.samples.slice(0,6).map(s=><img key={s.sample_id} src={s.url} alt={s.sample_id}/>)}</div>
 <dl>{Object.entries(detail.conditions).map(([key,item])=><div key={key}><dt>{labels[key]||key}</dt><dd>{item.value??'未知'} · {provenance[item.provenance]}{item.note&&<small>{item.note}</small>}</dd></div>)}</dl>
 <p>{detail.note}</p><button className="be-btn" onClick={()=>onApply(detail.conditions)}>填入已知温湿度与晴雨设置</button><p>风向需要与场景坐标对齐，风速和方向请在渲染设置中核对；未知条件保持原设置，原设置不代表实测值。</p>
 <a href={'/?project='+encodeURIComponent(prefix.split('/')[3])+'&reference='+encodeURIComponent(detail.id)+'#evaluation'}>前往效果评价 · 与该参照对比</a></>}
 <section className="reference-tuning"><h3>关键词调参</h3>
 <form onSubmit={analyze}>
  <label>现场描述<textarea rows={3} maxLength={500} required value={keywords} onChange={event=>{setKeywords(event.target.value);setSuggestion(null)}} placeholder="室外晴天，风速 3 m/s，沿场景 +X"/></label>
  <p>{dirty||binding?.stale?'请先保存场景。如有关联参照，请重新关联当前版本。':binding?'使用已关联参照：'+binding.reference.name:'使用现场描述生成建议。'}</p>
  <button type="submit" className="be-btn" disabled={!keywords.trim()||dirty||binding?.stale||busy||analyzing}>{analyzing?'正在分析…':'生成参数建议'}</button>
 </form>
 {suggestion&&suggestion.input.keywords===keywords&&suggestion.input.reference_id===(binding?.reference.id??null)&&<>
  <p>{suggestion.report.mode==='rules_with_local_model'?'规则建议 · 本地 AI 解释':'规则建议'}</p>
  {suggestion.report.suggestions.length>0&&<dl>{suggestion.report.suggestions.map(item=><div key={item.field}>
   <dt>{item.label}</dt><dd>{String(generation[item.field]??(item.field==='wind_axis'?'+x':item.field==='rain_mm_h'?5:'未设'))} → {String(item.value)} {item.unit}<small>{item.source} · {item.stage}</small></dd>
  </div>)}</dl>}
  {suggestion.report.notes.map(note=><p key={note}>{note}</p>)}
  {suggestion.report.explanation&&<p>{suggestion.report.explanation}</p>}
  <button type="button" className="be-btn primary" disabled={dirty||binding?.stale||!suggestion.report.suggestions.length} onClick={()=>onApplyTuning(suggestion)}>应用到本次 FDS 设置</button>
 </>}
 </section>
 </div>
}
