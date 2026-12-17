<template>
  <div v-loading="loading" class="rule-form">
    <el-form label-position="top" :disabled="loading">
      <el-form-item label="启用该场景">
        <div class="rule-form__inline">
          <el-switch v-model="form.enabled" />
          <span>{{ form.enabled ? '已启用' : '已停用' }}</span>
          <span v-if="isNewMaterial" class="muted rule-form__tip">与 P0 / P1 规则一起保存生效</span>
        </div>
      </el-form-item>

      <!-- 新素材自动追投：P0 / P1-条件一 / P1-条件二 同一页三栏并排，每块独立参数、独立保存 -->
      <div v-if="isNewMaterial" class="rule-tiers">
        <div class="rule-tiers__flow">
          <span class="rule-tiers__flow-label">判定顺序</span>
          <span>
            先判 P0：本场直播不足 {{ form.p0.minSessionHours }} 小时直接追投（不做 ROI 判定）；
            P0 未命中再进 P1：本场 1h 净 ROI 与「目标 ROI × {{ form.p1High.roiRatio }}」比较，条件一 / 条件二 二选一，同一轮只命中一个
          </span>
        </div>

        <div class="rule-tiers__grid">
          <div
            v-for="tier in TIER_META"
            :key="tier.key"
            class="rule-tier"
            :class="[`rule-tier--${tier.key}`, { 'rule-tier--off': !form[tier.key].enabled }]"
          >
            <div class="rule-tier__head">
              <div class="rule-tier__head-top">
                <span class="rule-tier__badge" :class="`rule-tier__badge--${tier.key}`">{{ tier.badge }}</span>
                <div class="rule-tier__ops">
                  <el-switch
                    v-model="form[tier.key].enabled"
                    size="small"
                    inline-prompt
                    active-text="启用"
                    inactive-text="停用"
                  />
                </div>
              </div>
              <div class="rule-tier__title">{{ tier.title }}</div>
              <div class="rule-tier__sub">{{ tier.subtitle }}</div>
            </div>

            <!-- 第一行：三个输入并排 -->
            <div class="tier-row tier-row--3">
              <el-form-item :label="tier.condLabel" class="tier-field">
                <el-input-number
                  :model-value="tier.condKey === 'roiRatio' ? form.p1High.roiRatio : form[tier.key][tier.condKey]"
                  :min="tier.condMin"
                  :max="tier.condMax"
                  :step="tier.condStep"
                  :precision="tier.condPrecision"
                  controls-position="right"
                  class="tier-input"
                  @update:model-value="tier.condKey === 'roiRatio' ? syncRatio($event) : (form[tier.key][tier.condKey] = $event)"
                />
              </el-form-item>
              <el-form-item label="无成交停投消耗比例" class="tier-field">
                <div class="pct-input">
                  <el-input-number
                    :model-value="pct(form[tier.key].stopCostRatio)"
                    :min="1"
                    :max="100"
                    :step="1"
                    controls-position="right"
                    class="tier-input"
                    @update:model-value="(value) => (form[tier.key].stopCostRatio = decimal(value))"
                  />
                  <span class="pct-input__unit">%</span>
                </div>
              </el-form-item>
              <el-form-item label="每轮素材上限" class="tier-field">
                <el-input-number
                  v-model="form[tier.key].maxMaterialsPerRound"
                  :min="1"
                  :max="20"
                  :step="1"
                  controls-position="right"
                  class="tier-input"
                />
              </el-form-item>
            </div>
            <div class="tier-hint">{{ tier.condHint }}</div>

            <!-- 第二行：追投方式 -->
            <el-form-item label="追投方式">
              <el-radio-group v-model="form[tier.key].boostMode" size="small">
                <el-radio-button value="scale">放量追投</el-radio-button>
                <el-radio-button value="cost">控成本追投</el-radio-button>
              </el-radio-group>
            </el-form-item>

            <!-- 第三行：追投预算 + 追投时间并排 -->
            <div class="tier-row tier-row--2">
              <el-form-item label="追投预算（元）">
                <el-input-number
                  v-model="form[tier.key].budget"
                  :min="100"
                  :max="1000000"
                  :step="100"
                  :precision="2"
                  controls-position="right"
                  class="tier-input"
                />
              </el-form-item>
              <el-form-item v-if="form[tier.key].boostMode === 'scale'" label="追投时长（小时）">
                <el-input-number
                  v-model="form[tier.key].durationHours"
                  :min="0.5"
                  :max="24"
                  :step="0.5"
                  :precision="1"
                  controls-position="right"
                  class="tier-input"
                />
              </el-form-item>
              <el-form-item v-else label="投放周期">
                <span class="rule-cond__longterm">长期投放，不设结束时间</span>
              </el-form-item>
            </div>

            <!-- 控成本追投独有：优化目标二选一 + 人群定向（仅对本块生效） -->
            <div v-if="form[tier.key].boostMode === 'cost'" class="rule-cost">
              <div class="rule-cost__head">
                <span class="rule-cost__title">控成本优化目标</span>
                <span class="muted rule-cost__hint-inline">二选一</span>
              </div>
              <el-radio-group
                v-model="costTypes[tier.key]"
                class="rule-cost__targets"
                @change="onCostTypeChange(tier.key)"
              >
                <el-radio value="roi">净成交 ROI 目标</el-radio>
                <el-radio value="bid">成交出价（元）</el-radio>
              </el-radio-group>
              <el-form-item v-if="costTypes[tier.key] === 'roi'" label="净成交 ROI 目标">
                <el-input-number
                  v-model="form[tier.key].costRoiTarget"
                  :min="0.01"
                  :max="100"
                  :step="0.05"
                  :precision="2"
                  controls-position="right"
                  class="tier-input"
                />
              </el-form-item>
              <el-form-item v-else-if="costTypes[tier.key] === 'bid'" label="成交出价（元）">
                <el-input-number
                  v-model="form[tier.key].costBid"
                  :min="0.01"
                  :max="10000"
                  :step="0.5"
                  :precision="2"
                  controls-position="right"
                  class="tier-input"
                />
              </el-form-item>

              <div class="rule-cost__head">
                <span class="rule-cost__title">人群定向</span>
                <el-button link type="primary" size="small" @click="clearAudience(tier.key)">清空定向</el-button>
              </div>
              <div class="rule-audience">
                <span class="rule-audience__summary">{{ audienceSummaryOf(tier.key) }}</span>
                <el-button size="small" @click="openAudience(tier.key)">+ 设置定向</el-button>
              </div>
              <el-dialog
                :model-value="audienceEditKey === tier.key"
                title="定向人群"
                width="880px"
                append-to-body
                @update:model-value="(visible) => onAudienceToggle(visible, tier.key)"
              >
                <AudienceTargeting :audience="audienceDraft" :advertiser-id="props.advertiserId" />
                <template #footer>
                  <el-button @click="onAudienceToggle(false, tier.key)">取消</el-button>
                  <el-button type="primary" @click="confirmAudience(tier.key)">确定</el-button>
                </template>
              </el-dialog>
            </div>
          </div>
        </div>
      </div>

      <!-- 刚开播存量素材追投：左栏判定条件，右栏追投方式与预算，两栏等宽 -->
      <div v-else-if="isSessionStart" class="rule-cols">
        <div class="rule-col">
          <div class="rule-cond">
            <div class="rule-cond__title">条件一：近 3 天单素材 ROI ≥ 计划整体 ROI × 系数</div>
            <el-form-item label="素材 ROI 系数" class="rule-cond__field">
              <el-input-number v-model="form.roiRatio" :min="0.01" :max="10" :step="0.05" :precision="3" />
            </el-form-item>
          </div>

          <div class="rule-cond">
            <div class="rule-cond__title">条件二：单素材消耗 ≥ 计划整体消耗 × 素材消耗占比</div>
            <el-form-item label="素材消耗占比" class="rule-cond__field">
              <div class="pct-input">
                <el-input-number
                  :model-value="pct(form.costRatio)"
                  :min="0.1"
                  :max="100"
                  :step="1"
                  controls-position="right"
                  @update:model-value="(value) => (form.costRatio = decimal(value))"
                />
                <span class="pct-input__unit">%</span>
              </div>
            </el-form-item>
          </div>

          <el-form-item label="数据窗口">
            <span class="rule-form__note">近 3 天素材表现（固定，不可配置）</span>
          </el-form-item>
        </div>

        <div class="rule-col">
          <el-form-item label="追投方式">
            <el-tag type="info" effect="plain">放量追投（固定）</el-tag>
          </el-form-item>

          <div class="rule-form__grid rule-form__grid--2">
            <el-form-item label="追投预算（元）">
              <el-input-number v-model="form.budget" :min="100" :max="1000000" :step="100" :precision="2" />
            </el-form-item>
            <el-form-item label="追投时长（小时）">
              <el-input-number v-model="form.durationHours" :min="0.5" :max="24" :step="0.5" :precision="1" />
            </el-form-item>
            <el-form-item label="每包素材数">
              <el-input-number v-model="form.packSize" :min="1" :max="20" :step="1" />
            </el-form-item>
          </div>
        </div>
      </div>

      <div v-else class="rule-form__grid">
        <template v-for="field in fields" :key="field.key">
          <el-form-item v-if="field.type === 'number'" :label="field.label">
            <el-input-number
              v-model="form[field.key]"
              :min="field.min"
              :max="field.max"
              :step="field.step || 1"
              :precision="field.precision"
            />
            <span v-if="field.hint" class="muted rule-form__tip">{{ field.hint }}</span>
          </el-form-item>

          <el-form-item v-else-if="field.type === 'optional'" :label="field.label">
            <div class="rule-form__inline">
              <el-input-number v-model="form[field.key]" :min="0.01" :step="1" :precision="2" />
              <el-button link type="primary" @click="form[field.key] = null">清空</el-button>
            </div>
          </el-form-item>

          <el-form-item v-else-if="field.type === 'mode'" :label="field.label">
            <el-radio-group v-model="form.boostMode">
              <el-radio-button value="scale">放量追投（scale）</el-radio-button>
              <el-radio-button value="cost">控成本追投（cost）</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-form-item v-else-if="field.type === 'fixedMode'" :label="field.label">
            <el-tag type="info" effect="plain">放量追投（固定）</el-tag>
          </el-form-item>

          <el-form-item v-else-if="field.type === 'ratios'" :label="field.label" class="rule-form__full">
            <div class="rule-form__ratios">
              <div v-for="(item, index) in form.roomRatios" :key="index" class="rule-form__ratio-row">
                <el-input v-model="item.keyword" placeholder="直播间关键词，如 KEIGAN" style="width: 220px" />
                <el-input-number v-model="item.ratio" :min="0.01" :max="100" :step="0.05" :precision="3" />
                <el-button link type="danger" @click="form.roomRatios.splice(index, 1)">删除</el-button>
              </div>
              <div>
                <el-button plain size="small" @click="form.roomRatios.push({ keyword: '', ratio: 1 })">
                  新增一条
                </el-button>
                <span class="muted rule-form__tip">{{ field.hint }}</span>
              </div>
            </div>
          </el-form-item>
        </template>
      </div>

      <el-form-item v-for="note in notes" :key="note.label" :label="note.label">
        <span class="rule-form__note">{{ note.text }}</span>
      </el-form-item>
    </el-form>

    <div class="rule-form__actions">
      <template v-if="isNewMaterial">
        <el-button type="primary" :loading="savingAll" @click="saveAllTiers">一键保存</el-button>
        <el-button :disabled="savingAll" @click="load">重置</el-button>
        <span class="muted rule-form__meta">P0 / P1 三块一次性保存；各块启用状态独立；P1 两条条件共用同一个 ROI 系数</span>
      </template>
      <template v-else>
        <el-button type="primary" :loading="saving" @click="handleSave">保存规则</el-button>
        <el-button :disabled="saving" @click="load">重置</el-button>
      </template>
      <span class="muted rule-form__meta">最近修改：{{ updatedBy || '—' }} · {{ formatUtcDateTime(updatedAt) }}</span>
    </div>

    <template v-if="changedRows.length">
      <el-divider content-position="left">本次保存的变更</el-divider>
      <el-table :data="changedRows" size="small" border>
        <el-table-column label="字段" width="180">
          <template #default="{ row }">{{ row.label }}</template>
        </el-table-column>
        <el-table-column label="改前" min-width="180">
          <template #default="{ row }"><span class="mono">{{ row.before }}</span></template>
        </el-table-column>
        <el-table-column label="改后" min-width="180">
          <template #default="{ row }"><span class="mono rule-form__after">{{ row.after }}</span></template>
        </el-table-column>
      </el-table>
    </template>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  fetchAutoBoostSettings,
  fetchAutoStopSettings,
  updateAutoBoostSettings,
  updateAutoStopSettings,
} from '@/api/modules/batch'
import AudienceTargeting from '@/components/batch/AudienceTargeting.vue'
import { formatUtcDateTime } from '@/utils/format'

