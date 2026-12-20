<template>
  <div ref="rootRef" class="cti">
    <div class="cti__summary">
      <span v-if="isRecoverable">
        本系统手动暂停的任务（长期保留，恢复/删除后移出）
        <strong class="num">{{ formatNumber(summary.activeCount) }}</strong> 个 · 关联素材
        <strong class="num">{{ formatNumber(summary.materialCount) }}</strong> 个
      </span>
      <span v-else>
        近 3 天创建、正在调控的任务
        <strong class="num">{{ formatNumber(summary.activeCount) }}</strong> 个 · 关联素材
        <strong class="num">{{ formatNumber(summary.materialCount) }}</strong> 个
      </span>
      <span class="cti__freshness">
        数据更新于 {{ updatedLabel || '—' }}
        <template v-if="reconciledLabel">· 最近对账 {{ reconciledLabel }}</template>
        <template v-if="cacheHit">· 缓存命中</template>
        <template v-if="stale">· {{ staleReason || '千川接口冷却中，展示上次结果' }}</template>
        <template v-if="costWindow">
          · 调控消耗窗口 {{ costWindow.start }} ~ {{ costWindow.end }}（北京时间）
        </template>
        <template v-if="costAttribution && costAttribution.driftAligned">
          · 实时漂移，已对齐
        </template>
        <template v-if="costAttribution && costAttribution.degraded">
          · 实时数据未完全对齐，任务内消耗暂不展示
        </template>
      </span>
      <span class="cti__legend">
        <template v-if="isRecoverable">
          列表只读本地暂停记录（含暂停时预算/时长/素材）；指标列不展示，恢复前会实时校验平台状态
        </template>
        <template v-else>
          <span class="cti__zero-dot" />红色「无成交」= 1h 净成交单数为 0 且净成交金额为 0
          <span class="cti__legend-sep">·</span>
          任务行 ROI 为净成交口径，成交单数/金额为整体（支付）口径，未去退、金额含券
          <span class="cti__legend-sep">·</span>
          展开素材行为 1h 净成交口径
        </template>
      </span>
      <el-button
        size="small"
        :loading="loading"
        :disabled="refreshLeft > 0"
        @click="onManualRefresh"
      >
        {{ refreshLeft > 0 ? `刷新（${refreshLeft}s）` : '刷新' }}
      </el-button>
    </div>

    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" />

    <div v-else v-loading="loading">
      <el-table
        v-if="rows.length"
        :data="rows"
        row-key="taskId"
        size="small"
        :row-class-name="taskRowClass"
        :expand-row-keys="expandKeys"
        @expand-change="onExpandChange"
      >
        <el-table-column type="expand" width="40" fixed="left">
          <template #default="{ row }">
            <div v-if="String(edit.taskId) === String(row.taskId)" class="cti-edit">
              <el-alert
                v-if="edit.error"
                type="error"
                :closable="false"
                show-icon
                :title="edit.error"
              />
              <div v-else v-loading="edit.loading">
                <div v-if="edit.loading && !edit.options" class="cti-edit__pending">
                  正在读取该任务的可改项…
                </div>
                <template v-if="edit.options">
                  <div class="cti-edit__freshness" :class="{ 'is-stale': edit.stale }">
                    数据更新于 {{ editFreshnessLabel || '—' }}
                    <template v-if="edit.cacheHit">· 缓存命中（{{ edit.cacheAgeSeconds }} 秒前）</template>
                    <template v-if="edit.stale">· 快照降级：{{ edit.staleReason }}</template>
                    · 提交前会实时回源校验，不会用旧值覆盖平台
                  </div>
                  <div class="cti-edit__block">
                    <div class="cti-edit__head">
                      <span class="cti-edit__title">追投素材</span>
                      <span class="muted">
                        已添加 {{ edit.materials.length }} / {{ MATERIAL_MAX }}
                        <template v-if="!materialEditable">（该任务不支持修改素材）</template>
                        <template v-else>（平台接口仅支持新增素材，移除需到千川后台）</template>
                      </span>
                      <span class="muted cti-edit__window">任务时间窗内（开始调控 → 现在）</span>
                      <span class="muted cti-edit__taskcost">
                        本任务消耗 ¥{{ formatMoney(edit.consumed) }}
                      </span>
                      <span class="cti-edit__head-actions">
                        <el-button size="small" @click="openTagManager">标签管理</el-button>
                        <el-button
                          size="small"
                          :disabled="!materialEditable || edit.materials.length >= MATERIAL_MAX"
                          @click="pickerVisible = true"
                        >
                          添加视频
                        </el-button>
                      </span>
                    </div>
                    <div class="cti-edit__topbar">
                      <span class="muted">已选 <b>{{ selectedMaterials.length }}</b> 个素材</span>
                      <el-button
                        size="small"
                        :disabled="!selectedMaterials.length"
                        @click="openMaterialTags"
                      >
                        添加标签
                      </el-button>
                      <el-button
                        size="small"
                        :disabled="!selectedMaterials.length"
                        @click="clearMaterialSelection"
                      >
                        清空
                      </el-button>
                      <span v-if="pendingTagCount" class="cti-edit__pending-tags">
                        {{ pendingTagCount }} 个素材的标签待保存
                      </span>
                    </div>
                    <el-table
                      ref="editMaterialTableRef"
                      :data="edit.materials"
                      size="small"
                      row-key="materialId"
                      :row-class-name="materialRowClass"
                      @selection-change="onMaterialSelectionChange"
                    >
                      <el-table-column type="selection" width="38" :selectable="isMaterialSelectable" />
                      <el-table-column label="素材 ID" width="158">
                        <template #default="{ row: material }">
                          <span
                            v-if="isScreenMaterial(material)"
                            class="cti__name"
                            :title="anchorLabel || '直播间画面'"
                          >
                            <RoomAvatar :src="anchorAvatar" :name="anchorLabel || '直播间画面'" size="sm" />
                            <span>{{ anchorLabel || '直播间画面' }}</span>
                          </span>
                          <span v-else class="num">{{ material.materialId }}</span>
                        </template>
                      </el-table-column>
                      <el-table-column label="素材名" min-width="140" show-overflow-tooltip>
                        <template #default="{ row: material }">
                          <span v-if="isScreenMaterial(material)">{{ roomTaskName }}</span>
                          <span v-else>{{ material.name || '未取到素材名' }}</span>
                          <el-tag
                            v-if="isScreenMaterial(material)"
                            size="small"
                            effect="plain"
                            class="cti__tag"
                          >
                            直播间画面
                          </el-tag>
                          <el-tag v-else-if="material.isNew" size="small" type="success" effect="plain" class="cti__tag">
                            新添加
                          </el-tag>
                        </template>
                      </el-table-column>
                      <el-table-column label="标签" width="160">
                        <template #default="{ row: material }">
                          <div
                            v-if="!isScreenMaterial(material)"
                            class="cti-tags"
                            :class="{ 'is-pending': hasPendingTags(material) }"
                          >
                            <el-tag
                              v-for="tag in tagsOf(material)"
                              :key="tag.id"
                              size="small"
                              effect="plain"
                              :type="hasPendingTags(material) ? 'warning' : ''"
                              :title="
                                hasPendingTags(material)
                                  ? '待保存：点底部「保存修改」后写入标签库'
                                  : ''
                              "
                            >
                              {{ tag.name }}
                            </el-tag>
                            <span v-if="!tagsOf(material).length" class="muted">—</span>
                            <span v-if="hasPendingTags(material)" class="cti-tags__pending">待保存</span>
                            <el-button
                              link
                              type="primary"
                              size="small"
                              title="设置标签"
                              @click.stop="openSingleMaterialTag(material)"
                            >
                              <el-icon><Plus /></el-icon>
                            </el-button>
                          </div>
                          <span v-else class="muted">—</span>
                        </template>
                      </el-table-column>
                      <el-table-column width="84" align="right">
                        <template #header>
                          <span title="素材整体消耗 stat_cost_for_overall_roi2，含该素材在主计划/其他任务里的消耗（近似），不是本任务消耗；本任务消耗见右侧「本任务调控消耗」">整体消耗</span>
                        </template>
                        <template #default="{ row: material }">¥{{ formatMoney(material.cost) }}</template>
                      </el-table-column>
                      <el-table-column width="138" align="right">
                        <template #header>
                          <span :title="costAttributionTip">本任务调控消耗</span>
                        </template>
                        <template #default="{ row: material }">
                          <template v-if="material.taskCostExact === true">
                            <span class="num">¥{{ formatMoney(material.taskCost) }}</span>
                            <el-tag size="small" type="success" effect="plain" class="cti__tag">
                              精确
                            </el-tag>
                          </template>
                          <template v-else-if="material.taskCostExact === false">
                            <span class="num">
                              ¥{{ formatMoney(material.taskCostLow) }} ~ ¥{{ formatMoney(material.taskCostHigh) }}
                            </span>
                            <el-tag
                              size="small"
                              type="warning"
                              effect="plain"
                              class="cti__tag"
                              :title="taskCostTip(material)"
                            >
                              区间
                            </el-tag>
                          </template>
                          <span v-else class="muted" :title="material.taskCostUnavailableReason || costAttributionTip">—</span>
                        </template>
                      </el-table-column>
                      <el-table-column width="84" align="right">
                        <template #header>
                          <span title="素材报表 1h 净成交订单数（去退），total_order_settle_count_for_roi2_1h">净成交单数</span>
                        </template>
                        <template #default="{ row: material }">{{ formatNumber(material.settleOrderCount) }}</template>
                      </el-table-column>
                      <el-table-column width="92" align="right">
                        <template #header>
                          <span title="素材报表 1h 净成交金额（去退），total_order_settle_amount_for_roi2_1h">净成交金额</span>
                        </template>
                        <template #default="{ row: material }">¥{{ formatMoney(material.settleAmount) }}</template>
                      </el-table-column>
                      <el-table-column width="86" align="right">
                        <template #header>
                          <span title="净成交金额 ÷ 消耗（单素材任务=任务口径，多素材任务=素材整体口径），1h 归因、去退">净成交ROI</span>
                        </template>
                        <template #default="{ row: material }">
                          <el-tag v-if="material.isNew" size="small" effect="plain">待回读</el-tag>
                          <el-tag v-else-if="!material.hasDeal" size="small" type="danger" effect="plain">
                            无成交
                          </el-tag>
                          <span v-else>{{ formatRoi(material.roi) }}</span>
                        </template>
                      </el-table-column>
                      <el-table-column label="数据" width="92">
                        <template #default="{ row: material }">
                          <span v-if="material.isNew" class="muted">保存后回读</span>
                          <span v-else-if="!material.reportMatched" class="muted">窗口内无数据</span>
                          <span v-else class="muted">时间窗内</span>
                        </template>
                      </el-table-column>
                      <el-table-column label="操作" width="56" align="center">
                        <template #default="{ row: material }">
                          <el-button
                            link
                            type="danger"
                            size="small"
                            :disabled="!materialEditable"
                            @click="removeMaterial(material)"
                          >
                            移除
                          </el-button>
                        </template>
                      </el-table-column>
                    </el-table>
                    <div
                      v-if="costAttribution && costAttribution.available === false"
                      class="cti-edit__warn"
                    >
                      本任务调控消耗归属不可用：{{ costAttribution.reason }}
                      <template v-if="costWindow">
                        （窗口 {{ costWindow.start }} ~ {{ costWindow.end }}）
                      </template>
                    </div>
                    <div
                      v-else-if="costAttribution && costAttribution.degraded"
                      class="cti-edit__warn"
                    >
                      实时数据尚未完全对齐：{{ costAttribution.reason }}
                      <template v-if="costAttribution.collectedAt">
                        （采集时刻 {{ costAttribution.collectedAt }}）
                      </template>
                      <template v-if="costWindow">
                        （窗口 {{ costWindow.start }} ~ {{ costWindow.end }}）
                      </template>
                      任务级指标正常展示；本任务调控消耗暂不展示，请稍后刷新或到千川后台核对。
                    </div>
                    <div
                      v-else-if="costAttribution && costAttribution.driftAligned"
                      class="cti-edit__warn"
                    >
                      实时漂移，已对齐（容差内放行；窗口 {{ costWindow?.start }} ~ {{ costWindow?.end }}）
                    </div>
                    <div v-if="removedMaterialIds.length" class="cti-edit__warn">
                      平台不支持从调控任务里直接移除素材：实测 control_task/update 传更少 material_ids 返回 code=0，
                      material_list 65 秒后仍原样返回；control_task/list 也没有任何素材状态字段。
                      只能在千川后台删除该素材，后台会显示「调控失效/已删除」，而本系统接口读不到该状态、列表仍按原素材展示。
                    </div>
                    <div v-else-if="materialEditable && !edit.materials.length" class="cti-edit__warn">
                      追投素材已全部移除，至少添加 1 个视频才能保存
                    </div>
                  </div>

                  <el-form label-width="110px" class="cti-edit__form">
                    <el-form-item v-if="edit.options.editable?.budget" label="调控预算（元）">
                      <el-input-number
                        v-model="edit.form.budget"
                        :min="edit.options.constraints?.budget?.min ?? 100"
                        :max="1000000"
                        :step="10"
                        :precision="2"
                      />
                      <span class="cti-edit__tip">
                        已消耗 ¥{{ formatMoney(edit.consumed) }}，预算必须大于已消耗且不低于
                        {{ edit.options.constraints?.budget?.min ?? 100 }} 元
                      </span>
                    </el-form-item>
                    <el-form-item v-else label="调控预算">
                      <span class="muted">
                        {{ edit.options.constraints?.budget?.lockedReason || '该任务当前不可修改预算' }}
                      </span>
                    </el-form-item>
                    <el-form-item v-if="edit.options.editable?.duration" label="调控时长（小时）">
                      <el-input-number
                        v-model="edit.form.duration"
                        :min="edit.options.constraints?.duration?.min ?? 0.5"
                        :max="edit.options.constraints?.duration?.max ?? 24"
                        :step="edit.options.constraints?.duration?.step ?? 0.5"
                        :precision="1"
                      />
                      <span class="cti-edit__tip">
                        步进 {{ edit.options.constraints?.duration?.step ?? 0.5 }} 小时，范围
                        {{ edit.options.constraints?.duration?.min ?? 0.5 }}~{{
                          edit.options.constraints?.duration?.max ?? 24
                        }} 小时
                      </span>
                    </el-form-item>
                    <el-form-item v-else label="调控时长">
                      <span class="muted">长期有效，不支持修改</span>
                    </el-form-item>
                    <el-form-item v-if="edit.options.task?.targetType === 'ROI'" label="净成交 ROI 目标">
                      <el-input-number
                        v-model="edit.form.roi2Goal"
                        :min="0.01"
                        :max="100"
                        :step="0.01"
                        :precision="2"
                        :disabled="!edit.options.editable?.roi2Goal"
                      />
                    </el-form-item>
                    <el-form-item v-else-if="edit.options.task?.targetType === 'BID'" label="成交出价（元）">
                      <el-input-number
                        v-model="edit.form.bid"
                        :min="0.01"
                        :max="1000000"
                        :step="0.5"
                        :precision="2"
                        :disabled="!edit.options.editable?.bid"
                      />
                      <span class="cti-edit__tip">修改以平台校验为准</span>
                    </el-form-item>
                  </el-form>

                  <div class="cti-edit__footer">
                    <span v-if="!canSubmit" class="cti-edit__warn-inline">
                      {{ submitBlockReason }}
                    </span>
                    <el-button @click="collapseEdit">取消</el-button>
                    <el-button type="primary" :disabled="!canSubmit" :loading="edit.saving" @click="save">
                      保存修改
                    </el-button>
                  </div>
                </template>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="任务 ID" min-width="120" fixed="left">
          <template #default="{ row }"><span class="num">{{ row.taskId }}</span></template>
        </el-table-column>
        <el-table-column label="任务名称" min-width="132" fixed="left" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.isRoomMaterial" class="cti__name" :title="roomTaskName">
              <RoomAvatar :src="anchorAvatar" :name="anchorLabel || '直播间画面'" size="sm" />
              <span>{{ roomTaskName }}</span>
            </span>
            <span v-else>{{ row.name || '—' }}</span>
            <el-tag
              v-if="!isRecoverable && !row.hasDeal"
              size="small"
              type="danger"
              effect="plain"
              class="cti__tag"
            >
              无成交
            </el-tag>
            <el-tag
              v-if="isRecoverable && row.pendingCheck"
              size="small"
              type="info"
              effect="plain"
              class="cti__tag"
              :title="row.pendingCheck"
            >
              待校验
            </el-tag>
            <el-tag
              v-if="row.pendingChange"
              size="small"
              type="warning"
              effect="plain"
              class="cti__tag"
              :title="row.pendingChange"
            >
              外部变更
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" min-width="60">
          <template #default="{ row }">
            <span
              :title="isRecoverable ? `暂停于 ${row.pausedAt || '—'}（${row.pausedBy || '—'}）` : ''"
            >
              <StatusLight
                :tone="isRecoverable && row.status === 'DISABLE' ? 'warn' : toneOf(row.statusType)"
                :label="isRecoverable && row.status === 'DISABLE' ? '已暂停' : row.statusLabel || row.status || '—'"
              />
              <el-tag
                v-if="!isRecoverable && row.status === 'PROCESSING' && !liveOn"
                size="small"
                type="info"
                effect="plain"
                class="cti__tag"
                title="直播间未开播：任务保留在调控中，不产生消耗"
              >
                未在播
              </el-tag>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="追投方式" min-width="60">
          <template #default="{ row }">{{ boostModeLabel(row) }}</template>
        </el-table-column>
        <el-table-column label="调控预算" min-width="80" align="right">
          <template #default="{ row }">
            <el-popover
              v-if="canCellEdit(row, 'budget')"
              :visible="cellEdit.key === `${row.taskId}:budget`"
              placement="top"
              :width="272"
              trigger="click"
              @update:visible="(visible) => toggleCellEdit(visible, row, 'budget')"
            >
              <template #reference>
                <button
                  type="button"
                  class="num cti-cell"
                  title="点击修改调控预算"
                  @click.stop
                >
                  {{ isNil(row.budget) ? '—' : `¥${formatMoney(row.budget)}` }}
                  <el-icon class="cti-cell__icon"><Edit /></el-icon>
                </button>
              </template>
              <div class="cti-editor" @click.stop>
                <div class="cti-editor__title">调控预算（元）</div>
                <el-input
                  v-model="cellEdit.text"
                  class="cti-editor__input"
                  size="small"
                  inputmode="decimal"
                  placeholder="输入新的调控预算"
                />
                <p class="cti-editor__hint">
                  平台要求：不低于 100 元且必须大于任务已消耗 ¥{{ formatMoney(row.cost) }}；单次调整幅度不低于 10 元。
                </p>
                <div class="cti-editor__actions">
                  <el-button size="small" @click="closeCellEdit">取消</el-button>
                  <el-button
                    size="small"
                    type="primary"
                    :loading="cellEdit.saving"
                    @click="submitCellEdit(row, 'budget')"
                  >
                    确认修改
                  </el-button>
                </div>
              </div>
            </el-popover>
            <span v-else class="num">{{ isNil(row.budget) ? '—' : `¥${formatMoney(row.budget)}` }}</span>
          </template>
        </el-table-column>
        <el-table-column label="调控时间" min-width="140" align="center" header-align="center">
          <template #default="{ row }">
            <div class="cti-time">
              <span v-if="row.isLongTerm" class="num cti__longterm" :title="timeTip(row)">
                长期投放
              </span>
              <template v-else>
                <el-popover
                  v-if="canCellEdit(row, 'duration')"
                  :visible="cellEdit.key === `${row.taskId}:duration`"
                  placement="top"
                  :width="272"
                  trigger="click"
                  @update:visible="(visible) => toggleCellEdit(visible, row, 'duration')"
                >
                  <template #reference>
                    <button
                      type="button"
                      class="num cti-cell cti__time"
                      :title="`点击修改调控时长；${TIME_TIP}`"
                      @click.stop
                    >
                      {{ durationText(row) }}
                      <el-icon class="cti-cell__icon"><Edit /></el-icon>
                    </button>
                  </template>
                  <div class="cti-editor" @click.stop>
                    <div class="cti-editor__title">调控时长（小时）</div>
                    <el-input
                      v-model="cellEdit.text"
                      class="cti-editor__input"
                      size="small"
                      inputmode="decimal"
                      placeholder="输入新的调控时长"
                    />
                    <p class="cti-editor__hint">
                      步进 0.5 小时，范围 0.5~24 小时；预计结束时间 = 开始调控时间 + 调控时长。
                    </p>
                    <div class="cti-editor__actions">
                      <el-button size="small" @click="closeCellEdit">取消</el-button>
                      <el-button
                        size="small"
                        type="primary"
                        :loading="cellEdit.saving"
                        @click="submitCellEdit(row, 'duration')"
                      >
                        确认修改
                      </el-button>
                    </div>
                  </div>
                </el-popover>
                <span v-else class="num cti__time" :title="timeTip(row)">
                  {{ durationText(row) }}
                </span>
                <span v-if="endTimeText(row)" class="num cti__end" :title="TIME_TIP">
                  预计结束：{{ endTimeText(row) }}
                </span>
              </template>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="ROI目标" min-width="62" align="right">
          <template #default="{ row }">
            <el-popover
              v-if="canCellEdit(row, 'roi2Goal')"
              :visible="cellEdit.key === `${row.taskId}:roi2Goal`"
              placement="top"
              :width="272"
              trigger="click"
              @update:visible="(visible) => toggleCellEdit(visible, row, 'roi2Goal')"
            >
              <template #reference>
                <button
                  type="button"
                  class="num cti-cell"
                  title="点击修改净成交 ROI 目标"
                  @click.stop
                >
                  {{ isNil(row.roi2Goal) ? '—' : formatRoi(row.roi2Goal) }}
                  <el-icon class="cti-cell__icon"><Edit /></el-icon>
                </button>
              </template>
              <div class="cti-editor" @click.stop>
                <div class="cti-editor__title">净成交 ROI 目标</div>
                <el-input
                  v-model="cellEdit.text"
                  class="cti-editor__input"
                  size="small"
                  inputmode="decimal"
                  placeholder="输入新的 ROI 目标"
                />
                <p class="cti-editor__hint">必须大于 0，最多两位小数；以平台实时校验为准。</p>
                <div class="cti-editor__actions">
                  <el-button size="small" @click="closeCellEdit">取消</el-button>
                  <el-button
                    size="small"
                    type="primary"
                    :loading="cellEdit.saving"
                    @click="submitCellEdit(row, 'roi2Goal')"
                  >
                    确认修改
                  </el-button>
                </div>
              </div>
            </el-popover>
            <span v-else class="num">{{ isNil(row.roi2Goal) ? '—' : formatRoi(row.roi2Goal) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="出价" min-width="66" align="center" header-align="center">
          <template #default="{ row }">
            <el-popover
              v-if="canCellEdit(row, 'bid')"
              :visible="cellEdit.key === `${row.taskId}:bid`"
              placement="top"
              :width="272"
              trigger="click"
              @update:visible="(visible) => toggleCellEdit(visible, row, 'bid')"
            >
              <template #reference>
                <button
                  type="button"
                  class="num cti-cell"
                  title="点击修改成交出价"
                  @click.stop
                >
                  {{ isNil(row.bid) ? '—' : `¥${formatMoney(row.bid)}` }}
                  <el-icon class="cti-cell__icon"><Edit /></el-icon>
                </button>
              </template>
              <div class="cti-editor" @click.stop>
                <div class="cti-editor__title">成交出价（元）</div>
                <el-input
                  v-model="cellEdit.text"
                  class="cti-editor__input"
                  size="small"
                  inputmode="decimal"
                  placeholder="输入新的成交出价"
                />
                <p class="cti-editor__hint">必须大于 0；能否修改以平台实时校验为准。</p>
                <div class="cti-editor__actions">
                  <el-button size="small" @click="closeCellEdit">取消</el-button>
                  <el-button
                    size="small"
                    type="primary"
                    :loading="cellEdit.saving"
                    @click="submitCellEdit(row, 'bid')"
                  >
                    确认修改
                  </el-button>
                </div>
              </div>
            </el-popover>
            <span v-else class="num">{{ isNil(row.bid) ? '—' : `¥${formatMoney(row.bid)}` }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="!isRecoverable" label="任务消耗" min-width="68" align="right">
          <template #default="{ row }">¥{{ formatMoney(row.cost) }}</template>
        </el-table-column>
        <el-table-column v-if="!isRecoverable" min-width="84" align="center" header-align="center">
          <template #header>
            <span title="调控净成交ROI，1h 归因、去退；total_prepay_and_pay_settle_roi2_1h_assist">净成交ROI</span>
          </template>
          <template #default="{ row }">
            <el-tag v-if="!row.hasDeal" size="small" type="danger" effect="plain">无成交</el-tag>
            <span v-else>{{ formatRoi(row.roi) }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="!isRecoverable" min-width="88" align="center" header-align="center">
          <template #header>
            <span title="调控成交订单数，支付口径、未去退；total_pay_order_count_for_roi2_assist">整体成交单数</span>
          </template>
          <template #default="{ row }">{{ formatNumber(row.payOrderCount) }}</template>
        </el-table-column>
        <el-table-column v-if="!isRecoverable" min-width="96" align="right">
          <template #header>
            <span title="调控整体成交金额，含优惠券、未去退；total_pay_order_gmv_include_coupon_for_roi2_assist">整体成交金额</span>
          </template>
          <template #default="{ row }">¥{{ formatMoney(row.gmv) }}</template>
        </el-table-column>
        <el-table-column label="操作" :width="isRecoverable ? 170 : 112" fixed="right">
          <template #default="{ row }">
            <div v-if="isRecoverable" class="cti__actions">
              <el-button
                link
                size="small"
                type="success"
                :disabled="isEditing(row) || Boolean(pendingIds[String(row.taskId)])"
                :loading="actionKey === `${row.taskId}:RESTORE`"
                @click="restorePool(row)"
              >
                继续调控
              </el-button>
              <el-button link size="small" :disabled="isEditing(row)" @click="openRowEdit(row)">
                编辑
              </el-button>
              <el-button
                link
                size="small"
                type="danger"
                :disabled="isEditing(row) || Boolean(pendingIds[String(row.taskId)])"
                :loading="actionKey === `${row.taskId}:DELETE_POOL`"
                @click="deletePool(row)"
              >
                删除
              </el-button>
            </div>
            <div v-else class="cti__actions">
              <el-button
                v-for="action in statusActions(row)"
                :key="action"
                link
                size="small"
                :type="statusActionType(action)"
                :disabled="isEditing(row) || Boolean(pendingIds[String(row.taskId)])"
                :loading="actionKey === `${row.taskId}:${action}`"
                @click="runStatus(row, action)"
              >
                {{ STATUS_LABELS[action] }}
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <el-empty
        v-else-if="!loading"
        :description="isRecoverable ? '当前没有可恢复的任务' : '当前没有调控中的任务'"
        :image-size="64"
      />
    </div>

    <LiveVideoPicker
      v-model="pickerVisible"
      :advertiser-id="advertiserId"
      :plan-id="summary.planId"
      :selected="pickerSelected"
      :max="MATERIAL_MAX"
      @confirm="applyPicked"
    />

    <MaterialTagDialogs
      ref="tagDialogsRef"
      :advertiser-id="advertiserId"
      defer
      @confirmed="applyPendingTags"
      @tags-change="onTagOptionsChange"
      @tags-mutated="onTagsMutated"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onUnmounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Edit, Plus } from '@element-plus/icons-vue'

import {
  bindMaterialTags,
  fetchMaterialTagsByMaterial,
  unbindMaterialTags,
} from '@/api/modules/batch'
import {
  deleteRecoverableTask,
  fetchLiveBoardTaskEditOptions,
  fetchLiveBoardTasks,
  fetchRecoverableTaskPlatformStatus,
  fetchRecoverableTasks,
  restoreRecoverableTask,
  updateLiveBoardTask,
  updateLiveBoardTaskStatus,
} from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import { formatMoney, formatNumber, formatRoi } from '@/utils/format'
import LiveVideoPicker from '@/components/batch/LiveVideoPicker.vue'
import MaterialTagDialogs from '@/components/batch/MaterialTagDialogs.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import StatusLight from '@/components/common/StatusLight.vue'

const MATERIAL_MAX = 20
const STATUS_LABELS = { PAUSE: '暂停', ENABLE: '恢复', DISABLE: '结束', DELETE: '删除' }

// 状态灯沿用后端给的语义 type：success→绿、warning→琥珀、danger→红、其余灰
const TONE_BY_TYPE = { success: 'ok', warning: 'warn', danger: 'crit', info: 'off' }
const toneOf = (type) => TONE_BY_TYPE[type] || 'off'

const props = defineProps({
  advertiserId: { type: String, required: true },
  // active=调控中任务（默认）；recoverable=近 7 天手动暂停的可恢复任务
  mode: { type: String, default: 'active' },
})
const emit = defineEmits(['loaded', 'restored', 'changed'])

const isRecoverable = computed(() => props.mode === 'recoverable')
const advertiserName = ref('')
const anchorName = ref('')
const anchorAvatar = ref('')

const loading = ref(false)
const error = ref('')
const rows = ref([])
const rootRef = ref(null)
const summary = reactive({ activeCount: 0, materialCount: 0, planId: '' })
// 数据新鲜度：生成时间来自后端缓存原始拉取时刻，命中缓存时不会刷新
const generatedAt = ref('')
const reconciledAt = ref('')
const cacheHit = ref(false)
// 后端因千川接口冷却改用上次结果时，stale=true 且 staleReason 说明原因
const stale = ref(false)
const staleReason = ref('')
// 任务内调控消耗的显式查询窗口与归属结果：窗口随接口返回，不在前端猜「今日」
const costWindow = ref(null)
const costAttribution = ref(null)
const liveOn = ref(true)
const nowTs = ref(Date.now())
const clockTimer = setInterval(() => {
  nowTs.value = Date.now()
}, 60_000)
// 手动刷新冷却：按钮 30 秒内不可再点，避免连点把 control_task/list 打成 40100
const REFRESH_COOLDOWN_SECONDS = 30
const refreshLeft = ref(0)
let refreshCdTimer = null
const startRefreshCooldown = () => {
  refreshLeft.value = REFRESH_COOLDOWN_SECONDS
  if (refreshCdTimer) return
  refreshCdTimer = setInterval(() => {
    refreshLeft.value = Math.max(0, refreshLeft.value - 1)
    if (!refreshLeft.value) {
      clearInterval(refreshCdTimer)
      refreshCdTimer = null
    }
  }, 1000)
}
const onManualRefresh = () => {
  if (refreshLeft.value > 0) return
  startRefreshCooldown()
  load(true)
}
onUnmounted(() => {
  clearInterval(clockTimer)
  if (refreshCdTimer) clearInterval(refreshCdTimer)
})

const parseIso = (value) => {
  if (!value) return 0
  const ts = Date.parse(value.endsWith('Z') ? value : `${value}Z`)
  return Number.isNaN(ts) ? 0 : ts
}
const relativeText = (value) => {
  const ts = parseIso(value)
  if (!ts) return ''
  const seconds = Math.max(0, Math.floor((nowTs.value - ts) / 1000))
  if (seconds < 60) return '刚刚'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  return `${Math.floor(hours / 24)} 天前`
}
const updatedLabel = computed(() => relativeText(generatedAt.value))
const reconciledLabel = computed(() => relativeText(reconciledAt.value))
const expandKeys = ref([])
const actionKey = ref('')
// 行级「处理中」标记：确认后立即点上，按钮转圈、整行降透明度，不必等接口回来
const pendingIds = reactive({})
const pickerVisible = ref(false)
// 任务编辑面板里的素材勾选：复用「直播视频素材」的批量标签弹窗
const editMaterialTableRef = ref(null)
const tagDialogsRef = ref(null)
const selectedMaterials = ref([])
// 待保存标签直接挂在素材行上：设置 material.pendingTags 才代表有未落库改动
const tagOptions = ref([])
const pendingTagCount = computed(
  () => edit.materials.filter((item) => Array.isArray(item.pendingTags)).length,
)

const isMaterialSelectable = (row) => !isScreenMaterial(row)
const onMaterialSelectionChange = (rows) => {
  selectedMaterials.value = rows
}
const clearMaterialSelection = () => {
  editMaterialTableRef.value?.clearSelection()
  selectedMaterials.value = []
}
const onTagOptionsChange = (items) => {
  tagOptions.value = items || []
}
const tagsOf = (material) =>
  Array.isArray(material.pendingTags) ? material.pendingTags : material.tags || []
const hasPendingTags = (material) => Array.isArray(material.pendingTags)
const clearPendingTags = () => {
  edit.materials.forEach((item) => delete item.pendingTags)
}
const tagById = (tagId) =>
  tagOptions.value.find((tag) => tag.id === tagId) || { id: tagId, name: `标签 ${tagId}` }
const setPendingTags = (material, next) => {
  const before = (material.tags || []).map((tag) => tag.id).sort((a, b) => a - b)
  const after = next.map((tag) => tag.id).sort((a, b) => a - b)
  const same = before.length === after.length && before.every((id, index) => id === after[index])
  if (same) delete material.pendingTags
  else material.pendingTags = next
}
// 标签弹窗返回的是待保存选择：单选=完整目标集合，批量=本次新增集合
const applyPendingTags = ({ mode, materialIds, tagIds }) => {
  if (!materialIds?.length) return
  const selected = (tagIds || []).map((tagId) => tagById(tagId))
  if (mode === 'single') {
    const material = edit.materials.find(
      (item) => String(item.materialId) === String(materialIds[0]),
    )
    if (material) setPendingTags(material, selected)
    return
  }
  for (const rawId of materialIds) {
    const material = edit.materials.find((item) => String(item.materialId) === String(rawId))
    if (!material) continue
    const base = Array.isArray(material.pendingTags) ? material.pendingTags : material.tags || []
    const merged = new Map(base.map((tag) => [tag.id, tag]))
    selected.forEach((tag) => merged.set(tag.id, tag))
    setPendingTags(material, [...merged.values()])
  }
}
const openTagManager = () => tagDialogsRef.value?.openManager()
const openSingleMaterialTag = (material) => {
  const current = tagsOf(material).map((tag) => tag.id)
  tagDialogsRef.value?.openSingle({
    materialId: String(material.materialId),
    label: `${material.name || '未命名素材'} · ${material.materialId}`,
    current,
  })
}
// 从本地标签库回读任务素材当前绑定的标签，填充「标签」列
const loadEditMaterialTags = async () => {
  const ids = edit.materials.map((item) => String(item.materialId)).filter(Boolean)
  if (!ids.length || !props.advertiserId) return
  try {
    const data = await fetchMaterialTagsByMaterial({
      advertiserId: props.advertiserId,
      materialIds: ids.join(','),
    })
    const mapping = data.items || {}
    edit.materials.forEach((item) => {
      item.tags = mapping[String(item.materialId)] || []
    })
  } catch (err) {
    // 标签回读失败不阻断任务编辑
  }
}
// 标签被删除会同时清除全部绑定：放弃未保存的待绑定选择，重新回读
const onTagsMutated = () => {
  clearPendingTags()
  loadEditMaterialTags()
}
const openMaterialTags = () => {
  const inList = new Set(edit.materials.map((item) => String(item.materialId)))
  const materialIds = selectedMaterials.value
    .filter((item) => !isScreenMaterial(item) && inList.has(String(item.materialId)))
    .map((item) => String(item.materialId))
  if (!materialIds.length) {
    ElMessage.warning('请先勾选需要添加标签的视频素材')
    return
  }
  tagDialogsRef.value?.openBatch({
    materialIds,
    label: `已选 ${materialIds.length} 个素材`,
  })
}

const edit = reactive({
  taskId: '',
  adId: '',
  loading: false,
  saving: false,
  error: '',
  options: null,
  consumed: 0,
  originalMaterialIds: [],
  materials: [],
  screenMaterialId: '',
  // 编辑面板数据时间：来自 edit-options 的缓存元信息，缓存命中时保留原始拉取时刻
  cacheHit: false,
  cacheAgeSeconds: 0,
  generatedAt: '',
  stale: false,
  staleReason: '',
  form: { budget: null, duration: null, bid: null, roi2Goal: null },
})
const editFreshnessLabel = computed(() => relativeText(edit.generatedAt))

// 抖音号昵称优先，没有昵称时退回店铺名；画面追投名称统一为「直播间画面追投-昵称」
const anchorLabel = computed(() => anchorName.value || advertiserName.value || '')
const roomTaskName = computed(() =>
  anchorLabel.value ? `直播间画面追投-${anchorLabel.value}` : '直播间画面追投',
)
// 画面素材只按 ID 识别（列表里的报表行 kind 为 live_screen，编辑接口给的是平台真实 ID）
const isScreenMaterial = (material) =>
  material?.kind === 'live_screen' ||
  Boolean(
    edit.screenMaterialId &&
      String(material?.materialId) === String(edit.screenMaterialId),
  )

const isNil = (value) => value === null || value === undefined

const boostModeLabel = (row) => {
  if (row.scene === 'SMART_BOOST') return '一键起量'
  if (row.scene !== 'MATERIAL_ADD_BUDGET') return row.sceneLabel || '—'
  return row.smartBidType === 'SMART_BID_CUSTOM' || !isNil(row.bid) || !isNil(row.roi2Goal)
    ? '控本追投'
    : '放量追投'
}

const durationText = (row) => {
  if (row.isLongTerm) return '长期投放'
  if (isNil(row.durationHours)) return '—'
  return `${String(row.durationHours).replace(/\.0$/, '')}小时`
}

// 预计结束时间按「开始调控时间 + 调控时长」本地推算，平台不直接返回该字段
const TIME_TIP = '预计结束时间 = 开始调控时间 + 调控时长（本地推算，非平台字段）'

const parseLocalTime = (text) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(text || '')
  if (!match) return null
  return new Date(+match[1], +match[2] - 1, +match[3], +match[4], +match[5], +(match[6] || 0))
}

const pad2 = (value) => String(value).padStart(2, '0')

const endTimeText = (row) => {
  if (row.isLongTerm) return ''
  const start = parseLocalTime(row.windowStart || row.createTime)
  const hours = Number(row.durationHours)
  if (!start || !Number.isFinite(hours) || hours <= 0) return ''
  const end = new Date(start.getTime() + hours * 3600 * 1000)
  return `${pad2(end.getMonth() + 1)}-${pad2(end.getDate())} ${pad2(end.getHours())}:${pad2(end.getMinutes())}`
}

const focusTaskId = ref('')
let focusTimer = null

const taskRowClass = ({ row }) => {
  const classes = row.hasDeal ? [] : ['cti__row--zero']
  // 画面追投只作用于直播间画面这一个素材：隐藏展开编辑入口，改用预算/时长单元格内联编辑
  if (row.isRoomMaterial) classes.push('cti__row--screen')
  if (focusTaskId.value && String(row.taskId) === String(focusTaskId.value)) {
    classes.push('cti__row--focus')
  }
  if (pendingIds[String(row.taskId)]) classes.push('cti__row--pending')
  return classes.join(' ')
}
const materialRowClass = ({ row }) => (row.hasDeal || row.isNew ? '' : 'cti__row--zero')
const costAttributionTip = computed(() => {
  const windowText = costWindow.value
    ? `窗口 ${costWindow.value.start} ~ ${costWindow.value.end}；`
    : ''
  return `${windowText}按小时二部图拆分任务×素材追投消耗：叶子剥离为精确值；剩余 2-core 环内不可唯一拆分，只给可行区间与环消耗占比。`
})
const taskCostTip = (material) => {
  const parts = ['2-core 环内不可唯一拆分，只能给可行区间，不是点估计']
  if (material.taskCostCycleCost) {
    const share = Number(material.taskCostCycleShare || 0) * 100
    parts.push(`该环消耗 ¥${formatMoney(material.taskCostCycleCost)}，占本任务 ${share.toFixed(1)}%`)
  }
  if (material.taskCostCycleHours?.length) {
    parts.push(`环所在小时：${material.taskCostCycleHours.join('、')}`)
  }
  return parts.join('；')
}

// 与后端 _status_actions 完全一致：控成本任务不提供「结束」（平台不支持 DISABLE）
const statusActions = (row) => {
  const custom = row.smartBidType === 'SMART_BID_CUSTOM'
  if (row.status === 'PROCESSING') {
    const actions = ['PAUSE', 'DELETE']
    if (!custom) actions.splice(1, 0, 'DISABLE')
    return actions
  }
  if (row.status === 'DISABLE') {
    const actions = ['ENABLE', 'DELETE']
    if (!custom) actions.splice(1, 0, 'DISABLE')
    return actions
  }
  if (row.status === 'DELETED') return []
  return ['DELETE']
}

const statusActionType = (action) =>
  action === 'DELETE' ? 'danger' : action === 'ENABLE' ? 'success' : 'warning'

const isEditing = (row) => String(edit.taskId) === String(row.taskId)

// 收起态单元格编辑：只提交当前这一个字段；三角展开后由整套面板负责，不再重复出现图标
const cellEdit = reactive({
  key: '',
  taskId: '',
  adId: '',
  field: '',
  text: '',
  saving: false,
})

const canCellEdit = (row, field) => {
  if (isEditing(row)) return false
  const custom = row.smartBidType === 'SMART_BID_CUSTOM'
  if (field === 'budget') return true
  // 控成本追投为长期有效，平台不支持修改时长 -> 不提供入口
  if (field === 'duration') return !custom
  // 列表行没有 targetType 字段，按 control_task/list 的实际取值推断：
  // 控成本任务只有 bid（控成本）或 roi2_goal（控ROI）其中之一有值
  if (field === 'bid') return custom && !isNil(row.bid)
  if (field === 'roi2Goal') return custom && !isNil(row.roi2Goal)
  return false
}

const durationLockedTip = (row) =>
  row.smartBidType === 'SMART_BID_CUSTOM'
    ? '控成本追投为长期有效，平台不支持修改时长'
    : ''

const timeTip = (row) => {
  const locked = durationLockedTip(row)
  if (row.isLongTerm) return locked
  return locked ? `${locked}；${TIME_TIP}` : TIME_TIP
}

const cellValueOf = (row, field) => {
  if (field === 'budget') return row.budget
  if (field === 'duration') return row.durationHours
  if (field === 'bid') return row.bid
  return row.roi2Goal
}

const closeCellEdit = () => {
  cellEdit.key = ''
  cellEdit.taskId = ''
  cellEdit.adId = ''
  cellEdit.field = ''
  cellEdit.text = ''
}

const toggleCellEdit = (visible, row, field) => {
  const key = `${row.taskId}:${field}`
  if (!visible) {
    if (cellEdit.key === key) closeCellEdit()
    return
  }
  if (!canCellEdit(row, field)) return
  const value = cellValueOf(row, field)
  cellEdit.key = key
  cellEdit.taskId = row.taskId
  cellEdit.adId = row.adId || summary.planId || ''
  cellEdit.field = field
  cellEdit.text = isNil(value) ? '' : String(value)
}

const submitCellEdit = async (row, field) => {
  const value = Number(cellEdit.text)
  if (String(cellEdit.text ?? '').trim() === '' || !Number.isFinite(value)) {
    ElMessage.warning('请输入有效数值')
    return
  }
  const payload = {
    advertiserId: props.advertiserId,
    adId: cellEdit.adId,
    taskId: row.taskId,
    confirmed: true,
  }
  // 显示值可能来自缓存：把看到的值带回去，后端写前回源不一致时拒绝本次修改
  if (field === 'budget' && !isNil(row.budget)) payload.expectedBudget = Number(row.budget)
  if (field === 'duration' && !isNil(row.durationHours)) {
    payload.expectedDuration = Number(row.durationHours)
  }
  if (row.status) payload.expectedStatus = row.status
  if (field === 'budget') {
    if (value < 100) {
      ElMessage.warning('调控预算不能低于 100 元')
      return
    }
    if (Number(row.cost) > 0 && value <= Number(row.cost)) {
      ElMessage.warning(`调控预算必须大于该任务已消耗金额（¥${formatMoney(row.cost)}）`)
      return
    }
    const delta = Math.abs(value - Number(row.budget || 0))
    if (delta < 0.005) {
      ElMessage.warning('未检测到修改内容')
      return
    }
    payload.budget = value
  } else if (field === 'duration') {
    if (value < 0.5 || value > 24) {
      ElMessage.warning(`调控时长需在 0.5~24 小时之间（当前 ${value} 小时）`)
      return
    }
    if (Math.abs(value * 2 - Math.round(value * 2)) > 1e-6) {
      ElMessage.warning('调控时长需为 0.5 小时的整数倍')
      return
    }
    if (Math.abs(value - Number(row.durationHours || 0)) < 0.05) {
      ElMessage.warning('未检测到修改内容')
      return
    }
    payload.duration = value
  } else if (field === 'bid') {
    if (value <= 0) {
      ElMessage.warning('成交出价必须大于 0')
      return
    }
    if (Math.abs(value - Number(row.bid || 0)) < 0.005) {
      ElMessage.warning('未检测到修改内容')
      return
    }
    payload.bid = value
  } else if (field === 'roi2Goal') {
    if (value <= 0) {
      ElMessage.warning('净成交 ROI 目标必须大于 0')
      return
    }
    if (Math.abs(value - Number(row.roi2Goal || 0)) < 0.005) {
      ElMessage.warning('未检测到修改内容')
      return
    }
    payload.roi2Goal = value
  }
  cellEdit.saving = true
  try {
    const result = await updateLiveBoardTask(row.taskId, payload, { silent: true })
    // 写后即时回填本行：后端已强制回源并返回最新任务，无需等下一次刷新
    const saved = result?.task || {}
    if (!isNil(saved.budget)) row.budget = saved.budget
    if (!isNil(saved.durationHours)) row.durationHours = saved.durationHours
    if (!isNil(saved.bid)) row.bid = saved.bid
    if (!isNil(saved.roi2Goal)) row.roi2Goal = saved.roi2Goal
    if (result?.uncertain) ElMessage.warning('平台返回待确认，正在回读最新值')
    else ElMessage.success(result?.message || '修改成功')
    closeCellEdit()
    await new Promise((resolve) => setTimeout(resolve, 1200))
    await load()
  } catch (err) {
    showActionError(err)
    // 写前回源发现平台值已变化：关闭单元格编辑并静默回读，以平台当前值为准
    if (isConflictError(err)) closeCellEdit()
    await load(false, true)
  } finally {
    cellEdit.saving = false
  }
}

const actionErrorParts = (err) => {
  const detail = err?.response?.data?.detail
  if (detail && typeof detail === 'object') {
    return {
      message: detail.message || describeApiError(err),
      platformMessage: detail.platformMessage || '',
      platformCode: detail.platformCode ?? null,
    }
  }
  return {
    message: typeof detail === 'string' ? detail : describeApiError(err),
    platformMessage: '',
    platformCode: null,
  }
}

const isConflictError = (err) =>
  err?.response?.status === 409 || Boolean(err?.response?.data?.detail?.conflict)

const showActionError = (err) => {
  const { message, platformMessage, platformCode } = actionErrorParts(err)
  const platformText = [
    platformCode !== null && platformCode !== undefined ? `平台 code=${platformCode}` : '',
    platformMessage ? `平台原文：${platformMessage}` : '',
  ].filter(Boolean).join('\n')
  const text = platformText ? `${message}\n${platformText}` : message
  ElMessageBox.alert(text, '操作失败', { type: 'error', confirmButtonText: '知道了' }).catch(() => {})
}

const confirmAction = async (message) => {
  try {
    await ElMessageBox.confirm(message, '请二次确认', {
      type: 'warning',
      confirmButtonText: '确认',
      cancelButtonText: '取消',
    })
    return true
  } catch {
    return false
  }
}

// quiet=true：后台静默回源，不点亮表格 loading、失败也不清空当前（乐观）状态
const load = async (force = false, quiet = false) => {
  if (!props.advertiserId) return
  if (!quiet) {
    loading.value = true
    error.value = ''
  }
  try {
    // 两个入口共用同一组件与同一套字段：只切换接口，不做任何本地二次计算
    const fetcher = isRecoverable.value ? fetchRecoverableTasks : fetchLiveBoardTasks
    const params = { advertiser_id: props.advertiserId }
    // 「刷新」按钮强制回源：调控中任务绕过 5 分钟快照缓存；可恢复任务回源平台清理已删除任务
    if (force) params.refresh = true
    const result = await fetcher(params, { silent: true })
    // 后端发现距上次回源不足 20 秒：返回的是快照而不是新请求，明确提示避免误以为刷新了
    if (force && !quiet && result?.refreshThrottled) {
      ElMessage.info(result.refreshNotice || '距上次回源过近，本次直接复用快照')
    }
    if (result?.available === false) {
      rows.value = []
      error.value = result.reason || (isRecoverable.value ? '可恢复任务拉取失败' : '调控任务拉取失败')
      return
    }
    advertiserName.value = result.advertiserName || ''
    anchorName.value = result.anchorName || ''
    anchorAvatar.value = result.anchorAvatar || ''
    rows.value = result.items || []
    generatedAt.value = result.generatedAt || ''
    reconciledAt.value = result.reconciledAt || ''
    cacheHit.value = Boolean(result.cacheHit)
    stale.value = Boolean(result.stale)
    staleReason.value = result.staleReason || ''
    costWindow.value = result.costWindow || null
    costAttribution.value = result.costAttribution || null
    liveOn.value = result.liveOn !== false
    summary.activeCount = result.activeCount || 0
    summary.materialCount = result.materialCount || 0
    summary.planId = result.planId || ''
    // 刷新回源清理了平台已删除任务时，明确提示清理数量（仅可恢复池的主动刷新）
    if (isRecoverable.value && force && Number(result.refreshRemoved) > 0) {
      ElMessage.success(`已清理 ${result.refreshRemoved} 个平台已删除的任务`)
    } else if (isRecoverable.value && force && result.refreshSkippedReason) {
      ElMessage.warning(`部分任务未能校验平台状态：${result.refreshSkippedReason}`)
    }
    emit('loaded', {
      items: rows.value.map((row) => ({
        ...row,
        active: row.status === 'PROCESSING',
        materialIds: (row.materials || []).map((item) => String(item.materialId)),
      })),
    })
  } catch (err) {
    if (!quiet) {
      rows.value = []
      error.value = describeApiError(err)
    }
  } finally {
    if (!quiet) loading.value = false
  }
}

const resetEdit = () => {
  clearMaterialSelection()
  clearPendingTags()
  edit.taskId = ''
  edit.adId = ''
  edit.loading = false
  edit.saving = false
  edit.error = ''
  edit.options = null
  edit.consumed = 0
  edit.originalMaterialIds = []
  edit.materials = []
  edit.screenMaterialId = ''
  edit.cacheHit = false
  edit.cacheAgeSeconds = 0
  edit.generatedAt = ''
  edit.stale = false
  edit.staleReason = ''
  edit.form = { budget: null, duration: null, bid: null, roi2Goal: null }
}

const collapseEdit = () => {
  expandKeys.value = []
  resetEdit()
}

// 展开后把编辑面板滚进视口，避免还要手动纵向滚动才能看到「取消 / 保存修改」
let scrollTimer = null
const applyPanelScroll = () => {
  const cell = rootRef.value?.querySelector('.el-table__expanded-cell')
  if (!cell) return
  const rect = cell.getBoundingClientRect()
  const topbar = 76
  if (rect.bottom > window.innerHeight - 8) {
    window.scrollBy({ top: rect.bottom - (window.innerHeight - 8) })
  } else if (rect.top < topbar) {
    window.scrollBy({ top: rect.top - topbar })
  }
}
const scrollEditIntoView = async () => {
  await nextTick()
  applyPanelScroll()
  // 素材/警告等内容渲染后高度还会变化，补一次滚动
  if (scrollTimer) clearTimeout(scrollTimer)
  scrollTimer = setTimeout(applyPanelScroll, 180)
}
let refreshTimer = null
onUnmounted(() => {
  if (scrollTimer) clearTimeout(scrollTimer)
  if (focusTimer) clearTimeout(focusTimer)
  if (refreshTimer) clearTimeout(refreshTimer)
})

// 保存/状态变更后：界面先走乐观更新，回源放后台静默执行，不阻塞按钮反馈。
// 平台写后读有 1s 左右延迟，延迟回读避免把旧值写进 5 分钟缓存。
const refreshAfterMutation = () => {
  collapseEdit()
  startRefreshCooldown()
  if (refreshTimer) clearTimeout(refreshTimer)
  refreshTimer = window.setTimeout(async () => {
    refreshTimer = null
    await load(true, true)
    await nextTick()
    expandKeys.value = []
    resetEdit()
  }, 1200)
}

// 写接口成功后立即把该任务从当前列表移除并同步计数，不等回源
const applyLocalStatus = (row) => {
  const taskId = String(row.taskId)
  rows.value = rows.value.filter((item) => String(item.taskId) !== taskId)
  summary.activeCount = Math.max(0, Number(summary.activeCount || 0) - 1)
  const materialCount = (row.materials || []).length
  summary.materialCount = Math.max(0, Number(summary.materialCount || 0) - materialCount)
  if (String(edit.taskId) === taskId) collapseEdit()
  expandKeys.value = expandKeys.value.filter((key) => String(key) !== taskId)
  emit('loaded', {
    items: rows.value.map((item) => ({
      ...item,
      active: item.status === 'PROCESSING',
      materialIds: (item.materials || []).map((material) => String(material.materialId)),
    })),
  })
}

// 点击可恢复池任务按钮前实时查询平台状态：
// GONE → 直接移出池；PROCESSING → 移出池并通知父级刷新「调控中」；OTHER → 提示不可操作；DISABLE → 可继续
const checkPlatformStatus = async (row) => {
  // 仅可恢复池需要平台状态校验；调控中任务不在池内，调池接口必然 404
  if (!isRecoverable.value) return true
  try {
    const result = await fetchRecoverableTaskPlatformStatus(
      String(row.taskId),
      { advertiser_id: props.advertiserId, ad_id: row.adId || summary.planId || '' },
      { silent: true },
    )
    const status = result?.platformStatus
    if (status === 'GONE') {
      ElMessage.warning(result?.message || '该任务在平台已不存在，已移出可恢复池')
      applyLocalStatus(row)
      return false
    }
    if (status === 'PROCESSING') {
      ElMessage.info(result?.message || '任务已是调控中，已移出可恢复池')
      applyLocalStatus(row)
      emit('restored', { taskId: String(row.taskId), action: 'ENABLE' })
      return false
    }
    if (status === 'OTHER') {
      ElMessage.warning(result?.message || `任务当前为「${result?.label || '不可操作'}」`)
      return false
    }
    // DISABLE：仍为手动暂停，可继续操作
    return true
  } catch (err) {
    showActionError(err)
    return false
  }
}

const openEdit = async (row) => {
  clearMaterialSelection()
  clearPendingTags()
  const adId = row.adId || summary.planId || ''
  const rowMaterials = (row.materials || []).map((item) => ({ ...item, materialId: String(item.materialId) }))
  Object.assign(edit, {
    taskId: String(row.taskId),
    adId: String(adId),
    loading: true,
    saving: false,
    error: '',
    options: null,
    consumed: Number(row.cost) || 0,
    originalMaterialIds: rowMaterials.map((item) => item.materialId),
    materials: rowMaterials,
    screenMaterialId: String(row.screenMaterialId || ''),
    form: { budget: null, duration: null, bid: null, roi2Goal: null },
  })
  if (!adId) {
    edit.loading = false
    edit.error = '缺少计划 ID，无法加载可改项'
    return
  }
  try {
    const result = await fetchLiveBoardTaskEditOptions(
      {
        advertiser_id: props.advertiserId,
        ad_id: adId,
        task_id: row.taskId,
        // 展开行已知 scene 且在投：后端只查该 scene 的 PROCESSING（1 条），不再翻三段历史
        scene: row.scene || '',
        active_only: row.active ? 1 : 0,
      },
      { silent: true },
    )
    edit.options = result
    edit.cacheHit = Boolean(result.cacheHit)
    edit.cacheAgeSeconds = Number(result.cacheAgeSeconds || 0)
    edit.generatedAt = result.generatedAt || ''
    edit.stale = Boolean(result.stale)
    edit.staleReason = result.staleReason || ''
    edit.form = {
      budget: result.task?.budget ?? null,
      duration: result.task?.durationHours ?? null,
      bid: result.task?.bid ?? null,
      roi2Goal: result.task?.roi2Goal ?? null,
    }
    // 任务列表里的素材是「近似归属」，可能因为没有报表数据而为空；
    // 以 edit-options 返回的 materialIds 为准回填，保证素材清单与平台一致。
    const ids = (result.task?.materialIds || []).map((id) => String(id))
    if (ids.length) {
      const known = new Map(rowMaterials.map((item) => [item.materialId, item]))
      const titles = result.task?.materialTitles || {}
      const screenId = String(result.task?.screenMaterialId || row.screenMaterialId || '')
      edit.screenMaterialId = screenId
      // 列表里的画面素材行用报表哨兵 LIVE_SCREEN 聚合，编辑接口给的是平台真实画面素材 ID：
      // 按 screenMaterialId 相等把这一行还原成画面素材，保留真实 ID 与画面消耗/成交指标。
      const screenRow = rowMaterials.find(
        (item) => item.kind === 'live_screen' || item.materialId === 'LIVE_SCREEN',
      )
      edit.originalMaterialIds = ids
      edit.materials = ids.map((id) => {
        if (screenId && id === screenId) {
          return {
            ...(screenRow || {}),
            materialId: id,
            kind: 'live_screen',
            name: roomTaskName.value,
            isNew: false,
          }
        }
        return (
          known.get(id) || {
            materialId: id,
            name: titles[id] || '',
            isNew: true,
            cost: null,
            settleOrderCount: null,
            settleAmount: null,
            roi: null,
            hasDeal: false,
            reportMatched: false,
          }
        )
      })
    }
    await loadEditMaterialTags()
  } catch (err) {
    edit.error = actionErrorParts(err).message
  } finally {
    edit.loading = false
    scrollEditIntoView()
  }
}

// 可恢复任务：点「编辑」与三角展开是同一套行内编辑，只是入口按钮更直观
const openRowEdit = async (row) => {
  // 点击「编辑」前先实时校验平台状态：已删除/已恢复/不可操作时直接处理并终止
  if (!(await checkPlatformStatus(row))) return
  // 画面追投没有素材可选：直接打开预算行内编辑，不展开素材下拉面板
  if (row.isRoomMaterial) {
    toggleCellEdit(true, row, 'budget')
    return
  }
  expandKeys.value = [row.taskId]
  openEdit(row)
}

const onExpandChange = async (row, expandedRows) => {
  // 画面追投行即使被程序化展开，也立即收起并改为预算行内编辑
  if (row.isRoomMaterial) {
    expandKeys.value = []
    toggleCellEdit(true, row, 'budget')
    return
  }
  const opened = expandedRows.some((item) => String(item.taskId) === String(row.taskId))
  if (opened) {
    // 展开前先实时校验平台状态：已删除/已恢复时直接移出池并终止，不再展开报「未找到」
    if (!(await checkPlatformStatus(row))) return
    expandKeys.value = [row.taskId]
    openEdit(row)
  } else if (isEditing(row)) {
    expandKeys.value = []
    resetEdit()
  }
}

// 素材表「查看详情」：按任务 ID 从新到旧匹配当前列表，展开该行并短暂高亮
const focusTask = async ({ taskIds } = {}) => {
  const ids = (taskIds || []).map((id) => String(id)).filter(Boolean)
  if (!ids.length) return
  let row = null
  for (let attempt = 0; attempt < 40; attempt += 1) {
    row = ids.map((id) => rows.value.find((item) => String(item.taskId) === id)).find(Boolean)
    if (row) break
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
  if (!row) {
    ElMessage.warning('未在当前「调控中任务」列表中找到该素材的任务，可能已结束或删除')
    return
  }
  expandKeys.value = [row.taskId]
  openEdit(row)
  const target = String(row.taskId)
  focusTaskId.value = target
  if (focusTimer) clearTimeout(focusTimer)
  focusTimer = setTimeout(() => {
    focusTaskId.value = ''
  }, 3000)
  await nextTick()
  const el = Array.from(
    rootRef.value?.querySelectorAll('.el-table__body-wrapper tbody tr.el-table__row') || [],
  ).find((node) => node.innerText.includes(target))
  el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  const isNewest = target === ids[0]
  let message = `已定位任务 ${target}`
  if (ids.length > 1) {
    message = isNewest
      ? `已定位最新任务 ${target}（该素材共 ${ids.length} 条调控任务）`
      : `最新任务不在当前调控中列表，已定位任务 ${target}（该素材共 ${ids.length} 条调控任务）`
  }
  ElMessage.success(message)
}

// 一键起量不支持改素材；直播间画面任务也不允许替换成视频素材
const materialEditable = computed(() => {
  if (!edit.options?.editable?.materials) return false
  return !edit.materials.some((item) => item.kind === 'live_screen')
})

const pickerSelected = computed(() =>
  edit.materials.map((item) => ({
    materialId: item.materialId,
    title: item.name || item.title || '',
    coverUrl: item.coverUrl || '',
  })),
)

const applyPicked = (items) => {
  const known = new Map(edit.materials.map((item) => [String(item.materialId), item]))
  edit.materials = (items || []).slice(0, MATERIAL_MAX).map((item) => {
    const id = String(item.materialId)
    return (
      known.get(id) || {
        materialId: id,
        name: item.title || '',
        isNew: true,
        cost: null,
        settleOrderCount: null,
        settleAmount: null,
        roi: null,
        hasDeal: false,
        reportMatched: false,
      }
    )
  })
  loadEditMaterialTags()
}

const removeMaterial = (material) => {
  edit.materials = edit.materials.filter((item) => item.materialId !== material.materialId)
  delete material.pendingTags
  clearMaterialSelection()
  if (edit.originalMaterialIds.includes(String(material.materialId))) {
    ElMessage.warning(
      '平台不支持从任务里直接移除素材；需到千川后台删除该素材（后台显示「调控失效/已删除」，本系统接口读不到该状态），否则无法保存',
    )
  }
}

// 实测：control_task/update 只增不删，传更少素材时平台返回成功但清单不变。
// 这里把「移除了原素材」直接判定为不可提交，避免伪造成移除成功。
const removedMaterialIds = computed(() => {
  if (!materialEditable.value) return []
  const current = new Set(edit.materials.map((item) => String(item.materialId)))
  return edit.originalMaterialIds.filter((id) => !current.has(String(id)))
})

const submitBlockReason = computed(() => {
  if (edit.loading || !edit.options) return '正在加载可改项'
  if (removedMaterialIds.value.length) {
    return '平台不支持从任务里直接移除素材；需到千川后台删除该素材（后台显示「调控失效/已删除」，本系统接口读不到该状态）后再保存其他修改'
  }
  if (materialEditable.value && !edit.materials.length) return '至少保留 1 个视频才能保存'
  return ''
})

const canSubmit = computed(
  () => Boolean(edit.options) && !edit.loading && !edit.saving && !submitBlockReason.value,
)

// 待保存标签 → 与已落库标签的差异，只有点「保存修改」时才写标签库
const buildTagChanges = () => {
  const changes = []
  edit.materials.forEach((material) => {
    if (!Array.isArray(material.pendingTags) || isScreenMaterial(material)) return
    const before = new Set((material.tags || []).map((tag) => tag.id))
    const after = new Set(material.pendingTags.map((tag) => tag.id))
    const added = [...after].filter((id) => !before.has(id))
    const removed = [...before].filter((id) => !after.has(id))
    if (added.length || removed.length) {
      changes.push({ materialId: String(material.materialId), added, removed })
    }
  })
  return changes
}

const persistTagChanges = async (changes) => {
  const addedByTag = new Map()
  const removedByTag = new Map()
  const push = (map, tagId, materialId) => {
    if (!map.has(tagId)) map.set(tagId, [])
    map.get(tagId).push(materialId)
  }
  changes.forEach(({ materialId, added, removed }) => {
    added.forEach((tagId) => push(addedByTag, tagId, materialId))
    removed.forEach((tagId) => push(removedByTag, tagId, materialId))
  })
  for (const [tagId, materialIds] of addedByTag) {
    await bindMaterialTags({
      advertiserId: props.advertiserId,
      materialIds,
      tagIds: [tagId],
    })
  }
  for (const [tagId, materialIds] of removedByTag) {
    await unbindMaterialTags({
      advertiserId: props.advertiserId,
      materialIds,
      tagIds: [tagId],
    })
  }
}

const save = async () => {
  const options = edit.options
  if (!options) return
  if (submitBlockReason.value) {
    ElMessage.warning(submitBlockReason.value)
    return
  }
  const task = options.task || {}
  const constraints = options.constraints || {}
  const currentBudget = Number(task.budget ?? 0)
  const payload = {
    advertiserId: props.advertiserId,
    adId: edit.adId,
    taskId: edit.taskId,
    confirmed: true,
  }
  const parts = []

  if (options.editable?.budget) {
    const budget = Number(edit.form.budget)
    if (!Number.isFinite(budget)) return ElMessage.warning('请填写调控预算')
    const min = constraints.budget?.min ?? 100
    if (budget < min) return ElMessage.warning(`调控预算不能低于 ${min} 元`)
    if (edit.consumed > 0 && budget <= edit.consumed) {
      return ElMessage.warning(
        `调控预算必须大于该任务已消耗金额（已消耗 ¥${formatMoney(edit.consumed)}）`,
      )
    }
    if (Math.abs(budget - currentBudget) >= 0.005) {
      // 实测（250→251 调 control_task/budget/update）：平台返回「单次修改预算幅度不能低于10.00元」
      if (Math.abs(budget - currentBudget) < 10) {
        return ElMessage.warning('平台要求单次预算调整幅度不低于 10 元')
      }
      payload.budget = budget
      parts.push(`预算 ¥${formatMoney(currentBudget)} → ¥${formatMoney(budget)}`)
    }
  }

  if (options.editable?.duration) {
    const duration = Number(edit.form.duration)
    const min = constraints.duration?.min ?? 0.5
    const max = constraints.duration?.max ?? 24
    const step = constraints.duration?.step ?? 0.5
    if (!Number.isFinite(duration)) return ElMessage.warning('请填写调控时长')
    if (duration < min || duration > max) {
      return ElMessage.warning(`调控时长需在 ${min}~${max} 小时之间`)
    }
    if (Math.abs(duration / step - Math.round(duration / step)) > 1e-6) {
      return ElMessage.warning(`调控时长需为 ${step} 小时的整数倍`)
    }
    const current = task.durationHours
    if (current == null || Math.abs(duration - Number(current)) >= 0.05) {
      payload.duration = duration
      parts.push(`时长 ${current ?? '—'} → ${duration} 小时`)
    }
  }

  if (options.editable?.roi2Goal && task.targetType === 'ROI') {
    const roi = Number(edit.form.roi2Goal)
    if (!Number.isFinite(roi) || roi <= 0) return ElMessage.warning('净成交 ROI 目标必须大于 0')
    if (task.roi2Goal == null || Math.abs(roi - Number(task.roi2Goal)) >= 0.005) {
      payload.roi2Goal = roi
      parts.push(`净成交 ROI 目标 ${task.roi2Goal ?? '—'} → ${roi}`)
    }
  }

  if (options.editable?.bid && task.targetType === 'BID') {
    const bid = Number(edit.form.bid)
    if (!Number.isFinite(bid) || bid <= 0) return ElMessage.warning('成交出价必须大于 0')
    if (task.bid == null || Math.abs(bid - Number(task.bid)) >= 0.005) {
      payload.bid = bid
      parts.push(`成交出价 ¥${formatMoney(task.bid)} → ¥${formatMoney(bid)}`)
    }
  }

  if (materialEditable.value) {
    const ids = edit.materials.map((item) => String(item.materialId))
    if (!ids.length) return ElMessage.warning('至少保留 1 个视频才能保存')
    if (ids.length > MATERIAL_MAX) return ElMessage.warning(`最多 ${MATERIAL_MAX} 个追投素材`)
    const before = edit.originalMaterialIds
    if (ids.length !== before.length || ids.some((id) => !before.includes(id))) {
      payload.materialIds = ids
      parts.push(`素材 ${before.length} → ${ids.length} 个`)
    }
  }

  const tagChanges = buildTagChanges()
  if (!parts.length && !tagChanges.length) return ElMessage.warning('未检测到修改内容')

  // 写前回源校验：把面板显示的值带回后端；显示可能来自缓存，冲突时以平台值为准
  if (payload.budget != null && !isNil(task.budget)) {
    payload.expectedBudget = Number(task.budget)
  }
  if (payload.duration != null && !isNil(task.durationHours)) {
    payload.expectedDuration = Number(task.durationHours)
  }
  if (task.status) payload.expectedStatus = task.status

  edit.saving = true
  try {
    // 任务本身的修改先落库；只有标签变化时不调用任务更新接口
    const result = parts.length
      ? await updateLiveBoardTask(payload.taskId, payload, { silent: true })
      : null
    if (tagChanges.length) {
      await persistTagChanges(tagChanges)
      clearPendingTags()
    }
    if (result) {
      if (result?.uncertain) {
        ElMessage.warning('结果待确认，正在后台回读')
      } else {
        ElMessage.success(result?.message || '修改成功')
      }
      refreshAfterMutation()
    } else {
      ElMessage.success('标签已保存')
      await loadEditMaterialTags()
    }
  } catch (err) {
    showActionError(err)
    await load(false, true)
    if (isConflictError(err)) {
      // 后端已清掉该账户缓存，重新打开面板会拿到平台当前值
      const current = rows.value.find((item) => String(item.taskId) === String(edit.taskId))
      if (current) openEdit(current)
    }
  } finally {
    edit.saving = false
  }
}

const restorePool = async (row) => {
  const name = row.name || '未命名任务'
  const confirmed = await confirmAction(
    `将先实时校验平台状态，再恢复任务「${name}」（ID ${row.taskId}）。\n确认继续？`,
  )
  if (!confirmed) return
  actionKey.value = `${row.taskId}:RESTORE`
  pendingIds[String(row.taskId)] = 'RESTORE'
  try {
    const result = await restoreRecoverableTask(
      {
        advertiserId: props.advertiserId,
        adId: row.adId || summary.planId,
        taskId: String(row.taskId),
        confirmed: true,
      },
      { silent: true },
    )
    ElMessage.success(result?.message || '已处理')
    if (result?.removed) {
      applyLocalStatus(row)
      if (result?.restored) emit('restored', { taskId: String(row.taskId), action: 'ENABLE' })
    } else {
      await load(false, true)
    }
  } catch (err) {
    // 校验不通过（已结束/不可恢复）时保留池内记录，让用户自行删除
    showActionError(err)
    await load(false, true)
  } finally {
    actionKey.value = ''
    delete pendingIds[String(row.taskId)]
  }
}

const deletePool = async (row) => {
  // 点击「删除」前先实时校验平台状态：平台已删除/已恢复时直接移出池并终止
  if (!(await checkPlatformStatus(row))) return
  const name = row.name || '未命名任务'
  const confirmed = await confirmAction(
    `将从可恢复池移除「${name}」（ID ${row.taskId}）。\n只删除本地记录，不会暂停、结束或删除平台任务。\n确认继续？`,
  )
  if (!confirmed) return
  actionKey.value = `${row.taskId}:DELETE_POOL`
  pendingIds[String(row.taskId)] = 'DELETE_POOL'
  try {
    const result = await deleteRecoverableTask(
      String(row.taskId),
      { advertiser_id: props.advertiserId },
      { silent: true },
    )
    ElMessage.success(result?.message || '已从可恢复池移除')
    applyLocalStatus(row)
  } catch (err) {
    showActionError(err)
  } finally {
    actionKey.value = ''
    delete pendingIds[String(row.taskId)]
  }
}

const runStatus = async (row, action) => {
  const label =
    isRecoverable.value && action === 'ENABLE'
      ? '继续调控'
      : STATUS_LABELS[action] || action
  const name = row.name || '未命名任务'
  const destructive = action === 'DISABLE' || action === 'DELETE'
  const text = destructive
    ? `将要${label}该任务「${name}」（ID ${row.taskId}），该操作不可撤销。\n确认继续？`
    : `将要${label}该任务「${name}」（ID ${row.taskId}）。\n确认继续？`
  if (!(await confirmAction(text))) return

  // 确认后立刻给出行级反馈：按钮转圈 + 整行降透明度
  actionKey.value = `${row.taskId}:${action}`
  pendingIds[String(row.taskId)] = action
  try {
    const result = await updateLiveBoardTaskStatus(
      {
        advertiserId: props.advertiserId,
        adId: row.adId || summary.planId,
        taskIds: [String(row.taskId)],
        optType: action,
        // 写前回源校验：状态已变化时后端拒绝并返回平台当前状态
        expectedStatuses: row.status ? { [String(row.taskId)]: row.status } : {},
        confirmed: true,
      },
      { silent: true },
    )
    const failures = result?.failures || []
    if (failures.length) {
      // 失败不做本地变更（等同于保持原状态），只做静默回读对账
      ElMessage.error(failures[0]?.message || `${label}失败`)
      await load(false, true)
    } else {
      ElMessage.success(result?.message || `${label}成功`)
      // 写成功立即本地移除该任务、同步计数，回源交给后台静默刷新
      applyLocalStatus(row)
      // 恢复成功：通知父级刷新「调控中任务」，本池随后自动少一条
      if (isRecoverable.value) emit('restored', { taskId: String(row.taskId), action })
      // 状态变更成功：父级（大屏卡片）据此立即扣减在调任务/素材数并 refresh=true 重拉该卡
      emit('changed', {
        advertiserId: props.advertiserId,
        action,
        taskIds: [String(row.taskId)],
        materialCount: (row.materials || []).length,
      })
      refreshAfterMutation()
    }
  } catch (err) {
    // 请求失败时行未做任何本地改动，无需回滚，只提示并静默对账
    showActionError(err)
    await load(false, true)
  } finally {
    actionKey.value = ''
    delete pendingIds[String(row.taskId)]
  }
}

watch(
  () => props.advertiserId,
  () => {
    collapseEdit()
    load()
  },
  { immediate: true },
)

defineExpose({ reload: load, focusTask })
</script>

<style scoped>
.cti__summary {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  font-size: 12.5px;
  color: var(--qc-ink-2);
}

.cti__freshness {
  color: var(--qc-ink-3);
}

.cti__summary .el-button {
  margin-left: auto;
}

.cti__legend {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.cti__legend-sep {
  opacity: 0.6;
}

.cti__zero-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--qc-danger);
}

.cti__tag {
  margin-left: 6px;
}

/* 画面追投：头像 + 固定名称；不改变行高与列宽 */
.cti__name {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  vertical-align: middle;
}

.cti__name > span:last-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 压缩到头像 20px，保证行高与未加头像的行一致 */
.cti__name :deep(.room-avatar) {
  width: 20px;
  height: 20px;
  font-size: 10px;
  border-radius: 6px;
}

/* 调控时间列：第一行时长+编辑图标，第二行预计结束；整体居中并与「长期投放」同轴 */
.cti-time {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  width: 100%;
  min-width: 0;
  min-height: 31px;
}

.cti__time {
  position: relative;
  font-size: 11px;
  white-space: nowrap;
}

.cti-cell.cti__time {
  line-height: 16px;
}

/* 图标绝对定位在「小时」右侧，不参与布局，保证时长文字中心与「长期投放」同轴 */
.cti__time .cti-cell__icon {
  position: absolute;
  top: 50%;
  left: 100%;
  margin-left: 2px;
  transform: translateY(-50%);
}

.cti__end {
  font-size: 10px;
  line-height: 14px;
  color: var(--el-text-color-secondary, #909399);
  white-space: nowrap;
}

.cti__longterm {
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
}

/* 从素材表「查看详情」跳转时短暂高亮目标任务行 */
.cti :deep(.el-table__body-wrapper .el-table__row.cti__row--focus > td) {
  background: #fff7e6;
}

/* 操作提交中：整行降透明度，配合按钮转圈给出即时反馈 */
.cti :deep(.el-table__body-wrapper .el-table__row.cti__row--pending > td) {
  opacity: 0.55;
  transition: opacity 0.15s ease;
}

/* 收起态单字段编辑：数值 + 小铅笔，点击弹出只改该字段的小面板 */
.cti-cell {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  line-height: inherit;
  cursor: pointer;
}

.cti-cell:hover {
  color: var(--qc-primary, #409eff);
}

.cti-cell__icon {
  font-size: 11px;
  opacity: 0.45;
  transition: opacity 0.15s;
}

.cti-cell:hover .cti-cell__icon {
  opacity: 1;
}

.cti-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cti-editor__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink);
}

.cti-editor__input {
  width: 100%;
}

.cti-editor__hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--qc-ink-2);
}

