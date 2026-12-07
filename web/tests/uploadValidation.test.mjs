import test from 'node:test'
import assert from 'node:assert/strict'
import { computeChunkCount, formatBytes, formatLimitMb, validateUploadFile } from '../src/components/uploadValidation.ts'

test('formatBytes formats bytes, MB, and GB cleanly', () => {
  assert.equal(formatBytes(0), '0 B')
  assert.equal(formatBytes(1024 * 1024 * 84.3), '84.3 MB')
  assert.equal(formatBytes(1024 * 1024 * 1024 * 1.5), '1.50 GB')
  assert.equal(formatLimitMb(2048), '2 GB')
  assert.equal(formatLimitMb(95), '95 MB')
})

test('validateUploadFile catches non-zip, empty, and oversized files before upload', () => {
  assert.equal(validateUploadFile(null, 2048).valid, true)

  const badExt = validateUploadFile({ name: 'dataset.tar.gz', size: 1024 }, 2048)
  assert.equal(badExt.valid, false)
  assert.match(badExt.error, /\.zip/)

  const empty = validateUploadFile({ name: 'empty.zip', size: 0 }, 2048)
  assert.equal(empty.valid, false)

  const tooBig = validateUploadFile({ name: 'huge.zip', size: 2100 * 1024 * 1024 }, 2048, 8)
  assert.equal(tooBig.valid, false)
  assert.match(tooBig.error, /2 GB/)

  const ok = validateUploadFile({ name: 'fire_1_2gb.zip', size: 1200 * 1024 * 1024 }, 2048, 8)
  assert.equal(ok.valid, true)
  assert.equal(ok.error, '')
  assert.equal(ok.totalChunks, computeChunkCount(1200 * 1024 * 1024, 8 * 1024 * 1024))
})
