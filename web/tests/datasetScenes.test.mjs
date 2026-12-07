import test from 'node:test'
import assert from 'node:assert/strict'
import {datasetScene,sceneDatasetLabels} from '../src/components/datasetScenes.ts'

test('catalog separates physical scenes and preserves the aerial recipe',()=>{
 const fire={route:'physics',expected_fire:true,boxes:[[10,10,30,30]]}
 assert.equal(datasetScene({...fire,scene_type:'indoor'}),'indoor')
 assert.equal(datasetScene({...fire,scene_type:'outdoor'},'separate_fires'),'multiple')
 assert.equal(datasetScene({...fire,scene_type:'outdoor'},'aerial_coverage'),'aerial')
 const aerialView={...fire,scene_type:'outdoor',scene_editor:{viewpoint:'斜俯视'}}
 assert.equal(datasetScene({...aerialView,fire_source_count:3}),'multiple')
 assert.equal(datasetScene({...aerialView,fire_source_count:3},'aerial_coverage'),'aerial')
 assert.equal(datasetScene({...aerialView,scene_type:'indoor'}),'indoor')
 assert.equal(datasetScene({...fire,scene_type:'outdoor'}),'outdoor')
 assert.equal(datasetScene({...fire,route:'real'}),null)
 assert.equal(datasetScene({route:'real',real_scene:'outdoor',review_status:'pending',boxes:[],width:100,height:100}),'outdoor')
 assert.equal(datasetScene({route:'real',real_scene:'multiple',review_status:'pending',boxes:[],width:100,height:100}),'multiple')
 assert.equal(datasetScene({route:'real',real_scene:'multiple',review_status:'approved',boxes:[[0,0,10,10]],width:100,height:100}),null)
 assert.equal(datasetScene({route:'real',real_scene:'outdoor',review_status:'approved',boxes:[],width:100,height:100}),null)
})

test('missing flame boxes are no-fire candidates only when simulation expects no fire',()=>{
 const sample={route:'physics',scene_type:'indoor',boxes:[]}
 assert.equal(datasetScene({...sample,expected_fire:false}),'negative')
 assert.equal(datasetScene({...sample,expected_fire:true}),'indoor')
 assert.equal(datasetScene({...sample,expected_fire:false,boxes:[[1,1,3,3]]}),null)
})

test('sceneDatasetLabels derives dataset scene labels for 3D scenes',()=>{
 assert.deepEqual(sceneDatasetLabels({config:{scene_type:'indoor'}}),['室内近中景与遮挡'])
 assert.deepEqual(sceneDatasetLabels({config:{scene_type:'outdoor',editor_scene:{viewpoints:['斜俯视']}}}),['无人机远景小火'])
 assert.deepEqual(sceneDatasetLabels({config:{scene_type:'outdoor',editor_scene:{viewpoints:['斜俯视','侧视']}}}),['无人机远景小火','室外常规明火'])
 assert.deepEqual(sceneDatasetLabels({config:{scene_type:'outdoor',editor_scene:{viewpoints:['斜俯视'],placements:[{ignition:true}]}}}),['室外多火点'])
})
