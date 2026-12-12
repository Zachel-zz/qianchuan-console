<template>
  <el-dialog
    :model-value="modelValue"
    :title="dialogTitle"
    :width="isLiveBoost ? '760px' : '980px'"
    @update:model-value="emit('update:modelValue', $event)"
    @open="handleOpen"
  >
    <div v-loading="loading">
      <el-alert
        v-if="realExecute"
        type="error"
        :closable="false"
        show-icon
        class="boost__notice boost__notice--real"
        title="真实执行已开启：提交后会调用千川写接口并产生真实消耗"
        :description="
          isLiveBoost
            ? '提交即直接创建调控任务，不再进入预览确认；任务 ID 会在批次明细中回读。'
            : '预览通过后仍需勾选确认并再次弹窗确认；执行成功会返回真实调控任务 ID。'
        "
      />
      <el-alert
        v-else
        type="info"
        :closable="false"
        show-icon
        class="boost__notice"
        title="当前为模拟执行，不会立即下单"
        :description="noticeText"
      />

      <el-alert
        v-if="paramsUnconfirmed"
        type="warning"
        :closable="false"
        show-icon
        class="boost__notice"
        title="参数项待真实后台确认"
        description="一键起量已按官方 create 参数建模；搜索抢首屏暂无千川开放平台写接口，预览会被硬校验直接阻断。"
      />

      <template v-if="step === 1">
        <!-- 直播：对齐千川「快速激活素材」弹窗 -->
        <template v-if="isLiveBoost">
          <div class="qi-tip">
            快速激活素材，支持在设定的时间段、对素材投入特定预算进行探索。
            <span class="qi-tip__link">查看素材追投原理</span>
          </div>

          <el-form label-position="top" class="qi-form">
            <el-form-item label="追投方式">
              <el-radio-group v-model="mode">
                <el-radio-button value="scale">放量追投</el-radio-button>
                <el-radio-button value="cost">控成本追投</el-radio-button>
              </el-radio-group>
            </el-form-item>

            <el-form-item v-if="targetType === 'video'" class="qi-materials">
              <template #label>
                <div class="qi-materials__head">
                  <span>追投素材</span>
                  <span class="qi-materials__count">已添加：{{ quickMaterials.length }}/{{ MAX_MATERIALS }}</span>
                </div>
              </template>
              <div class="qi-materials__bar">
                <el-button size="small" :disabled="quickMaterials.length >= MAX_MATERIALS" @click="openPicker">
                  + 添加视频
                </el-button>
              </div>
              <div v-if="quickMaterials.length" class="qi-cards">
                <div v-for="item in quickMaterials" :key="item.materialId" class="qi-card">
                  <MaterialCover
                    v-if="!item.coverUrl"
                    :advertiser-id="account?.advertiserId"
                    :material-id="item.materialId"
                    :size="32"
                    :radius="4"
                  />
                  <img v-else :src="item.coverUrl" class="qi-card__cover" alt="" />
                  <div class="qi-card__text">
                    <div class="qi-card__title" :title="item.title || '未命名素材'">
                      {{ item.title || '未命名素材' }}
                    </div>
                    <div class="qi-card__id" :title="`素材ID: ${item.materialId}`">
                      素材ID: {{ item.materialId }}
                    </div>
                  </div>
                  <el-button link type="danger" class="qi-card__del" @click="removeQuick(item)">
                    移除
                  </el-button>
                </div>
              </div>
              <div v-else class="qi-materials__empty">还没有添加视频，点击「+ 添加视频」从允许追投的全域在投视频中选择</div>
            </el-form-item>

            <div v-else class="qi-screen">将对「直播间画面」发起追投，不需要选择短视频素材。</div>

            <el-form-item v-if="mode === 'cost'" label="优化目标">
              <el-radio-group v-model="costTarget">
                <el-radio-button value="roi">综合营销ROI</el-radio-button>
                <el-radio-button value="bid">直播间成交</el-radio-button>
              </el-radio-group>
            </el-form-item>

            <el-form-item v-if="mode === 'cost' && costTarget === 'roi'" label="综合营销ROI目标">
              <el-input-number
                v-model="roiTarget"
                :min="0.01"
                :max="100"
                :step="0.1"
                :precision="2"
                controls-position="right"
              />
              <div class="qi-hint">
                综合营销ROI = 净成交金额 ÷ 整体消耗。建议不低于账户近 7 天综合营销ROI。
              </div>
            </el-form-item>

            <el-form-item v-if="mode === 'cost' && costTarget === 'bid'" label="成交出价（元/成交）">
              <el-input-number
                v-model="targetValue"
                :min="0.01"
                :max="10000"
                :step="1"
                :precision="2"
                controls-position="right"
              />
              <div class="qi-hint">
                平台建议预算不低于成交出价的 5~10 倍（仅建议，不拦截提交，最终以平台校验为准）。
              </div>
            </el-form-item>

            <el-form-item v-if="mode === 'cost'" label="定向人群">
              <div class="qi-inline">
                <span class="muted qi-audience__summary">{{ audienceSummary }}</span>
                <el-button size="small" @click="openAudience">+ 设置定向</el-button>
                <el-button v-if="hasAudience" link type="primary" @click="clearAudience">清空</el-button>
              </div>
              <div class="qi-hint">
                支持地域、性别、年龄、抖音达人（行为 + 天数 + 分类/账号）；新客与抖音号粉丝开放接口不支持。
              </div>
            </el-form-item>

            <el-form-item label="调控总预算">
              <div class="qi-inline">
                <el-input-number
                  v-model="budget"
                  :min="100"
                  :max="1000000"
                  :step="100"
                  :precision="2"
                  controls-position="right"
                  placeholder="100 元起"
                />
                <span class="qi-unit">元</span>
              </div>
              <div class="qi-hint">
                调控预算为额外追加的独立预算，平台允许 100 元起。初期建议小预算尝试。「放量追投」不支持成本保障，预算越高ROI下降风险越大，请合理设置
              </div>
            </el-form-item>

            <el-form-item v-if="mode === 'scale'" label="调控时长">
              <div class="qi-inline">
                <el-input-number
                  v-model="duration"
                  :min="0.5"
                  :max="24"
                  :step="0.5"
                  :precision="1"
                  controls-position="right"
                  placeholder="请输入"
                />
                <span class="qi-unit">小时</span>
              </div>
              <div class="qi-hint">平台限制 0.5~24 小时，步进 0.5 小时。有起量需求时，建议提前 10 分钟创建任务</div>
            </el-form-item>
            <div v-else class="qi-hint qi-hint--block">
              控成本追投长期投放，平台不支持自定义调控时长
            </div>

            <el-form-item label="任务名称">
              <el-input v-model="taskName" maxlength="50" show-word-limit placeholder="请输入任务名称" />
            </el-form-item>
          </el-form>

          <!-- 定向人群：与官方「设置定向」一致，独立子页；确定后才写回 -->
          <el-dialog
            v-model="audienceVisible"
            title="定向人群"
            width="780px"
            append-to-body
            class="qi-audience-dialog"
          >
            <AudienceTargeting :audience="audienceDraft" :advertiser-id="account?.advertiserId || ''" />
            <template #footer>
              <el-button @click="audienceVisible = false">取消</el-button>
              <el-button type="primary" @click="confirmAudience">确定</el-button>
            </template>
          </el-dialog>

          <div class="boost__actions">
            <el-button :disabled="previewLoading" @click="emit('update:modelValue', false)">取消</el-button>
            <el-button type="primary" :loading="previewLoading" @click="handlePreview">
              {{ previewLoading ? `提交中… ${submitElapsed}s` : '提交' }}
            </el-button>
          </div>
          <div v-if="previewLoading" class="qi-hint">
            已提交后端处理，平台限流时可能需要 1–3 分钟，请勿重复点击；等待超时会自动回查是否已创建。
          </div>
        </template>

        <!-- 商品调控任务：对齐千川「新建调控任务」——工具卡片可切换、预算默认空、任务名带工具+时间 -->
        <template v-else-if="isQuickProduct">
          <div class="qt-tools">
            <div class="qt-tools__title">调控工具</div>
            <div class="qt-tools__grid">
              <button
                v-for="tool in QUICK_TOOLS"
                :key="tool.key"
                type="button"
                class="qt-tool"
                :class="{
                  'is-active': productTool === tool.key,
                  'is-disabled': tool.disabled,
                }"
                :disabled="tool.disabled"
                @click="selectQuickTool(tool.key)"
              >
                <span class="qt-tool__head">
                  <el-icon class="qt-tool__icon"><component :is="tool.icon" /></el-icon>
                  <span class="qt-tool__name">{{ tool.title }}</span>
                </span>
                <span class="qt-tool__desc">{{ tool.desc }}</span>
                <el-popover
                  v-if="!tool.disabled"
                  placement="bottom-start"
                  :width="300"
                  trigger="hover"
                  :content="tool.principle"
                >
                  <template #reference>
                    <span class="qt-tool__link" @click.stop>查看{{ tool.short }}原理</span>
                  </template>
                </el-popover>
                <span v-else class="qt-tool__link is-disabled">查看{{ tool.short }}原理</span>
              </button>
            </div>
          </div>

          <el-form label-position="top" class="qi-form qt-form">
            <el-form-item v-if="productTool === 'material'" class="qi-materials">
              <template #label>
                <span class="qt-label">追投素材</span>
              </template>
              <div class="qi-materials__bar">
                <el-button
                  size="small"
                  :disabled="quickMaterials.length >= MAX_MATERIALS"
                  @click="productPickerVisible = true"
                >
                  + 添加视频
                </el-button>
                <span class="qi-materials__count">已添加：{{ quickMaterials.length }}/{{ MAX_MATERIALS }}</span>
              </div>
              <div v-if="quickMaterials.length" class="qi-cards">
                <div v-for="item in quickMaterials" :key="item.materialId" class="qi-card">
                  <MaterialCover
                    v-if="!item.coverUrl"
                    :advertiser-id="account?.advertiserId"
                    :material-id="item.materialId"
                    :size="32"
                    :radius="4"
                  />
                  <img v-else :src="item.coverUrl" class="qi-card__cover" alt="" />
                  <div class="qi-card__text">
                    <div class="qi-card__title" :title="item.title || '未命名素材'">
                      {{ item.title || '未命名素材' }}
                    </div>
                    <div class="qi-card__id" :title="`素材ID: ${item.materialId}`">
                      素材ID: {{ item.materialId }}
                    </div>
                  </div>
                  <el-button link type="danger" class="qi-card__del" @click="removeQuick(item)">
                    移除
                  </el-button>
                </div>
              </div>
              <div v-else class="qt-empty">
                <el-icon class="qt-empty__icon"><VideoCamera /></el-icon>
                <span>暂无视频，点击上方按钮添加视频</span>
              </div>
            </el-form-item>

            <el-form-item label="调控预算(元)">
              <div class="qt-field">
                <el-input-number
                  v-model="budget"
                  :min="100"
                  :max="1000000"
                  :step="100"
                  :precision="2"
                  :controls="false"
                  placeholder="请输入"
                  class="qt-field__input"
                />
                <span class="qt-field__unit">元</span>
              </div>
              <div class="qi-hint">
                调控预算为额外追加的独立预算，调控预算越高ROI下降风险越大，且不支持成本保障，请合理设置
              </div>
            </el-form-item>

            <el-form-item label="调控时长">
              <div class="qt-field qt-field--stepper">
                <button type="button" class="qt-step" @click="stepDuration(-0.5)">−</button>
                <el-input-number
                  v-model="duration"
                  :min="0.5"
                  :max="24"
                  :step="0.5"
                  :precision="1"
                  :controls="false"
                  placeholder="请输入"
                  class="qt-field__input"
                />
                <button type="button" class="qt-step" @click="stepDuration(0.5)">+</button>
                <span class="qt-field__unit">小时</span>
              </div>
              <div class="qi-hint">可设范围0.5-24小时。注意：有起量需求时，建议提前10分钟创建任务</div>
            </el-form-item>

            <el-form-item label="任务名称">
              <el-input
                v-model="taskName"
                maxlength="50"
                show-word-limit
                placeholder="请输入任务名称"
                class="qt-field qt-field--name"
                @input="taskNameTouched = true"
              />
            </el-form-item>
          </el-form>

          <div class="boost__actions">
            <span class="muted boost__hint">
              {{ productSubmitReason || '参数已齐全，可生成调控预览' }}
            </span>
            <el-button
              type="primary"
              :loading="previewLoading"
              :disabled="!productCanSubmit"
              @click="handlePreview"
            >
              生成调控预览
            </el-button>
          </div>

          <LiveVideoPicker
            v-model="productPickerVisible"
            scope="product"
            :advertiser-id="account?.advertiserId"
            :plan-id="planId"
            :selected="quickMaterials"
            :max="MAX_MATERIALS"
            @confirm="applyPicked"
          />
        </template>

        <!-- 商品侧：沿用原有素材表 / 计划级调控 -->
        <template v-else>
          <template v-if="needsMaterial">
            <div class="boost__filters">
              <el-form label-position="top" size="default" class="boost__form">
                <el-form-item label="按标签圈选">
                  <el-radio-group v-model="tag">
                    <el-radio-button value="">全部</el-radio-button>
                    <el-radio-button v-for="item in CREATIVE_TAGS" :key="item" :value="item">
                      {{ item }}
                    </el-radio-button>
                  </el-radio-group>
                </el-form-item>
                <el-form-item label="按 ROI 筛选">
                  <div class="boost__threshold">
                    <el-switch v-model="useRoiFilter" active-text="启用" />
                    <template v-if="useRoiFilter">
                      <span class="muted">≥ 账户均值 ×</span>
                      <el-input-number v-model="ratio" :min="0.5" :max="3" :step="0.1" size="small" />
                      <span class="muted">（均值 {{ avgRoiText }}）</span>
                    </template>
                  </div>
                </el-form-item>
              </el-form>
              <div class="boost__count">
                候选 <b>{{ filteredItems.length }}</b> 个<template v-if="lockedCount">
                  （其中 <b class="is-over">{{ lockedCount }}</b> 个不可调控）</template> · 已选
                <b :class="{ 'is-over': selectedIds.length > MAX_MATERIALS }">{{ selectedIds.length }}</b>
                / {{ MAX_MATERIALS }} · 素材来自实时榜（当前小时桶，未结算）
              </div>
            </div>

            <el-table
              ref="tableRef"
              :data="filteredItems"
              row-key="creativeId"
              size="small"
              max-height="300"
              @selection-change="handleSelection"
            >
              <el-table-column type="selection" width="44" :selectable="isSelectable" reserve-selection />
              <el-table-column label="素材" min-width="220">
                <template #default="{ row }">
                  <div class="boost__name">
                    <span>
                      {{ row.name }}
                      <el-tag
                        v-if="isBoosting(row.creativeId)"
                        size="small"
                        type="success"
                        effect="light"
                        class="boost__boosting"
                      >
                        追投中
                      </el-tag>
                      <el-tooltip
                        v-if="row.adjustable === false"
                        :content="lockReason(row)"
                        placement="top"
                        :show-after="120"
                      >
                        <el-tag size="small" type="warning" effect="plain" class="boost__locked">
                          不可调控
                        </el-tag>
                      </el-tooltip>
                    </span>
                    <span class="mono muted">{{ row.creativeId }} · 视频</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="标签" width="90">
                <template #default="{ row }">
                  <el-tag size="small" effect="plain">{{ row.tags || '未标注' }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="消耗" width="110" align="right">
                <template #default="{ row }"><span class="num">{{ formatMoneyOrDash(row.cost, 2) }}</span></template>
              </el-table-column>
              <el-table-column label="整体成交" width="120" align="right">
                <template #default="{ row }">
                  <span class="num" :class="{ muted: row.revenue === null }">
                    {{ formatMoneyOrDash(row.revenue, 2) }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="净成交ROI" width="104" align="right">
                <template #default="{ row }">
                  <span class="num" :class="{ muted: row.roi === null }">{{ formatRoiOrDash(row.roi) }}</span>
                </template>
              </el-table-column>
            </el-table>
          </template>

          <div class="boost__config">
            <el-form label-position="top" size="default">
              <el-form-item label="调控预算（元）">
                <el-input-number v-model="budget" :min="100" :max="1000000" :step="100" :precision="2" />
                <span class="muted boost__hint">追投预算独立于主计划，不占主计划日预算；平台允许 100 元起</span>
              </el-form-item>
              <el-form-item v-if="showDuration" label="调控时长（小时）">
                <el-input-number
                  v-model="duration"
                  :min="0.5"
                  :max="24"
                  :step="0.5"
                  :precision="1"
                  controls-position="right"
                  placeholder="请输入 0.5~24"
                />
                <div class="muted boost__hint boost__hint--block">平台限制 0.5~24 小时，步进 0.5 小时</div>
              </el-form-item>
              <el-form-item v-if="isOneClick" label="任务名称">
                <el-input v-model="taskName" maxlength="50" show-word-limit />
              </el-form-item>
            </el-form>
          </div>

          <div class="boost__actions">
            <span class="muted boost__hint">
              <template v-if="needsMaterial">图片素材不可追投，已在勾选时禁用</template>
              <template v-else>计划级调控，不按素材执行</template>
            </span>
            <el-button type="primary" :loading="previewLoading" @click="handlePreview">
              生成调控预览
            </el-button>
          </div>
        </template>
      </template>

      <template v-else>
        <el-alert
          v-if="preview.realExecute"
          type="error"
          :closable="false"
          show-icon
          class="boost__notice"
          title="本次将真实调用千川写接口"
          :description="`将调用 ${(preview.calls || []).length} 次 ${preview.apiPath || 'control_task/create'}，产生真实消耗。`"
        />

        <el-descriptions :column="4" border size="small" class="boost__summary">
          <el-descriptions-item label="账户">{{ preview.advertiserName }}</el-descriptions-item>
          <el-descriptions-item label="调控类型">{{ preview.controlTypeLabel }}</el-descriptions-item>
          <el-descriptions-item label="方式">{{ preview.modeLabel }}</el-descriptions-item>
          <el-descriptions-item label="对象">
            {{ preview.targetType === 'live_screen' ? '直播间画面' : preview.planId ? preview.planName || preview.planId : '短视频素材' }}
          </el-descriptions-item>
          <el-descriptions-item label="预算">¥{{ formatMoney(preview.budget) }}</el-descriptions-item>
          <el-descriptions-item label="时长">
            {{ preview.duration ? `${preview.duration} 小时` : '长期投放' }}
          </el-descriptions-item>
          <el-descriptions-item label="目标">
            {{ preview.targetValue ?? '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="可执行 / 阻断">
            {{ preview.validCount }} / {{ preview.blockedCount }}
          </el-descriptions-item>
          <el-descriptions-item label="调用接口" :span="2">
            <span class="mono boost__api">{{ preview.apiPath || '—' }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="计划状态">{{ preview.planStatus || '未探测' }}</el-descriptions-item>
          <el-descriptions-item label="计划日预算">
            {{ preview.planBudget != null ? `¥${formatMoney(preview.planBudget)}` : '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="账户余额">
            {{ preview.balance != null ? `¥${formatMoney(preview.balance)}` : '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="在投调控任务" :span="3">
            {{ preview.activeTaskCount != null ? `${preview.activeTaskCount} / ${preview.activeTaskLimit}` : '—' }}
          </el-descriptions-item>
        </el-descriptions>

        <el-alert
          v-if="preview.blockers?.length"
          type="error"
          :closable="false"
          show-icon
          class="boost__notice"
          title="硬校验未通过，不能执行"
        >
          <ul class="boost__list">
            <li v-for="item in preview.blockers" :key="item">{{ item }}</li>
          </ul>
        </el-alert>
        <el-alert
          v-if="preview.warnings?.length"
          type="warning"
          :closable="false"
          show-icon
          class="boost__notice"
          title="执行前请留意"
        >
          <ul class="boost__list">
            <li v-for="item in preview.warnings" :key="item">{{ item }}</li>
          </ul>
        </el-alert>

        <div class="boost__section-title">执行计划（逐条调用）</div>
        <el-table :data="preview.calls || []" size="small" max-height="240" class="boost__calls">
          <el-table-column label="接口" min-width="230">
            <template #default="{ row }"><span class="mono boost__api">{{ row.api }}</span></template>
          </el-table-column>
          <el-table-column label="计划" min-width="170">
            <template #default="{ row }">
              <span>{{ row.planName || '—' }}</span>
              <span class="mono muted boost__id">{{ row.planId }}</span>
            </template>
          </el-table-column>
          <el-table-column label="素材" width="70" align="right">
            <template #default="{ row }">{{ row.materialCount }}</template>
          </el-table-column>
          <el-table-column label="请求参数" min-width="300">
            <template #default="{ row }">
              <el-tooltip :content="paramsJson(row.params)" placement="top">
                <span class="mono boost__params">{{ paramsText(row.params) }}</span>
              </el-tooltip>
            </template>
          </el-table-column>
        </el-table>

        <el-table :data="preview.items" size="small" max-height="240" class="boost__items">
          <el-table-column label="对象" min-width="200">
            <template #default="{ row }">
              <span>{{ row.name }}</span>
              <span class="mono muted boost__id">{{ row.creativeId }}</span>
            </template>
          </el-table-column>
          <el-table-column label="净成交ROI" width="104" align="right">
            <template #default="{ row }">{{ formatRoiOrDash(row.roi) }}</template>
          </el-table-column>
          <el-table-column label="结果" width="260">
            <template #default="{ row }">
              <el-tag :type="row.status === 'valid' ? 'success' : 'danger'" size="small" effect="light">
                {{ row.status === 'valid' ? '可执行' : '已阻断' }}
              </el-tag>
              <span class="muted boost__id">{{ row.reason || '—' }}</span>
            </template>
          </el-table-column>
        </el-table>

        <p class="muted boost__hint">{{ preview.executorNotice }}</p>

        <div v-if="preview.realExecute" class="boost__confirm">
          <el-checkbox v-model="confirmed">
            我已核对接口、计划与参数，确认执行并接受真实消耗
          </el-checkbox>
        </div>

        <div class="boost__actions">
          <el-button :disabled="executing" @click="step = 1">返回修改</el-button>
          <el-button
            type="primary"
            :loading="executing"
            :disabled="hasBlockers || (preview.realExecute && !confirmed)"
            @click="handleExecute"
          >
            {{ executing ? `提交中… ${submitElapsed}s` : executeLabel }}
          </el-button>
        </div>
        <div v-if="executing" class="qi-hint">
          已提交后端处理，平台限流时可能需要 1–3 分钟，请勿重复点击；等待超时会自动回查是否已创建。
        </div>
      </template>
    </div>

    <!-- 添加视频选择器：与「直播视频素材」面板同一份全量可追投库 -->
    <LiveVideoPicker
      v-model="pickerVisible"
      :advertiser-id="account?.advertiserId"
      :plan-id="planId"
      :selected="quickMaterials"
      :max="MAX_MATERIALS"
      @confirm="applyPicked"
    />
  </el-dialog>
</template>

<script setup>
import { computed, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Lightning, Search, VideoCamera } from '@element-plus/icons-vue'

import { executeBoost, fetchBoostRequest, previewBoost } from '@/api/modules/batch'
import { describeApiError } from '@/api/request'
import { fetchMaterialRank, fetchSystemMeta } from '@/api/modules/ops'
import MaterialCover from '@/components/common/MaterialCover.vue'
import AudienceTargeting from '@/components/batch/AudienceTargeting.vue'
import LiveVideoPicker from '@/components/batch/LiveVideoPicker.vue'
import { CREATIVE_TAGS } from '@/constants'
import { formatMoney, formatMoneyOrDash, formatRoi, formatRoiOrDash } from '@/utils/format'

const MAX_MATERIALS = 20
// 官方 create 接口：一键起量起量探索目标实测只接受这两个值
const EXTERNAL_ACTIONS = [
  { value: 'AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY', label: '直播间成交' },
  { value: 'AD_CONVERT_TYPE_LIVE_HEAT', label: '直播间人气' },
]

const CONTROL_TITLE = {
  live_boost: '快速激活素材',
  product_boost: '商品 · 素材追投（等同放量追投）',
  product_oneclick: '商品 · 一键起量',
  product_search_first: '商品 · 搜索抢首屏',
}

// 千川「新建调控任务」三种工具；搜索抢首屏无开放平台写接口，卡片置灰不可选
const QUICK_TOOLS = [
  {
    key: 'oneclick',
    title: '一键起量',
    short: '起量',
    icon: Lightning,
    desc: '对指定计划额外付出预算追加投放，系统将在指定时长及预算内，额外探索流量。',
    principle:
      '在计划原有预算之外追加一笔独立预算，由系统把预算集中投给更容易起量的时段与人群，加速跑量；不修改主计划预算与出价。',
  },
  {
    key: 'material',
    title: '素材追投',
    short: '素材追投',
    icon: VideoCamera,
    desc: '对指定素材额外付出预算追加投放（支持多素材同时追投），系统将在指定时长及预算内，额外探索流量。',
    principle:
      '只对选中的挂车短视频追加独立预算，不改主计划的预算与出价，适合给已验证的爆量素材延长生命周期、放大成交。',
  },
  {
    key: 'search',
    title: '搜索抢首屏',
    short: '抢首屏',
    icon: Search,
    desc: '开启抢首屏工具后，系统将为你探索更多搜索首屏曝光，获取更多优质流量。',
    principle: '需在千川后台开启「搜索抢首屏」工具；开放平台暂未提供对应写接口，本系统暂不可用。',
    disabled: true,
  },
]

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  account: { type: Object, default: null },
  // 直播追投 / 商品素材追投 / 商品一键起量 / 商品搜索抢首屏
  controlType: { type: String, default: 'live_boost' },
  planId: { type: String, default: '' },
  planName: { type: String, default: '' },
  // 当前计划下「调控中」任务已关联的素材，用于标记「追投中」
  activeMaterialIds: { type: Array, default: () => [] },
  // 列表里点「追投」/ 批量追投时带入的目标类型与素材：单行 = 1 个，多选 = N 个
  initialTargetType: { type: String, default: 'video' },
  initialMaterials: { type: Array, default: () => [] },
  // 商品素材追投：新建任务弹窗，只有放量，不出现控本/ROI 目标
  quickProduct: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'executed'])

const loading = ref(false)
const previewLoading = ref(false)
const executing = ref(false)
const step = ref(1)
const items = ref([])
const tag = ref('')
// 实时榜是当前小时桶，整点后大量素材 ROI 还是 0，默认不按 ROI 过滤，避免把候选筛空
const useRoiFilter = ref(false)
const ratio = ref(1)
// 控成本追投的人群定向：与自动规则页共用 AudienceTargeting，字段/校验保持一致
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

const cloneAudience = (source) => ({
  ...emptyAudience(),
  ...JSON.parse(JSON.stringify(source || {})),
})

// 与后端 clean_audience 同一套字段：全空返回 {}，请求时不带 audience
const normalizedAudience = (source) => {
  const out = {}
  if (!source) return out
  if (source.gender) out.gender = source.gender
  if (source.age?.length) out.age = [...source.age]
  if (source.awemeFanBehaviors?.length) {
    out.awemeFanBehaviors = [...source.awemeFanBehaviors]
    if (source.awemeFanBehaviorsDays) out.awemeFanBehaviorsDays = source.awemeFanBehaviorsDays
  }
  if (source.awemeFanCategories?.length) {
    out.awemeFanCategories = source.awemeFanCategories.map((item) => Number(item))
  }
  if (source.awemeFanAccounts?.length) {
    out.awemeFanAccounts = source.awemeFanAccounts.map((item) => Number(item))
  }
  if (source.locationType) out.locationType = source.locationType
  if (source.district && source.district !== 'NONE') out.district = source.district
  const city = (source.city || [])
    .map((item) => Number(item))
    .filter((item) => Number.isFinite(item) && item > 0)
  if (city.length) out.city = city
  if (source.districtType) out.districtType = true
  return out
}

const audience = reactive(emptyAudience())
const audienceDraft = reactive(emptyAudience())
const audienceVisible = ref(false)

const hasAudience = computed(() => Object.keys(normalizedAudience(audience)).length > 0)

const audienceSummary = computed(() => {
  const parts = []
  if (audience.gender) parts.push('性别')
  if (audience.age.length) parts.push(`年龄 ${audience.age.length} 项`)
  if (audience.awemeFanBehaviors.length) {
    parts.push(`达人行为 ${audience.awemeFanBehaviors.length} 项`)
  }
  if (audience.city.length) {
    parts.push(`${audience.districtType ? '排除' : '定向'} ${audience.city.length} 个地区`)
  }
  if (audience.awemeFanCategories.length) parts.push(`类目 ${audience.awemeFanCategories.length} 个`)
  if (audience.awemeFanAccounts.length) parts.push(`达人 ${audience.awemeFanAccounts.length} 位`)
  return parts.length ? parts.join('；') : '不限（未设置定向）'
})

const openAudience = () => {
  Object.assign(audienceDraft, cloneAudience(audience))
  audienceVisible.value = true
}

const confirmAudience = () => {
  // 确定才写回，取消直接丢弃草稿
  Object.assign(audience, cloneAudience(audienceDraft))
  audienceVisible.value = false
}

const clearAudience = () => {
  Object.assign(audience, emptyAudience())
}

const mode = ref('scale')
// 控成本追投优化目标：roi=综合营销ROI（净成交ROI），bid=直播间成交（成交出价）
const costTarget = ref('roi')
const roiTarget = ref(null)
const targetType = ref('video')
const targetValue = ref(null)
const budget = ref(1000)
const duration = ref(2)
const externalAction = ref(EXTERNAL_ACTIONS[0].value)
const confirmed = ref(false)
// 真实执行开关来自后端 BOOST_REAL_EXECUTE，打开时界面必须醒目标识
const realExecute = ref(false)
const selectedIds = ref([])
const preview = ref(null)
const tableRef = ref(null)

// 快速激活素材：已添加素材 + 任务名
const quickMaterials = ref([])
const taskName = ref('')
// 商品调控任务：工具可在弹窗内切换（一键起量 / 素材追投），初始值来自点击的按钮
const productTool = ref('material')
const quickControlType = computed(() =>
  productTool.value === 'oneclick' ? 'product_oneclick' : 'product_boost',
)
// 用户手动改过任务名后，切换工具不再覆盖
const taskNameTouched = ref(false)
const productPickerVisible = ref(false)

// 添加视频选择器
const pickerVisible = ref(false)

// 提交防重：同一批提交复用同一个 requestId，后端据此只建一批；
// 超时后按 requestId 回查，不再让用户「没反应就再点一次」。
const submitElapsed = ref(0)
const requestId = ref('')
const submitSignature = ref('')
let elapsedTimer = null

const isLiveBoost = computed(() => props.controlType === 'live_boost')
const isProductBoost = computed(() => props.controlType === 'product_boost')
const isOneClick = computed(() => props.controlType === 'product_oneclick')
const isQuickProduct = computed(
  () => props.quickProduct && (isProductBoost.value || isOneClick.value),
)
const needsMaterial = computed(() =>
  isQuickProduct.value ? quickControlType.value === 'product_boost' : isProductBoost.value,
)
const showDuration = computed(() => !isLiveBoost.value && (isProductBoost.value || isOneClick.value))
const paramsUnconfirmed = computed(
  () => ['product_oneclick', 'product_search_first'].includes(props.controlType),
)
const hasBlockers = computed(() => Boolean(preview.value?.blockers?.length))
const executeLabel = computed(() => {
  const base = isLiveBoost.value
    ? `确认执行（${quickMaterials.value.length || 1} 个素材）`
    : needsMaterial.value
      ? `确认执行（${preview.value?.validCount || 0} 个素材）`
      : '确认执行（计划级调控）'
  return preview.value?.realExecute ? `${base} · 真实下单` : base
})
const dialogTitle = computed(() =>
  isQuickProduct.value ? '新建调控任务' : CONTROL_TITLE[props.controlType] || '调控任务',
)
const noticeText = computed(() =>
  [
    isLiveBoost.value ? '单次最多 20 个视频素材，或 1 个直播间画面' : '单次最多 20 个视频素材',
    showDuration.value ? '调控时长 0.5~24 小时' : '',
    '追投预算独立于主计划，不占主计划日预算',
    `当前执行器：${executorLabel.value}`,
  ]
    .filter(Boolean)
    .join(' · '),
)

const executorLabel = computed(() =>
  realExecute.value ? '真实执行器（调用千川 control_task/create）' : '模拟执行器（不调用千川写接口）',
)
const productSubmitReason = computed(() => {
  if (needsMaterial.value) {
    if (!quickMaterials.value.length) return '请先添加至少 1 个视频'
    if (quickMaterials.value.length > MAX_MATERIALS) {
      return `单次最多 ${MAX_MATERIALS} 个视频，请减少选择`
    }
  }
  if (budget.value === null || budget.value === undefined || budget.value === '') {
    return '请填写调控预算'
  }
  if (Number(budget.value) < 100) return '调控预算不能低于 100 元'
  if (duration.value === null || duration.value === undefined || duration.value === '') {
    return '请填写调控时长（0.5~24 小时）'
  }
  if (!(duration.value >= 0.5 && duration.value <= 24)) {
    return `调控时长需在 0.5~24 小时之间（当前 ${duration.value} 小时）`
  }
  if (Math.abs(duration.value * 2 - Math.round(duration.value * 2)) > 1e-6) {
    return `调控时长需为 0.5 小时的整数倍（当前 ${duration.value} 小时）`
  }
  if (!taskName.value.trim()) return '请填写任务名称'
  return ''
})
const productCanSubmit = computed(() => !productSubmitReason.value)
const avgRoi = computed(() => {
  // 直接用净成交/消耗算账户均值；不能用 roi 的简单平均，小额消耗素材会被放大
  const valid = items.value.filter((item) => typeof item.roi === 'number')
  const totalCost = valid.reduce((sum, item) => sum + (Number(item.cost) || 0), 0)
  if (!valid.length) return null
  if (!totalCost) return valid.reduce((sum, item) => sum + item.roi, 0) / valid.length
  const totalSettle = valid.reduce((sum, item) => sum + (Number(item.settleAmount) || 0), 0)
  return totalSettle / totalCost
})
const avgRoiText = computed(() => (avgRoi.value === null ? '—' : formatRoi(avgRoi.value)))
const filteredItems = computed(() =>
  items.value.filter((item) => {
    if (tag.value && !(item.tags || '').split(',').includes(tag.value)) return false
    if (useRoiFilter.value) {
      if (typeof item.roi !== 'number') return false
      if (avgRoi.value !== null && item.roi < avgRoi.value * ratio.value) return false
    }
    return true
  })
)

const lockedCount = computed(() => filteredItems.value.filter((item) => item.adjustable === false).length)

const isSelectable = (row) => row.materialType === 'video' && row.adjustable !== false
const lockReason = (row) => {
  if (row.inPlan === false) {
    return '未加入全域投放：全域会自动测并产生消耗，但不能追投；请先在千川「我的视频」里手动加入全域投放'
  }
  if (row.adjustable === false) {
    return `已加入投放但当前不可调控（${row.statusLabel || '不可投'}）`
  }
  return ''
}
const isBoosting = (materialId) => props.activeMaterialIds.includes(String(materialId))

const handleSelection = (rows) => {
  selectedIds.value = rows.map((item) => item.creativeId)
  if (rows.length > MAX_MATERIALS) {
    ElMessage.warning(`单次最多 ${MAX_MATERIALS} 个素材，请减少勾选`)
  }
}

const pad2 = (value) => String(value).padStart(2, '0')
// 千川默认任务名：20261212_一键起量_23:21:16（点击的按钮 + 点击时间）
const defaultTaskName = (toolLabel = '素材追投') => {
  const now = new Date()
  return `${now.getFullYear()}${pad2(now.getMonth() + 1)}${pad2(now.getDate())}_${toolLabel}_${pad2(now.getHours())}:${pad2(now.getMinutes())}:${pad2(now.getSeconds())}`
}

const QUICK_TOOL_LABELS = { oneclick: '一键起量', material: '素材追投' }
const quickToolLabel = (key) => QUICK_TOOL_LABELS[key] || '素材追投'

// 切换工具：任务名按「新工具 + 切换时间」重算，用户手改过则不覆盖
const selectQuickTool = (key) => {
  if (key === productTool.value) return
  const tool = QUICK_TOOLS.find((item) => item.key === key)
  if (!tool || tool.disabled) return
  productTool.value = key
  if (!taskNameTouched.value) taskName.value = defaultTaskName(quickToolLabel(key))
}

// 时长步进：千川用 − / 输入框 / + 三段式，空值点 + 直接落到 0.5
const stepDuration = (delta) => {
  const current = Number(duration.value) || 0
  const next = Math.min(24, Math.max(0.5, Math.round((current + delta) * 2) / 2))
  duration.value = next
}

const newRequestId = () => {
  if (window.crypto?.randomUUID) return window.crypto.randomUUID()
  return `boost-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

const stopElapsed = () => {
  if (elapsedTimer) {
    clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

const startElapsed = () => {
  stopElapsed()
  submitElapsed.value = 0
  elapsedTimer = window.setInterval(() => {
    submitElapsed.value += 1
  }, 1000)
}

onUnmounted(stopElapsed)

// 参数变了就换新的幂等键，避免回查到上一组参数的批次
const ensureRequestId = (body) => {
  const signature = JSON.stringify(body)
  if (!requestId.value || signature !== submitSignature.value) {
    requestId.value = newRequestId()
    submitSignature.value = signature
  }
  return requestId.value
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// 超时/断网时后端可能已经受理：按幂等键回查，明确区分「已提交成功」和「失败」
const recoverUnknownSubmit = async () => {
  const pendingId = requestId.value
  ElMessage.warning('提交等待超时，正在核对是否已创建调控任务…')
  for (let attempt = 0; attempt < 4; attempt += 1) {
    if (attempt) await sleep(2000)
    try {
      const data = await fetchBoostRequest(pendingId)
      if (data?.job) {
        finishSubmitted(data.job)
        return
      }
    } catch (error) {
      // 回查本身失败时继续下一轮，不把「查不到」当成「没建」
    }
  }
  ElMessage.warning(
    '暂未查到批次，可能仍在排队：请勿重复提交，稍后可在「最近批次」核对。再次点击提交也只会创建一条任务。',
  )
}

const handleOpen = async () => {
  step.value = 1
  selectedIds.value = []
  preview.value = null
  confirmed.value = false
  mode.value = 'scale'
  costTarget.value = 'roi'
  roiTarget.value = null
  Object.assign(audience, emptyAudience())
  targetType.value = props.initialTargetType || 'video'
  quickMaterials.value = []
  requestId.value = ''
  submitSignature.value = ''
  stopElapsed()
  if (isLiveBoost.value) {
    budget.value = null
    // 新建任务不预填时长（官方默认空），只有调控中的任务编辑才带出已有值
    duration.value = null
    taskName.value = defaultTaskName()
  } else if (isQuickProduct.value) {
    // 商品调控任务：预算/时长必须手填，任务名按「点击的按钮 + 点击时间」生成
    budget.value = null
    duration.value = null
    productTool.value = isOneClick.value ? 'oneclick' : 'material'
    taskNameTouched.value = false
    taskName.value = defaultTaskName(quickToolLabel(productTool.value))
    productPickerVisible.value = false
  } else {
    budget.value = 1000
    duration.value = null
  }
  loadMeta()
  if (isLiveBoost.value && targetType.value === 'video') applyInitialMaterials()
  if (!isLiveBoost.value && needsMaterial.value && !isQuickProduct.value) await loadMaterials()
}

// 单行追投 = 预填 1 个；批量追投 = 预填 N 个。素材来源已在列表按直播域过滤，后端提交前还会再校验
const applyInitialMaterials = () => {
  quickMaterials.value = (props.initialMaterials || [])
    .filter((item) => item?.materialId)
    .slice(0, MAX_MATERIALS)
    .map((item) => ({
      materialId: String(item.materialId),
      title: item.name || item.title || '',
      coverUrl: item.coverUrl || '',
    }))
}

const removeQuick = (item) => {
  quickMaterials.value = quickMaterials.value.filter((row) => row.materialId !== item.materialId)
}

const openPicker = () => {
  pickerVisible.value = true
}

// 选择器确认后整体替换已选素材
const applyPicked = (items) => {
  quickMaterials.value = (items || []).slice(0, MAX_MATERIALS).map((item) => ({
    materialId: String(item.materialId),
    title: item.title || '',
    coverUrl: item.coverUrl || '',
  }))
}

const loadMeta = async () => {
  try {
    const meta = await fetchSystemMeta()
    realExecute.value = Boolean(meta?.boostRealExecute)
  } catch (error) {
    // 取不到就按模拟执行展示，避免误以为已开启真实下单
    realExecute.value = false
  }
}

const loadMaterials = async () => {
  if (!props.account) return
  loading.value = true
  step.value = 1
  try {
    // 商品侧候选：只取商品推视频素材，直播素材不再混入
    const data = await fetchMaterialRank({
      advertiserId: props.account.advertiserId,
      sort: 'cost',
      limit: 200,
      sources: 'product',
    })
    if (data.enabled === false) {
      items.value = []
      ElMessage.warning(data.reason || '账户当前未在播，暂时拿不到素材数据')
      return
    }
    items.value = (data.rows || [])
      .filter(
        (row) =>
          row.materialId &&
          row.materialId !== '-' &&
          /^\d+$/.test(String(row.materialId)) &&
          !row.unknownMaterial,
      )
      .map((row) => ({
        creativeId: row.materialId,
        name: row.name || '未命名素材',
        materialType: 'video',
        tags: row.tagList?.map((item) => item.name).join(',') || '',
        cost: row.cost,
        revenue: row.gmv,
        roi: row.roi,
        settleAmount: row.settleAmount,
        inPlan: row.inPlan,
        adjustable: row.adjustable,
        statusLabel: row.materialStatusLabel || '',
      }))
    if (data.error) ElMessage.warning(data.error)
  } catch (error) {
    items.value = []
    ElMessage.error(`素材列表加载失败：${error?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

const payload = () => {
  if (isLiveBoost.value) {
    const materialIds =
      targetType.value === 'video' ? quickMaterials.value.map((item) => item.materialId) : []
    return {
      advertiserId: props.account.advertiserId,
      materialIds,
      mode: targetType.value === 'video' ? mode.value : 'scale',
      targetType: targetType.value,
      budget: budget.value || 0,
      duration: targetType.value === 'video' && mode.value === 'scale' ? duration.value : 0,
      targetValue:
        targetType.value === 'video' && mode.value === 'cost'
          ? costTarget.value === 'roi'
            ? roiTarget.value
            : targetValue.value
          : null,
      costTarget: mode.value === 'cost' ? costTarget.value : undefined,
      audience:
        targetType.value === 'video' && mode.value === 'cost'
          ? normalizedAudience(audience)
          : null,
      controlType: 'live_boost',
      planId: props.planId || '',
      planName: props.planName || '',
      taskName: taskName.value.trim(),
    }
  }
  if (isQuickProduct.value) {
    return {
      advertiserId: props.account.advertiserId,
      materialIds:
        quickControlType.value === 'product_boost'
          ? quickMaterials.value.map((item) => item.materialId).slice(0, MAX_MATERIALS)
          : [],
      mode: 'scale',
      targetType: 'video',
      budget: budget.value,
      duration: duration.value,
      targetValue: null,
      controlType: quickControlType.value,
      planId: props.planId || '',
      planName: props.planName || '',
      taskName: taskName.value.trim(),
    }
  }
  return {
    advertiserId: props.account.advertiserId,
    materialIds: selectedIds.value.slice(0, MAX_MATERIALS),
    mode: 'scale',
    targetType: 'video',
    budget: budget.value,
    duration: showDuration.value ? duration.value : 0,
    targetValue: null,
    controlType: props.controlType,
    planId: props.planId || '',
    planName: props.planName || '',
    externalAction: isOneClick.value ? externalAction.value : '',
  }
}

// 请求参数摘要：完整内容放在 tooltip 里，表格里只展示可读的一行
const paramsText = (params) => {
  if (!params) return '—'
  return Object.entries(params)
    .map(([key, value]) => `${key}=${Array.isArray(value) ? `[${value.length}项]` : JSON.stringify(value)}`)
    .join(' · ')
}
const paramsJson = (params) => (params ? JSON.stringify(params, null, 2) : '')

const validateLive = () => {
  if (targetType.value === 'video') {
    if (!quickMaterials.value.length) {
      ElMessage.warning('请先添加追投素材')
      return false
    }
    if (quickMaterials.value.length > MAX_MATERIALS) {
      ElMessage.warning(`单次最多 ${MAX_MATERIALS} 个素材`)
      return false
    }
  }
  if (!budget.value) {
    ElMessage.warning('请填写调控总预算')
    return false
  }
  if (budget.value < 100) {
    ElMessage.warning('调控预算不能低于 100 元（平台允许 100 元起）')
    return false
  }
  if (targetType.value === 'video' && mode.value === 'cost') {
    if (costTarget.value === 'roi') {
      if (!(roiTarget.value >= 0.01 && roiTarget.value <= 100)) {
        ElMessage.warning('综合营销ROI目标需在 0.01~100 之间')
        return false
      }
    } else {
      if (!targetValue.value) {
        ElMessage.warning('请填写成交出价')
        return false
      }
    }
  }
  if (targetType.value === 'video' && mode.value === 'scale') {
    if (duration.value === null || duration.value === undefined) {
      ElMessage.warning('请填写调控时长（0.5~24 小时，步进 0.5 小时）')
      return false
    }
    if (!(duration.value >= 0.5 && duration.value <= 24)) {
      ElMessage.warning(`调控时长需在 0.5~24 小时之间（当前 ${duration.value} 小时）`)
      return false
    }
    if (Math.abs(duration.value * 2 - Math.round(duration.value * 2)) > 1e-6) {
      ElMessage.warning(`调控时长需为 0.5 小时的整数倍（当前 ${duration.value} 小时）`)
      return false
    }
  }
  if (!taskName.value.trim()) {
    ElMessage.warning('请填写任务名称')
    return false
  }
  return true
}

const handlePreview = async () => {
  if (previewLoading.value) return
  if (isLiveBoost.value) {
    // 视频切片追投：跳过预览/二次确认，提交即调用建单接口
    if (!validateLive()) return
    await submitLiveBoost()
    return
  }
  if (isQuickProduct.value) {
    if (productSubmitReason.value) {
      return ElMessage.warning(productSubmitReason.value)
    }
  } else if (needsMaterial.value) {
    if (!selectedIds.value.length) return ElMessage.warning('请先勾选素材')
    if (selectedIds.value.length > MAX_MATERIALS) {
      return ElMessage.warning(`单次最多 ${MAX_MATERIALS} 个素材`)
    }
  }
  if (!budget.value) return ElMessage.warning('请填写调控预算')
  if (Number(budget.value) < 100) {
    return ElMessage.warning('调控预算不能低于 100 元（平台允许 100 元起）')
  }
  if (showDuration.value) {
    if (duration.value === null || duration.value === undefined) {
      return ElMessage.warning('请填写调控时长（0.5~24 小时，步进 0.5 小时）')
    }
    if (!(duration.value >= 0.5 && duration.value <= 24)) {
      return ElMessage.warning(`调控时长需在 0.5~24 小时之间（当前 ${duration.value} 小时）`)
    }
    if (Math.abs(duration.value * 2 - Math.round(duration.value * 2)) > 1e-6) {
      return ElMessage.warning(`调控时长需为 0.5 小时的整数倍（当前 ${duration.value} 小时）`)
    }
  }
  if (isPlanLevelMissing()) return ElMessage.warning('商品调控必须指定计划')
  previewLoading.value = true
  try {
    preview.value = await previewBoost(payload())
    step.value = 2
  } finally {
    previewLoading.value = false
  }
}

const finishSubmitted = (job, message = '') => {
  const text =
    message ||
    `调控任务「${taskName.value.trim() || '未命名'}」已提交创建（批次 ${job.jobNo}），任务 ID 生成后可在批次明细查看`
  ElMessage.success(text)
  requestId.value = ''
  submitSignature.value = ''
  emit('update:modelValue', false)
  emit('executed', job)
}

const submitLiveBoost = async () => {
  if (previewLoading.value) return
  const body = { ...payload(), confirmed: true }
  const rid = ensureRequestId(body)
  previewLoading.value = true
  startElapsed()
  try {
    const job = await executeBoost({ ...body, requestId: rid })
    finishSubmitted(job)
  } catch (error) {
    if (error?.response?.status) {
      // 后端明确拒绝（校验/权限/服务端错误）：没有建单，保留弹窗便于改参数
      ElMessage.error(`提交失败：${describeApiError(error)}`)
    } else {
      // 超时/断连：不能当失败处理，按幂等键回查
      await recoverUnknownSubmit()
    }
  } finally {
    previewLoading.value = false
    stopElapsed()
  }
}

const isPlanLevelMissing = () =>
  ['product_oneclick', 'product_search_first'].includes(
    isQuickProduct.value ? quickControlType.value : props.controlType,
  ) && !props.planId

const handleExecute = async () => {
  if (executing.value) return
  if (hasBlockers.value) {
    return ElMessage.error('硬校验未通过，请先处理预览中的阻断项')
  }
  if (preview.value?.realExecute) {
    if (!confirmed.value) return ElMessage.warning('请先勾选确认，再执行真实调控')
    const calls = preview.value.calls || []
    const totalBudget = calls.reduce((sum, call) => sum + (Number(call.params?.budget) || 0), 0)
    try {
      await ElMessageBox.confirm(
        `将调用 ${calls.length} 次千川 control_task/create，调控预算合计 ¥${formatMoney(totalBudget)}，会立即产生真实消耗且不可撤销（只能回滚结束任务）。确认继续？`,
        '确认真实执行',
        {
          type: 'warning',
          confirmButtonText: '确认下单',
          cancelButtonText: '取消',
          confirmButtonClass: 'el-button--danger',
        },
      )
    } catch (error) {
      return
    }
  }
  executing.value = true
  startElapsed()
  const body = { ...payload(), confirmed: confirmed.value }
  const rid = ensureRequestId(body)
  try {
    const job = await executeBoost({ ...body, requestId: rid })
    finishSubmitted(
      job,
      preview.value?.realExecute
        ? `已提交真实调控批次 ${job.jobNo}，任务 ID 见下方批次明细`
        : `已创建调控批次 ${job.jobNo}，可在下方「最近批次」查看与回滚`,
    )
  } catch (error) {
    if (error?.response?.status) {
      ElMessage.error(`提交失败：${describeApiError(error)}`)
    } else {
      await recoverUnknownSubmit()
    }
  } finally {
    executing.value = false
    stopElapsed()
  }
}
</script>

<style scoped>
.boost__notice {
  margin-bottom: 14px;
}

.boost__notice--real {
  border: 1px solid var(--qc-danger);
}

.boost__list {
  margin: 2px 0 0;
  padding-left: 16px;
  font-size: 12px;
  line-height: 1.7;
}

.boost__section-title {
  margin: 14px 0 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--qc-ink-2);
}

.boost__calls {
  margin-bottom: 12px;
}

.boost__items {
  margin-bottom: 8px;
}

.boost__api {
  font-size: 11px;
  word-break: break-all;
}

.boost__params {
  font-size: 11px;
  color: var(--qc-ink-3);
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
}

.boost__confirm {
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px dashed var(--qc-danger);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-danger-soft);
}

.boost__filters {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.boost__form {
  display: flex;
  gap: 24px;
  flex-wrap: wrap;
}

.boost__threshold {
  display: flex;
  align-items: center;
  gap: 8px;
}

.boost__count {
  font-size: 12px;
  color: var(--qc-ink-3);
  padding-bottom: 20px;
}

.boost__count b {
  color: var(--qc-primary);
}

.boost__count b.is-over {
  color: var(--qc-danger);
}

.boost__name {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.boost__id {
  font-size: 11px;
  margin-left: 6px;
}

.boost__boosting,
.boost__locked {
  margin-left: 6px;
}

.boost__config {
  margin-top: 14px;
  border-top: 1px dashed var(--qc-line);
  padding-top: 12px;
}

.boost__config :deep(.el-form) {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 24px;
}

.boost__hint {
  font-size: 11.5px;
}

/* 说明文字独占一行，显示在输入框下方 */
.boost__hint--block {
  flex: 0 0 100%;
  margin-top: 4px;
}

.boost__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 16px;
}

.boost__summary {
  margin-bottom: 12px;
}

/* 快速激活素材 */
.qi-tip {
  margin-bottom: 16px;
  padding: 10px 14px;
  border: 1px solid #cfe3ff;
  border-radius: 8px;
  background: #f2f7ff;
  font-size: 12.5px;
  color: var(--qc-ink-2);
}

.qi-tip__link {
  color: var(--qc-primary);
  cursor: pointer;
}

.qi-form :deep(.el-form-item) {
  margin-bottom: 18px;
}

.qi-materials__head {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.qi-materials__count {
  font-size: 12px;
  color: var(--qc-ink-3);
  font-weight: 400;
}

.qi-materials__bar {
  width: 100%;
  margin-bottom: 8px;
}

.qi-materials__empty {
  width: 100%;
  padding: 14px;
  border: 1px dashed var(--qc-line);
  border-radius: 8px;
  font-size: 12px;
  color: var(--qc-ink-3);
  background: #fafbfd;
}

.qi-cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  width: 100%;
}

.qi-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 5px 8px;
  border: 1px solid var(--qc-line);
  border-radius: 6px;
  background: #fff;
}

.qi-card__cover {
  width: 32px;
  height: 32px;
  object-fit: cover;
  border-radius: 4px;
  flex: none;
}

.qi-card__text {
  min-width: 0;
  flex: 1;
}

.qi-card__title {
  font-size: 12px;
  line-height: 15px;
  color: var(--qc-ink-1);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.qi-card__id {
  font-size: 10.5px;
  line-height: 13px;
  color: var(--qc-ink-3);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.qi-card__del {
  flex: none;
  padding: 0;
  height: auto;
  font-size: 12px;
}

.qi-screen {
  padding: 16px;
  margin-bottom: 16px;
  background: #f8f9fc;
  border: 1px dashed var(--qc-line);
  border-radius: 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.qi-inline {
  display: flex;
  align-items: center;
  gap: 8px;
}

.qi-inline :deep(.el-input-number) {
  width: 220px;
}

.qi-unit {
  font-size: 12px;
  color: var(--qc-ink-3);
}

.qi-hint {
  flex: 0 0 100%;
  margin-top: 4px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

.qi-hint--block {
  margin: -8px 0 16px;
}

/* 添加视频选择器 */
.qi-sort {
  cursor: pointer;
  user-select: none;
}

.qi-sort__arrow {
  margin-left: 2px;
  font-size: 10px;
  color: var(--qc-ink-3);
}

/* 商品调控任务：对齐千川「新建调控任务」 */
.qt-tools {
  margin-bottom: 16px;
}

.qt-tools__title {
  margin-bottom: 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--qc-ink-2);
}

.qt-tools__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.qt-tool {
  display: block;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid var(--qc-line);
  border-radius: 6px;
  background: #f7f8fa;
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}

.qt-tool:hover:not(.is-disabled) {
  border-color: var(--el-color-primary-light-5);
}

.qt-tool.is-active {
  border-color: var(--qc-primary);
  background: #fff;
}

.qt-tool.is-disabled {
  background: #f2f3f5;
  cursor: not-allowed;
}

.qt-tool__head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.qt-tool__icon {
  font-size: 17px;
  color: var(--qc-primary);
}

.qt-tool.is-disabled .qt-tool__icon {
  color: var(--qc-ink-3);
}

.qt-tool__name {
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink);
}

.qt-tool.is-disabled .qt-tool__name {
  color: var(--qc-ink-3);
}

.qt-tool__desc {
  display: -webkit-box;
  min-height: 42px;
  margin: 0 0 6px;
  overflow: hidden;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
}

.qt-tool__link {
  font-size: 11.5px;
  color: var(--qc-primary);
  cursor: pointer;
}

.qt-tool__link.is-disabled {
  color: var(--qc-ink-3);
  cursor: default;
}

.qt-form :deep(.el-form-item) {
  margin-bottom: 14px;
}

.qt-label {
  font-size: 12.5px;
}

.qt-form .qi-materials__bar {
  display: flex;
  align-items: center;
  gap: 10px;
}

.qt-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 26px 14px;
  border: 1px dashed var(--qc-line);
  border-radius: 6px;
  background: #fafbfd;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.qt-empty__icon {
  font-size: 26px;
  color: #c8d2dc;
}

.qt-field {
  position: relative;
  display: flex;
  align-items: center;
  width: 320px;
}

.qt-field__input {
  width: 100%;
}

/* 预算：单位「元」贴在输入框右侧内部 */
.qt-field__input :deep(.el-input__inner) {
  padding-right: 34px;
}

.qt-field__unit {
  position: absolute;
  right: 12px;
  font-size: 12px;
  color: var(--qc-ink-3);
  pointer-events: none;
}

/* 时长：− / 输入 / + 三段式，与千川一致 */
.qt-field--stepper {
  width: 300px;
}

.qt-field--stepper .qt-field__input {
  flex: 1 1 auto;
  width: auto;
  min-width: 0;
}

.qt-field--stepper .qt-field__input :deep(.el-input__inner) {
  border-left: 0;
  border-right: 0;
  border-radius: 0;
  text-align: center;
}

.qt-field--stepper .qt-field__unit {
  position: static;
  flex: none;
  margin-left: 8px;
  white-space: nowrap;
}

.qt-step {
  flex: none;
  width: 32px;
  height: 32px;
  border: 1px solid var(--el-border-color);
  background: #fff;
  color: var(--qc-ink-2);
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}

.qt-step:first-child {
  border-radius: 4px 0 0 4px;
}

.qt-step:last-of-type {
  border-radius: 0 4px 4px 0;
}

.qt-step:hover {
  color: var(--qc-primary);
  border-color: var(--el-color-primary-light-5);
}

.qt-field--name {
  width: 320px;
}
</style>