const props = defineProps({
  scenario: { type: String, required: true },
  advertiserId: { type: String, default: '' },
})

const emit = defineEmits(['meta'])

const SCENARIO_FIELDS = {
  // NEW_MATERIAL 走优先级分层（P0 / P1-条件一 / P1-条件二）独立表单，不再用通用字段表
  SESSION_START: [
    { key: 'roiRatio', label: '素材 ROI 系数', type: 'number', min: 0.01, max: 10, step: 0.05, precision: 3, hint: '近 3 天单素材 ROI ≥ 计划整体 ROI × 系数' },
    { key: 'costRatio', label: '素材消耗占比', type: 'number', min: 0.001, max: 1, step: 0.01, precision: 3, hint: '单素材消耗 ≥ 计划整体消耗 × 该比例' },
    { key: 'packSize', label: '每包素材数', type: 'number', min: 1, max: 20, step: 1 },
    { key: 'budget', label: '追投预算（元）', type: 'number', min: 100, max: 1000000, step: 100, precision: 2 },
    { key: 'durationHours', label: '追投时长（小时）', type: 'number', min: 0.5, max: 24, step: 0.5, precision: 1 },
    { key: 'boostMode', label: '追投方式', type: 'fixedMode' },
  ],
  STOP_SESSION_LOW_ROI: [
    { key: 'roiRatio', label: '停投阈值系数', type: 'number', min: 0.01, max: 1.5, step: 0.05, precision: 3, hint: '本场净 ROI ≤ 目标 ROI × 系数即命中' },
    { key: 'minSessionHours', label: '起判时长（小时）', type: 'number', min: 0.1, max: 24, step: 0.5, precision: 1, hint: '本场直播达到该时长后开始第一次判定，此后每 30 分钟一次' },
  ],
}

