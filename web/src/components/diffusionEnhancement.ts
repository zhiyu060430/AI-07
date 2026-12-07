export interface SynthesisJob {
 id: string
 kind: string
 status: string
 created?: number
 payload?: {
  name?: string
  enhance?: boolean
  base_render?: { job_id?: string }
  plan?: {
   framing_trial?: unknown
   guided_preview?: unknown
   counts?: { raw?: number; requested_augmented?: number }
   options?: { modes?: string[]; variants?: number; controlnet?: boolean }
  }
 }
 result?: {
  run_id?: string
  samples?: number
  error?: string
  synthesis_counts?: { raw?: number; augmented?: number; rejected?: number }
 }
}

export function isEligibleBaseSynthesisJob(job: SynthesisJob | null | undefined): job is SynthesisJob {
 if (!job || job.kind !== 'synthesis' || job.status !== 'succeeded') return false
 const payload = job.payload ?? {}
 if (payload.enhance) return false
 const plan = payload.plan ?? {}
 if (plan.framing_trial || plan.guided_preview) return false
 if ((plan.counts?.requested_augmented ?? 0) > 0) return false
 return Boolean(job.result?.run_id)
}

export function eligibleBaseSynthesisJobs(jobs: SynthesisJob[]): SynthesisJob[] {
 return jobs.filter(isEligibleBaseSynthesisJob)
}

export function relatedEnhancementJobs(jobs: SynthesisJob[], baseJobId: string): SynthesisJob[] {
 if (!baseJobId) return []
 return jobs
  .filter(job => job.kind === 'synthesis' && Boolean(job.payload?.enhance) && job.payload?.base_render?.job_id === baseJobId)
  .sort((a, b) => (b.created ?? 0) - (a.created ?? 0))
}

export function resolveInitialBaseJob(
 eligible: SynthesisJob[],
 runFilter: string,
 requestedJobId = '',
): SynthesisJob | undefined {
 if (requestedJobId) {
  const exact = eligible.find(job => job.id === requestedJobId)
  if (exact) return exact
 }
 if (runFilter && runFilter !== 'all') {
  const byRun = eligible.find(job => job.result?.run_id === runFilter)
  if (byRun) return byRun
 }
 return eligible[0]
}

export function enhancementModeLabel(job: SynthesisJob): string {
 const modes = job.payload?.plan?.options?.modes ?? []
 if (modes.includes('flame')) return '火焰重绘'
 if (modes.includes('background')) return '背景增强'
 return job.payload?.name || '扩散增强'
}
