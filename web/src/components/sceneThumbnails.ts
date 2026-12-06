export type SceneThumbnail = {
  dataUrl: string
  revision: number
  updatedAt: number
}

const KEY_PREFIX = 'ai07:scene-thumb:v1:'
const INDEX_KEY = 'ai07:scene-thumb-index:v1'
const MAX_ENTRIES = 40

type IndexItem = {
  key: string
  updatedAt: number
}

function getStorage(storage?: Storage | null): Storage | null {
  if (storage !== undefined) return storage
  try {
    return typeof window !== 'undefined' && window.localStorage ? window.localStorage : null
  } catch {
    return null
  }
}

export function thumbnailKey(project: string, sceneId: string): string {
  return `${KEY_PREFIX}${encodeURIComponent(project)}:${encodeURIComponent(sceneId)}`
}

function readIndex(store: Storage): IndexItem[] {
  try {
    const raw = store.getItem(INDEX_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.filter(
      (item): item is IndexItem =>
        Boolean(item) && typeof item.key === 'string' && typeof item.updatedAt === 'number',
    )
  } catch {
    return []
  }
}

function writeIndex(store: Storage, items: IndexItem[]): void {
  try {
    store.setItem(INDEX_KEY, JSON.stringify(items))
  } catch {
    // ignore quota errors on index
  }
}

export function getSceneThumbnail(
  project: string,
  sceneId: string,
  storage?: Storage | null,
): SceneThumbnail | null {
  const store = getStorage(storage)
  if (!store || !project || !sceneId) return null
  try {
    const raw = store.getItem(thumbnailKey(project, sceneId))
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed.dataUrl !== 'string' || !parsed.dataUrl.startsWith('data:image/')) {
      return null
    }
    return {
      dataUrl: parsed.dataUrl,
      revision: typeof parsed.revision === 'number' ? parsed.revision : 0,
      updatedAt: typeof parsed.updatedAt === 'number' ? parsed.updatedAt : 0,
    }
  } catch {
    return null
  }
}

export function getAllSceneThumbnails(
  project: string,
  sceneIds: string[],
  storage?: Storage | null,
): Record<string, SceneThumbnail> {
  const result: Record<string, SceneThumbnail> = {}
  for (const id of sceneIds) {
    const hit = getSceneThumbnail(project, id, storage)
    if (hit) result[id] = hit
  }
  return result
}

export function saveSceneThumbnail(
  project: string,
  sceneId: string,
  dataUrl: string,
  revision = 0,
  storage?: Storage | null,
  maxEntries = MAX_ENTRIES,
): boolean {
  const store = getStorage(storage)
  if (!store || !project || !sceneId || !dataUrl.startsWith('data:image/')) return false

  const key = thumbnailKey(project, sceneId)
  const updatedAt = Date.now()
  const payload = JSON.stringify({ dataUrl, revision, updatedAt })

  let index = readIndex(store).filter((item) => item.key !== key)
  index.unshift({ key, updatedAt })

  while (index.length > maxEntries) {
    const evicted = index.pop()
    if (evicted) {
      try {
        store.removeItem(evicted.key)
      } catch {
        // ignore
      }
    }
  }

  for (let attempt = 0; attempt <= index.length; attempt++) {
    try {
      store.setItem(key, payload)
      writeIndex(store, index)
      return true
    } catch {
      if (index.length <= 1) return false
      const evicted = index.pop()
      if (evicted && evicted.key !== key) {
        try {
          store.removeItem(evicted.key)
        } catch {
          // ignore
        }
      }
    }
  }
  return false
}

export function removeSceneThumbnail(
  project: string,
  sceneId: string,
  storage?: Storage | null,
): void {
  const store = getStorage(storage)
  if (!store || !project || !sceneId) return
  const key = thumbnailKey(project, sceneId)
  try {
    store.removeItem(key)
  } catch {
    // ignore
  }
  const nextIndex = readIndex(store).filter((item) => item.key !== key)
  writeIndex(store, nextIndex)
}

export function subscribeSceneThumbnails(onChange: () => void): () => void {
  if (typeof window === 'undefined') return () => {}
  const onStorage = (event: StorageEvent) => {
    if (!event.key || event.key.startsWith(KEY_PREFIX) || event.key === INDEX_KEY) {
      onChange()
    }
  }
  const onVisibility = () => {
    if (document.visibilityState === 'visible') onChange()
  }
  window.addEventListener('storage', onStorage)
  window.addEventListener('focus', onChange)
  document.addEventListener('visibilitychange', onVisibility)
  return () => {
    window.removeEventListener('storage', onStorage)
    window.removeEventListener('focus', onChange)
    document.removeEventListener('visibilitychange', onVisibility)
  }
}

export function formatDimension(value: number): string {
  if (!Number.isFinite(value)) return String(value)
  const rounded = Number(value.toFixed(3))
  return Object.is(rounded, -0) ? '0' : String(rounded)
}
