<template>
  <el-dialog
    v-model="visible"
    :title="name || '素材原片'"
    width="720px"
    destroy-on-close
    append-to-body
    @closed="reset"
  >
    <div v-loading="loading" class="mv">
      <video v-if="src" :src="src" class="mv__player" controls autoplay playsinline />
      <div v-else-if="error" class="mv__error">
        <p class="mv__error-title">{{ errorTitle }}</p>
        <p>{{ error }}</p>
        <p v-if="hint" class="mv__hint">{{ hint }}</p>
        <el-button
          v-if="fallbackUrl"
          class="mv__fallback"
          type="primary"
          plain
          size="small"
          tag="a"
          :href="fallbackUrl"
          target="_blank"
          rel="noopener noreferrer"
        >
          打开抖音视频
        </el-button>
      </div>
      <div v-else class="mv__idle">
        {{ loading ? '正在从千川拉取原片并落盘…' : '等待加载' }}
      </div>
    </div>
    <template #footer>
      <div class="mv__foot">
        <span class="mv__meta">
          <template v-if="bytes">已缓存 {{ sizeText }} · 本地路径 data/video_cache/</template>
          <template v-else>首次打开会下载并缓存到后端本地，之后直接读盘</template>
        </span>
        <span>
          <el-button size="small" @click="visible = false">关闭</el-button>
          <el-button size="small" type="primary" :disabled="!src" @click="download">下载 mp4</el-button>
        </span>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { fetchMaterialVideo } from '@/api/modules/ops'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  advertiserId: { type: String, default: '' },
  materialId: { type: String, default: '' },
  name: { type: String, default: '' },
  // 抖音主页视频链接：无素材接口权限时作为兜底入口
  awemeUrl: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const loading = ref(false)
const error = ref('')
const errorTitle = ref('原片加载失败')
const hint = ref('')
const fallbackUrl = ref('')
const src = ref('')
const bytes = ref(0)
let objectUrl = ''

const sizeText = computed(() => `${(bytes.value / 1024 / 1024).toFixed(1)} MB`)

const reset = () => {
  if (objectUrl) {
    URL.revokeObjectURL(objectUrl)
    objectUrl = ''
  }
  src.value = ''
  error.value = ''
  errorTitle.value = '原片加载失败'
  hint.value = ''
  fallbackUrl.value = ''
  bytes.value = 0
}

// 下载接口返回 Blob，错误体也是 Blob：先读文本再解析 JSON，才能拿到后端 detail
const readBlobJson = async (data) => {
  if (!(data instanceof Blob)) return data || null
  try {
    return JSON.parse(await data.text())
  } catch {
    return null
  }
}

const load = async () => {
  if (!props.advertiserId || !props.materialId) {
    error.value = '缺少账户或素材 ID'
    return
  }
  reset()
  loading.value = true
  try {
    const blob = await fetchMaterialVideo({
      advertiserId: props.advertiserId,
      materialId: String(props.materialId),
    })
    objectUrl = URL.createObjectURL(blob)
    src.value = objectUrl
    bytes.value = blob.size || 0
  } catch (err) {
    const payload = await readBlobJson(err?.response?.data)
    const detail = payload?.detail
    fallbackUrl.value = props.awemeUrl || detail?.awemeUrl || ''
    if (detail && typeof detail === 'object') {
      const noPermission = detail.code === 'MATERIAL_VIDEO_NO_PERMISSION'
      errorTitle.value = noPermission ? '该账户还没有素材接口权限' : '暂时取不到原片'
      error.value = detail.message || '原片加载失败'
      hint.value =
        detail.hint ||
        (fallbackUrl.value
          ? '可以先点「打开抖音视频」在原页面查看；需要下载 mp4 请先补齐授权。'
          : '素材可能已停投/删除，或直链签名已过期。')
    } else {
      error.value =
        (typeof detail === 'string' && detail) || err?.message || '原片加载失败'
      hint.value = fallbackUrl.value ? '可以先点「打开抖音视频」查看。' : ''
    }
  } finally {
    loading.value = false
  }
}

const download = () => {
  if (!src.value) return
  const link = document.createElement('a')
  link.href = src.value
  link.download = `${props.materialId || 'material'}.mp4`
  link.click()
}

watch(
  () => [props.modelValue, props.advertiserId, props.materialId],
  ([open]) => {
    if (open) load()
    else reset()
  },
)
</script>

<style scoped>
.mv {
  min-height: 260px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #0f1115;
  border-radius: 6px;
  overflow: hidden;
}

.mv__player {
  width: 100%;
  max-height: 60vh;
  display: block;
  background: #000;
}

.mv__error,
.mv__idle {
  padding: 24px;
  text-align: center;
  color: #c9cdd4;
  font-size: 12.5px;
  line-height: 1.7;
}

.mv__hint {
  color: #8a8f99;
  font-size: 11.5px;
}

.mv__error-title {
  margin-bottom: 6px;
  color: #f0b95a;
  font-size: 13.5px;
  font-weight: 600;
}

.mv__fallback {
  margin-top: 10px;
}

.mv__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.mv__meta {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  text-align: left;
}
</style>