const SCENARIO_NOTES = {
  STOP_SESSION_LOW_ROI: [
    { label: '判定节奏', text: '超过起判时长判第一次，之后每 30 分钟判定一次（固定，不可配置）' },
    { label: '命中后的动作', text: '无成交的调控任务结束（不可恢复）；有成交的任务暂停（可恢复）' },
  ],
}

const AUDIENCE_GENDERS = [
  { value: 'GENDER_FEMALE', label: '女性' },
  { value: 'GENDER_MALE', label: '男性' },
  { value: 'NONE', label: '不限' },
]

const AUDIENCE_AGES = [
  { value: 'AGE_BETWEEN_18_23', label: '18-23 岁' },
  { value: 'AGE_BETWEEN_24_30', label: '24-30 岁' },
  { value: 'AGE_BETWEEN_31_40', label: '31-40 岁' },
  { value: 'AGE_BETWEEN_41_49', label: '41-49 岁' },
  { value: 'AGE_ABOVE_50', label: '50 岁以上' },
]

const AUDIENCE_BEHAVIORS = [
  { value: 'COMMENTED_USER', label: '评论过' },
  { value: 'FOLLOWED_USER', label: '关注过' },
  { value: 'GOODS_CARTS_CLICK', label: '购物车点击' },
  { value: 'GOODS_CARTS_ORDER', label: '购物车下单' },
  { value: 'LIKED_USER', label: '点赞过' },
  { value: 'LIVE_COMMENT', label: '直播评论' },
  { value: 'LIVE_EFFECTIVE_WATCH', label: '直播有效观看' },
  { value: 'LIVE_EXCEPTIONAL', label: '直播精彩互动' },
  { value: 'LIVE_GOODS_CLICK', label: '直播商品点击' },
  { value: 'LIVE_GOODS_ORDER', label: '直播商品下单' },
  { value: 'LIVE_WATCH', label: '直播观看' },
  { value: 'SHARED_USER', label: '分享过' },
]

const AUDIENCE_DAYS = [
  { value: 'DAYS_15', label: '近 15 天' },
  { value: 'DAYS_30', label: '近 30 天' },
  { value: 'DAYS_60', label: '近 60 天' },
]

