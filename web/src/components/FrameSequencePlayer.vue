<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'

interface TimelineFrame {
  time_s: number
  image_url?: string
  mask_url?: string
}

interface VideoItem {
  viewpoint?: string
  camera?: string
  weather?: string
  url: string
  mp4_ready?: boolean
  source_frames?: number
  start_s?: number
  end_s?: number
  timeline?: TimelineFrame[]
}

const props = defineProps<{
  video: VideoItem
  jobId: string
  viewIndex: number
  live?: boolean
  totalFrames?: number
}>()

const MODES = [
  { id: 'smooth8', label: '流畅 8fps', fps: 8 },
  { id: 'smooth12', label: '流畅 12fps', fps: 12 },
  { id: 'realtime', label: '1:1 实时', fps: null as number | null },
]

const index = ref(0)
const playing = ref(false)
const mode = ref('smooth8')
const showMask = ref(false)
const maskBroken = ref(false)
const loadedCount = ref(0)
const exporting = ref(false)
const exportError = ref('')
let timer: number | null = null
const preloaded = new Set<string>()

const timeline = computed(() => props.video.timeline || [])
const expectedTotal = computed(() => props.totalFrames || props.video.source_frames || timeline.value.length)
const safeIndex = computed(() =>
  timeline.value.length ? Math.min(Math.max(0, index.value), timeline.value.length - 1) : 0,
)
const current = computed(() => timeline.value[safeIndex.value])

function clearTimer() {
  if (timer !== null) {
    window.clearTimeout(timer)
    timer = null
  }
}

function preloadNewFrames(list: TimelineFrame[]) {
  for (const item of list) {
    const url = item.image_url
    if (!url || preloaded.has(url)) continue
    preloaded.add(url)
    const img = new Image()
    const tick = () => {
      loadedCount.value += 1
    }
    img.onload = tick
    img.onerror = tick
    img.src = url
  }
}

watch(
  () => [props.jobId, props.viewIndex],
  () => {
    clearTimer()
    playing.value = false
    index.value = props.live && timeline.value.length ? timeline.value.length - 1 : 0
    maskBroken.value = false
    exportError.value = ''
    loadedCount.value = 0
    preloaded.clear()
    preloadNewFrames(timeline.value)
  },
  { immediate: true },
)

watch(
  () => timeline.value.length,
  (nextLen, prevLen = 0) => {
    if (nextLen <= 0) return
    if (props.live && nextLen > prevLen && !playing.value && (prevLen === 0 || index.value >= prevLen - 1)) {
      index.value = nextLen - 1
    }
    preloadNewFrames(timeline.value)
  },
)

watch(
  () => current.value?.mask_url,
  () => {
    maskBroken.value = false
  },
)

watch([playing, mode, safeIndex], () => {
  clearTimer()
  if (!playing.value || timeline.value.length < 2) return
  const preset = MODES.find((m) => m.id === mode.value) || MODES[0]
  let delayMs = 125
  if (preset.fps) {
    delayMs = Math.round(1000 / preset.fps)
  } else {
    const curT = Number(timeline.value[safeIndex.value]?.time_s ?? 0)
    const nextIdx = (safeIndex.value + 1) % timeline.value.length
    const nextT = Number(timeline.value[nextIdx]?.time_s ?? curT)
    const dt = nextIdx > safeIndex.value ? Math.max(0.08, nextT - curT) : 0.6
    delayMs = Math.round(dt * 1000)
  }
  timer = window.setTimeout(() => {
    index.value = (safeIndex.value + 1) % timeline.value.length
  }, delayMs)
})

onUnmounted(clearTimer)

function step(delta: number) {
  if (!timeline.value.length) return
  playing.value = false
  index.value = (safeIndex.value + delta + timeline.value.length) % timeline.value.length
}

function onKeyDown(event: KeyboardEvent) {
  if (event.key === 'ArrowLeft') {
    event.preventDefault()
    step(-1)
  } else if (event.key === 'ArrowRight') {
    event.preventDefault()
    step(1)
  } else if (event.key === ' ') {
    event.preventDefault()
    playing.value = !playing.value
  }
}

