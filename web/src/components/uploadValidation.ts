export interface UploadValidationResult {
  valid: boolean
  error: string
  sizeLabel: string
  totalChunks: number
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let idx = 0
  let value = bytes
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024
    idx += 1
  }
  return `${value >= 100 || idx === 0 ? value.toFixed(0) : value.toFixed(value >= 10 ? 1 : 2)} ${units[idx]}`
}

export function formatLimitMb(limitMb: number): string {
  if (limitMb >= 1024 && limitMb % 1024 === 0) return `${limitMb / 1024} GB`
  return `${limitMb} MB`
}

export function computeChunkCount(totalSize: number, chunkSizeBytes: number): number {
  if (totalSize <= 0 || chunkSizeBytes <= 0) return 0
  return Math.ceil(totalSize / chunkSizeBytes)
}

export function validateUploadFile(
  file: { name: string; size: number } | null | undefined,
  maxMb: number,
  chunkMb = 8
): UploadValidationResult {
  if (!file) {
    return { valid: true, error: '', sizeLabel: '', totalChunks: 0 }
  }
  const sizeLabel = formatBytes(file.size)
  const totalChunks = computeChunkCount(file.size, chunkMb * 1024 * 1024)
  if (!file.name.toLowerCase().endsWith('.zip')) {
    return { valid: false, error: '仅支持 .zip 格式压缩包', sizeLabel, totalChunks }
  }
  if (file.size <= 0) {
    return { valid: false, error: '所选压缩包为空文件，请检查后重试', sizeLabel, totalChunks: 0 }
  }
  const maxBytes = maxMb * 1024 * 1024
  if (file.size > maxBytes) {
    return {
      valid: false,
      error: `所选文件 ${sizeLabel} 超过当前上限 ${formatLimitMb(maxMb)}，请分批压缩或改用数据集链接导入`,
      sizeLabel,
      totalChunks,
    }
  }
  return { valid: true, error: '', sizeLabel, totalChunks }
}