const REGION_LABELS = {
  ALL: '不限',
  CURRENT: '当前城市',
  HOME: '家乡',
  TRAVEL: '旅行',
  CITY: '按城市',
  COUNTY: '按区县',
  NONE: '不限',
}

const optionLabel = (options, value) => options.find((item) => item.value === value)?.label || value

// 比例类参数只在界面层用百分比展示/输入，表单模型、接口与落库仍保持小数（0.5 = 50%）
const pct = (value) => (value === null || value === undefined ? undefined : Math.round(value * 1000) / 10)
const decimal = (value) => (value === null || value === undefined ? null : Math.round(value * 10) / 1000)
const pctText = (value) => (value === null || value === undefined ? '—' : `${pct(value)}%`)

const emptyAudience = () => ({
  gender: null,
  age: [],
  awemeFanBehaviors: [],
  awemeFanBehaviorsDays: null,
  awemeFanCategories: [],
  awemeFanAccounts: [],
  locationType: null,
  district: null,
  city: [],
  districtType: false,
})

const loading = ref(false)
const saving = ref(false)
const raw = ref({})
const changed = ref({})

const fields = computed(() => SCENARIO_FIELDS[props.scenario] || [])
const notes = computed(() => SCENARIO_NOTES[props.scenario] || [])
const isNewMaterial = computed(() => props.scenario === 'NEW_MATERIAL')
const isSessionStart = computed(() => props.scenario === 'SESSION_START')
const updatedBy = computed(() => raw.value.updatedBy || '')
const updatedAt = computed(() => raw.value.updatedAt || '')

// P0 / P1-条件一 / P1-条件二：三块独立配置、独立保存
const TIER_KEYS = ['p0', 'p1High', 'p1Low']
const TIER_TITLES = { p0: 'P0 规则块', p1High: 'P1-条件一 规则块', p1Low: 'P1-条件二 规则块' }

const tierDefaults = () => ({
  enabled: true,
  boostMode: 'scale',
  budget: 100,
  durationHours: 4,
  stopCostRatio: 0.5,
  maxMaterialsPerRound: 20,
  costRoiTarget: null,
  costBid: null,
  audience: emptyAudience(),
})

const form = reactive({
  enabled: true,
  roiRatio: 0.9,
  roomRatios: [],
  boostMode: 'scale',
  budget: 100,
  durationHours: 4,
  stopCostRatio: 0.5,
  maxMaterialsPerRound: 20,
  minSessionHours: 2,
  costTarget: null,
  costRoiTarget: null,
  costBid: null,
  audience: emptyAudience(),
  costRatio: 0.02,
  packSize: 10,
  p0: { ...tierDefaults(), minSessionHours: 2 },
  p1High: { ...tierDefaults(), roiRatio: 0.9 },
  p1Low: { ...tierDefaults(), roiRatio: 0.9 },
})

// 控成本优化目标单选状态：按块独立（roi / bid / 空字符串）
const costTypes = reactive({ p0: '', p1High: '', p1Low: '' })
const savingAll = ref(false)

const onCostTypeChange = (key) => {
  if (costTypes[key] === 'roi') form[key].costBid = null
  else if (costTypes[key] === 'bid') form[key].costRoiTarget = null
  else {
    form[key].costRoiTarget = null
    form[key].costBid = null
  }
}

// P1 两条条件共用同一个 ROI 系数：任一边改动都联动另一边，保证首尾相接、不留空档
const syncRatio = (value) => {
  form.p1High.roiRatio = value
  form.p1Low.roiRatio = value
}

const clearAudience = (key) => {
  Object.assign(form[key].audience, emptyAudience())
}

// 设置定向改为独立弹窗，保证省/市/区县三列和完整名称有足够宽度（与快速激活弹窗一致）
const audienceEditKey = ref('')
const audienceDraft = reactive(emptyAudience())

const cloneAudience = (source) => ({
  gender: source.gender ?? null,
  age: [...(source.age || [])],
  awemeFanBehaviors: [...(source.awemeFanBehaviors || [])],
  awemeFanBehaviorsDays: source.awemeFanBehaviorsDays ?? null,
  awemeFanCategories: [...(source.awemeFanCategories || [])],
  awemeFanAccounts: [...(source.awemeFanAccounts || [])],
  locationType: source.locationType ?? null,
  district: source.district ?? null,
  city: [...(source.city || [])],
  districtType: Boolean(source.districtType),
})

const audienceSummaryOf = (key) => {
  const target = form[key]?.audience
  if (!target) return '不限（未设置定向）'
  const parts = []
  if (target.city?.length) parts.push(`地域 ${target.city.length} 个${target.districtType ? '（排除）' : ''}`)
  if (target.gender) parts.push('性别')
  if (target.age?.length) parts.push(`年龄 ${target.age.length} 项`)
  if (target.awemeFanBehaviors?.length) parts.push(`达人行为 ${target.awemeFanBehaviors.length} 项`)
  if (target.awemeFanCategories?.length) parts.push(`类目 ${target.awemeFanCategories.length} 个`)
  if (target.awemeFanAccounts?.length) parts.push(`达人 ${target.awemeFanAccounts.length} 位`)
  return parts.length ? parts.join('；') : '不限（未设置定向）'
}

const openAudience = (key) => {
  Object.assign(audienceDraft, cloneAudience(form[key].audience))
  audienceEditKey.value = key
}

const onAudienceToggle = (visible, key) => {
  if (!visible && audienceEditKey.value === key) audienceEditKey.value = ''
}

const confirmAudience = (key) => {
  // 确定才写回，取消直接丢弃草稿
  Object.assign(form[key].audience, cloneAudience(audienceDraft))
  audienceEditKey.value = ''
}

