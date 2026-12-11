<template>
  <!-- 素材标签设置：只勾选即增删绑定，不提供改名 -->
  <el-dialog
    v-model="editor.visible"
    :title="editor.mode === 'batch' ? '批量添加标签' : '设置素材标签'"
    width="380px"
    append-to-body
  >
    <div class="muted mtg__tip">{{ editor.label }}</div>
    <div v-if="editor.mode === 'batch'" class="muted mtg__tip">
      只给选中素材新增绑定，不会移除它们已有的标签。
    </div>
    <el-checkbox-group v-model="editor.selected" class="mtg__check">
      <el-checkbox v-for="tag in tags" :key="tag.id" :value="tag.id">
        {{ tag.name }}
      </el-checkbox>
    </el-checkbox-group>
    <div v-if="!tags.length" class="muted mtg__tip">
      还没有标签，请先到「标签管理」新建。
    </div>
    <template #footer>
      <el-button size="small" @click="editor.visible = false">取消</el-button>
      <el-button size="small" type="primary" :loading="editor.saving" @click="saveEditor">
        保存
      </el-button>
    </template>
  </el-dialog>

  <!-- 标签管理：只支持新建 / 删除 -->
  <el-dialog v-model="manager.visible" title="标签管理" width="440px" append-to-body>
    <div class="mtg__create">
      <el-input
        v-model="manager.name"
        size="small"
        maxlength="16"
        placeholder="输入标签名，回车新建"
        @keyup.enter="createTag"
      />
      <el-button size="small" type="primary" :loading="manager.creating" @click="createTag">
        新建
      </el-button>
    </div>
    <div class="mtg__note">
      标签为本地标签库，与千川后台「素材管理 → 标签管理」互不同步。标签不支持改名，需要调整请删除后重建。
    </div>
    <el-table :data="tags" size="small" max-height="260">
      <el-table-column prop="name" label="标签" />
      <el-table-column label="绑定素材" width="90" align="right">
        <template #default="{ row }">{{ row.materialCount }}</template>
      </el-table-column>
      <el-table-column label="操作" width="70" align="center">
        <template #default="{ row }">
          <el-button link type="danger" size="small" @click="removeTag(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
  </el-dialog>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  bindMaterialTags,
  createMaterialTag,
  deleteMaterialTag,
  fetchMaterialTags,
  unbindMaterialTags,
} from '@/api/modules/batch'

const props = defineProps({
  advertiserId: { type: String, default: '' },
  // true：只把选择结果交给父级暂存，不立即写标签库（任务编辑面板点「保存修改」才落库）
  defer: { type: Boolean, default: false },
})
const emit = defineEmits(['tags-change', 'saved', 'confirmed', 'tags-mutated'])

const tags = ref([])
const editor = reactive({
  visible: false,
  saving: false,
  mode: 'single',
  materialIds: [],
  label: '',
  selected: [],
  current: [],
})
const manager = reactive({ visible: false, name: '', creating: false })

const loadTags = async () => {
  if (!props.advertiserId) {
    tags.value = []
    emit('tags-change', [])
    return
  }
  try {
    const data = await fetchMaterialTags({ advertiserId: props.advertiserId })
    tags.value = data.items || []
  } catch (err) {
    tags.value = []
  }
  emit('tags-change', tags.value)
}

const ensureTags = () => {
  if (!tags.value.length) loadTags()
}

// 与账户同步加载标签：父级筛选/标签管理都依赖这份列表
watch(() => props.advertiserId, loadTags, { immediate: true })

const openSingle = ({ materialId, label = '', current = [] }) => {
  editor.mode = 'single'
  editor.materialIds = [String(materialId)]
  editor.label = label
  editor.current = [...current]
  editor.selected = [...current]
  editor.visible = true
  ensureTags()
}

// 批量：只新增绑定，不回填、不移除已有标签
const openBatch = ({ materialIds = [], label = '' } = {}) => {
  const ids = materialIds.map((id) => String(id)).filter(Boolean)
  if (!ids.length) return
  editor.mode = 'batch'
  editor.materialIds = ids
  editor.label = label || `已选 ${ids.length} 个素材`
  editor.current = []
  editor.selected = []
  editor.visible = true
  ensureTags()
}

const openManager = () => {
  manager.visible = true
  ensureTags()
}

// 绑定只做「添加 / 移除」两类调用，没有整体覆盖的修改语义
const saveEditor = async () => {
  const selected = editor.selected
  if (props.defer) {
    // 任务编辑面板：先只在本地形成待绑定状态，由「保存修改」统一落库
    editor.visible = false
    emit('confirmed', {
      mode: editor.mode,
      materialIds: [...editor.materialIds],
      tagIds: [...selected],
    })
    return
  }
  const added = selected.filter((id) => !editor.current.includes(id))
  const removed = editor.current.filter((id) => !selected.includes(id))
  if (!added.length && !removed.length) {
    editor.visible = false
    return
  }
  editor.saving = true
  try {
    const base = {
      advertiserId: props.advertiserId,
      materialIds: editor.materialIds,
    }
    if (added.length) await bindMaterialTags({ ...base, tagIds: added })
    if (removed.length) await unbindMaterialTags({ ...base, tagIds: removed })
    editor.visible = false
    ElMessage.success(editor.mode === 'batch' ? '已给选中素材添加标签' : '素材标签已更新')
    emit('saved', { mode: editor.mode, materialIds: [...editor.materialIds] })
    await loadTags()
  } catch (err) {
    ElMessage.error(err?.message || '标签保存失败')
  } finally {
    editor.saving = false
  }
}

const createTag = async () => {
  const name = manager.name.trim()
  if (!name) {
    ElMessage.warning('请输入标签名')
    return
  }
  manager.creating = true
  try {
    await createMaterialTag({ advertiserId: props.advertiserId, name })
    manager.name = ''
    ElMessage.success('标签已新建')
    await loadTags()
    emit('tags-mutated')
  } catch (err) {
    ElMessage.error(err?.message || '新建标签失败')
  } finally {
    manager.creating = false
  }
}

const removeTag = async (row) => {
  try {
    await ElMessageBox.confirm(
      `删除标签「${row.name}」会同时解除它和全部素材的绑定。标签不支持改名，需要调整只能删除后重建。`,
      '删除标签',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch (err) {
    return
  }
  try {
    await deleteMaterialTag(row.id, { advertiserId: props.advertiserId })
    ElMessage.success('标签已删除')
    await loadTags()
    emit('tags-mutated')
  } catch (err) {
    ElMessage.error(err?.message || '删除标签失败')
  }
}

defineExpose({ openSingle, openBatch, openManager, loadTags })
</script>

<style scoped>
.mtg__tip {
  font-size: 12px;
  color: var(--qc-ink-3, #909399);
  line-height: 1.5;
  margin-bottom: 10px;
}

.mtg__check {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  margin-bottom: 8px;
}

.mtg__create {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}

.mtg__note {
  font-size: 12px;
  color: var(--qc-ink-3, #909399);
  line-height: 1.5;
  margin-bottom: 10px;
}
</style>
