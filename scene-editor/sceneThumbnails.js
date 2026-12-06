const KEY_PREFIX = 'ai07:scene-thumb:v1:'
const INDEX_KEY = 'ai07:scene-thumb-index:v1'
const MAX_ENTRIES = 40
const THUMB_WIDTH = 480
const THUMB_HEIGHT = 270

function thumbnailKey(project, sceneId) {
  return `${KEY_PREFIX}${encodeURIComponent(project)}:${encodeURIComponent(sceneId)}`
}

function readIndex(store) {
  try {
    const raw = store.getItem(INDEX_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed)
      ? parsed.filter((item) => item && typeof item.key === 'string' && typeof item.updatedAt === 'number')
      : []
  } catch {
    return []
  }
}

export function hasSceneThumbnail(project, sceneId, minRevision = 0) {
  try {
    const raw = window.localStorage?.getItem(thumbnailKey(project, sceneId))
    if (!raw) return false
    const parsed = JSON.parse(raw)
    return Boolean(
      parsed &&
      typeof parsed.dataUrl === 'string' &&
      parsed.dataUrl.startsWith('data:image/') &&
      (typeof parsed.revision === 'number' ? parsed.revision : 0) >= minRevision,
    )
  } catch {
    return false
  }
}

function saveThumbnail(project, sceneId, dataUrl, revision = 0) {
  try {
    const store = window.localStorage
    if (!store || !project || !sceneId || !dataUrl.startsWith('data:image/')) return false
    const key = thumbnailKey(project, sceneId)
    const updatedAt = Date.now()
    const payload = JSON.stringify({ dataUrl, revision, updatedAt })

    const index = readIndex(store).filter((item) => item.key !== key)
    index.unshift({ key, updatedAt })

    while (index.length > MAX_ENTRIES) {
      const evicted = index.pop()
      if (evicted) store.removeItem(evicted.key)
    }

    for (let attempt = 0; attempt <= index.length; attempt++) {
      try {
        store.setItem(key, payload)
        store.setItem(INDEX_KEY, JSON.stringify(index))
        return true
      } catch {
        if (index.length <= 1) return false
        const evicted = index.pop()
        if (evicted && evicted.key !== key) store.removeItem(evicted.key)
      }
    }
    return false
  } catch {
    return false
  }
}

function findPrimaryViewportCanvas() {
  const canvases = Array.from(document.querySelectorAll('canvas'))
  let best = null
  let bestArea = 0
  for (const canvas of canvases) {
    if (!canvas.width || !canvas.height) continue
    const rect = canvas.getBoundingClientRect()
    const area = rect.width * rect.height
    if (area > bestArea && rect.width >= 160 && rect.height >= 120) {
      bestArea = area
      best = canvas
    }
  }
  return best
}

export function captureAndSaveSceneThumbnail(project, sceneId, revision = 0) {
  if (!project || !sceneId) return false
  try {
    const source = findPrimaryViewportCanvas()
    if (!source) return false

    const out = document.createElement('canvas')
    out.width = THUMB_WIDTH
    out.height = THUMB_HEIGHT
    const ctx = out.getContext('2d')
    if (!ctx) return false

    const srcRatio = source.width / source.height
    const dstRatio = THUMB_WIDTH / THUMB_HEIGHT
    let sx = 0
    let sy = 0
    let sw = source.width
    let sh = source.height

    if (srcRatio > dstRatio) {
      sw = source.height * dstRatio
      sx = (source.width - sw) / 2
    } else if (srcRatio < dstRatio) {
      sh = source.width / dstRatio
      sy = (source.height - sh) / 2
    }

    ctx.fillStyle = '#241b14'
    ctx.fillRect(0, 0, THUMB_WIDTH, THUMB_HEIGHT)
    ctx.drawImage(source, sx, sy, sw, sh, 0, 0, THUMB_WIDTH, THUMB_HEIGHT)

    let dataUrl = ''
    try {
      dataUrl = out.toDataURL('image/webp', 0.78)
    } catch {
      dataUrl = ''
    }
    if (!dataUrl.startsWith('data:image/webp')) {
      dataUrl = out.toDataURL('image/jpeg', 0.8)
    }
    if (!dataUrl || dataUrl.length < 256) return false

    return saveThumbnail(project, sceneId, dataUrl, revision)
  } catch {
    return false
  }
}