const TIER_META = computed(() => [
  {
    key: 'p0',
    badge: 'P0',
    title: '第一优先级：不足门槛时长，直接追投',
    subtitle: '不做 ROI 判定；P1 的起点就是这里的门槛，时间轴首尾相接',
    condKey: 'minSessionHours',
    condLabel: '最短直播时长',
    condMin: 0.1,
    condMax: 24,
    condStep: 0.5,
    condPrecision: 1,
    condHint: `单位：小时。不足该时长命中 P0；到 ${form.p0.minSessionHours}h 后进入 P1 判定`,
  },
  {
    key: 'p1High',
    badge: 'P1',
    title: '条件一：本场 1h 净 ROI ≥ 目标 ROI × 系数',
    subtitle: '第二优先级；与条件二互斥，同一轮只命中一条',
    condKey: 'roiRatio',
    condLabel: 'ROI 阈值系数',
    condMin: 0.01,
    condMax: 100,
    condStep: 0.05,
    condPrecision: 3,
    condHint: '阈值 = 计划目标 ROI × 该系数；改这里联动条件二',
  },
  {
    key: 'p1Low',
    badge: 'P1',
    title: '条件二：本场 1h 净 ROI < 目标 ROI × 系数',
    subtitle: '第二优先级；与条件一互斥，同一轮只命中一条',
    condKey: 'roiRatio',
    condLabel: 'ROI 阈值系数',
    condMin: 0.01,
    condMax: 100,
    condStep: 0.05,
    condPrecision: 3,
    condHint: '与条件一共用同一系数；命中条件一时不再判条件二',
  },
])

const EXTRA_LABELS = {
  costRoiTarget: '净成交 ROI 目标',
  costBid: '成交出价（元）',
  audience: '人群定向',
  p0: 'P0 规则块',
  p1High: 'P1-条件一 规则块',
  p1Low: 'P1-条件二 规则块',
}

const labelOf = (key) =>
  fields.value.find((item) => item.key === key)?.label || EXTRA_LABELS[key] || key

const formatValue = (key, value) => {
  if (key === 'enabled') return value ? '开启' : '停用'
  if (key === 'boostMode') return value === 'cost' ? '控成本追投' : '放量追投'
  if (TIER_KEYS.includes(key)) {
    if (!value || typeof value !== 'object') return '未设置'
    const mode = value.boostMode === 'cost' ? '控成本' : '放量'
    const cond =
      key === 'p0'
        ? `不足${value.minSessionHours}h 直接追`
        : `ROI ${key === 'p1High' ? '≥' : '<'} 目标×${value.roiRatio}`
    const cap = `${value.maxMaterialsPerRound ?? '—'} 个/轮`
    const stop = `无成交 ${pctText(value.stopCostRatio)} 停投`
    return `${mode} / ¥${value.budget} / ${value.durationHours}h / 上限${cap} / ${stop} / ${cond}${value.enabled === false ? '（停用）' : ''}`
  }
  if (key === 'roomRatios') {
    return (value || []).map((item) => `${item.keyword}=${item.ratio}`).join('、') || '无'
  }
  if (key === 'audience') {
    if (!value || typeof value !== 'object') return '不限'
    const parts = []
    if (value.gender) parts.push(`性别：${optionLabel(AUDIENCE_GENDERS, value.gender)}`)
    if (value.age?.length) parts.push(`年龄：${value.age.map((v) => optionLabel(AUDIENCE_AGES, v)).join('/')}`)
    if (value.awemeFanBehaviors?.length) {
      const behaviors = value.awemeFanBehaviors.map((v) => optionLabel(AUDIENCE_BEHAVIORS, v)).join('/')
      const days = value.awemeFanBehaviorsDays ? `（${optionLabel(AUDIENCE_DAYS, value.awemeFanBehaviorsDays)}）` : ''
      parts.push(`行为：${behaviors}${days}`)
    }
    if (value.locationType) parts.push(`地域：${REGION_LABELS[value.locationType] || value.locationType}`)
    if (value.district) parts.push(`粒度：${REGION_LABELS[value.district] || value.district}`)
    if (value.city?.length) parts.push(`城市码：${value.city.join('/')}`)
    if (value.awemeFanCategories?.length) parts.push(`类目：${value.awemeFanCategories.length} 个`)
    if (value.awemeFanAccounts?.length) parts.push(`达人：${value.awemeFanAccounts.length} 位`)
    parts.push(value.districtType ? '地域动作：排除' : '地域动作：定向')
    return parts.length ? parts.join('；') : '不限'
  }
  if (value === null || value === undefined || value === '') return '未设置'
  if (key === 'costRatio' || key === 'stopCostRatio') return pctText(value)
  if (key === 'budget' || key === 'costTarget') return `¥${value}`
  return String(value)
}

// 人群定向归一化：全部为空返回 null（后端不下发 audience）
const normalizedAudience = (source = form.audience) => {
  const audience = source
  const out = {}
  if (audience.gender) out.gender = audience.gender
  if (audience.age?.length) out.age = [...audience.age]
  if (audience.awemeFanBehaviors?.length) {
    out.awemeFanBehaviors = [...audience.awemeFanBehaviors]
    if (audience.awemeFanBehaviorsDays) out.awemeFanBehaviorsDays = audience.awemeFanBehaviorsDays
  }
  if (audience.awemeFanCategories?.length) {
    out.awemeFanCategories = audience.awemeFanCategories.map((item) => Number(item))
  }
  if (audience.awemeFanAccounts?.length) {
    out.awemeFanAccounts = audience.awemeFanAccounts.map((item) => Number(item))
  }
  if (audience.locationType) out.locationType = audience.locationType
  if (audience.district) out.district = audience.district
  const city = (audience.city || [])
    .map((item) => Number(item))
    .filter((item) => Number.isFinite(item) && item > 0)
  if (city.length) out.city = city
  if (audience.districtType) out.districtType = true
  return Object.keys(out).length ? out : null
}