.cti-editor__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* 压缩单元格内边距，13 列在 1366 视口下也能整行完整展示，不出现横向滚动条 */
.cti :deep(.el-table .cell) {
  padding: 0 5px;
  font-size: 12px;
  white-space: nowrap;
}

/* 状态 / 无成交标签收紧内边距与字号，避免窄列把标签文字截断 */
.cti :deep(.el-table .el-tag) {
  padding: 0 4px;
  font-size: 11px;
}

.cti :deep(.el-table th.el-table__cell .cell) {
  white-space: nowrap;
}

/* 展开行自带 20px 50px 内边距，压缩后编辑面板才有足够可用宽度 */
.cti :deep(.el-table__expanded-cell[class*='cell']) {
  padding: 8px 12px;
}

.cti :deep(.el-table__expanded-cell) {
  scroll-margin-top: 72px;
}

.cti__actions {
  display: flex;
  gap: 2px;
  flex-wrap: wrap;
}

.cti__actions .el-button + .el-button {
  margin-left: 0;
}

.cti-edit {
  padding: 2px 4px 8px;
}

.cti-edit__pending {
  display: flex;
  align-items: center;
  min-height: 64px;
  padding-left: 4px;
  font-size: 12.5px;
  color: var(--qc-ink-2);
}

.cti-edit__block {
  margin-bottom: 10px;
}

