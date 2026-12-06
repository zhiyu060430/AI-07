import React from 'react'

export function SceneCoverage({reports}){
 if(!reports?.length)return null
 return <section className="scene-coverage" aria-label="样图覆盖检查">
  <h4>样图覆盖检查</h4>
  <p>按基础渲染统计。候选框用于扩批前复核。</p>
  {reports.map(report=><article key={report.scene}>
   <h5>{report.scene}</h5>
   <p>{report.conditions} 个 FDS 工况 · {report.samples} 张基础图 · {report.usable} 张候选框可检查</p>
   <p>可检查机位 · {report.views.join('、')||'暂无'}</p>
   {report.usable>0&&<>
    <p>最大候选框面积占比 · {Object.entries(report.area_bands).map(([label,count])=>label+' '+count+' 张').join(' · ')}</p>
    {Object.keys(report.width_bands).length>0&&<p>按长边 640 px 折算框宽 · {Object.entries(report.width_bands).map(([label,count])=>label+' '+count+' 张').join(' · ')}</p>}
   </>}
   {report.fire_sources.length>0&&<p>设定火源数 · {report.fire_sources.join('、')} 个 · {report.multiple_boxes} 张含多个可检查候选框</p>}
   {report.ground_surfaces.length>0&&<p>渲染地面设置 · {report.ground_surfaces.join('、')}</p>}
   {(report.no_boxes>0||report.edge>0||report.structural_fail>0)&&
    <p>待排查 · 无框 {report.no_boxes} · 触边 {report.edge} · 结构异常 {report.structural_fail}{report.blank>0&&'（含黑帧 '+report.blank+'）'}</p>}
   {report.issues.length>0&&<ul>{report.issues.map(issue=><li key={issue.text}>
    <strong>{issue.stage}阶段</strong> · {issue.text}
   </li>)}</ul>}
  </article>)}
 </section>
}
