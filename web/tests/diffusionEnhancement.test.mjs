import test from 'node:test'
import assert from 'node:assert/strict'
import {
 eligibleBaseSynthesisJobs,
 enhancementModeLabel,
 isEligibleBaseSynthesisJob,
 relatedEnhancementJobs,
 resolveInitialBaseJob,
} from '../src/components/diffusionEnhancement.ts'

const baseJob = (id, overrides = {}) => ({
 id,
 kind: 'synthesis',
 status: 'succeeded',
 created: 100,
 payload: {
  name: `基础渲染-${id}`,
  enhance: false,
  plan: { counts: { raw: 6, requested_augmented: 0 } },
 },
 result: { run_id: `run-${id}`, samples: 6 },
 ...overrides,
})

test('eligibleBaseSynthesisJobs filters out previews, trials, enhanced, and failed jobs', () => {
 const jobs = [
  baseJob('ok-1'),
  baseJob('failed', { status: 'failed' }),
  baseJob('video', { kind: 'video' }),
  baseJob('already-enhanced', { payload: { enhance: true, plan: { counts: { raw: 6, requested_augmented: 6 } } } }),
  baseJob('framing', { payload: { enhance: false, plan: { framing_trial: { target: 0.05 }, counts: { raw: 3, requested_augmented: 0 } } } }),
  baseJob('guided', { payload: { enhance: false, plan: { guided_preview: { target: 'aerial' }, counts: { raw: 3, requested_augmented: 0 } } } }),
  baseJob('no-run', { result: {} }),
 ]
 const eligible = eligibleBaseSynthesisJobs(jobs)
 assert.deepEqual(eligible.map(j => j.id), ['ok-1'])
 assert.equal(isEligibleBaseSynthesisJob(null), false)
})

test('resolveInitialBaseJob prefers requestedJobId, then matching runFilter, then first eligible', () => {
 const jobs = [baseJob('first'), baseJob('second')]
 assert.equal(resolveInitialBaseJob(jobs, 'run-second')?.id, 'second')
 assert.equal(resolveInitialBaseJob(jobs, 'run-second', 'first')?.id, 'first')
 assert.equal(resolveInitialBaseJob(jobs, 'all')?.id, 'first')
 assert.equal(resolveInitialBaseJob([], 'run-first'), undefined)
})

test('relatedEnhancementJobs matches base_render.job_id and sorts newest first', () => {
 const jobs = [
  baseJob('base-1'),
  {
   id: 'enh-old',
   kind: 'synthesis',
   status: 'succeeded',
   created: 200,
   payload: { enhance: true, base_render: { job_id: 'base-1' }, plan: { options: { modes: ['background'] } } },
  },
  {
   id: 'enh-new',
   kind: 'synthesis',
   status: 'running',
   created: 300,
   payload: { enhance: true, base_render: { job_id: 'base-1' }, plan: { options: { modes: ['flame'] } } },
  },
  {
   id: 'enh-other',
   kind: 'synthesis',
   status: 'succeeded',
   created: 400,
   payload: { enhance: true, base_render: { job_id: 'base-2' }, plan: { options: { modes: ['background'] } } },
  },
 ]
 const related = relatedEnhancementJobs(jobs, 'base-1')
 assert.deepEqual(related.map(j => j.id), ['enh-new', 'enh-old'])
 assert.equal(enhancementModeLabel(related[0]), '火焰重绘')
 assert.equal(enhancementModeLabel(related[1]), '背景增强')
})
