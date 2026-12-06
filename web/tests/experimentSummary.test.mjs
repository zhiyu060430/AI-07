import test from 'node:test'
import assert from 'node:assert/strict'
import {detectorVerdict,distributionDelta,evaluationReportForJob,evaluationResultPages,fidBatchSelections} from '../src/components/experimentSummary.ts'

test('verdict is computed from the record it is rendered for',()=>{
 const older={id:'old',created:1,result:{delta_pp:{mAP50:-1.5}}}
 const newer={id:'new',created:2,result:{delta_pp:{mAP50:2.25}}}
 assert.equal(detectorVerdict(older).sentence,'加入合成数据后，mAP50 下降 1.50 个百分点')
 assert.equal(detectorVerdict(newer).up,true)
 assert.equal(detectorVerdict(newer).sentence,'加入合成数据后，mAP50 提升 2.25 个百分点')
})

test('missing delta does not render a verdict',()=>{
 assert.equal(detectorVerdict({result:{}}).visible,false)
 assert.equal(detectorVerdict(null).visible,false)
})

test('FID A/B needs matching frozen reference, region, feature set, and sample size',()=>{
 const snapshot={real_reference:{sha256:'reference'},view:'flame',selection:'raw',intent:'calibration',
  synthetic_snapshot_sha256:'original',source_groups:{synthetic:2}}
 const a={id:'a',result:{metric:'FID-64',value:40,real_count:20,synthetic_count:20,evaluation_snapshot:snapshot}}
 const b={id:'b',result:{...a.result,value:30,evaluation_snapshot:{...snapshot,synthetic_snapshot_sha256:'new'}}}
 assert.equal(distributionDelta(a,b),-10)
 assert.equal(distributionDelta(a,{...b,result:{...b.result,metric:'FID-2048'}}),null)
 assert.equal(distributionDelta(a,{...b,result:{...b.result,synthetic_count:21}}),null)
 assert.equal(distributionDelta(a,{...b,result:{...b.result,evaluation_snapshot:{...b.result.evaluation_snapshot,view:'whole'}}}),null)
 assert.equal(distributionDelta(a,a),null)
})

test('FID offers only valid modes with at least two distinct reviewed fire images',()=>{
 const sample=(sha256,source='fds_openvdb_volume')=>({
  sha256,source,review_status:'approved',boxes:[[1,1,4,4]],review:{image_sha256:sha256}
 })
 const rows=[sample('a'),sample('b'),sample('c','diffusion'),
  {...sample('d'),review_status:'pending'},{...sample('e'),boxes:[]}]
 assert.deepEqual(fidBatchSelections(rows,new Set()),[{id:'raw',count:2},{id:'all',count:3}])
 assert.deepEqual(fidBatchSelections(rows,new Set(['b'])),[])
 assert.deepEqual(fidBatchSelections([sample('a'),sample('c','diffusion')],new Set()),[{id:'all',count:2}])
 assert.deepEqual(fidBatchSelections([sample('a'),sample('a')],new Set()),[])
 assert.deepEqual(fidBatchSelections([sample('a'),{...sample('b'),review:{image_sha256:'old'}}],new Set()),[])
})

test('each result page contains one task, including both FID views with matching inputs',()=>{
 const snapshot={real_run:'real',synthetic_run:'synthetic',real_snapshot_sha256:'real-hash',
  synthetic_snapshot_sha256:'synthetic-hash',selection:'raw',synthetic_mode:'tuned',positive_only:true}
 const fid=(id,view,extra={},metric='FID-64')=>({id,kind:'fid',result:{metric,evaluation_snapshot:{...snapshot,...extra,view}}})
 const flame=fid('new-flame','flame')
 const whole=fid('new-whole','whole')
 const older=fid('old-whole','whole',{synthetic_snapshot_sha256:'old-hash'})
 const differentDimension=fid('other-dimension','flame',{},'FID-2048')
 const legacy=fid('legacy','flame',{real_snapshot_sha256:undefined})
 const detection={id:'detector',kind:'detector-pair',result:{}}
 const physical={id:'physical',kind:'physical',result:{}}
 const records=[flame,older,differentDimension,whole,legacy,detection,physical]
 const pages=evaluationResultPages(records)
 assert.deepEqual(pages.map(page=>page.records),[[whole,flame],[older],[differentDimension],[legacy],[detection],[physical]])
 assert.equal(pages[0].id,evaluationResultPages([flame])[0].id)
})

test('task links resolve the exact evaluation and do not guess ambiguous historical FID records',()=>{
 const job={id:'job',kind:'fid',status:'succeeded',result:{metric:'FID-64',value:12,evaluation_snapshot:{view:'whole',selection:'raw'}}}
 const exact={id:'experiment',kind:'fid',result:{evaluation_snapshot:{selection:'raw',view:'whole'},value:12,metric:'FID-64'}}
 const other={...exact,id:'other',result:{...exact.result,evaluation_snapshot:{...exact.result.evaluation_snapshot,view:'flame'}}}
 const detector={id:'job',kind:'detector-pair',result:{}}
 assert.equal(evaluationReportForJob(job,[other,exact,detector]),exact)
 assert.equal(evaluationReportForJob({...job,kind:'detector-pair'},[exact,detector]),detector)
 assert.equal(evaluationReportForJob(job,[other]),undefined)
 assert.equal(evaluationReportForJob(job,[exact,{...exact,id:'duplicate'}]),undefined)
 assert.equal(evaluationReportForJob({...job,status:'failed'},[exact]),undefined)
})
