import test from 'node:test'
import assert from 'node:assert/strict'
import {durationLabel,jobStages,stageIds} from '../src/components/jobStages.ts'

const job=(overrides)=>Object.assign({id:'a'.repeat(24),kind:'simulation',status:'succeeded',stage:'succeeded',log:'',result:{},payload:{route:'physics',enhance:false}},overrides)

test('FDS simulation never shows a blender stage',()=>{
 assert.deepEqual(stageIds(job({})),['physics'])
 assert.deepEqual(jobStages(job({})).map(s=>s.id),['physics'])
})

test('physics generation keeps physics, blender and optional enhance',()=>{
 assert.deepEqual(stageIds(job({kind:'generate'})),['physics','blender'])
 assert.deepEqual(stageIds(job({kind:'generate',payload:{route:'physics',enhance:true}})),['physics','blender','enhance'])
 assert.deepEqual(stageIds(job({kind:'video'})),['physics','video'])
})

test('failed stage is reported on the stage named in the log',()=>{
 const stages=jobStages(job({kind:'generate',status:'failed',stage:'blender',log:'\n[physics] 开始执行\n[blender] 开始执行\n'}))
 assert.deepEqual(stages.map(s=>[s.id,s.state]),[['physics','完成'],['blender','失败']])
})

test('duration is shown whenever the worker recorded elapsed_s',()=>{
 assert.equal(durationLabel(job({result:{elapsed_s:5.83}})),'耗时 5.83 秒')
 assert.equal(durationLabel(job({status:'failed',result:{error:'x',elapsed_s:2.4}})),'耗时 2.4 秒')
})

test('interrupted job explains why duration is missing',()=>{
 assert.equal(durationLabel(job({status:'interrupted',result:{}})),'耗时未记录（执行器失联）')
 assert.equal(durationLabel(job({status:'queued',result:{}})),'')
})
