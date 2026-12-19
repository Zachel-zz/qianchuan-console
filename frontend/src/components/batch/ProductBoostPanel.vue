<template>
  <div class="product-control">
    <div class="product-control__bar">
      <div class="product-control__group">
        <span class="product-control__label">统计周期</span>
        <DateRangePicker
          :period="period"
          :model-value="customRange"
          :max-span-days="PRODUCT_REPORT_MAX_LOOKBACK_DAYS"
          :min-date="minSelectableDate"
          :min-date-hint="`推商品报表仅支持近 ${PRODUCT_REPORT_MAX_LOOKBACK_DAYS} 天数据`"
          @change="onDateRangeChange"
        />
      </div>
      <span class="product-control__freshness" :class="{ 'is-stale': freshness.stale }">
        数据截至 {{ freshness.text }}
      </span>
      <el-button size="small" @click="reloadAll">刷新</el-button>
    </div>

    <!-- 与商品库同一组件、同一数据源、同一口径 -->
    <CatalogSummary :summary="summary" />

    <div class="product-control__views" role="tablist" aria-label="商品追投视图">
      <button
        v-for="item in VIEWS"
        :key="item.key"
        type="button"
        role="tab"
        class="product-control__view"
        :class="{ 'is-active': view === item.key }"
        :aria-selected="view === item.key"
        @click="view = item.key"
      >
        {{ item.title }}
      </button>
    </div>

    <template v-if="view === 'product'">
      <section class="panel">
        <div class="panel__head">
          <h2 class="panel__title">商品视图</h2>
          <span class="muted" style="font-size: 12px; margin-right: auto">
            与商品库同一份数据 · 共 {{ formatNumber(total) }} 个商品
          </span>
          <el-button
            size="small"
            type="primary"
            class="pc-new-plan"
            @click="openCreatePlan"
          >
            新建计划
          </el-button>
        </div>
        <div class="product-control__filters">
          <el-input
            v-model="keyword"
            size="small"
            clearable
            placeholder="搜索商品 ID / 商品名称"
            class="product-control__search"
            @keyup.enter="search"
            @clear="search"
          />
          <el-select v-model="planType" size="small" style="width: 140px">
            <el-option label="全部计划类型" value="all" />
            <el-option label="商品自选" value="self" />
            <el-option label="全店托管" value="full" />
          </el-select>
          <el-select v-model="hasCost" size="small" style="width: 130px">
            <el-option label="全部消耗" value="all" />
            <el-option label="有消耗" value="has_cost" />
            <el-option label="无消耗" value="no_cost" />
          </el-select>
          <el-button size="small" @click="resetFilters">重置</el-button>
        </div>
        <!-- 照搬商品库表格：同一数据源、同一口径，含展开下钻（商品投产口径 + 挂车短视频投放数据） -->
        <ProductLibraryTable
          :rows="data.items || []"
          :loading="loading"
        />
        <div class="product-control__pager">
          <el-pagination
            :current-page="page"
            :page-size="pageSize"
            :total="total"
            :page-sizes="[10, 20, 50, 100, 200]"
            layout="total, sizes, prev, pager, next"
            background
            @current-change="onPageChange"
            @size-change="onSizeChange"
          />
        </div>
      </section>
    </template>

    <template v-else>
      <div class="product-control__slices" role="tablist" aria-label="计划视图切片">
        <button
          v-for="item in PLAN_SLICES"
          :key="item.key"
          type="button"
          role="tab"
          class="product-control__slice"
          :class="{ 'is-active': planSlice === item.key }"
          :aria-selected="planSlice === item.key"
          @click="planSlice = item.key"
        >
          {{ item.title }}
        </button>
        <span class="product-control__freshness" :class="{ 'is-stale': planFreshness.stale }">
          计划数据截至 {{ planFreshness.text }}
        </span>
      </div>

      <!-- 商品自选才有搜索/消耗/状态筛选；全店托管只有一条计划，整行删掉 -->
      <div v-if="planSlice === 'self'" class="product-control__filters">
        <el-button
          size="small"
          type="primary"
          class="pc-new-plan"
          @click="openCreatePlan"
        >
          新建计划
        </el-button>
        <el-input
          v-model="planKeyword"
          size="small"
          clearable
          placeholder="搜索计划名称 / 计划ID"
          class="product-control__search"
          @keyup.enter="loadPlans()"
          @clear="loadPlans()"
        />
        <el-select v-model="planHavingCost" size="small" style="width: 120px" @change="loadPlans()">
          <el-option label="全部消耗" value="ALL" />
          <el-option label="有消耗" value="YES" />
          <el-option label="无消耗" value="NO" />
        </el-select>
        <el-select v-model="planStatus" size="small" style="width: 150px" @change="loadPlans()">
          <el-option label="全部状态" value="ALL" />
          <el-option label="投放中" value="DELIVERY_OK" />
          <el-option label="已暂停" value="DISABLE" />
          <el-option label="新建审核中" value="AUDIT" />
          <el-option label="修改审核中" value="REAUDIT" />
          <el-option label="审核不通过" value="OFFLINE_AUDIT" />
          <el-option label="已完成" value="TIME_DONE" />
          <el-option label="已删除" value="DELETED" />
          <el-option label="余额不足" value="OFFLINE_BALANCE" />
          <el-option label="系统暂停" value="SYSTEM_DISABLE" />
          <el-option label="冻结" value="FROZEN" />
        </el-select>
        <el-button size="small" @click="resetPlanFilters">重置</el-button>
      </div>

      <div
        v-if="planListErrorMessage"
        class="product-control__notice product-control__notice--error"
        data-testid="qc-product-plan-error"
        :data-state="planListPartial ? 'partial' : 'error'"
      >
        <strong>商品计划列表取数失败</strong>
        <p>{{ planListErrorMessage }}</p>
        <p>结果不完整，已阻断计划列表与在投统计展示，避免把部分数据当全量。</p>
      </div>

      <div class="product-control__plan-layout">
        <section class="panel product-control__plan-table">
          <div class="panel__head">
            <h2 class="panel__title">
              {{ planSlice === 'self' ? '商品自选计划' : '全店托管计划' }}
            </h2>
            <span v-if="planListErrorMessage" class="muted" style="font-size: 12px">
              已阻断，未展示计划列表
            </span>
            <span v-else class="muted" style="font-size: 12px">
              <template v-if="planSlice === 'self'">
                共 {{ slicePlans.length }} 条 · 来源未知计划只读，接口层同样拒绝调控
              </template>
              <template v-else>
                共 {{ slicePlans.length }} 条 · 全店托管计划唯一且只读，不支持一键起量 / 素材追投，
                可展开查看商品与挂车短视频
              </template>
            </span>
          </div>

          <div v-if="planSlice === 'full'" class="pc-agc">
            <div class="pc-agc__text">
              <strong>AGC 自动创意</strong>
              <span>
                全店托管由系统自动生成创意，计划与调控均只读；如需补充素材，请前往千川后台操作。
              </span>
            </div>
            <el-button size="small" disabled title="全店托管只读，请在千川后台补充素材">
              添加更多素材
            </el-button>
          </div>

          <el-table
            v-loading="planLoading"
            :data="slicePlans"
            row-key="planId"
            size="small"
            border
            scrollbar-always-on
            :empty-text="planEmptyText"
            @expand-change="onPlanExpand"
          >
            <el-table-column type="expand" width="36">
              <template #default="{ row }">
                <!-- 计划 → 商品：与商品视图同一张表（标签/销量/库存/上架时间），
                     商品行继续展开即进入商品视图同款「投产口径 + 挂车短视频」下钻 -->
                <div class="pc-plan-products">
                  <ProductLibraryTable
                    :rows="planProductsCache[row.planId]?.products || []"
                    :loading="Boolean(planProductsCache[row.planId]?.loading)"
                    hide-tail-columns
                  />
                  <p
                    v-if="!planProductsCache[row.planId]?.loading && !planProductsCache[row.planId]?.products?.length"
                    class="muted pc-plan-products__empty"
                  >
                    该计划在所选周期内暂无商品数据
                  </p>
                  <div
                    v-if="(planProductsCache[row.planId]?.total || 0) > planProductPageSize"
                    class="pc-plan-products__pager"
                  >
                    <el-pagination
                      :current-page="planProductsCache[row.planId].page"
                      :page-size="planProductPageSize"
                      :total="planProductsCache[row.planId].total"
                      :page-sizes="PLAN_PRODUCT_PAGE_SIZES"
                      layout="total, sizes, prev, pager, next"
                      small
                      background
                      @current-change="(p) => loadPlanProducts(row.planId, p)"
                      @size-change="onPlanProductSizeChange"
                    />
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="计划" min-width="180" fixed>
              <template #default="{ row }">
                <div class="pc-plan__name">{{ row.name || '未命名计划' }}</div>
                <div class="pc-plan__sub mono">ID {{ row.planId }}</div>
              </template>
            </el-table-column>
            <el-table-column label="商品数" width="76" align="center">
              <template #default="{ row }">{{ formatNumber(row.productCount) }}</template>
            </el-table-column>
            <el-table-column label="素材数" width="76" align="center">
              <template #default="{ row }">{{ formatNumber(row.materialCount) }}</template>
            </el-table-column>
            <el-table-column label="投放状态" width="92" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.statusType || 'info'" effect="plain">
                  {{ row.statusLabel || '未知' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="投放设置" min-width="210">
              <template #default="{ row }">
                <el-popover
                  :visible="isCellEditing(row, 'budget')"
                  placement="bottom-start"
                  :width="300"
                  @update:visible="(visible) => onCellPopoverToggle(visible)"
                >
                  <template #reference>
                    <div
                      class="pc-plan__setting pc-plan__setting--editable"
                      :title="row.editable ? '点击修改日预算' : row.blockedReason"
                      @click="beginCellEdit(row, 'budget')"
                    >
                      日预算
                      <b>{{ row.budget == null ? '不限' : `¥${formatMoney(row.budget)}` }}</b>
                      <el-icon v-if="row.editable" class="pc-plan__pencil"><EditPen /></el-icon>
                    </div>
                  </template>
                  <div class="pc-cell-edit">
                    <div class="pc-cell-edit__label">日预算 <b class="pc-cell-edit__req">*</b></div>
                    <el-input v-model="cellEdit.value" class="pc-cell-edit__input" placeholder="请输入">
                      <template #suffix>元</template>
                    </el-input>
                    <p class="pc-cell-edit__hint">预算需要在 300~999999999.99 之间</p>
                    <div class="pc-cell-edit__actions">
                      <el-button size="small" @click="closeCellEdit">取消</el-button>
                      <el-button
                        size="small"
                        type="primary"
                        :loading="cellEdit.saving"
                        @click="saveCellEdit(row)"
                      >
                        确定
                      </el-button>
                    </div>
                  </div>
                </el-popover>

                <el-popover
                  :visible="isCellEditing(row, 'roiGoal')"
                  placement="bottom-start"
                  :width="300"
                  @update:visible="(visible) => onCellPopoverToggle(visible)"
                >
                  <template #reference>
                    <div
                      class="pc-plan__setting pc-plan__setting--editable"
                      :title="row.editable ? '点击修改综合ROI目标' : row.blockedReason"
                      @click="beginCellEdit(row, 'roiGoal')"
                    >
                      综合ROI目标
                      <b>{{ row.roiGoal == null ? '未知' : row.roiGoal }}</b>
                      <el-icon v-if="row.editable" class="pc-plan__pencil"><EditPen /></el-icon>
                    </div>
                  </template>
                  <div class="pc-cell-edit">
                    <div class="pc-cell-edit__label">综合ROI目标 <b class="pc-cell-edit__req">*</b></div>
                    <el-input v-model="cellEdit.value" class="pc-cell-edit__input" placeholder="请输入" />
                    <p class="pc-cell-edit__hint">ROI目标需在 0.01~100 之间，最多两位小数</p>
                    <p class="pc-cell-edit__hint pc-cell-edit__hint--warn">
                      1 小时内调整 ROI 目标会导致成本保障失效，请确认
                    </p>
                    <div class="pc-cell-edit__actions">
                      <el-button size="small" @click="closeCellEdit">取消</el-button>
                      <el-button
                        size="small"
                        type="primary"
                        :loading="cellEdit.saving"
                        @click="saveCellEdit(row)"
                      >
                        确定
                      </el-button>
                    </div>
                  </div>
                </el-popover>
              </template>
            </el-table-column>
            <el-table-column v-if="planSlice === 'self'" label="营销服务" min-width="160">
              <template #default="{ row }">
                <div class="pc-plan__services">
                  <el-button
                    link
                    type="primary"
                    :disabled="!row.controllable"
                    :title="row.controllable ? '' : row.blockedReason"
                    @click="emit('oneclick-plan', row)"
                  >
                    一键起量
                  </el-button>
                  <el-button
                    link
                    type="success"
                    :disabled="!row.controllable"
                    :title="row.controllable ? '' : row.blockedReason"
                    @click="emit('boost-plan', row)"
                  >
                    素材追投
                  </el-button>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="调控工具" width="204" align="center">
              <template #default="{ row }">
                <el-button
                  link
                  type="primary"
                  :disabled="!row.editable"
                  :title="row.editable ? '编辑日预算 / ROI目标 / 投放状态' : row.blockedReason"
                  @click="openEditPlan(row)"
                >
                  编辑
                </el-button>
                <el-button
                  link
                  :type="row.inDelivery ? 'warning' : 'success'"
                  :disabled="!row.editable"
                  :title="row.inDelivery ? '关闭后计划立即停止投放' : '开启后计划恢复投放'"
                  @click="togglePlanStatus(row)"
                >
                  {{ row.inDelivery ? '关闭' : '开启' }}
                </el-button>
                <el-button link @click="openLog(row)">日志</el-button>
                <el-button
                  link
                  type="danger"
                  :disabled="!row.deletable"
                  :title="row.deletable ? '删除计划（不可恢复）' : '该计划来源未知，暂不支持删除'"
                  @click="handleDeletePlan(row)"
                >
                  删除
                </el-button>
              </template>
            </el-table-column>
            <el-table-column label="综合成本" width="100" align="right">
              <template #header>
                <FieldHint :content="METRIC_HINTS.cost" label="综合成本" />
              </template>
              <template #default="{ row }">
                <span class="num">¥{{ formatMoney(row.metrics?.cost) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="整体成交金额" width="120" align="right">
              <template #header>
                <FieldHint :content="METRIC_HINTS.gmvGross" label="整体成交金额" />
              </template>
              <template #default="{ row }">
                <span class="num">¥{{ formatMoney(row.metrics?.gmv) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="1h 净成交" width="112" align="right">
              <template #header>
                <FieldHint :content="METRIC_HINTS.settle1h" label="1h 净成交" />
              </template>
              <template #default="{ row }">
                <span class="num">¥{{ formatMoney(row.metrics?.settleAmount) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="1h 退款率" width="98" align="center">
              <template #header>
                <FieldHint :content="METRIC_HINTS.refundRate" label="1h 退款率" />
              </template>
              <template #default="{ row }">{{ formatPercent(row.metrics?.refundRate) }}</template>
            </el-table-column>
            <el-table-column :label="NET_SETTLE_ROI_LABEL" width="130" align="center">
              <template #header>
                <FieldHint :content="METRIC_HINTS.roiNet" :label="NET_SETTLE_ROI_LABEL" />
              </template>
              <template #default="{ row }">{{ formatRoi(row.metrics?.roi) }}</template>
            </el-table-column>
          </el-table>
        </section>
      </div>

      <slot name="tasks" />
    </template>

    <el-dialog v-model="logVisible" :title="`调控日志 · ${logPlan?.name || logPlan?.planId || ''}`" width="980px">
      <ControlTaskTable
        v-if="logVisible && logPlan"
        :key="logPlan.planId"
        :advertiser-id="accountStore.currentAccountId"
        :plan-id="logPlan.planId"
        marketing-goal="VIDEO_PROM_GOODS"
      />
    </el-dialog>

    <!-- 编辑计划：预算 / ROI目标 / 投放开关（全店托管同样可改，但不支持起量与追投） -->
    <el-dialog v-model="editPlanVisible" title="编辑计划" width="520px">
      <div v-if="editPlanRow" class="pc-edit">
        <div class="pc-edit__head">
          <span class="pc-edit__name" :title="editPlanRow.name">{{ editPlanRow.name || '未命名计划' }}</span>
          <span class="mono muted">ID {{ editPlanRow.planId }}</span>
        </div>
        <p class="pc-edit__note">
          <template v-if="editPlanRow.planType === 'full'">
            全店托管计划：支持修改日预算 / 支付ROI目标 / 投放开关；不支持一键起量与素材追投。
          </template>
          <template v-else>
            确认修改后会直接调用千川接口修改线上计划，请确认数值后再提交。
          </template>
        </p>
        <el-form label-position="top">
          <el-form-item label="日预算(元)">
            <el-input-number
              v-model="editForm.budget"
              :min="0"
              :precision="2"
              :step="100"
              :controls="false"
              placeholder="留空表示不限"
              class="pc-edit__input"
            />
          </el-form-item>
          <el-form-item label="支付ROI目标">
            <el-input-number
              v-model="editForm.roi2Goal"
              :min="0.01"
              :precision="2"
              :step="0.1"
              :controls="false"
              class="pc-edit__input"
            />
          </el-form-item>
          <el-form-item label="投放状态">
            <el-radio-group v-model="editForm.optStatus">
              <el-radio-button value="ENABLE">开启投放</el-radio-button>
              <el-radio-button value="DISABLE">暂停投放</el-radio-button>
            </el-radio-group>
          </el-form-item>
        </el-form>

        <!-- 改动明细：与原值逐项对照，未改动时不展示 -->
        <div v-if="editDiff.length" class="pc-edit__diff">
          <div class="pc-edit__diff-title">本次修改</div>
          <div v-for="item in editDiff" :key="item.key" class="pc-edit__diff-row">
            <span class="pc-edit__diff-label">{{ item.label }}</span>
            <span class="pc-edit__diff-value num">{{ item.before }} → {{ item.after }}</span>
          </div>
          <p v-if="editRoiChanged" class="pc-edit__warn">
            1 小时内调整 ROI 目标会导致成本保障失效，请确认
          </p>
        </div>
      </div>
      <template #footer>
        <el-button size="small" @click="editPlanVisible = false">取消</el-button>
        <el-button
          size="small"
          type="primary"
          :loading="editSaving"
          :disabled="!editDiff.length"
          @click="submitEditPlan"
        >
          确认修改
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="createPlanVisible" title="新建商品推广计划" width="720px" top="4vh">
      <div v-loading="createPlanLoading" class="pc-create">
        <!-- 板块1：选择投放对象 -->
        <section class="pc-create__section">
          <h3 class="pc-create__title">1. 选择投放对象</h3>
          <div class="pc-create__products">
            <div
              v-for="p in selectedProducts"
              :key="p.productId"
              class="pc-create__product"
              :class="{ 'is-conflict': conflictProductIds.includes(String(p.productId)) }"
            >
              <ProductCover
                :advertiser-id="p.advertiserId || accountStore.currentAccountId"
                :product-id="p.productId"
                :size="36"
                :radius="4"
              />
              <div class="pc-create__pinfo">
                <div class="pc-create__pname" :title="p.name">{{ p.name || '未命名商品' }}</div>
                <div class="pc-create__psub mono">ID {{ p.productId }}</div>
                <div v-if="conflictProductIds.includes(String(p.productId))" class="pc-create__conflict">
                  该商品已存在计划内，无法选择投放
                </div>
              </div>
              <el-button link type="danger" size="small" @click="removeSelectedProduct(p)">移除</el-button>
            </div>
            <el-button class="pc-create__add" size="small" type="primary" @click="openProductPicker">
              + 添加商品（已选 {{ selectedProducts.length }}/30）
            </el-button>
          </div>
          <div class="pc-create__row">
            <span class="pc-create__label">抖音号 <b class="pc-create__req">*</b></span>
            <el-select
              v-model="createPlanForm.awemeId"
              size="small"
              filterable
              placeholder="必选：本店铺抖音号或授权达人抖音号"
              style="width: 320px"
              :loading="awemeLoading"
            >
              <el-option-group
                v-for="group in awemeGroups"
                :key="group.label"
                :label="group.label"
              >
                <el-option
                  v-for="a in group.options"
                  :key="a.awemeId"
                  :label="`${a.name}（ID ${a.awemeId}）`"
                  :value="a.awemeId"
                />
              </el-option-group>
            </el-select>
          </div>
        </section>

        <!-- 板块2：素材创意 -->
        <section class="pc-create__section">
          <h3 class="pc-create__title">2. 素材创意</h3>
          <div class="pc-create__row">
            <span class="pc-create__label">智能优选素材</span>
            <el-tag size="small" type="danger" effect="plain">必选</el-tag>
            <span class="muted">自动获取优化素材的主图、图文、商品卡</span>
          </div>
          <div class="pc-create__row">
            <span class="pc-create__label">AIGC 动态创意</span>
            <el-switch v-model="createPlanForm.aigcEnabled" :disabled="!canEnableAigc" />
            <span class="muted">
              {{ canEnableAigc ? '启用后系统自动生成素材' : '需先选完商品和抖音号后启用' }}
            </span>
          </div>
        </section>

        <!-- 板块3：营销目标与预算 -->
        <section class="pc-create__section">
          <h3 class="pc-create__title">3. 营销目标与预算</h3>
          <div class="pc-create__row">
            <span class="pc-create__label">支付ROI目标 <b class="pc-create__req">*</b></span>
            <el-input-number
              v-model="createPlanForm.roi2Goal"
              :min="0.01"
              :precision="2"
              :step="0.1"
              placeholder="必填"
            />
          </div>
          <div class="pc-create__row">
            <span class="pc-create__label">投放预算</span>
            <el-input-number
              v-model="createPlanForm.budget"
              :min="0"
              :precision="2"
              :step="100"
              placeholder="0 或留空为不限"
            />
          </div>
          <div class="pc-create__row">
            <span class="pc-create__label">投放时间</span>
            <el-radio-group v-model="createPlanForm.scheduleType">
              <el-radio-button value="SCHEDULE_FROM_NOW">从今日起长期投放</el-radio-button>
              <el-radio-button value="SCHEDULE_START_END">设置起止日期</el-radio-button>
            </el-radio-group>
          </div>
          <div v-if="createPlanForm.scheduleType === 'SCHEDULE_START_END'" class="pc-create__row">
            <span class="pc-create__label">起止日期</span>
            <el-date-picker
              v-model="createPlanForm.dateRange"
              type="daterange"
              size="small"
              start-placeholder="开始日期"
              end-placeholder="结束日期"
              value-format="YYYY-MM-DD"
              style="width: 300px"
            />
          </div>
        </section>

        <!-- 板块4：增值权益 -->
        <section class="pc-create__section">
          <h3 class="pc-create__title">4. 增值权益</h3>
          <div class="pc-create__row">
            <span class="pc-create__label">智能优惠券</span>
            <el-switch v-model="createPlanForm.qcpxEnabled" />
            <span class="muted">已启用享平台额外补贴</span>
          </div>
        </section>

        <!-- 板块5：计划名称 -->
        <section class="pc-create__section">
          <h3 class="pc-create__title">5. 计划名称</h3>
          <el-input
            v-model="createPlanForm.name"
            placeholder="选填，1~100 字符"
            maxlength="100"
            show-word-limit
          />
        </section>
      </div>
      <template #footer>
        <el-button size="small" @click="createPlanVisible = false">取消</el-button>
        <el-button
          size="small"
          type="primary"
          :loading="createPlanLoading"
          @click="submitCreatePlan"
        >
          创建计划
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="productPickerVisible" title="选择商品" width="920px" top="4vh">
      <div class="pc-picker">
        <div class="pc-picker__filters">
          <el-input
            v-model="pickerKeyword"
            size="small"
            clearable
            placeholder="搜索商品名称 / 商品ID"
            class="pc-picker__search"
            @keyup.enter="pickerPage = 1; loadPickerProducts()"
            @clear="pickerPage = 1; loadPickerProducts()"
          />
          <el-checkbox v-model="pickerAvailableOnly" size="small" @change="pickerPage = 1; loadPickerProducts()">只看可投商品</el-checkbox>
          <el-checkbox v-model="pickerRunGoodOnly" size="small" @change="onRunGoodToggle">只看跑量优选商品</el-checkbox>
          <el-select
            v-model="pickerTag"
            size="small"
            clearable
            placeholder="标签筛选"
            style="width: 150px"
            :disabled="pickerRunGoodOnly"
            @change="pickerPage = 1; loadPickerProducts()"
          >
            <el-option v-for="t in PRODUCT_TAG_OPTIONS" :key="t" :label="t" :value="t" />
          </el-select>
        </div>
        <el-table
          v-loading="pickerLoading"
          :data="pickerProducts"
          row-key="productId"
          size="small"
          border
          max-height="440"
          @selection-change="onPickerSelectionChange"
          @sort-change="onPickerSortChange"
        >
          <el-table-column type="selection" width="40" />
          <el-table-column label="商品" min-width="260">
            <template #default="{ row }">
              <div class="pc-cell">
                <ProductCover
                  :advertiser-id="row.advertiserId || accountStore.currentAccountId"
                  :product-id="row.productId"
                  :size="36"
                  :radius="4"
                  eager
                />
                <div class="pc-cell__text">
                  <div class="pc-cell__name" :title="row.name">{{ row.name || '未命名商品' }}</div>
                  <div class="pc-cell__sub mono">ID {{ row.productId }}</div>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="标签" min-width="180" align="center">
            <template #default="{ row }">
              <div v-if="String(row.tags || '').trim()" class="ptags">
                <span
                  v-for="tag in String(row.tags || '').split(',').filter(Boolean)"
                  :key="tag"
                  class="ptags__item"
                  :class="{ 'ptags__item--promo': isPromoTag(tag) }"
                >
                  {{ tag }}
                </span>
              </div>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="类目" width="130" align="center" show-overflow-tooltip>
            <template #default="{ row }">{{ row.categoryName || '—' }}</template>
          </el-table-column>
          <el-table-column prop="sellNum" label="销量" width="90" align="center" sortable="custom">
            <template #default="{ row }">{{ row.sellNum ?? '—' }}</template>
          </el-table-column>
          <el-table-column prop="stockNum" label="库存" width="90" align="center" sortable="custom">
            <template #default="{ row }">{{ row.stockNum ?? '—' }}</template>
          </el-table-column>
          <el-table-column prop="saleTime" label="首次上架时间" width="165" align="center" sortable="custom">
            <template #default="{ row }">{{ row.saleTime || '—' }}</template>
          </el-table-column>
        </el-table>
        <div class="pc-picker__pager">
          <el-pagination
            v-model:current-page="pickerPage"
            v-model:page-size="pickerPageSize"
            :total="pickerTotal"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
            background
            @current-change="loadPickerProducts"
            @size-change="pickerPage = 1; loadPickerProducts()"
          />
        </div>
      </div>
      <template #footer>
        <span class="pc-picker__hint">已选 {{ pickerSelected.length }}/30</span>
        <el-button size="small" @click="productPickerVisible = false">取消</el-button>
        <el-button size="small" type="primary" @click="confirmPickProducts">确认</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { EditPen } from '@element-plus/icons-vue'

import CatalogSummary from '@/components/catalog/CatalogSummary.vue'
import ProductLibraryTable from '@/components/catalog/ProductLibraryTable.vue'
import ControlTaskTable from '@/components/batch/ControlTaskTable.vue'
import DateRangePicker from '@/components/common/DateRangePicker.vue'
import ProductCover from '@/components/common/ProductCover.vue'
import FieldHint from '@/components/catalog/FieldHint.vue'
import { PRODUCT_REPORT_MAX_LOOKBACK_DAYS } from '@/constants'
import { METRIC_HINTS } from '@/constants/catalogHints'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { useCatalogLibrary } from '@/composables/useCatalogLibrary'
import { useAccountStore } from '@/stores/account'
import { createProductPlan, fetchProductLibrary } from '@/api/modules/ops'
import { deleteProductPlan, fetchAwemes, fetchExistingPlanProducts, fetchProductPlanProducts, fetchProductPlans, updateProductPlan } from '@/api/modules/batch'
import {
  addDays,
  formatDate,
  resolvePresetRange,
  todayOf,
} from '@/utils/dateRange'
import { formatMoney, formatNumber, formatPercent, formatRoi, formatUtcDateTime } from '@/utils/format'
import { describeApiError } from '@/api/request'

const emit = defineEmits(['edit-plan', 'oneclick-plan', 'boost-plan'])

const VIEWS = [
  { key: 'product', title: '商品视图' },
  { key: 'plan', title: '计划视图' },
]
const PLAN_SLICES = [
  { key: 'self', title: '商品自选' },
  { key: 'full', title: '全店托管' },
]
const FRESHNESS_LABELS = { fresh: '数据新鲜', stale: '数据已过期', empty: '无数据' }

const accountStore = useAccountStore()
const view = ref('product')
const planSlice = ref('self')
const minSelectableDate = formatDate(
  addDays(todayOf(), -PRODUCT_REPORT_MAX_LOOKBACK_DAYS),
)

const {
  period,
  customRange,
  keyword,
  planType,
  hasCost,
  availableOnly,
  runGoodOnly,
  page,
  pageSize,
  data,
  loading,
  total,
  freshness,
  load,
  search,
  resetFilters,
  onPageChange,
  onSizeChange,
  onDateRangeChange,
} = useCatalogLibrary(fetchProductLibrary, { pageSize: 10 })

const summary = computed(() => data.value.summary || {})

const planData = ref({
  plans: [],
  planListError: '',
  planListPartial: false,
  asOf: null,
  dataStatus: '',
})
const planLoading = ref(false)

// 商品计划 strict：ERROR / partial=True 都是「结果不完整」，不能当业务列表或在投统计使用
const extractPlanListError = (result) => {
  if (!result) return ''
  const raw = result.data && typeof result.data === 'object' ? result.data : {}
  const status = String(
    result.status || result.planListStatus || raw.status || '',
  ).toUpperCase()
  const partial =
    result.partial === true ||
    result.partial === 'true' ||
    raw.partial === true ||
    raw.partial === 'true'
  const message = result.message || result.planListError || raw.message || ''
  if (status === 'ERROR' || partial) {
    return message || '商品计划列表取数失败，结果不完整'
  }
  return result.planListError || ''
}
const planListErrorMessage = computed(() => planData.value.planListError || '')
const planListPartial = computed(() => Boolean(planData.value.planListPartial))
const planEmptyText = computed(() =>
  planListErrorMessage.value ? '计划列表取数失败，未展示计划数据' : '所选周期内没有计划',
)
let planRequestSeq = 0
// 计划视图筛选：关键词（计划名称/ID）、有无消耗、计划状态
const planKeyword = ref('')
const planHavingCost = ref('ALL')
const planStatus = ref('ALL')

const planRange = computed(() => {
  if (period.value === 'custom' && customRange.value?.length === 2) {
    return customRange.value
  }
  return resolvePresetRange(period.value) || resolvePresetRange('today')
})

const planFreshness = computed(() => {
  if (planListErrorMessage.value) {
    return { text: '不可用（计划列表取数失败）', stale: true }
  }
  const asOf = planData.value.asOf
  const status = planData.value.dataStatus || ''
  const label = FRESHNESS_LABELS[status] || ''
  if (!asOf) {
    return {
      text: status === 'empty' ? '无数据' : '暂无同步记录',
      stale: status !== 'fresh',
    }
  }
  return {
    text: `${formatUtcDateTime(asOf)}${label ? `（${label}）` : ''}`,
    stale: status !== 'fresh',
  }
})

const slicePlans = computed(() => {
  const plans = planData.value.plans || []
  if (planSlice.value === 'full') {
    return plans.filter((item) => item.planType === 'full')
  }
  // 来源未知的计划放入商品自选切片，但保持只读，避免被误当成可调控
  return plans.filter((item) => item.planType !== 'full')
})

const loadPlans = async (refresh = false) => {
  const advertiserId = accountStore.currentAccountId
  const range = planRange.value
  if (!advertiserId || !range?.length) return
  const seq = ++planRequestSeq
  planLoading.value = true
  try {
    const result = await fetchProductPlans({
      advertiserId,
      startDate: range[0],
      endDate: range[1],
      keyword: planKeyword.value.trim(),
      havingCost: planHavingCost.value,
      status: planStatus.value,
      ...(refresh ? { refresh: true } : {}),
    })
    if (seq !== planRequestSeq) return
    const listError = extractPlanListError(result)
    if (listError) {
      // data.plans 是 strict 失败时带回的部分数据，只用于诊断，绝不渲染成业务列表
      const rawPlans = result?.data?.plans
      if (Array.isArray(rawPlans)) {
        console.warn('[product-plans] 后端返回不完整 data.plans，仅用于诊断，不渲染', {
          count: rawPlans.length,
          message: listError,
        })
      }
      planData.value = {
        ...(result || {}),
        plans: [],
        total: 0,
        planListError: listError,
        planListPartial:
          result?.partial === true || result?.partial === 'true' ||
          result?.data?.partial === true || result?.data?.partial === 'true',
      }
      return
    }
    planData.value = result || { plans: [] }
  } catch (error) {
    if (seq !== planRequestSeq) return
    // 网络/接口异常同样阻断列表与统计，不保留上次数据冒充本次结果
    planData.value = {
      ...planData.value,
      plans: [],
      total: 0,
      planListError: `计划视图加载失败：${error?.message || '未知错误'}`,
      planListPartial: false,
    }
    ElMessage.error(`计划视图加载失败：${error?.message || '未知错误'}`)
  } finally {
    if (seq === planRequestSeq) planLoading.value = false
  }
}

const resetPlanFilters = () => {
  planKeyword.value = ''
  planHavingCost.value = 'ALL'
  planStatus.value = 'ALL'
  loadPlans()
}

// 计划下钻：展开时按需加载计划下商品明细（与商品视图同一行结构，可继续下钻视频）
// 默认每页 10 条，可选 10/20/50/100/200，与千川计划下钻一致
const PLAN_PRODUCT_PAGE_SIZE = 10
const PLAN_PRODUCT_PAGE_SIZES = [10, 20, 50, 100, 200]
const planProductPageSize = ref(PLAN_PRODUCT_PAGE_SIZE)
const planProductsCache = reactive({})

const loadPlanProducts = async (planId, page = 1) => {
  const key = String(planId)
  const range = planRange.value
  if (!range?.length) return
  const current = planProductsCache[key]
  planProductsCache[key] = {
    loading: true,
    products: current?.products || [],
    total: current?.total || 0,
    page,
    loaded: true,
  }
  try {
    const result = await fetchProductPlanProducts(key, {
      advertiserId: accountStore.currentAccountId,
      startDate: range[0],
      endDate: range[1],
      page,
      pageSize: planProductPageSize.value,
    })
    planProductsCache[key] = {
      loading: false,
      products: result?.products || [],
      total: result?.total || 0,
      page,
      loaded: true,
    }
  } catch (e) {
    planProductsCache[key] = { loading: false, products: [], total: 0, page, loaded: true }
    ElMessage.warning(`商品明细加载失败：${e?.message || '未知错误'}`)
  }
}

// 每页条数变更：所有已展开的计划统一回到第 1 页重取
const onPlanProductSizeChange = (size) => {
  planProductPageSize.value = size
  Object.keys(planProductsCache).forEach((planId) => {
    if (planProductsCache[planId]?.loaded) loadPlanProducts(planId, 1)
  })
}

const onPlanExpand = (row, expandedRows) => {
  const opened = expandedRows.some((item) => String(item.planId) === String(row.planId))
  if (!opened) return
  const cache = planProductsCache[String(row.planId)]
  if (cache?.loaded || cache?.loading) return
  loadPlanProducts(row.planId, 1)
}

// 统计周期变了，已展开计划的商品明细必须按新周期重取，避免旧数字留在表里
watch(planRange, () => {
  Object.keys(planProductsCache).forEach((planId) => {
    if (planProductsCache[planId]?.loaded) loadPlanProducts(planId, 1)
    else delete planProductsCache[planId]
  })
})

const reloadAll = () => {
  load()
  if (view.value === 'plan') loadPlans()
}

// 新建商品推广计划：勾选商品后弹出，预留后续批量选品能力
const createPlanVisible = ref(false)
const createPlanLoading = ref(false)
const selectedProducts = ref([])
const createPlanForm = reactive({
  name: '',
  awemeId: '',
  roi2Goal: null,
  budget: null,
  aigcEnabled: false,
  qcpxEnabled: true,
  scheduleType: 'SCHEDULE_FROM_NOW',
  dateRange: [],
})

// 授权抖音号列表（本店 + 达人），新建计划选择投放抖音号（必选）
const awemeList = ref([])
const awemeLoading = ref(false)
const loadAwemes = async () => {
  awemeLoading.value = true
  try {
    const result = await fetchAwemes({ advertiserId: accountStore.currentAccountId })
    awemeList.value = result?.awemes || []
  } catch (e) {
    awemeList.value = []
  } finally {
    awemeLoading.value = false
  }
}

const awemeGroups = computed(() => {
  const selfGroup = []
  const daRenGroup = []
  for (const a of awemeList.value) {
    const types = a.bindTypes || []
    const isSelf = types.some((t) => /OFFICIAL|SELF|SHOP|STORE/i.test(t))
    ;(isSelf ? selfGroup : daRenGroup).push(a)
  }
  return [
    { label: '本店铺抖音号', options: selfGroup },
    { label: '达人抖音号', options: daRenGroup },
  ]
})

// AIGC 启用条件：商品确定都可投放 + 已选抖音号
const canEnableAigc = computed(() => selectedProducts.value.length > 0 && !!createPlanForm.awemeId)

// 已投商品计划的商品 ID，选本店抖音号后提示「该商品已存在计划内无法选择投放」
const existingProductIds = ref([])
const loadExistingPlanProducts = async () => {
  try {
    const result = await fetchExistingPlanProducts({ advertiserId: accountStore.currentAccountId })
    existingProductIds.value = result?.productIds || []
  } catch (e) {
    existingProductIds.value = []
  }
}
const conflictProductIds = computed(() => {
  const ids = new Set(existingProductIds.value)
  return selectedProducts.value
    .filter((p) => ids.has(String(p.productId)))
    .map((p) => String(p.productId))
})

watch(
  () => createPlanForm.awemeId,
  (val) => {
    if (val) loadExistingPlanProducts()
  },
)

const removeSelectedProduct = (p) => {
  selectedProducts.value = selectedProducts.value.filter(
    (item) => String(item.productId) !== String(p.productId),
  )
  if (!selectedProducts.value.length) {
    createPlanVisible.value = false
  }
}

// 选择商品弹窗：新建计划内点击「添加商品」打开，可选全部可投商品（含全店托管排除的可投商品）
const productPickerVisible = ref(false)
const pickerKeyword = ref('')
const pickerAvailableOnly = ref(true)
const pickerRunGoodOnly = ref(false)
const pickerProducts = ref([])
const pickerLoading = ref(false)
const pickerTotal = ref(0)
const pickerPage = ref(1)
const pickerPageSize = ref(20)
const pickerSelected = ref([])
const pickerTag = ref('')
const pickerSortBy = ref('')
const pickerSortOrder = ref('desc')

// 商品标签（千川 product_tag，与千川后台「添加商品」标签筛选一致）
const PRODUCT_TAG_OPTIONS = [
  '店铺新品',
  '新潮新品',
  '猜喜入选',
  '破圈尖货',
  '搜索趋势品',
  '搜索热点品',
  '双佣金',
  '可享智能优惠券增发',
]

const openProductPicker = () => {
  pickerPage.value = 1
  pickerSelected.value = []
  productPickerVisible.value = true
  loadPickerProducts()
}

const loadPickerProducts = async () => {
  pickerLoading.value = true
  try {
    const result = await fetchProductLibrary({
      advertiserIds: accountStore.currentAccountId,
      period: 'today',
      keyword: pickerKeyword.value.trim(),
      page: pickerPage.value,
      pageSize: pickerPageSize.value,
      includeExcluded: true,
      availableOnly: pickerAvailableOnly.value,
      runGoodOnly: pickerRunGoodOnly.value,
      ...(pickerTag.value ? { tag: pickerTag.value } : {}),
      ...(pickerSortBy.value ? { sortBy: pickerSortBy.value, sortOrder: pickerSortOrder.value } : {}),
    })
    pickerProducts.value = result?.items || []
    pickerTotal.value = result?.total || 0
  } catch (e) {
    pickerProducts.value = []
    pickerTotal.value = 0
  } finally {
    pickerLoading.value = false
  }
}

const PICKER_SORT_MAP = { sellNum: 'sell_num', stockNum: 'stock_num', saleTime: 'sale_time' }
const onPickerSortChange = ({ prop, order }) => {
  pickerSortBy.value = order ? (PICKER_SORT_MAP[prop] || prop) : ''
  pickerSortOrder.value = order === 'ascending' ? 'asc' : 'desc'
  pickerPage.value = 1
  loadPickerProducts()
}

// 「只看跑量优选商品」与「标签筛选」互斥：勾选跑量优选后清空并禁用标签筛选
const onRunGoodToggle = () => {
  if (pickerRunGoodOnly.value) pickerTag.value = ''
  pickerPage.value = 1
  loadPickerProducts()
}

const onPickerSelectionChange = (rows) => {
  pickerSelected.value = rows
}

const confirmPickProducts = () => {
  if (!pickerSelected.value.length) {
    ElMessage.warning('请选择要投放的商品')
    return
  }
  selectedProducts.value = pickerSelected.value
  productPickerVisible.value = false
}

// 大促类标签（红字粉底），其余标签（蓝字蓝底）
const PROMO_TAGS = ['优惠券', '增发', '大促', '双11', '双十二', '年终', '狂欢', '返现', '补贴']
const isPromoTag = (tag) => PROMO_TAGS.some((kw) => (tag || '').includes(kw))

const openCreatePlan = () => {
  selectedProducts.value = []
  createPlanForm.name = ''
  createPlanForm.awemeId = ''
  createPlanForm.roi2Goal = null
  createPlanForm.budget = null
  createPlanForm.aigcEnabled = false
  createPlanForm.qcpxEnabled = true
  createPlanForm.scheduleType = 'SCHEDULE_FROM_NOW'
  createPlanForm.dateRange = []
  createPlanVisible.value = true
  loadAwemes()
}

const submitCreatePlan = async () => {
  if (!selectedProducts.value.length) return
  if (!createPlanForm.awemeId) {
    ElMessage.warning('请选择投放抖音号（本店或达人）')
    return
  }
  if (conflictProductIds.value.length) {
    ElMessage.warning('部分商品已存在计划内，无法选择投放，请先移除')
    return
  }
  if (createPlanForm.roi2Goal == null) {
    ElMessage.warning('请填写 ROI 目标')
    return
  }
  createPlanLoading.value = true
  try {
    const deliverySetting = {
      smart_bid_type: 'SMART_BID_CUSTOM',
      roi2_goal: Number(createPlanForm.roi2Goal),
      qcpx_mode: createPlanForm.qcpxEnabled ? 'QCPX_MODE_ON' : 'QCPX_MODE_OFF',
    }
    if (createPlanForm.budget != null) {
      deliverySetting.budget = Number(createPlanForm.budget)
    }
    if (createPlanForm.scheduleType === 'SCHEDULE_START_END' && createPlanForm.dateRange?.length === 2) {
      deliverySetting.video_schedule_type = 'SCHEDULE_START_END'
      deliverySetting.start_time = createPlanForm.dateRange[0]
      deliverySetting.end_time = createPlanForm.dateRange[1]
    } else {
      deliverySetting.video_schedule_type = 'SCHEDULE_FROM_NOW'
    }
    const result = await createProductPlan(
      {
        advertiserId: accountStore.currentAccountId,
        productIds: selectedProducts.value.map((row) => String(row.productId)),
        awemeId: createPlanForm.awemeId,
        name: createPlanForm.name,
        deliverySetting,
      },
      { silent: true },
    )
    ElMessage.success(result?.message || '已创建商品推广计划')
    createPlanVisible.value = false
    selectedProducts.value = []
    load()
  } catch (err) {
    ElMessage.error(err?.message || '创建失败')
  } finally {
    createPlanLoading.value = false
  }
}

const logVisible = ref(false)
const logPlan = ref(null)
const openLog = (row) => {
  logPlan.value = row
  logVisible.value = true
}

// 编辑计划：预算 / 支付ROI目标 / 投放开关；全店托管计划同样支持（不含起量/追投）
const editPlanVisible = ref(false)
const editPlanRow = ref(null)
const editSaving = ref(false)
const editForm = reactive({ budget: null, roi2Goal: null, optStatus: 'ENABLE' })

const currentOptStatus = (row) => {
  if (row?.optStatus === 'ENABLE' || row?.optStatus === 'DISABLE') return row.optStatus
  return row?.inDelivery ? 'ENABLE' : 'DISABLE'
}

const OPT_STATUS_LABELS = { ENABLE: '开启投放', DISABLE: '暂停投放' }

// 单条计划编辑的改动明细：逐项给出「原值 → 新值」，同时驱动确认按钮的可用态
const editDiff = computed(() => {
  const row = editPlanRow.value
  if (!row) return []
  const diff = []
  const budget = editForm.budget == null ? null : Number(editForm.budget)
  if (budget != null && budget !== Number(row.budget ?? NaN)) {
    diff.push({
      key: 'budget',
      label: '日预算',
      before: row.budget == null ? '不限' : `¥${formatMoney(row.budget)}`,
      after: `¥${formatMoney(budget)}`,
    })
  }
  const roiGoal = editForm.roi2Goal == null ? null : Number(editForm.roi2Goal)
  if (roiGoal != null && roiGoal !== Number(row.roiGoal ?? NaN)) {
    diff.push({
      key: 'roi2Goal',
      label: '支付ROI目标',
      before: row.roiGoal == null ? '未知' : String(row.roiGoal),
      after: String(roiGoal),
    })
  }
  const beforeStatus = currentOptStatus(row)
  if (editForm.optStatus !== beforeStatus) {
    diff.push({
      key: 'optStatus',
      label: '投放状态',
      before: OPT_STATUS_LABELS[beforeStatus] || beforeStatus,
      after: OPT_STATUS_LABELS[editForm.optStatus] || editForm.optStatus,
    })
  }
  return diff
})

const editRoiChanged = computed(() => editDiff.value.some((item) => item.key === 'roi2Goal'))

// 投放设置列内联编辑：点日预算 / 综合ROI目标 → 小弹层改完直接提交平台
const cellEdit = reactive({ planId: '', field: '', value: '', saving: false })

const isCellEditing = (row, field) =>
  cellEdit.planId === String(row.planId) && cellEdit.field === field

const beginCellEdit = (row, field) => {
  if (!row?.editable) return
  if (isCellEditing(row, field)) return
  cellEdit.planId = String(row.planId)
  cellEdit.field = field
  cellEdit.value = field === 'budget' ? row.budget ?? '' : row.roiGoal ?? ''
  cellEdit.saving = false
}

const closeCellEdit = () => {
  cellEdit.planId = ''
  cellEdit.field = ''
  cellEdit.value = ''
  cellEdit.saving = false
}

const onCellPopoverToggle = (visible) => {
  if (!visible) closeCellEdit()
}

const saveCellEdit = async (row) => {
  const field = cellEdit.field
  const raw = String(cellEdit.value ?? '').trim()
  const label = field === 'budget' ? '日预算' : '综合ROI目标'
  if (!raw) {
    ElMessage.warning(`请填写${label}`)
    return
  }
  if (!/^\d+(\.\d{1,2})?$/.test(raw)) {
    ElMessage.warning(`${label}需为数字，最多两位小数`)
    return
  }
  const value = Number(raw)
  if (field === 'budget' && (value < 300 || value > 999999999.99)) {
    ElMessage.warning('日预算需要在 300~999999999.99 之间')
    return
  }
  if (field === 'roiGoal' && (value < 0.01 || value > 100)) {
    ElMessage.warning('ROI目标需在 0.01~100 之间')
    return
  }
  const before = field === 'budget' ? row.budget : row.roiGoal
  if (before != null && Math.abs(Number(before) - value) < 0.005) {
    ElMessage.warning(`${label}与当前值相同，无需修改`)
    return
  }
  cellEdit.saving = true
  try {
    await updateProductPlan({
      advertiserId: accountStore.currentAccountId,
      planId: row.planId,
      [field]: value,
      confirmed: true,
    })
    ElMessage.success(`${label}已更新`)
    closeCellEdit()
    loadPlans(true)
  } catch (error) {
    ElMessage.error(describeApiError(error))
  } finally {
    cellEdit.saving = false
  }
}

const openEditPlan = (row) => {
  if (!row?.editable) return
  // 同步把计划带入下方「调控任务」切片
  emit('edit-plan', row)
  editPlanRow.value = row
  editForm.budget = row.budget ?? null
  editForm.roi2Goal = row.roiGoal ?? null
  editForm.optStatus = currentOptStatus(row)
  editPlanVisible.value = true
}

// 快速开启 / 关闭计划：商品自选与全店托管都走 uni_promotion/ad/status/update
const togglePlanStatus = async (row) => {
  if (!row?.editable) return
  const enable = !row.inDelivery
  const action = enable ? '开启' : '关闭'
  try {
    await ElMessageBox.confirm(
      enable
        ? `将开启计划「${row.name || row.planId}」，开启后立即恢复投放。确认开启？`
        : `将关闭计划「${row.name || row.planId}」，关闭后立即停止投放（计划保留，可再次开启）。确认关闭？`,
      `${action}计划确认`,
      { type: 'warning', confirmButtonText: `确认${action}`, cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await updateProductPlan({
      advertiserId: accountStore.currentAccountId,
      planId: row.planId,
      optStatus: enable ? 'ENABLE' : 'DISABLE',
      confirmed: true,
    })
    ElMessage.success(`计划已${action}`)
    loadPlans(true)
  } catch (error) {
    ElMessage.error(describeApiError(error))
  }
}

const submitEditPlan = async () => {
  const row = editPlanRow.value
  if (!row) return
  const diff = editDiff.value
  if (!diff.length) {
    ElMessage.warning('没有修改任何字段')
    return
  }
  const payload = {
    advertiserId: accountStore.currentAccountId,
    planId: row.planId,
    confirmed: true,
  }
  const changedKeys = diff.map((item) => item.key)
  if (changedKeys.includes('budget')) payload.budget = Number(editForm.budget)
  if (changedKeys.includes('roi2Goal')) payload.roi2Goal = Number(editForm.roi2Goal)
  if (changedKeys.includes('optStatus')) payload.optStatus = editForm.optStatus
  const changes = diff.map((item) => `${item.label} ${item.before} → ${item.after}`)
  const roiWarn = editRoiChanged.value
    ? '\n注意：1 小时内调整 ROI 目标会导致成本保障失效，请确认。'
    : ''
  try {
    await ElMessageBox.confirm(
      `将直接修改线上计划「${row.name || row.planId}」：\n${changes.join('\n')}${roiWarn}\n确认提交？`,
      '修改线上计划确认',
      { type: 'warning', confirmButtonText: '确认修改', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  editSaving.value = true
  try {
    const result = await updateProductPlan(payload)
    ElMessage.success(result?.message || '计划已更新')
    editPlanVisible.value = false
    loadPlans(true)
  } catch (error) {
    ElMessage.error(describeApiError(error))
  } finally {
    editSaving.value = false
  }
}

// 删除计划：调千川 uni_promotion/ad/status/update（opt_status=DELETE），仅推商品计划支持
const handleDeletePlan = async (row) => {
  if (!row?.deletable) return
  try {
    await ElMessageBox.confirm(
      `将删除计划「${row.name || row.planId}」（ID ${row.planId}）。\n删除后不可恢复，确认继续？`,
      '删除计划确认',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deleteProductPlan({
      advertiserId: accountStore.currentAccountId,
      planId: row.planId,
    })
    ElMessage.success('计划已删除')
    loadPlans(true)
  } catch (error) {
    ElMessage.error(`删除失败：${describeApiError(error)}`)
  }
}

watch(
  [view, () => accountStore.currentAccountId, period, customRange],
  () => {
    if (view.value === 'plan') loadPlans()
  },
  { immediate: true },
)

defineExpose({ reloadPlans: loadPlans })
</script>

<style scoped>
.product-control__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 10px 16px;
  margin-bottom: 14px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.product-control__group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.product-control__filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 10px 16px;
  margin-bottom: 12px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.product-control__search {
  width: 240px;
}

.pc-new-plan__summary {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--qc-ink-2);
}

.product-control__label {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.product-control__freshness {
  margin-left: auto;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.product-control__freshness.is-stale {
  color: var(--qc-warning);
}

.product-control__views {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 14px;
  padding: 4px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-inset);
}

.product-control__view,
.product-control__slice {
  flex: 0 0 auto;
  padding: 7px 18px;
  border: 1px solid transparent;
  border-radius: var(--qc-radius-sm);
  background: transparent;
  color: var(--qc-ink-2);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.product-control__view:hover,
.product-control__slice:hover {
  background: var(--qc-card);
  color: var(--qc-ink);
}

.product-control__view.is-active,
.product-control__slice.is-active {
  border-color: var(--qc-ink-3);
  background: var(--qc-card);
  color: var(--qc-ink);
  font-weight: 700;
}

.product-control__slices {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 14px;
  padding: 4px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-inset);
}

.product-control__notice {
  padding: 8px 12px;
  margin-bottom: 12px;
  font-size: 12px;
  color: var(--qc-warning);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-card);
}

.product-control__notice--error {
  color: var(--qc-danger);
  border-color: color-mix(in srgb, var(--qc-danger) 35%, var(--qc-line));
  background: color-mix(in srgb, var(--qc-danger) 6%, var(--qc-card));
}

.product-control__notice--error strong {
  display: block;
  margin-bottom: 4px;
}

.product-control__notice--error p {
  margin: 2px 0 0;
  line-height: 1.6;
}

.product-control__plan-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  margin-bottom: 14px;
}

.product-control__plan-table {
  min-width: 0;
}

.product-control__pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 14px;
  border-top: 1px solid var(--qc-line);
}

.pc-plan__name {
  font-size: 12.5px;
  color: var(--qc-ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pc-plan__sub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.pc-plan__setting {
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

/* 投放设置：点数字直接改预算 / ROI */
.pc-plan__setting--editable {
  display: flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  cursor: pointer;
  border-radius: 3px;
}

.pc-plan__setting--editable:hover {
  color: var(--qc-primary);
}

.pc-plan__pencil {
  font-size: 12px;
  color: var(--qc-ink-3);
  opacity: 0.8;
}

.pc-plan__setting--editable:hover .pc-plan__pencil {
  color: var(--qc-primary);
  opacity: 1;
}

.pc-cell-edit__label {
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.pc-cell-edit__req {
  color: var(--qc-danger, #f56c6c);
}

.pc-cell-edit__input {
  width: 100%;
}

.pc-cell-edit__hint {
  margin: 6px 0 10px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--qc-ink-3);
}

.pc-cell-edit__hint--warn {
  margin-top: -4px;
  color: var(--qc-warning);
}

.pc-cell-edit__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.pc-plan__setting b {
  color: var(--qc-ink-1);
  font-weight: 600;
}

.pc-plan__services {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 8px;
}

.pc-plan__unknown {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.pc-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.pc-cell__text {
  min-width: 0;
}

.pc-cell__name {
  font-size: 12px;
  color: var(--qc-ink-1);
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pc-cell__sub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.pc-plan-products {
  padding: 8px 12px;
  background: var(--qc-inset);
}

.pc-plan-products__empty {
  margin: 8px 0 0;
  font-size: 12px;
}

.pc-plan-products__pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 8px;
}

.pc-edit__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 6px;
}

.pc-edit__name {
  max-width: 320px;
  overflow: hidden;
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pc-edit__note {
  margin: 0 0 12px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

.pc-edit__input {
  width: 220px;
}

.pc-edit__diff {
  padding: 8px 10px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
}

.pc-edit__diff-title {
  margin-bottom: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--qc-ink-2);
}

.pc-edit__diff-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  line-height: 1.7;
}

.pc-edit__diff-label {
  color: var(--qc-ink-3);
}

.pc-edit__diff-value {
  color: var(--qc-ink);
}

.pc-edit__warn {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-warning);
}

.pc-create {
  max-height: 70vh;
  overflow-y: auto;
}

.pc-create__section {
  padding: 10px 14px;
  margin-bottom: 10px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-card);
}

.pc-create__title {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink);
}

.pc-create__row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 0;
  font-size: 12px;
}

.pc-create__label {
  flex: none;
  min-width: 120px;
  color: var(--qc-ink-2);
}

.pc-create__req {
  color: var(--qc-danger, #f56c6c);
}

.pc-create__products {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 10px;
}

.pc-create__product {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 8px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
}

.pc-create__product.is-conflict {
  border-color: var(--qc-danger, #f56c6c);
  background: #fef0f0;
}

.pc-create__conflict {
  margin-top: 2px;
  font-size: 11px;
  color: var(--qc-danger, #f56c6c);
}

.pc-create__pinfo {
  flex: 1;
  min-width: 0;
}

.pc-create__pname {
  font-size: 12px;
  color: var(--qc-ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pc-create__psub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.pc-create__add {
  width: 100%;
}

.pc-picker__filters {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  margin-bottom: 10px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.pc-picker__search {
  width: 240px;
}

.pc-picker__pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 0 0;
}

.pc-picker__hint {
  margin-right: auto;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.ptags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  justify-content: center;
}

.ptags__item {
  padding: 1px 8px;
  font-size: 11px;
  line-height: 18px;
  color: #409eff;
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 10px;
  white-space: nowrap;
}

.ptags__item--promo {
  color: #f56c6c;
  background: #fef0f0;
  border: 1px solid #fbc4c4;
}

.pc-agc {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 14px;
  margin: 0 14px 12px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
}

.pc-agc__text {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.pc-agc__text strong {
  color: var(--qc-ink-1);
}

</style>
