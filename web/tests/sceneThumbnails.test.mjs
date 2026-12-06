import test from 'node:test'
import assert from 'node:assert/strict'
import {
  formatDimension,
  getAllSceneThumbnails,
  getSceneThumbnail,
  saveSceneThumbnail,
} from '../src/components/sceneThumbnails.ts'

function createMemoryStorage(maxKeys = Infinity) {
  const map = new Map()
  return {
    get length() {
      return map.size
    },
    clear() {
      map.clear()
    },
    getItem(key) {
      return map.has(key) ? map.get(key) : null
    },
    key(index) {
      return Array.from(map.keys())[index] ?? null
    },
    removeItem(key) {
      map.delete(key)
    },
    setItem(key, value) {
      if (!map.has(key) && map.size >= maxKeys) {
        throw new Error('QuotaExceededError')
      }
      map.set(key, String(value))
    },
  }
}

test('saves and loads cached 3D scene thumbnails per project', () => {
  const store = createMemoryStorage()
  const ok = saveSceneThumbnail('ai07', 'room', 'data:image/webp;base64,AAAA', 8, store)
  assert.equal(ok, true)

  const hit = getSceneThumbnail('ai07', 'room', store)
  assert.equal(hit?.dataUrl, 'data:image/webp;base64,AAAA')
  assert.equal(hit?.revision, 8)
  assert.equal(getSceneThumbnail('other', 'room', store), null)

  const all = getAllSceneThumbnails('ai07', ['room', 'missing'], store)
  assert.deepEqual(Object.keys(all), ['room'])
})

test('evicts oldest thumbnails when exceeding maxEntries', () => {
  const store = createMemoryStorage()
  saveSceneThumbnail('ai07', 's1', 'data:image/jpeg;base64,1111', 1, store, 2)
  saveSceneThumbnail('ai07', 's2', 'data:image/jpeg;base64,2222', 2, store, 2)
  saveSceneThumbnail('ai07', 's3', 'data:image/jpeg;base64,3333', 3, store, 2)

  assert.equal(getSceneThumbnail('ai07', 's1', store), null)
  assert.equal(getSceneThumbnail('ai07', 's2', store)?.revision, 2)
  assert.equal(getSceneThumbnail('ai07', 's3', store)?.revision, 3)
})

test('rejects non-image data URLs', () => {
  const store = createMemoryStorage()
  assert.equal(saveSceneThumbnail('ai07', 'room', 'javascript:alert(1)', 1, store), false)
  assert.equal(getSceneThumbnail('ai07', 'room', store), null)
})

test('formats floating-point dimensions cleanly without precision noise', () => {
  assert.equal(formatDimension(2.4000000000000004), '2.4')
  assert.equal(formatDimension(10), '10')
  assert.equal(formatDimension(0.125), '0.125')
  assert.equal(formatDimension(6.0), '6')
})