.cti-edit__freshness {
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.cti-edit__freshness.is-stale {
  color: var(--el-color-warning);
}

.cti-edit__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  row-gap: 6px;
  margin-bottom: 6px;
  font-size: 12.5px;
  color: var(--qc-ink-2);
}

.cti-edit__taskcost {
  margin-left: auto;
}

.cti-edit__head-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.cti-edit__title {
  font-weight: 600;
  color: var(--qc-ink);
}

.cti-edit__warn {
  margin-top: 6px;
  font-size: 12px;
  color: var(--qc-danger);
}

.cti-edit__topbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.cti-edit__topbar b {
  color: var(--qc-ink-1);
}

.cti-edit__pending-tags {
  margin-left: auto;
  font-size: 12px;
  color: var(--el-color-warning);
}

.cti-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px 4px;
}

.cti-tags .el-button {
  padding: 0;
  height: auto;
}

.cti-tags__pending {
  font-size: 11px;
  color: var(--el-color-warning);
}

.cti-edit__form {
  max-width: 620px;
}

.cti-edit__tip {
  margin-left: 10px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.cti-edit__footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 8px;
}

.cti-edit__warn-inline {
  margin-right: auto;
  font-size: 12px;
  color: var(--qc-danger);
}

:deep(.cti__row--zero) {
  color: var(--qc-danger);
}

/* 画面追投：隐藏展开入口，预算/时长改走单元格内联编辑，避免出现素材下拉 */
:deep(.cti__row--screen .el-table__expand-icon) {
  visibility: hidden;
  pointer-events: none;
}
</style>
