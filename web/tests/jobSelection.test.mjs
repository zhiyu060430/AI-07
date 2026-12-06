import test from 'node:test'
import assert from 'node:assert/strict'
import {hasVideo,selectJob} from '../src/components/jobSelection.ts'

const job=(id,status,kind='video')=>({id,status,kind})
test('explicit selection is preserved, including failed or cancelled jobs',()=>{
 const jobs=[job('cancelled','cancelled'),job('video','succeeded')]
 assert.equal(selectJob(jobs,'cancelled').id,'cancelled')
})
test('without a selection the newest task stays ahead of older videos and live tasks',()=>{
 const jobs=[job('data','succeeded','synthesis'),job('video','succeeded'),job('live','running')]
 assert.equal(selectJob(jobs).id,'data')
 assert.equal(selectJob(jobs,'live').id,'live')
})
test('selection uses the filtered list and does not invent video for other outputs',()=>{
 assert.equal(selectJob([], 'absent'),undefined)
 assert.equal(selectJob([job('data','succeeded','synthesis')],'absent').id,'data')
 assert.equal(hasVideo(job('data','succeeded','synthesis')),false)
 assert.equal(hasVideo(job('video','cancelled')),false)
 assert.equal(hasVideo(job('mantaflow','succeeded','editor')),true)
})