const changedRows = computed(() =>
  Object.entries(changed.value).map(([key, diff]) => ({
    key,
    label: labelOf(key),
    before: formatValue(key, diff.before),
    after: formatValue(key, diff.after),
  })),
)

const applyTier = (key, block = {}) => {
  const target = form[key]
  // 人群定向子组件直接持有 audience 对象引用：这里必须原地清空/赋值，
  // 不能把 audience 换成新对象，否则组件仍写旧对象，界面会出现「改了不生效」。
  const audienceTarget = target.audience || emptyAudience()
  Object.assign(target, tierDefaults(), {
    enabled: block.enabled ?? true,
    boostMode: block.boostMode || 'scale',
    budget: block.budget ?? 100,
    durationHours: block.durationHours ?? 4,
    stopCostRatio: block.stopCostRatio ?? 0.5,
    maxMaterialsPerRound: block.maxMaterialsPerRound ?? 20,
    costRoiTarget: block.costRoiTarget ?? null,
    costBid: block.costBid ?? null,
  })
  target.audience = audienceTarget
  if (key === 'p0') target.minSessionHours = block.minSessionHours ?? 2
  else target.roiRatio = block.roiRatio ?? 0.9
  const audience = block.audience || {}
  Object.assign(target.audience, emptyAudience(), {
    gender: audience.gender ?? null,
    age: [...(audience.age || [])],
    awemeFanBehaviors: [...(audience.awemeFanBehaviors || [])],
    awemeFanBehaviorsDays: audience.awemeFanBehaviorsDays ?? null,
    awemeFanCategories: [...(audience.awemeFanCategories || [])],
    awemeFanAccounts: [...(audience.awemeFanAccounts || [])],
    locationType: audience.locationType ?? null,
    district: audience.district ?? null,
    city: [...(audience.city || [])].map(Number),
    districtType: Boolean(audience.districtType),
  })
  costTypes[key] =
    block.costRoiTarget != null ? 'roi' : block.costBid != null ? 'bid' : ''
}

const applySettings = (data) => {
  raw.value = data || {}
  const settings = data?.settings || {}
  Object.assign(form, {
    enabled: Boolean(settings.enabled),
    roiRatio: settings.roiRatio ?? 0.9,
    roomRatios: (settings.roomRatios || []).map((item) => ({ ...item })),
    boostMode: settings.boostMode || 'scale',
    budget: settings.budget ?? 100,
    durationHours: settings.durationHours ?? 4,
    stopCostRatio: settings.stopCostRatio ?? 0.5,
    maxMaterialsPerRound: settings.maxMaterialsPerRound ?? 20,
    minSessionHours: settings.minSessionHours ?? 2,
    costTarget: settings.costTarget ?? null,
    costRoiTarget: settings.costRoiTarget ?? null,
    costBid: settings.costBid ?? null,
    costRatio: settings.costRatio ?? 0.02,
    packSize: settings.packSize ?? 10,
  })
  const audience = settings.audience || {}
  // 同上：保留 form.audience 的对象引用，避免子组件绑定失效
  Object.assign(form.audience, emptyAudience(), {
    gender: audience.gender ?? null,
    age: [...(audience.age || [])],
    awemeFanBehaviors: [...(audience.awemeFanBehaviors || [])],
    awemeFanBehaviorsDays: audience.awemeFanBehaviorsDays ?? null,
    awemeFanCategories: [...(audience.awemeFanCategories || [])],
    awemeFanAccounts: [...(audience.awemeFanAccounts || [])],
    locationType: audience.locationType ?? null,
    district: audience.district ?? null,
    city: [...(audience.city || [])].map(Number),
    districtType: Boolean(audience.districtType),
  })
  TIER_KEYS.forEach((key) => applyTier(key, settings[key]))
  emit('meta', {
    source: data?.source || 'global_default',
    updatedBy: data?.updatedBy || '',
    updatedAt: data?.updatedAt || '',
  })
}

const load = async () => {
  loading.value = true
  try {
    const isStop = props.scenario === 'STOP_SESSION_LOW_ROI'
    const params = { scenario: props.scenario }
    if (props.advertiserId) params.advertiserId = props.advertiserId
    const data = isStop
      ? await fetchAutoStopSettings({ advertiserId: props.advertiserId, rule: props.scenario })
      : await fetchAutoBoostSettings(params)
    applySettings(data)
  } finally {
    loading.value = false
  }
}

const validate = () => {
  if (!['scale', 'cost'].includes(form.boostMode)) return '追投方式只能是放量（scale）或控成本（cost）'
  for (const field of fields.value) {
    if (field.type === 'number') {
      const value = form[field.key]
      if (value === null || value === undefined) return `${field.label}不能为空`
      if (value < field.min || value > field.max) {
        if (field.key === 'costRatio') return `${field.label}需在 0.1%~100% 之间`
        return `${field.label}需在 ${field.min}~${field.max} 之间`
      }
    }
    if (field.type === 'optional' && form[field.key] !== null && !(form[field.key] > 0)) {
      return `${field.label}需大于 0 或留空`
    }
  }
  if (!(form.roiRatio > 0)) return 'ROI 阈值系数需大于 0'
  return ''
}

