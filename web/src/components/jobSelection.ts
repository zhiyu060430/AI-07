export function hasVideo(job:any):boolean {
 return job?.status==='succeeded'&&['video','editor'].includes(job.kind)
}

export function selectJob(jobs:any[],selectedId?:string):any {
 return jobs.find(j=>j.id===selectedId)||jobs[0]
}
