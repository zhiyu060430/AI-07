export const datasetScenes=[
 {id:'aerial',label:'无人机远景小火'},
 {id:'indoor',label:'室内近中景与遮挡'},
 {id:'multiple',label:'室外多火点'},
 {id:'outdoor',label:'室外常规明火'},
 {id:'negative',label:'无火候选'},
] as const

export function datasetScene(sample:any,target?:string) {
 if(sample.route==='real'){
  const type=sample.real_scene
  if(!datasetScenes.some(scene=>scene.id===type))return null
  if(type==='negative')return sample.boxes?.length?null:type
  if(type==='multiple' && sample.boxes?.length<2)return null
  if(type==='aerial' && !sample.boxes?.some(([x1,y1,x2,y2]:number[])=>((x2-x1)*(y2-y1))/(sample.width*sample.height)<.01))return null
  return sample.boxes?.length?type:null
 }
 if(sample.route!=='physics')return null
 if(sample.expected_fire===false) {
  return !sample.boxes?.length?'negative':null
 }
 if(!sample.boxes?.length && sample.review_status==='approved')return null
 if(sample.scene_type==='indoor')return 'indoor'
 if(sample.scene_type==='outdoor') {
  if(['aerial_small','aerial_coverage'].includes(target??''))return 'aerial'
  const multi=target==='separate_fires' || sample.minimum_candidate_boxes>1 || sample.fire_source_count>1
  if(!multi && ['斜俯视','陡俯视'].includes(sample.scene_editor?.viewpoint))return 'aerial'
  if(sample.review_status==='approved'){
   if(multi&&sample.boxes.length<2)return null
   return sample.boxes.length>=2?'multiple':'outdoor'
  }
  return multi?'multiple':'outdoor'
 }
 return null
}