const payloadSettings = () => {
  const settings = { enabled: form.enabled }
  for (const field of fields.value) {
    settings[field.key] =
      field.type === 'ratios'
        ? (form.roomRatios || []).map((item) => ({ keyword: String(item.keyword).trim(), ratio: item.ratio }))
        : form[field.key]
  }
  return settings
}

// 单块校验：P0 / P1-条件一 / P1-条件二 各自保存前校验
const validateTier = (key) => {
  const tier = form[key]
  if (!['scale', 'cost'].includes(tier.boostMode)) return '追投方式只能是放量或控成本'
  if (!(tier.budget >= 100 && tier.budget <= 1000000)) {
    return `${TIER_TITLES[key]}：追投预算需在 100~1000000 元之间`
  }
  if (tier.boostMode === 'scale' && !(tier.durationHours >= 0.5 && tier.durationHours <= 24)) {
    return `${TIER_TITLES[key]}：追投时长需在 0.5~24 小时之间`
  }
  if (
    tier.boostMode === 'scale' &&
    Math.abs(tier.durationHours * 2 - Math.round(tier.durationHours * 2)) > 1e-6
  ) {
    return `${TIER_TITLES[key]}：追投时长需为 0.5 小时的整数倍`
  }
  if (!(tier.stopCostRatio >= 0.01 && tier.stopCostRatio <= 1)) {
    return `${TIER_TITLES[key]}：无成交停投消耗比例需在 1%~100% 之间`
  }
  if (!(tier.maxMaterialsPerRound >= 1 && tier.maxMaterialsPerRound <= 20)) {
    return `${TIER_TITLES[key]}：每轮素材上限需在 1~20 之间`
  }
  if (key === 'p0') {
    if (!(tier.minSessionHours >= 0.1 && tier.minSessionHours <= 24)) {
      return 'P0 最短直播时长需在 0.1~24 小时之间'
    }
  } else if (!(tier.roiRatio >= 0.01 && tier.roiRatio <= 100)) {
    return `${TIER_TITLES[key]}：ROI 阈值系数需在 0.01~100 之间`
  }
  if (tier.boostMode === 'cost') {
    if (tier.costRoiTarget != null && tier.costBid != null) {
      return `${TIER_TITLES[key]}：控成本优化目标只能选一个`
    }
    if (!costTypes[key]) return `${TIER_TITLES[key]}：请选择控成本优化目标`
    if (costTypes[key] === 'roi' && !(tier.costRoiTarget >= 0.01 && tier.costRoiTarget <= 100)) {
      return `${TIER_TITLES[key]}：净成交 ROI 目标需在 0.01~100 之间`
    }
    if (costTypes[key] === 'bid' && !(tier.costBid >= 0.01 && tier.costBid <= 10000)) {
      return `${TIER_TITLES[key]}：成交出价需在 0.01~10000 之间`
    }
    const hasFanTarget =
      (tier.audience.awemeFanCategories || []).length > 0 ||
      (tier.audience.awemeFanAccounts || []).length > 0
    if (hasFanTarget && !(tier.audience.awemeFanBehaviors || []).length) {
      return '已选择达人分类或达人，需同时选择「达人行为」才能保存'
    }
    if (hasFanTarget && !tier.audience.awemeFanBehaviorsDays) {
      return '已选择达人分类或达人，需同时选择「行为天数」才能保存'
    }
  }
  return ''
}

// 单块提交体：只带本块的追投方式与可调控项，其他块服务端原样保留
const tierPayload = (key) => {
  const tier = form[key]
  const payload = {
    enabled: tier.enabled,
    boostMode: tier.boostMode,
    budget: tier.budget,
    durationHours: tier.durationHours,
    stopCostRatio: tier.stopCostRatio,
    maxMaterialsPerRound: tier.maxMaterialsPerRound,
    costRoiTarget: tier.boostMode === 'cost' && costTypes[key] === 'roi' ? tier.costRoiTarget : null,
    costBid: tier.boostMode === 'cost' && costTypes[key] === 'bid' ? tier.costBid : null,
    audience: tier.boostMode === 'cost' ? normalizedAudience(tier.audience) : null,
  }
  if (key === 'p0') payload.minSessionHours = tier.minSessionHours
  else payload.roiRatio = tier.roiRatio
  return payload
}

// 一键保存：三块规则一次性提交，各块启用状态与参数互不覆盖
const saveAllTiers = async () => {
  for (const key of TIER_KEYS) {
    const error = validateTier(key)
    if (error) {
      ElMessage.warning(error)
      return
    }
  }
  savingAll.value = true
  try {
    const settings = {
      enabled: form.enabled,
      p0: tierPayload('p0'),
      p1High: tierPayload('p1High'),
      p1Low: tierPayload('p1Low'),
    }
    const result = await updateAutoBoostSettings({
      advertiserId: props.advertiserId,
      scenario: props.scenario,
      settings,
    })
    changed.value = result.changed || {}
    ElMessage.success(
      Object.keys(changed.value).length ? 'P0 / P1 规则已保存' : '规则已保存，没有字段变化',
    )
    await load()
  } finally {
    savingAll.value = false
  }
}

const handleSave = async () => {
  const error = validate()
  if (error) {
    ElMessage.warning(error)
    return
  }
  saving.value = true
  try {
    const payload = {
      advertiserId: props.advertiserId,
      scenario: props.scenario,
      settings: payloadSettings(),
    }
    const isStop = props.scenario === 'STOP_SESSION_LOW_ROI'
    const result = isStop
      ? await updateAutoStopSettings({ ...payload, rule: props.scenario })
      : await updateAutoBoostSettings(payload)
    changed.value = result.changed || {}
    ElMessage.success(Object.keys(changed.value).length ? '规则已保存' : '规则已保存，没有字段变化')
    await load()
  } finally {
    saving.value = false
  }
}