async function downloadMp4() {
  if (!props.video.url || exporting.value) return
  exporting.value = true
  exportError.value = ''
  try {
    const res = await fetch(props.video.url, { credentials: 'same-origin' })
    if (!res.ok) {
      const text = await res.text()
      let detail = '按需导出 MP4 失败'
      try {
        detail = JSON.parse(text).detail || detail
      } catch {
        // ignore parse failure
      }
      throw new Error(detail)
    }
    const blob = await res.blob()
    const href = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = href
    a.download = `${props.jobId}-${props.viewIndex}.mp4`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(href)
  } catch (e) {
    exportError.value = (e as Error).message || '导出失败'
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <div v-if="timeline.length" class="seq-player" tabindex="0" aria-label="仿真帧序列播放器" @keydown="onKeyDown">
    <div class="seq-stage">
      <img v-if="current?.image_url" class="seq-rgb" :src="current.image_url" :alt="`第 ${safeIndex + 1} 帧`" />
      <img
        v-if="showMask && current?.mask_url && !maskBroken"
        class="seq-mask"
        :src="current.mask_url"
        alt="火焰掩码叠加"
        @error="maskBroken = true"
      />
      <span class="seq-hud">
        <span v-if="live" class="seq-live-dot" aria-hidden="true"></span>
        <template v-if="live">渲染中 · 已出 {{ timeline.length }}<template v-if="expectedTotal > timeline.length">/{{ expectedTotal }}</template> 帧 · 当前第 {{ safeIndex + 1 }} 帧 · {{ Number(current?.time_s || 0).toFixed(2) }} s</template>
        <template v-else>第 {{ safeIndex + 1 }}/{{ timeline.length }} 帧 · {{ Number(current?.time_s || 0).toFixed(2) }} s</template>
      </span>
      <span v-if="loadedCount < timeline.length" class="seq-preload">预加载 {{ loadedCount }}/{{ timeline.length }}</span>
    </div>
    <div class="seq-controls">
      <button type="button" class="secondary small" title="上一帧 (←)" :disabled="timeline.length < 2" @click="step(-1)">◀</button>
      <button type="button" class="primary small" :disabled="timeline.length < 2" @click="playing = !playing">{{ playing ? '暂停' : '播放' }}</button>
      <button type="button" class="secondary small" title="下一帧 (→)" :disabled="timeline.length < 2" @click="step(1)">▶</button>
      <select v-model="mode" aria-label="播放节奏">
        <option v-for="m in MODES" :key="m.id" :value="m.id">{{ m.label }}</option>
      </select>
      <label class="seq-mask-toggle">
        <input v-model="showMask" type="checkbox" />
        <span>叠加掩码</span>
      </label>
      <button type="button" class="secondary small seq-export" :disabled="exporting || live" @click="downloadMp4">
        {{ live ? '渲染完成后可导出 MP4' : exporting ? '正在生成 MP4…' : video.mp4_ready ? '下载 MP4' : '按需导出 MP4' }}
      </button>
    </div>
    <input
      class="seq-scrubber"
      type="range"
      aria-label="帧进度"
      min="0"
      :max="timeline.length - 1"
      :value="safeIndex"
      @input="playing = false; index = Number(($event.target as HTMLInputElement).value)"
    />
    <p v-if="exportError" class="message error" role="alert">{{ exportError }}</p>
  </div>
</template>

<style scoped>
.seq-player { outline: none; display: flex; flex-direction: column; gap: 10px; }
.seq-stage { position: relative; width: 100%; max-height: 440px; aspect-ratio: 16 / 10; background: #1a1511; border-radius: 10px; overflow: hidden; }
.seq-rgb, .seq-mask { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
.seq-mask { opacity: .42; mix-blend-mode: screen; pointer-events: none; }
.seq-hud, .seq-preload { position: absolute; bottom: 10px; padding: 3px 9px; border-radius: 6px; background: rgba(25, 18, 12, .78); color: #f8f1e7; font-size: 12px; font-variant-numeric: tabular-nums; }
.seq-hud { left: 10px; display: inline-flex; align-items: center; gap: 6px; }
.seq-live-dot { width: 7px; height: 7px; border-radius: 50%; background: #f08a3c; box-shadow: 0 0 8px rgba(240, 138, 60, .85); flex-shrink: 0; }
.seq-preload { right: 10px; color: #d6c8b6; }
.seq-controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.seq-controls select { width: auto; min-width: 112px; padding: 5px 10px; }
.seq-mask-toggle { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--ink); cursor: pointer; }
.seq-mask-toggle input { width: auto; }
.seq-export { margin-left: auto; }
.seq-scrubber { width: 100%; accent-color: var(--orange); margin: 0; }
</style>
