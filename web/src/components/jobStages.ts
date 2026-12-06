export type JobStage={id:string;name:string;state:string}

const NAMES:Record<string,string>={'detector-pair':'检测A/B训练与真实集评价','detector-inference':'真实批次自动框火',fid:'审核快照分布评价','synthesis-render':'组合渲染（复用FDS）','synthesis-enhance':'受控inpainting',original:'火焰烘焙与渲染',physics:'FDS求解',video:'Blender渲染与视频',blender:'Blender渲染',enhance:'AI增强',preview:'预览生成',evaluation:'效果评价'}

export function stageIds(job:any):string[]{
 if(job.kind==='simulation')return ['physics']
 if(job.kind==='detector-pair')return ['detector-pair']
 if(job.kind==='fid')return ['fid']
 if(job.kind==='synthesis')return [...(job.payload.base_render?[]:['synthesis-render']),...(job.payload.enhance?['synthesis-enhance']:[])]
 if(job.kind==='editor')return ['original']
 if(job.kind==='video')return ['physics','video']
 if(job.payload.route==='physics')return ['physics','blender',...(job.payload.enhance?['enhance']:[])]
 if(job.payload.route==='preview')return ['preview']
 return [job.kind]
}

export function jobStages(job:any):JobStage[]{
 const ids=stageIds(job)
 const started=ids.filter(id=>String(job.log||'').includes(`[${id}]`))
 const current=ids.includes(job.stage)?job.stage:started.at(-1)
 const terminal:Record<string,string>={failed:'失败',interrupted:'中断',cancelled:'已取消'}
 return ids.map((id,i)=>({id,name:NAMES[id]||id,state:job.status==='succeeded'?'完成':id===current?(terminal[job.status]||'执行中'):current&&i<ids.indexOf(current)?'完成':'等待'}))
}

export function durationLabel(job:any):string{
 if(typeof job?.result?.elapsed_s==='number')return `耗时 ${job.result.elapsed_s} 秒`
 if(job?.status==='interrupted')return '耗时未记录（执行器失联）'
 return ''
}