watch(() => [props.scenario, props.advertiserId], load, { immediate: true })
</script>

<style scoped>
.rule-form__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0 18px;
}

.rule-form__grid--2 {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

/* 左栏判定条件 / 右栏追投方式与可调控项，两栏等宽 */
.rule-cols {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 28px;
  align-items: start;
}

.rule-col {
  min-width: 0;
}

.rule-form__grid :deep(.el-form-item) {
  margin-bottom: 14px;
}

.rule-form__full {
  grid-column: 1 / -1;
}

.rule-form__inline {
  display: flex;
  align-items: center;
  gap: 10px;
}

.rule-form__tip {
  font-size: 11.5px;
  line-height: 1.4;
}

.rule-form__note {
  font-size: 12px;
  color: var(--qc-ink-2);
}

.rule-cond {
  margin-bottom: 2px;
}

.rule-cond__title {
  margin-bottom: 8px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--qc-ink-1);
}

.rule-cond__field {
  max-width: 320px;
}

.rule-cond__longterm {
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink-1);
}

.rule-cost {
  margin: 4px 0 16px;
  padding: 14px 16px;
  border: 1px dashed var(--qc-line);
  border-radius: 10px;
  background: #f8fafc;
}

.rule-cost__head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 4px 0 10px;
}

.rule-audience {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}

.rule-audience__summary {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.rule-cost__title {
  font-size: 13px;
  font-weight: 700;
  color: var(--qc-ink-1);
}

.rule-cost__hint {
  margin: 0 0 10px;
  font-size: 12px;
}

.rule-cost__hint-inline {
  font-size: 12px;
}

.rule-cost__targets {
  display: flex;
  gap: 20px;
  margin-bottom: 4px;
}

.rule-form__city {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

.rule-form__ratios {
  display: grid;
  gap: 8px;
  width: 100%;
}

.rule-form__ratio-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.rule-form__actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.rule-form__meta {
  font-size: 12px;
}

/* P0 / P1-条件一 / P1-条件二：同一页三栏并排，等宽、结构对称 */
.rule-tiers {
  display: grid;
  gap: 12px;
}

/* 卡片变窄时，P0/P1 三栏与三列输入逐级降为单列，避免横向溢出 */
@container scenario (max-width: 900px) {
  .rule-tiers .rule-tiers__grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .rule-form .rule-cols {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }

  .rule-form .rule-form__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rule-form .rule-form__grid--2 {
    grid-template-columns: minmax(0, 1fr);
  }
}

@container scenario (max-width: 680px) {
  .rule-form .rule-form__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@container scenario (max-width: 680px) {
  .rule-tiers .tier-row--3,
  .rule-tiers .tier-row--2 {
    grid-template-columns: minmax(0, 1fr);
  }

  .rule-tiers .rule-tiers__flow {
    flex-direction: column;
    gap: 4px;
  }
}

.rule-tiers__flow {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 9px 12px;
  border-left: 3px solid var(--qc-primary, #3d6df5);
  border-radius: 8px;
  background: #f3f6ff;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--qc-ink-2);
}

.rule-tiers__flow-label {
  flex: none;
  font-weight: 700;
  color: var(--qc-primary, #3d6df5);
}

.rule-tiers__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  align-items: start;
}

.rule-tier {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 12px 14px 4px;
  border: 1px solid var(--qc-line);
  border-radius: 12px;
  background: #fff;
}

.rule-tier--off {
  opacity: 0.72;
  background: #fafafa;
}

.rule-tier__head {
  margin-bottom: 10px;
}

.rule-tier__head-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.rule-tier__badge {
  flex: none;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--qc-primary, #3d6df5);
  color: #fff;
  font-size: 11.5px;
  font-weight: 700;
  letter-spacing: 0.5px;
}

.rule-tier__badge--p1High,
.rule-tier__badge--p1Low {
  background: #7b61ff;
}

.rule-tier__title {
  font-size: 13px;
  font-weight: 700;
  line-height: 1.45;
  color: var(--qc-ink-1);
}

.rule-tier__sub {
  margin-top: 3px;
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--qc-ink-2);
}

.rule-tier__ops {
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
}

/* 卡片内：第一行三输入 / 第二行追投方式 / 第三行预算+时长 */
.tier-row {
  display: grid;
  gap: 0 10px;
}

.tier-row--3 {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.tier-row--2 {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.rule-tier :deep(.el-form-item) {
  margin-bottom: 12px;
}

.rule-tier :deep(.el-form-item__label) {
  display: flex;
  align-items: flex-end;
  min-height: 30px;
  padding-bottom: 3px;
  font-size: 11px;
  line-height: 1.3;
  color: var(--qc-ink-2);
  white-space: nowrap;
}

.tier-input {
  width: 100%;
}

.rule-tier :deep(.el-input-number) {
  width: 100%;
}

/* 百分比参数：输入框右侧挂 % 单位，模型值仍按小数保存 */
.pct-input {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}

.pct-input :deep(.el-input-number) {
  width: auto;
  flex: 1 1 auto;
  min-width: 0;
}

.pct-input__unit {
  flex: none;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.tier-hint {
  margin: -6px 0 10px;
  font-size: 11px;
  line-height: 1.4;
  color: var(--qc-ink-3, #9aa3b2);
}

.rule-tier .rule-cost {
  padding: 10px 12px;
}

.rule-tier .rule-cost__targets {
  flex-wrap: wrap;
  gap: 8px 16px;
}

.rule-form__after {
  color: var(--qc-primary);
  font-weight: 600;
}

@media (max-width: 1280px) {
  .rule-tiers__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 1200px) {
  .rule-form__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rule-cols {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
