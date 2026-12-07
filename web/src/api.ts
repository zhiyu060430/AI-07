export async function api(path:string,method='GET',data?:unknown) {
  const response=await fetch('/api'+path,{method,headers:data instanceof FormData?{}:{'Content-Type':'application/json'},credentials:'same-origin',body:data===undefined?undefined:data instanceof FormData?data:JSON.stringify(data)})
  if(!response.ok){
    if(response.status===413)throw new Error('上传文件过大（HTTP 413），请减小压缩包体积、分批导入或改用数据集链接')
    const e=await response.json().catch(()=>({detail:'服务暂时不可用'}))
    throw new Error(typeof e.detail==='string'?e.detail:JSON.stringify(e.detail))
  }
  return response.json()
}

export interface UploadProgressState {
  phase: 'init' | 'uploading' | 'processing'
  loadedBytes: number
  totalBytes: number
  percent: number
  speedBps: number
  currentChunk: number
  totalChunks: number
  retryAttempt: number
  retryingChunk?: number
}

export interface ChunkedUploadOptions {
  project: string
  file: File
  sourceUrl: string
  licenseNote: string
  realScene: string
  chunkMb?: number
  signal?: AbortSignal
  onProgress?: (state: UploadProgressState) => void
}

function sendChunkXhr(
  url: string,
  chunk: Blob,
  signal: AbortSignal | undefined,
  onChunkProgress: (loaded: number) => void
): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('上传已取消', 'AbortError'))
      return
    }
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', url, true)
    xhr.withCredentials = true
    xhr.timeout = 180000
    const onAbort = () => xhr.abort()
    signal?.addEventListener('abort', onAbort, { once: true })

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) onChunkProgress(ev.loaded)
    }
    xhr.onload = () => {
      signal?.removeEventListener('abort', onAbort)
      if (xhr.status >= 200 && xhr.status < 300) {
        onChunkProgress(chunk.size)
        resolve()
        return
      }
      let message = `分片上传失败（HTTP ${xhr.status}）`
      if (xhr.status === 413) message = '单个分片超出网关限制（HTTP 413）'
      else {
        try {
          const parsed = JSON.parse(xhr.responseText)
          if (typeof parsed?.detail === 'string') message = parsed.detail
        } catch {
          // keep fallback status message
        }
      }
      const err = new Error(message) as Error & { status?: number; retryable?: boolean }
      err.status = xhr.status
      err.retryable = xhr.status >= 500 || xhr.status === 408 || xhr.status === 429
      reject(err)
    }
    xhr.onerror = () => {
      signal?.removeEventListener('abort', onAbort)
      const err = new Error('网络连接中断') as Error & { retryable?: boolean }
      err.retryable = true
      reject(err)
    }
    xhr.ontimeout = () => {
      signal?.removeEventListener('abort', onAbort)
      const err = new Error('分片上传超时') as Error & { retryable?: boolean }
      err.retryable = true
      reject(err)
    }
    xhr.onabort = () => {
      signal?.removeEventListener('abort', onAbort)
      reject(new DOMException('上传已取消', 'AbortError'))
    }
    xhr.send(chunk)
  })
}

async function waitWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) throw new DOMException('上传已取消', 'AbortError')
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      reject(new DOMException('上传已取消', 'AbortError'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

export async function uploadChunkedZip(options: ChunkedUploadOptions) {
  const { project, file, sourceUrl, licenseNote, realScene, chunkMb = 8, signal, onProgress } = options
  const chunkSize = chunkMb * 1024 * 1024
  const totalChunks = Math.max(1, Math.ceil(file.size / chunkSize))
  onProgress?.({
    phase: 'init',
    loadedBytes: 0,
    totalBytes: file.size,
    percent: 0,
    speedBps: 0,
    currentChunk: 0,
    totalChunks,
    retryAttempt: 0,
  })

  const initResp = await api(`/projects/${project}/import-coco/init`, 'POST', {
    filename: file.name,
    total_size: file.size,
    chunk_size: chunkSize,
    total_chunks: totalChunks,
    source_url: sourceUrl,
    license_note: licenseNote,
    real_scene: realScene,
  })

  const uploadId: string = initResp.upload_id
  const serverChunkSize: number = initResp.chunk_size || chunkSize
  const uploadedSet = new Set<number>(initResp.uploaded_chunks || [])

  let completedBytes = 0
  for (const idx of uploadedSet) {
    const start = idx * serverChunkSize
    const end = Math.min(file.size, start + serverChunkSize)
    completedBytes += Math.max(0, end - start)
  }

  const startedAt = performance.now()
  const baseUploadedBytes = completedBytes

  const emitProgress = (inFlightBytes: number, currentChunk: number, retryAttempt = 0, retryingChunk?: number) => {
    const loadedBytes = Math.min(file.size, completedBytes + inFlightBytes)
    const elapsedSec = Math.max((performance.now() - startedAt) / 1000, 0.2)
    const sessionBytes = Math.max(0, loadedBytes - baseUploadedBytes)
    const speedBps = sessionBytes / elapsedSec
    const percent = file.size > 0 ? Math.min(100, Math.round((loadedBytes / file.size) * 100)) : 100
    onProgress?.({
      phase: 'uploading',
      loadedBytes,
      totalBytes: file.size,
      percent,
      speedBps,
      currentChunk,
      totalChunks,
      retryAttempt,
      retryingChunk,
    })
  }

  emitProgress(0, uploadedSet.size)

  try {
    for (let idx = 0; idx < totalChunks; idx += 1) {
      if (uploadedSet.has(idx)) continue
      const start = idx * serverChunkSize
      const end = Math.min(file.size, start + serverChunkSize)
      const blob = file.slice(start, end)
      const maxRetries = 3
      let attempt = 0
      while (true) {
        try {
          await sendChunkXhr(
            `/api/projects/${project}/import-coco/chunks/${uploadId}/${idx}`,
            blob,
            signal,
            (loaded) => emitProgress(loaded, idx + 1, attempt, attempt > 0 ? idx + 1 : undefined)
          )
          completedBytes += blob.size
          emitProgress(0, idx + 1)
          break
        } catch (err) {
          if ((err as DOMException)?.name === 'AbortError') throw err
          const retryable = Boolean((err as { retryable?: boolean })?.retryable)
          if (!retryable || attempt >= maxRetries) throw err
          attempt += 1
          emitProgress(0, idx + 1, attempt, idx + 1)
          await waitWithAbort(1000 * Math.pow(2, attempt - 1), signal)
        }
      }
    }
  } catch (err) {
    if ((err as DOMException)?.name === 'AbortError') {
      await fetch(`/api/projects/${project}/import-coco/chunks/${uploadId}`, {
        method: 'DELETE',
        credentials: 'same-origin',
      }).catch(() => undefined)
    }
    throw err
  }

  onProgress?.({
    phase: 'processing',
    loadedBytes: file.size,
    totalBytes: file.size,
    percent: 100,
    speedBps: 0,
    currentChunk: totalChunks,
    totalChunks,
    retryAttempt: 0,
  })

  return api(`/projects/${project}/import-coco/complete/${uploadId}`, 'POST')
}

export const time=(t:number)=>new Date(t*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})
export const statusNames:Record<string,string>={pending:'待审核',approved:'已通过',rejected:'已剔除',queued:'排队中',running:'执行中',succeeded:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已取消',published:'已发布',staging:'发布中',physics:'物理生成',preview:'程序预览',real:'真实导入'}
