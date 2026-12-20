<template>
  <el-drawer
    v-model="visible"
    class="lsd-drawer"
    size="78%"
    :title="drawerTitle"
    @open="load"
    @closed="reset"
  >
    <div v-loading="loading" class="lsd" data-testid="live-session-drawer">
      <el-alert
        v-if="error"
        class="lsd__alert"
        type="error"
        :closable="false"
        show-icon
        title="场次详情加载失败"
        data-testid="live-session-detail-error"
      >
        <div class="lsd__alert-body">
          <span>{{ error }}</span>
          <el-button size="small" type="primary" plain @click="load">重试</el-button>
        </div>
      </el-alert>

      <template v-else-if="detail">
        <!-- v3 已停用：历史场次只剩本地观测，不是权限错误 -->
        <el-alert
          v-if="detailLocalOnly"
          class="lsd__alert"
          type="info"
          :closable="false"
          show-icon
          title="历史场次仅本地观测，无法回补"
          data-testid="live-session-local-only-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailLocalOnlyText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <!-- 真实 40002（其他接口/历史记录）仍按权限问题展示 -->
        <el-alert
          v-else-if="detailDenied"
          class="lsd__alert"
          type="error"
          :closable="false"
          show-icon
          title="缺少直播场次报表权限"
          data-testid="live-session-permission-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailPermissionText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <el-alert
          v-else-if="detailPartial"
          class="lsd__alert"
          type="warning"
          :closable="false"
          show-icon
          :title="detailPartialTitle"
          data-testid="live-session-partial-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailPermissionText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <el-alert
          v-else-if="detailError"
          class="lsd__alert"
          type="error"
          :closable="false"
          show-icon
          title="场次同步失败"
          data-testid="live-session-status-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailPermissionText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <!-- B 场次指标真实返回 40002 时单独提示，与已停用的 v3 报表无关 -->
        <el-alert
          v-if="detailMetricsDenied"
          class="lsd__alert"
          type="warning"
          :closable="false"
          show-icon
          title="场次指标接口无权限（40002）"
          data-testid="live-session-metrics-permission-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailMetricsDeniedText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <!-- 口径提示常驻：素材估算 / 场次平台口径 / token 校准前待校准 -->
        <div class="lsd__caliber" data-testid="live-session-caliber">
          <el-icon class="lsd__caliber-icon"><WarningFilled /></el-icon>
          <div>
            <p class="lsd__caliber-title">
              素材消耗为估算，场次指标为平台口径；真实 token 校准前场次指标待校准
            </p>
            <p class="lsd__caliber-desc">
              素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
              AIGC / AI成片当前无接口，与差额合并展示；素材合计与场次总消耗的差额见 overflowCost。
              素材侧为估算，场次侧为平台口径，两侧不可直接相加或互相校验。
            </p>
          </div>
        </div>

        <div class="lsd__head">
          <div class="lsd__head-main">
            <span class="lsd__status">
              <i class="led" :class="statusDotClass(detail.status)" />
              {{ detail.statusLabel || detail.status || '未知' }}
            </span>
            <span v-if="detail.windowMismatch" class="lsd__mismatch">
              <el-icon><WarningFilled /></el-icon>
              时间不一致
            </span>
          </div>
          <dl class="lsd__meta">
            <div>
              <dt>账户</dt>
              <dd>{{ advertiserName || detail.advertiserId }}</dd>
            </div>
            <div>
              <dt>直播间</dt>
              <dd class="mono">{{ detail.roomId }}</dd>
            </div>
            <div>
              <dt>主播</dt>
              <dd>{{ detail.anchorNick || '-' }}</dd>
            </div>
            <div>
              <dt>场次时间（北京）</dt>
              <dd class="num">{{ displayTime(detail.startAt) }} ~ {{ displayTime(detail.endAt, '未结束') }}</dd>
            </div>
            <div>
              <dt>时长</dt>
              <dd class="num">{{ formatDuration(detail.durationMinutes) }}</dd>
            </div>
            <div>
              <dt>抖音号</dt>
              <dd class="mono">{{ detail.awemeId || '-' }}</dd>
            </div>
          </dl>
        </div>

        <el-alert
          v-if="detail.windowMismatch"
          class="lsd__alert"
          type="warning"
          :closable="false"
          show-icon
          title="场次时间与本地状态事件不一致"
          :description="mismatchText"
        />

        <div class="lsd__metrics" data-testid="live-session-metrics">
          <article v-for="item in metricItems" :key="item.key" class="lsd__metric">
            <span class="lsd__metric-label">{{ item.label }}</span>
            <b class="lsd__metric-value num">{{ item.value }}</b>
            <span v-if="item.tip" class="lsd__metric-tip">{{ item.tip }}</span>
          </article>
        </div>

        <p class="lsd__metric-note" :class="{ 'lsd__metric-note--warn': !metricsReady }">
          {{ metricStatusText }}
        </p>
        <p v-if="adCostNote" class="lsd__metric-note">{{ adCostNote }}</p>

        <section class="panel lsd__drill">
          <div class="panel__head">
            <h3 class="panel__title">
              素材消耗下钻
              <span class="tag-soft">估算</span>
            </h3>
            <span class="lsd__drill-meta">
              <template v-if="detail.drilldownAvailable">
                共 {{ materials.length }} 条
              </template>
              <template v-else>本场不可下钻</template>
            </span>
          </div>

          <div v-if="!detail.drilldownAvailable" class="panel__body">
            <el-alert
              type="info"
              :closable="false"
              show-icon
              title="本场不展示素材明细"
              :description="detail.drilldownReason || '场次时长不足或指标未就绪，素材拆分误差过大，不做估算。'"
              data-testid="live-session-drilldown-disabled"
            />
          </div>

          <template v-else>
            <el-table
              v-if="materials.length"
              :data="materials"
              size="small"
              max-height="360"
              row-key="materialId"
              data-testid="live-session-materials"
            >
              <el-table-column label="封面" width="60">
                <template #default="{ row }">
                  <MaterialCover
                    v-if="isNumericId(row.materialId)"
                    :advertiser-id="detail.advertiserId"
                    :material-id="String(row.materialId)"
                    :size="34"
                    :radius="5"
                    eager
                  />
                  <span v-else class="lsd__cover-fallback">
                    {{ row.type === 'live_screen' ? '画面' : '素材' }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="标题" min-width="220">
                <template #default="{ row }">
                  <span class="lsd__material-title" :title="row.title || row.materialId">
                    {{ row.title || '未命名素材' }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="素材 ID" min-width="140">
                <template #default="{ row }">
                  <span class="mono">{{ row.materialId }}</span>
                </template>
              </el-table-column>
              <el-table-column label="类型" width="96">
                <template #default="{ row }">
                  <el-tag
                    v-if="row.type === 'live_screen'"
                    size="small"
                    type="info"
                    effect="plain"
                  >
                    直播间画面
                  </el-tag>
                  <span v-else class="lsd__type">视频素材</span>
                </template>
              </el-table-column>
              <el-table-column label="归因消耗" width="112" align="right">
                <template #default="{ row }">
                  <span class="num">¥{{ money(row.costEstimate) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="占比" width="82" align="right">
                <template #default="{ row }">
                  <span class="num">{{ percent(row.costShare) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="小时桶数" width="90" align="right">
                <template #default="{ row }">
                  <el-tooltip
                    v-if="row.hourKeys && row.hourKeys.length"
                    placement="top"
                    :show-after="100"
                  >
                    <template #content>
                      <div class="lsd__hour-tip">{{ row.hourKeys.join('、') }}</div>
                    </template>
                    <span class="num lsd__bucket">{{ countOrDash(row.bucketCount) }}</span>
                  </el-tooltip>
                  <span v-else class="num">{{ countOrDash(row.bucketCount) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="是否估算" width="92" align="center">
                <template #default="{ row }">
                  <el-tag v-if="row.estimated" size="small" type="warning" effect="plain">
                    估算
                  </el-tag>
                  <span v-else class="muted">平台原值</span>
                </template>
              </el-table-column>
            </el-table>

            <div v-else class="panel__body">
              <el-empty
                description="本场没有可归属的视频素材消耗"
                :image-size="60"
              />
            </div>
          </template>
        </section>

        <!-- 归因小时桶：默认折叠，避免占用版面 -->
        <details
          v-if="detail.drilldownAvailable && hourBuckets.length"
          class="lsd__hours"
          data-testid="live-session-hour-buckets"
        >
          <summary class="lsd__hours-summary">
            归因小时桶
            <span class="muted">共 {{ hourBuckets.length }} 个</span>
          </summary>
          <div class="lsd__hours-list">
            <span v-for="hour in hourBuckets" :key="hour" class="lsd__hour">{{ hour }}</span>
          </div>
        </details>

        <!-- 商品 / 人群 / 录屏与内容收口成 tab，避免抽屉过长；商品、人群内容保持原样 -->
        <div class="lsd__seg" role="tablist" aria-label="场次详情分组">
          <button
            v-for="tab in sectionTabs"
            :key="tab.name"
            type="button"
            role="tab"
            class="lsd__seg-btn"
            :class="{ 'lsd__seg-btn--active': activeSection === tab.name }"
            :aria-selected="activeSection === tab.name"
            :data-testid="`live-session-tab-${tab.name}`"
            @click="activeSection = tab.name"
          >
            {{ tab.label }}
            <span v-if="tab.count" class="lsd__seg-count">{{ tab.count }}</span>
          </button>
        </div>

          <!-- 场次 × 商品：只有当日场次可得；历史场次 unavailable，绝不用 0 补 -->
        <section
          v-show="activeSection === 'products'"
          class="panel lsd__drill"
          data-testid="live-session-products"
        >
          <div class="panel__head">
            <h3 class="panel__title">
              商品
              <span class="tag-soft">{{ productTag }}</span>
            </h3>
            <span class="lsd__drill-meta">
              <template v-if="productsAvailable">共 {{ products.length }} 个</template>
              <template v-else>{{ productStatusText }}</template>
              <template v-if="detail.productsFetchedAt">
                · 取数 {{ formatUtcDateTime(detail.productsFetchedAt) }}
              </template>
            </span>
          </div>

          <div v-if="productsAvailable && productUnitUnknown" class="lsd__unit-note">
            <el-icon><InfoFilled /></el-icon>
            <span>
              单位未标注：平台未返回金额 / 价格单位（productUnit=unknown），
              表格按平台原值展示，未按元或分换算。
            </span>
          </div>

          <el-table
            v-if="productsAvailable"
            :data="products"
            size="small"
            max-height="360"
            row-key="productId"
            data-testid="live-session-products-table"
          >
            <el-table-column label="封面" width="56">
              <template #default="{ row }">
                <ProductCover
                  :advertiser-id="detail.advertiserId"
                  :product-id="row.productId"
                  :size="32"
                  :radius="4"
                  eager
                />
              </template>
            </el-table-column>
            <el-table-column label="商品 ID" min-width="132">
              <template #default="{ row }">
                <span class="mono">{{ row.productId }}</span>
              </template>
            </el-table-column>
            <el-table-column label="标题" min-width="200">
              <template #default="{ row }">
                <span class="lsd__material-title" :title="row.title || row.productId">
                  {{ row.title || '未命名商品' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column width="112" align="right">
              <template #header>
                消耗
                <el-tooltip
                  v-if="productUnitUnknown"
                  content="单位未标注（productUnit=unknown），未做元/分换算"
                  placement="top"
                  :show-after="100"
                >
                  <el-icon class="lsd__unit-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </template>
              <template #default="{ row }">
                <span class="num">{{ unitValue(row.cost) }}</span>
              </template>
            </el-table-column>
            <el-table-column width="112" align="right">
              <template #header>
                GMV
                <el-tooltip
                  v-if="productUnitUnknown"
                  content="单位未标注（productUnit=unknown），未做元/分换算"
                  placement="top"
                  :show-after="100"
                >
                  <el-icon class="lsd__unit-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </template>
              <template #default="{ row }">
                <span class="num">{{ unitValue(row.gmv) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="ROI" width="82" align="right">
              <template #default="{ row }">
                <span class="num">{{ roiText(row.roi) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="成交订单" width="96" align="right">
              <template #default="{ row }">
                <span class="num">{{ countText(row.payOrderCount) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="讲解次数" width="96" align="right">
              <template #default="{ row }">
                <span class="num">{{ countText(row.explainCount) }}</span>
              </template>
            </el-table-column>
            <el-table-column width="112" align="right">
              <template #header>
                价格
                <el-tooltip
                  v-if="productUnitUnknown"
                  content="单位未标注（productUnit=unknown），未做元/分换算"
                  placement="top"
                  :show-after="100"
                >
                  <el-icon class="lsd__unit-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </template>
              <template #default="{ row }">
                <span class="num">{{ unitValue(row.price) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="库存" width="90" align="right">
              <template #default="{ row }">
                <span class="num">{{ countText(row.inventory) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="上架/绑定时间" width="150">
              <template #default="{ row }">
                <span class="num">{{ displayTime(row.bindTime) }}</span>
              </template>
            </el-table-column>
          </el-table>

          <!-- 未就绪：历史场次 / 拉取失败 / 平台返回空 / 尚未拉取 分开说，都不显示 0 -->
          <div v-else class="panel__body" data-testid="live-session-products-state">
            <div class="lsd__state">
              <p class="lsd__state-title">{{ productStateTitle }}</p>
              <p class="lsd__state-desc">{{ productStateDesc }}</p>
              <p v-if="productErrorMeta" class="lsd__state-meta">{{ productErrorMeta }}</p>
            </div>
          </div>
        </section>

        <!-- 直播间人群：城市 / 性别 / 年龄，进入与成交人数 + 占比 -->
        <section
          v-show="activeSection === 'audience'"
          class="panel lsd__drill"
          data-testid="live-session-audience"
        >
          <div class="panel__head">
            <h3 class="panel__title">
              人群
              <span class="tag-soft">城市 / 性别 / 年龄</span>
            </h3>
            <span class="lsd__drill-meta">
              <template v-if="audienceAvailable">
                采集 {{ formatUtcDateTime(audience.capturedAt) }}
              </template>
              <template v-else>— 不可用</template>
            </span>
          </div>

          <div v-if="!audienceAvailable" class="panel__body" data-testid="live-session-audience-state">
            <div class="lsd__state">
              <p class="lsd__state-title">— 不可用</p>
              <p class="lsd__state-desc">{{ audienceMessage }}</p>
            </div>
          </div>

          <div v-else class="panel__body lsd__aud" data-testid="live-session-audience-table">
            <div v-for="group in audienceGroups" :key="group.key" class="lsd__aud-group">
              <div class="lsd__aud-head">
                <span class="lsd__aud-title">{{ group.label }}</span>
                <span class="lsd__aud-total">
                  进入 {{ group.totalEnter }} · 成交 {{ group.totalPay }}
                </span>
              </div>
              <table class="lsd__aud-table">
                <thead>
                  <tr>
                    <th>取值</th>
                    <th class="num">进入人数</th>
                    <th class="num">成交人数</th>
                    <th class="num">进入占比</th>
                    <th class="num">成交占比</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in group.items" :key="item.label">
                    <td>{{ item.label }}</td>
                    <td class="num">{{ countText(item.enter) }}</td>
                    <td class="num">{{ countText(item.pay) }}</td>
                    <td class="num">{{ ratioText(item.enterShare) }}</td>
                    <td class="num">{{ ratioText(item.payShare) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="lsd__aud-note">
              人群为最新一次快照（每场按需拉取）；占比按同维度同事件现算。
              某一侧人数或占比缺失时显示「—」，不用 0 填。
            </p>
          </div>
        </section>

        <!-- 录屏与内容：本场录屏列表 + 本机目录导入 + AI 拆解 + 目标人群画像 -->
        <section
          v-show="activeSection === 'recordings'"
          class="panel lsd__drill"
          data-testid="live-session-recordings"
        >
          <div class="panel__head">
            <h3 class="panel__title">
              录屏与内容
              <span class="tag-soft">本场录屏 / 拆解 / 画像</span>
            </h3>
            <span class="lsd__drill-meta">
              录屏 {{ recordingsCountText }} · 最近导入 {{ latestRecordingText }} · 拆解
              {{ analysisStatusText }}
            </span>
          </div>

          <div class="panel__body lsd__rec">
            <!-- 本场录屏列表：加载 / 无权限 / 错误 / 空 四态分开 -->
            <div class="lsd__rec-block" data-testid="live-recording-list">
              <div class="lsd__rec-head">
                <span class="lsd__rec-title">本场录屏</span>
                <el-button
                  size="small"
                  text
                  type="primary"
                  :loading="recordingsLoading"
                  @click="loadRecordings"
                >
                  刷新
                </el-button>
              </div>

              <div v-if="recordingsLoading && !recordings.length" class="lsd__rec-loading">
                <el-icon class="is-loading"><Loading /></el-icon>
                录屏列表加载中…
              </div>

              <el-alert
                v-else-if="recordingsDenied"
                type="warning"
                :closable="false"
                show-icon
                title="无权限查看录屏"
                description="当前账号缺少 dashboard:view / live:view 权限，录屏列表不可见。"
                data-testid="live-recording-denied"
              />

              <el-alert
                v-else-if="recordingsError"
                type="error"
                :closable="false"
                show-icon
                title="录屏列表加载失败"
                data-testid="live-recording-error"
              >
                <div class="lsd__alert-body">
                  <span class="lsd__alert-text">{{ recordingsError }}</span>
                  <el-button size="small" type="primary" plain @click="loadRecordings">重试</el-button>
                </div>
              </el-alert>

              <div
                v-else-if="!recordings.length"
                class="lsd__state"
                data-testid="live-recording-empty"
              >
                <p class="lsd__state-title">本场还没有录屏</p>
                <p class="lsd__state-desc">
                  用插件产物（BrandBAI_*.zip）或本机目录导入后，这里会显示文件名、来源、录制起止与拆解状态。
                </p>
              </div>

              <el-table
                v-else
                :data="recordings"
                size="small"
                max-height="300"
                row-key="id"
                highlight-current-row
                :current-row-key="selectedRecording?.id"
                data-testid="live-recording-table"
                @row-click="selectRecording"
              >
                <el-table-column label="文件名" min-width="200">
                  <template #default="{ row }">
                    <span class="lsd__material-title" :title="recordFileName(row)">
                      {{ recordFileName(row) }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="来源" width="120">
                  <template #default="{ row }">
                    <span>{{ sourceLabel(row.source) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="时长" width="82" align="right">
                  <template #default="{ row }">
                    <span class="num">{{ secondsText(row.duration) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="大小" width="92" align="right">
                  <template #default="{ row }">
                    <span class="num">{{ sizeText(row.size) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="录制起止" width="190">
                  <template #default="{ row }">
                    <span class="num">
                      {{ bjMinute(row.recordedStart) }} ~ {{ bjMinute(row.recordedEnd, '未记录') }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="状态" width="96">
                  <template #default="{ row }">
                    <el-tag size="small" effect="plain" :type="statusTagType(row.status)">
                      {{ statusLabel(row.status) }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="匹配状态" min-width="170">
                  <template #default="{ row }">
                    <span v-if="row.matchStatus === 'matched'" class="lsd__match-ok">已匹配场次</span>
                    <span v-else class="lsd__match-unmatched">
                      <el-tag size="small" type="warning" effect="plain">未匹配场次</el-tag>
                      <el-button
                        size="small"
                        text
                        type="primary"
                        :loading="bindingId === row.id"
                        :disabled="!canWriteLive"
                        data-testid="live-recording-bind"
                        @click.stop="bindRecording(row)"
                      >
                        绑定到本场
                      </el-button>
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="导入时间" width="150">
                  <template #default="{ row }">
                    <span class="num">{{ bjMinute(row.importedAt) }}</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>

            <!-- 从本机目录导入：预检只读不写库；无权限（403）直接隐藏入口 -->
            <div v-if="importVisible" class="lsd__rec-block" data-testid="live-recording-import">
              <div class="lsd__rec-head">
                <span class="lsd__rec-title">从本机目录导入</span>
                <el-upload
                  :show-file-list="false"
                  :http-request="uploadRecording"
                  :disabled="uploading"
                  class="lsd__upload"
                >
                  <el-button size="small" :loading="uploading" data-testid="live-recording-upload">
                    上传文件
                  </el-button>
                </el-upload>
              </div>
              <div class="lsd__import-row">
                <el-input
                  v-model="importPath"
                  size="small"
                  clearable
                  placeholder="运行机上的绝对路径，如 D:\qianchuan\recordings 或 BrandBAI_*.zip"
                  data-testid="live-recording-import-path"
                />
                <el-button
                  size="small"
                  :loading="importDryLoading"
                  :disabled="!importPath.trim()"
                  @click="runImportPath(true)"
                >
                  预检
                </el-button>
                <el-button
                  size="small"
                  type="primary"
                  :loading="importLoading"
                  :disabled="!importPath.trim()"
                  @click="runImportPath(false)"
                >
                  导入
                </el-button>
              </div>
              <p class="lsd__import-hint">
                预检只扫描目录里的 manifest.json、不写库；导入按 manifest 幂等写入，重复文件记「已存在」。
                上传仅作补充，大文件建议走本机目录。
              </p>

              <el-alert
                v-if="importError"
                class="lsd__import-error"
                type="error"
                :closable="false"
                show-icon
                title="导入未完成"
                data-testid="live-recording-import-error"
              >
                <span class="lsd__alert-text">{{ importError }}</span>
              </el-alert>

              <div
                v-if="importResult"
                class="lsd__import-result"
                data-testid="live-recording-import-result"
              >
                <template v-if="importResult.dryRun">
                  <p class="lsd__import-counts">预检结果</p>
                  <ul class="lsd__import-list">
                    <li v-for="(line, index) in importResult.preview" :key="index">{{ line }}</li>
                  </ul>
                </template>
                <template v-else>
                  <p class="lsd__import-counts">
                    导入 {{ importResult.imported }} · 已存在 {{ importResult.exists }} · 未匹配
                    {{ importResult.unmatched }} · 错误 {{ importResult.errors.length }}
                  </p>
                  <ul v-if="importResult.items.length" class="lsd__import-list">
                    <li v-for="(item, index) in importResult.items" :key="`item-${index}`">
                      <span class="mono">{{ item.name }}</span>
                      <span class="lsd__import-status">{{ item.statusText }}</span>
                      <span v-if="item.reason" class="lsd__import-reason">{{ item.reason }}</span>
                    </li>
                  </ul>
                  <ul v-if="importResult.errors.length" class="lsd__import-list">
                    <li v-for="(item, index) in importResult.errors" :key="`err-${index}`">
                      <span class="mono">{{ item.name }}</span>
                      <span class="lsd__import-reason">{{ item.message }}</span>
                    </li>
                  </ul>
                </template>
              </div>
            </div>

            <p
              v-else
              class="lsd__rec-deny"
              data-testid="live-recording-import-denied"
            >
              当前账号无录屏导入 / 绑定权限（需 live:task_edit 或 live:view），已隐藏导入入口。
            </p>

            <!-- AI 拆解：按 recording + analysisVersion 隔离，没有片段就说「尚未拆解」 -->
            <div class="lsd__rec-block" data-testid="live-recording-segments">
              <div class="lsd__rec-head">
                <span class="lsd__rec-title">
                  AI 拆解
                  <span v-if="selectedRecording" class="lsd__rec-file">
                    {{ recordFileName(selectedRecording) }}
                  </span>
                </span>
                <el-select
                  v-if="segmentVersions.length > 1"
                  v-model="segmentVersion"
                  size="small"
                  class="lsd__version-select"
                  data-testid="live-recording-version"
                >
                  <el-option
                    v-for="version in segmentVersions"
                    :key="version"
                    :label="`版本 ${version}`"
                    :value="version"
                  />
                </el-select>
              </div>

              <div v-if="!selectedRecording" class="lsd__state">
                <p class="lsd__state-title">尚未选择录屏</p>
                <p class="lsd__state-desc">在上方录屏列表点一行，即可查看该文件的拆解片段。</p>
              </div>
              <div v-else-if="segmentsLoading" class="lsd__rec-loading">
                <el-icon class="is-loading"><Loading /></el-icon>
                拆解片段加载中…
              </div>
              <el-alert
                v-else-if="segmentsError"
                type="error"
                :closable="false"
                show-icon
                title="拆解片段加载失败"
                data-testid="live-recording-segments-error"
              >
                <div class="lsd__alert-body">
                  <span class="lsd__alert-text">{{ segmentsError }}</span>
                  <el-button size="small" type="primary" plain @click="selectRecording(selectedRecording)">
                    重试
                  </el-button>
                </div>
              </el-alert>
              <div
                v-else-if="!segments.length"
                class="lsd__state"
                data-testid="live-recording-segments-empty"
              >
                <p class="lsd__state-title">{{ segmentEmptyTitle }}</p>
                <p class="lsd__state-desc">{{ segmentEmptyDesc }}</p>
              </div>
              <el-table
                v-else
                :data="segments"
                size="small"
                max-height="320"
                data-testid="live-recording-segment-table"
              >
                <el-table-column label="起止" width="128">
                  <template #default="{ row }">
                    <span class="num">
                      {{ secondsText(row.startSec) }} ~ {{ secondsText(row.endSec) }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="主播" width="110">
                  <template #default="{ row }">
                    <span class="mono">{{ row.hostId || '—' }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="类型" width="82">
                  <template #default="{ row }">
                    <span>{{ segmentTypeLabel(row.segmentType) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="商品 ID" width="130">
                  <template #default="{ row }">
                    <span class="mono">{{ row.productId || '—' }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="转写" min-width="260">
                  <template #default="{ row }">
                    <span v-if="row.transcript" class="lsd__transcript" :title="row.transcript">
                      {{ row.transcript }}
                    </span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="标签" min-width="140">
                  <template #default="{ row }">
                    <span v-if="segmentTags(row).length" class="lsd__tags">
                      <span v-for="tag in segmentTags(row)" :key="tag" class="tag-soft">{{ tag }}</span>
                    </span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="置信度" width="88" align="right">
                  <template #default="{ row }">
                    <span class="num">{{ ratioText(row.confidence) }}</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>

            <!-- 目标人群画像：底座只保管版本，AI 推断来源不写成平台数据 -->
            <div class="lsd__rec-block" data-testid="live-session-persona">
              <div class="lsd__rec-head">
                <span class="lsd__rec-title">目标人群画像</span>
                <span v-if="persona" class="lsd__drill-meta">
                  生成 {{ formatUtcDateTime(persona.createdAt) }}
                </span>
              </div>

              <div v-if="personaLoading" class="lsd__rec-loading">
                <el-icon class="is-loading"><Loading /></el-icon>
                画像加载中…
              </div>
              <el-alert
                v-else-if="personaError"
                type="error"
                :closable="false"
                show-icon
                title="目标人群画像加载失败"
                data-testid="live-persona-error"
              >
                <div class="lsd__alert-body">
                  <span class="lsd__alert-text">{{ personaError }}</span>
                  <el-button size="small" type="primary" plain @click="loadPersona">重试</el-button>
                </div>
              </el-alert>
              <div
                v-else-if="!persona"
                class="lsd__state"
                data-testid="live-persona-empty"
              >
                <p class="lsd__state-title">尚未生成目标人群画像</p>
                <p class="lsd__state-desc">
                  底座只保管画像版本，不自行推断；等 AI / 官方 / 插件写入结论后在这里展示。
                </p>
              </div>
              <div v-else class="lsd__persona" data-testid="live-persona-card">
                <div class="lsd__persona-meta">
                  <span class="tag-soft">{{ personaView.source.label }}</span>
                  <span>置信度 {{ personaView.confidenceText }}</span>
                  <span>模型版本 {{ personaView.modelVersion || '未标注' }}</span>
                </div>
                <p v-if="personaView.source.inferred" class="lsd__persona-tip">
                  来源为 AI 推断，不是平台返回的官方人群数据；仅作参考，不要当作平台口径。
                </p>
                <div v-if="personaGroups.length" class="lsd__persona-dims">
                  <div v-for="group in personaGroups" :key="group.key" class="lsd__persona-group">
                    <div class="lsd__persona-group-title">{{ group.label }}</div>
                    <div v-for="item in group.items" :key="item.label" class="lsd__persona-row">
                      <span class="lsd__persona-label">{{ item.label }}</span>
                      <span class="lsd__persona-bar"><i :style="{ width: item.width }" /></span>
                      <span class="num lsd__persona-share">{{ item.shareText }}</span>
                    </div>
                  </div>
                </div>
                <p v-else class="lsd__state-desc">画像没有可展示的维度分布。</p>
              </div>
            </div>
          </div>
        </section>

        <section class="lsd__notes">
          <h4 class="lsd__notes-title">口径与说明</h4>
          <ul class="lsd__notes-list">
            <li v-for="(note, index) in detail.notes || []" :key="index">{{ note }}</li>
          </ul>
        </section>

        <!-- 底部固定汇总：按最终契约分项展示，不强行拼等式 -->
        <div class="lsd__summary" data-testid="live-session-summary">
          <div class="lsd__summary-grid">
            <div class="lsd__summary-item" data-testid="live-session-platform-cost">
              <span class="lsd__summary-label">平台场次消耗</span>
              <b class="lsd__summary-value num">{{ platformCostDisplay }}</b>
              <span class="lsd__summary-tip">{{ platformCostTip }}</span>
              <span v-if="hourBucketSum" class="lsd__summary-warn">平台场次值缺失，用小时桶合计</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-live-screen-cost">
              <span class="lsd__summary-label">直播画面</span>
              <b class="lsd__summary-value num">{{ liveScreenDisplay }}</b>
              <span class="lsd__summary-tip">直播间画面小时桶</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-video-cost">
              <span class="lsd__summary-label">视频素材</span>
              <b class="lsd__summary-value num">{{ videoMaterialDisplay }}</b>
              <span class="lsd__summary-tip">视频素材小时桶</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-ai-cost">
              <span class="lsd__summary-label">AIGC + AI成片（差额估算）</span>
              <b class="lsd__summary-value num">{{ aiCombinedDisplay }}</b>
              <span class="lsd__summary-tip">当前无接口，合并展示；有接口后拆分</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-material-cost">
              <span class="lsd__summary-label">素材归因合计</span>
              <b class="lsd__summary-value num">{{ materialCostDisplay }}</b>
              <span class="lsd__summary-tip">整小时桶估算</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-overflow-cost">
              <span class="lsd__summary-label">差额</span>
              <b class="lsd__summary-value num">{{ overflowDisplay }}</b>
              <span class="lsd__summary-tip">overflowCost</span>
              <span v-if="overflowPositive" class="lsd__summary-warn">素材合计高于平台场次值</span>
            </div>
          </div>
          <p class="lsd__summary-desc">
            素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
            AIGC / AI成片当前无接口，合并展示；有接口后拆分。素材合计可能高于平台场次值，
            高出的部分记 overflowCost，不再用「素材合计 + 未归属 = 平台场次消耗」强行对齐。
          </p>
        </div>
      </template>

      <el-empty v-else-if="!loading" description="暂无场次详情" :image-size="64" />
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'

import MaterialCover from '@/components/common/MaterialCover.vue'
import ProductCover from '@/components/common/ProductCover.vue'
import {
  fetchLiveAnalysisSession,
  fetchLiveRecording,
  fetchLiveRecordings,
  fetchPersona,
  importLiveRecordingPath,
  matchLiveRecording,
  uploadLiveRecording,
} from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import { useAuthStore } from '@/stores/auth'
import {
  formatMoney,
  formatNumber,
  formatPercent,
  formatRoi,
  formatUtcDateTime,
} from '@/utils/format'
import { InfoFilled, Loading, WarningFilled } from '@element-plus/icons-vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // 列表行：详情只带 roomId，账户 ID / 账户名从行上带过来
  session: { type: Object, default: null },
  advertiserName: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const detail = ref(null)
const loading = ref(false)
const error = ref('')
let loadSeq = 0

const PULL_STATUS_LABEL = {
  ok: '已就绪',
  pending: '待拉取',
  empty: '接口返回空',
  error: '拉取失败',
  missing: '尚未拉取',
  permission_denied: '无权限（平台 40002）',
}

// 指标状态优先看 metricsStatus：zero_cost 时 pullStatus 仍是 ok（平台调用成功），
// 不能显示「已就绪」，否则和全「-」的数值自相矛盾。
const METRICS_STATUS_LABEL = {
  nonzero: '已就绪',
  zero_cost: '平台返回全 0，待核验',
  no_rows: '接口无可用数据行',
  error: '拉取失败或无权限',
}

const STATUS_DOT = {
  LIVING: '',
  END: 'led--off',
  PAUSE: 'led--warning',
  PREPARING: 'led--warning',
}

const drawerTitle = computed(() => {
  const room = detail.value?.roomTitle || props.session?.roomTitle || props.session?.roomId || '场次'
  return `场次详情 · ${room}`
})

const statusDotClass = (status) => STATUS_DOT[status] || 'led--off'
const isNumericId = (id) => /^\d+$/.test(String(id || ''))
const metricsReady = computed(() => detail.value?.metrics?.available === true)

// 详情数据状态：local_only（v3 停用）/ 真实 40002 / partial / error 分别说明
const detailDataStatus = computed(() => detail.value?.dataStatus || null)
const detailStatus = computed(() => detailDataStatus.value?.status || '')
const detailLocalOnly = computed(
  () => detailStatus.value === 'local_only' || detailDataStatus.value?.localOnly === true,
)
const detailDenied = computed(() => detailStatus.value === 'permission_denied')
const detailPartial = computed(() => detailStatus.value === 'partial')
const detailError = computed(() => detailStatus.value === 'error')
const detailPartialTitle = computed(() => {
  const accounts = detailDataStatus.value?.accounts || []
  const denied = accounts.some((item) => item.status === 'permission_denied')
  return denied ? '部分账户缺少直播场次报表权限' : '部分账户仅本地观测，无法回补'
})
const detailPermissionText = computed(() => {
  const meta = detailDataStatus.value
  if (!meta) return ''
  const parts = []
  if (meta.platformCode) parts.push(`平台码 code=${meta.platformCode}`)
  if (meta.message) parts.push(meta.message)
  if (meta.platformMessage) parts.push(`接口原文：${meta.platformMessage}`)
  if (meta.hint && meta.hint !== meta.message) parts.push(meta.hint)
  return parts.join('；') || '接口未返回说明；指标显示「-」不代表 0。'
})
const detailLocalOnlyText = computed(
  () =>
    detailDataStatus.value?.hint ||
    detailDataStatus.value?.message ||
    'v3 report/live_room/analysis/get 已停用，历史场次仅保留本地已观测记录，无法回补。',
)

// B 场次指标真实 40002：只有这一类才继续用「缺少权限」的说法
const detailMetricsDenied = computed(
  () => detail.value?.metrics?.pullStatus === 'permission_denied',
)
const detailMetricsDeniedText = computed(() => {
  const metrics = detail.value?.metrics
  const parts = []
  if (metrics?.pullError) parts.push(metrics.pullError)
  parts.push('场次指标接口返回 40002，需在千川开放平台确认 B 报表接口权限；指标显示「-」不代表 0。')
  return parts.join('；')
})

// 素材归因合计：最终契约用 attributedCost，materialCostSum 保留为别名
const attributedCost = computed(
  () => detail.value?.attributedCost ?? detail.value?.materialCostSum ?? null,
)

const hourBuckets = computed(() => detail.value?.hourBuckets || [])
const hourBucketSum = computed(() => detail.value?.sessionCostSource === 'hour_bucket_sum')
const platformCostTip = computed(() =>
  hourBucketSum.value ? '小时桶合计' : '平台口径原值',
)
const breakdown = computed(() => detail.value?.typeBreakdown || {})
const overflowPositive = computed(() => Number(detail.value?.overflowCost || 0) > 0)

const money = (value) =>
  value === null || value === undefined || value === '' ? '-' : formatMoney(value)
const yuan = (value) =>
  value === null || value === undefined || value === '' ? '-' : `¥${formatMoney(value)}`
const percent = (value) => formatPercent(value)

// 差额可能为负：负数写成 -¥x.xx，避免出现 ¥-x.xx
const signedMoney = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) {
    return '-'
  }
  return number < 0 ? `-¥${formatMoney(Math.abs(number))}` : `¥${formatMoney(number)}`
}

// 汇总分项：不可用显示「-」，不拿 0 冒充
const materialCostDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(attributedCost.value)
})

const platformCostDisplay = computed(() => {
  const data = detail.value
  if (!data) return '-'
  // 平台场次值缺失、小时桶也没有可用消耗时显示「-」，不用 ¥0.00 冒充
  if (hourBucketSum.value && !(Number(attributedCost.value) > 0)) return '-'
  return yuan(data.sessionCost)
})

const liveScreenDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(breakdown.value.liveScreen)
})

const videoMaterialDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(breakdown.value.videoMaterial)
})

// AIGC / AI成片当前无接口：aigc + aiVideo + residual 合并展示
const aiCombinedDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  const b = breakdown.value
  const total = [b.aigc, b.aiVideo, b.residual].reduce((sum, value) => {
    const number = Number(value)
    return sum + (Number.isFinite(number) ? number : 0)
  }, 0)
  return `¥${formatMoney(total)}`
})

const countOrDash = (value) => {
  const number = Number(value)
  return Number.isFinite(number) ? formatNumber(number) : '-'
}

const overflowDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return signedMoney(data.overflowCost)
})

const displayTime = (text, fallback = '-') => {
  const raw = String(text || '')
  return raw ? raw.slice(0, 16) : fallback
}

const formatDuration = (minutes) => {
  const value = Number(minutes)
  if (!Number.isFinite(value) || value <= 0) return '-'
  if (value < 60) return `${Math.round(value)} 分钟`
  let hours = Math.floor(value / 60)
  let rest = Math.round(value - hours * 60)
  if (rest === 60) {
    hours += 1
    rest = 0
  }
  return rest ? `${hours} 小时 ${rest} 分` : `${hours} 小时`
}

const metricValue = (value, formatter) => {
  if (!metricsReady.value || value === null || value === undefined || value === '') return '-'
  return formatter(value)
}

const metricItems = computed(() => {
  const m = detail.value?.metrics || {}
  return [
    { key: 'cost', label: '消耗', value: metricValue(m.cost, (v) => `¥${formatMoney(v)}`) },
    { key: 'gmv', label: 'GMV', value: metricValue(m.gmv, (v) => `¥${formatMoney(v)}`) },
    { key: 'roi', label: 'ROI', value: metricValue(m.roi, formatRoi) },
    {
      key: 'settleAmount',
      label: '净成交',
      value: metricValue(m.settleAmount, (v) => `¥${formatMoney(v)}`),
    },
    {
      key: 'settleOrderCount',
      label: '净成交订单',
      value: metricValue(m.settleOrderCount, formatNumber),
    },
    {
      key: 'payOrderCount',
      label: '支付订单',
      value: metricValue(m.payOrderCount, formatNumber),
    },
    {
      key: 'refundAmount',
      label: '退款金额',
      value: metricValue(m.refundAmount, (v) => `¥${formatMoney(v)}`),
    },
    {
      key: 'refundOrderCount',
      label: '退款订单',
      value: metricValue(m.refundOrderCount, formatNumber),
    },
  ]
})

const metricStatusText = computed(() => {
  const m = detail.value?.metrics
  if (!m) return '场次指标未返回'
  if (m.available) {
    const fetched = m.fetchedAt ? formatUtcDateTime(m.fetchedAt) : '-'
    const source = m.roiSource === 'computed' ? 'ROI 由 GMV ÷ 消耗计算' : 'ROI 取平台原值'
    return `场次指标已就绪 · ${source} · 取数时间 ${fetched}`
  }
  const state = m.metricsStatus
  const status =
    METRICS_STATUS_LABEL[state] || PULL_STATUS_LABEL[m.pullStatus] || m.pullStatus || '未就绪'
  let reason = ''
  if (state === 'zero_cost') {
    reason = ' · 平台返回了行但消耗/GMV/订单全 0，不作为真实 0'
  } else if (m.pullError) {
    reason = ` · ${m.pullError}`
  }
  return `场次指标未就绪：${status}${reason}；指标显示「-」不代表 0`
})

const adCostNote = computed(() => {
  const m = detail.value?.metrics
  if (!m || m.adCostRaw === null || m.adCostRaw === undefined) return ''
  const unit = m.adCostUnit === 'unknown' ? '单位未标注' : m.adCostUnit
  return `抖音号维度消耗原值 ${m.adCostRaw}（${unit}）仅用于核对，未计入本场消耗。`
})

const mismatchText = computed(() => {
  const w = detail.value?.window || {}
  const parts = []
  if (w.mismatchReason) parts.push(w.mismatchReason)
  if (w.statusEventAt) {
    parts.push(`本地状态事件：${w.statusEventAt}${w.statusEventStatus ? `（${w.statusEventStatus}）` : ''}`)
  }
  if (w.startTimeRaw) parts.push(`平台开播原文：${w.startTimeRaw}`)
  if (w.endTimeRaw) parts.push(`平台关播原文：${w.endTimeRaw}`)
  return parts.join('；') || '场次时间与本地状态事件相差超过 10 分钟。'
})

const materials = computed(() => detail.value?.materials || [])

// ---------- 场次 × 商品 ----------
const products = computed(() => detail.value?.products || [])
const productsStatus = computed(() => detail.value?.productsStatus || 'not_pulled')
// available=false 一律不渲染表格，也不把「0 个」当成取数结果
const productsAvailable = computed(
  () => detail.value?.productsAvailable === true && products.value.length > 0,
)
const PRODUCT_STATUS_LABEL = {
  ok: '已就绪',
  not_pulled: '尚未拉取',
  empty: '平台返回空',
  unavailable: '历史场次不可用',
  error: '拉取失败',
}
const productStatusText = computed(
  () => PRODUCT_STATUS_LABEL[productsStatus.value] || productsStatus.value,
)
const productTag = computed(() =>
  productsAvailable.value ? '平台商品维度' : productStatusText.value,
)
// product_list 没有金额单位：unknown 时只展示平台原值，绝不按元/分换算
const productUnitUnknown = computed(() => {
  const unit = detail.value?.productUnit
  return !unit || unit === 'unknown'
})
const unitValue = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return formatMoney(number)
}
const countText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return formatNumber(number)
}
const roiText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return formatRoi(number)
}
// 占比：真实 0 显示 0.00%，只有缺失才显示「—」
const ratioText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return `${formatMoney(number * 100, 2)}%`
}
const productEmpty = computed(
  () =>
    productsStatus.value === 'empty' ||
    (productsStatus.value === 'ok' && !products.value.length),
)
const productStateTitle = computed(() => {
  if (productsStatus.value === 'unavailable') return '历史场次商品维度不可用（已实测一次）'
  if (productsStatus.value === 'error') return '商品维度拉取失败'
  if (productEmpty.value) return '平台返回空：本场没有商品维度记录'
  return '尚未拉取商品维度'
})
const productStateDesc = computed(() => {
  const message = detail.value?.productsMessage || ''
  if (productsStatus.value === 'unavailable') {
    return (
      message ||
      '商品接口 product_list 没有 date_time，只有当日场次能按场取到商品；历史场次不做回补，也不按 0 个商品计。'
    )
  }
  if (productsStatus.value === 'error') {
    return message || '平台接口返回失败，商品表暂不可用；显示「—」不代表 0。'
  }
  if (productEmpty.value) {
    return message || '接口调用成功但没有返回商品行；这不等于「本场 0 个商品消耗」。'
  }
  return message || '打开详情时会按需补齐商品维度，稍后重试或等后台同步完成。'
})
// 错误里带平台 code / request_id（后端返回了才展示，不自己编）
const productErrorMeta = computed(() => {
  const data = detail.value || {}
  const parts = []
  const code = data.productsCode ?? data.productsPlatformCode
  const requestId = data.productsRequestId
  if (code !== null && code !== undefined && code !== '') parts.push(`平台 code=${code}`)
  if (requestId) parts.push(`request_id=${requestId}`)
  return parts.join(' · ')
})

// ---------- 直播间人群 ----------
const audience = computed(() => detail.value?.audience || {})
const AUDIENCE_STATUS_LABEL = {
  ok: '已就绪',
  not_pulled: '尚未拉取',
  empty: '接口返回空',
  unavailable: '历史场次不可用',
  error: '拉取失败',
}
const AUDIENCE_GROUPS = [
  { key: 'city', label: '城市' },
  { key: 'gender', label: '性别' },
  { key: 'age', label: '年龄' },
]
const audienceGroups = computed(() => {
  const data = audience.value
  return AUDIENCE_GROUPS.map((group) => {
    const items = Array.isArray(data[group.key]) ? data[group.key] : []
    const totals = data.totals?.[group.key] || {}
    return {
      key: group.key,
      label: group.label,
      items,
      totalEnter: countText(totals.enter),
      totalPay: countText(totals.pay),
    }
  }).filter((group) => group.items.length)
})
// available=false 一律「— 不可用」，不渲染 0 行
const audienceAvailable = computed(() => {
  if (detail.value?.audienceAvailable === false) return false
  return audience.value.available === true && audienceGroups.value.length > 0
})
const audienceMessage = computed(() => {
  const status = audience.value.status || detail.value?.audienceStatus || 'not_pulled'
  const label = AUDIENCE_STATUS_LABEL[status] || status
  return (
    [label, audience.value.message].filter(Boolean).join('；') ||
    '直播间人群接口暂未返回数据'
  )
})

// ---------- 分组 tab：商品 / 人群 / 录屏与内容 ----------
const activeSection = ref('products')

// ---------- 录屏与内容 ----------
const auth = useAuthStore()
// 录屏读接口要 dashboard:view 或 live:view，写接口要 live:task_edit 或 live:view
const canWriteLive = computed(
  () => auth.can('live:task_edit') || auth.can('live:view'),
)

const recordings = ref([])
const recordingsLoading = ref(false)
const recordingsError = ref('')
const recordingsDenied = ref(false)
const writeDenied = ref(false)
const bindingId = ref(0)

const recordingsCount = computed(() => {
  const count = Number(detail.value?.recordingsCount)
  return Number.isFinite(count) && count > 0 ? count : 0
})
const recordingsCountText = computed(() =>
  recordingsCount.value ? `${recordingsCount.value} 条` : '无',
)
const latestRecordingText = computed(() =>
  detail.value?.latestRecordingAt ? formatUtcDateTime(detail.value.latestRecordingAt) : '—',
)
const ANALYSIS_STATUS_LABEL = {
  analyzed: '已拆解',
  analyzing: '拆解中',
  failed: '拆解失败',
  imported: '待拆解',
  none: '无',
}
const analysisStatusText = computed(
  () => ANALYSIS_STATUS_LABEL[detail.value?.analysisStatus] || '未标注',
)
const sectionTabs = computed(() => [
  {
    name: 'products',
    label: '商品',
    count: productsAvailable.value ? products.value.length : 0,
  },
  { name: 'audience', label: '人群', count: 0 },
  { name: 'recordings', label: '录屏与内容', count: recordingsCount.value },
])

const RECORDING_SOURCE_LABEL = {
  plugin_brandbai: '插件 BrandBAI',
  manual: '手动导入',
  obs: 'OBS',
}
const RECORDING_STATUS_LABEL = {
  imported: '已导入',
  analyzing: '拆解中',
  analyzed: '已拆解',
  failed: '失败',
}
const RECORDING_STATUS_TAG = {
  imported: 'info',
  analyzing: 'warning',
  analyzed: 'success',
  failed: 'danger',
}
const sourceLabel = (value) => RECORDING_SOURCE_LABEL[value] || value || '—'
const statusLabel = (value) => RECORDING_STATUS_LABEL[value] || value || '—'
const statusTagType = (value) => RECORDING_STATUS_TAG[value] || 'info'
// 后端 DTO 已隐藏绝对路径：只展示文件名，取不到时再回退
const recordFileName = (row) => row?.fileNameOnly || row?.fileName || '未命名录屏'
const baseName = (value) => String(value || '').split(/[\\/]/).filter(Boolean).pop() || ''

// 秒 → mm:ss / h:mm:ss（时长与拆解起止共用）
const secondsText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) {
    return '—'
  }
  const total = Math.round(number)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  const pad = (item) => String(item).padStart(2, '0')
  return hours ? `${hours}:${pad(minutes)}:${pad(seconds)}` : `${pad(minutes)}:${pad(seconds)}`
}

// 文件大小：按 TB/MB 展示，缺失显示「—」
const sizeText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || !Number.isFinite(number) || number <= 0) return '—'
  if (number >= 1024 * 1024 * 1024) return `${formatMoney(number / (1024 * 1024 * 1024), 2)} GB`
  if (number >= 1024 * 1024) return `${formatMoney(number / (1024 * 1024), 1)} MB`
  return `${formatMoney(number / 1024, 0)} KB`
}

// 库内时间列是无时区 UTC：按本地时区折算后只显示 MM-DD HH:mm
const bjMinute = (value, fallback = '—') => {
  if (!value) return fallback
  const text = String(value)
  const normalized = /[zZ]|[+-]\d{2}:\d{2}$/.test(text) ? text : `${text}Z`
  const date = new Date(normalized)
  if (Number.isNaN(date.getTime())) return text
  const pad = (item) => String(item).padStart(2, '0')
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const loadRecordings = async () => {
  const roomId = props.session?.roomId || detail.value?.roomId
  const advertiserId = props.session?.advertiserId || detail.value?.advertiserId
  if (!roomId) return
  const seq = loadSeq
  recordingsLoading.value = true
  recordingsError.value = ''
  try {
    const data = await fetchLiveRecordings({
      roomId,
      advertiserId: advertiserId || undefined,
      pageSize: 50,
    })
    if (seq !== loadSeq) return
    recordingsDenied.value = false
    recordings.value = Array.isArray(data?.items) ? data.items : []
    // 默认展开最近一条已拆解的录屏，其次第一条
    const preferred =
      recordings.value.find((item) => item.status === 'analyzed') || recordings.value[0] || null
    if (preferred) await selectRecording(preferred)
    else {
      selectedRecording.value = null
      recordingDetail.value = null
      segmentVersion.value = ''
    }
  } catch (err) {
    if (seq !== loadSeq) return
    recordings.value = []
    selectedRecording.value = null
    recordingDetail.value = null
    segmentSeq += 1
    if (err?.response?.status === 403) {
      recordingsDenied.value = true
      // 读接口 403 说明两个读权限都没有，写入口也一并收起
      writeDenied.value = true
    } else {
      recordingsError.value = describeApiError(err)
    }
  } finally {
    if (seq === loadSeq) recordingsLoading.value = false
  }
}

// ---------- AI 拆解 ----------
const selectedRecording = ref(null)
const recordingDetail = ref(null)
const segmentsLoading = ref(false)
const segmentsError = ref('')
const segmentVersion = ref('')
let segmentSeq = 0
const SEGMENT_TYPE_LABEL = {
  host: '主播',
  product: '商品',
  interaction: '互动',
  other: '其他',
}
const segmentTypeLabel = (value) => SEGMENT_TYPE_LABEL[value] || value || '其他'
const segmentTags = (row) => (Array.isArray(row?.tags) ? row.tags.map(String).filter(Boolean) : [])
const segmentVersions = computed(() => {
  const items = Array.isArray(recordingDetail.value?.segments) ? recordingDetail.value.segments : []
  const versions = []
  items.forEach((item) => {
    const version = item?.analysisVersion || ''
    if (version && !versions.includes(version)) versions.push(version)
  })
  return versions
})
// 多版本时默认最新（列表行上的 analysisVersion = 最近一次写入），其余按所选版本过滤
const segments = computed(() => {
  const items = Array.isArray(recordingDetail.value?.segments) ? recordingDetail.value.segments : []
  if (!segmentVersion.value) return items
  return items.filter((item) => (item.analysisVersion || '') === segmentVersion.value)
})
const segmentEmptyTitle = computed(() => {
  const status = selectedRecording.value?.status
  if (status === 'analyzing') return 'AI 拆解中'
  if (status === 'failed') return '拆解失败'
  return '尚未拆解'
})
const segmentEmptyDesc = computed(() => {
  const status = selectedRecording.value?.status
  if (status === 'analyzing') return '后台正在拆解这条录屏，稍后刷新查看。'
  if (status === 'failed') return '本条录屏拆解失败，可重新提交拆解任务后再看。'
  return '这条录屏还没有 AI 拆解片段；拆解结果写入后按 analysisVersion 展示，这里不做伪造。'
})

const selectRecording = async (row) => {
  if (!row?.id) return
  selectedRecording.value = row
  recordingDetail.value = null
  segmentsError.value = ''
  segmentVersion.value = ''
  // 单独一个序号：连点两行时只认最后一次，避免先发后到的片段盖住当前行
  const seq = ++segmentSeq
  segmentsLoading.value = true
  try {
    const data = await fetchLiveRecording(row.id)
    if (seq !== segmentSeq) return
    recordingDetail.value = data || null
    const versions = (data?.segments || [])
      .map((item) => item?.analysisVersion || '')
      .filter(Boolean)
    const preferred = row.analysisVersion
    segmentVersion.value =
      preferred && versions.includes(preferred) ? preferred : versions[versions.length - 1] || ''
  } catch (err) {
    if (seq !== segmentSeq) return
    segmentsError.value = describeApiError(err)
  } finally {
    if (seq === segmentSeq) segmentsLoading.value = false
  }
}

const bindRecording = async (row) => {
  const advertiserId = detail.value?.advertiserId || props.session?.advertiserId
  const roomId = detail.value?.roomId || props.session?.roomId
  if (!row?.id || !advertiserId || !roomId) {
    ElMessage.error('缺少账户或场次号，无法绑定')
    return
  }
  bindingId.value = row.id
  try {
    await matchLiveRecording(row.id, { advertiserId, roomId })
    ElMessage.success('已绑定到本场')
    await loadRecordings()
  } catch (err) {
    if (err?.response?.status === 403) writeDenied.value = true
    ElMessage.error(`绑定失败：${describeApiError(err)}`)
  } finally {
    bindingId.value = 0
  }
}

// ---------- 本机目录导入 / 上传 ----------
const importPath = ref('')
const importDryLoading = ref(false)
const importLoading = ref(false)
const importResult = ref(null)
const importError = ref('')
const uploading = ref(false)
// 403 后立刻收起入口：只提示一次无权限，不刷错误 toast
const importVisible = computed(() => canWriteLive.value && !writeDenied.value)

const IMPORT_STATUS_LABEL = {
  imported: '已导入',
  exists: '已存在（跳过）',
  unmatched: '未匹配场次',
  skipped: '未导入',
  analyzing: '拆解中',
  analyzed: '已拆解',
}
const normalizeImportResult = (raw) => {
  if (!raw) return null
  // 预检：目录只回 manifest 清单，单文件只回插件文件名线索
  if (raw.dryRun) {
    const manifests = Array.isArray(raw.manifests) ? raw.manifests : []
    const plugin = raw.pluginName || null
    return {
      dryRun: true,
      preview: [
        manifests.length ? `发现 ${manifests.length} 个 manifest.json，可导入` : '',
        plugin
          ? `插件 ZIP：主体 ${plugin.subject_id || '—'}（${plugin.subject_kind || 'unknown'}）`
          : '',
        !manifests.length && !plugin
          ? '该路径下没有 manifest.json 或 BrandBAI_* ZIP，导入会没有可处理文件'
          : '',
      ].filter(Boolean),
    }
  }
  // 目录扫描结果：imported / exists / unmatched / errors + 逐条
  if (Array.isArray(raw.items) || raw.imported !== undefined) {
    return {
      dryRun: false,
      imported: Number(raw.imported || 0),
      exists: Number(raw.exists || 0),
      unmatched: Number(raw.unmatched || 0),
      errors: (Array.isArray(raw.errors) ? raw.errors : []).map((item) => ({
        name: baseName(item.path),
        message: [item.field, item.message].filter(Boolean).join('：') || '未说明原因',
      })),
      items: (Array.isArray(raw.items) ? raw.items : []).map((item) => ({
        name: baseName(item.path),
        statusText: [
          IMPORT_STATUS_LABEL[item.status] || item.status || '—',
          item.matchStatus === 'unmatched' ? '未匹配场次' : '',
        ]
          .filter(Boolean)
          .join(' · '),
        reason: item.reason || item.matchNote || '',
      })),
    }
  }
  // 单个插件 ZIP / 上传结果
  const status = raw.status || ''
  const matched = raw.matchStatus === 'unmatched' ? '未匹配场次' : ''
  return {
    dryRun: false,
    imported: status === 'imported' ? 1 : 0,
    exists: status === 'exists' ? 1 : 0,
    unmatched: status === 'unmatched' || matched ? 1 : 0,
    errors:
      status === 'skipped'
        ? [{ name: baseName(importPath.value), message: raw.reason || '未导入' }]
        : [],
    items: [
      {
        name: baseName(importPath.value),
        statusText: [IMPORT_STATUS_LABEL[status] || status || '—', matched]
          .filter(Boolean)
          .join(' · '),
        reason: raw.reason || raw.matchNote || (raw.subjectId ? `主体 ${raw.subjectId}` : ''),
      },
    ],
  }
}

const handleImportError = (err) => {
  importResult.value = null
  if (err?.response?.status === 403) {
    writeDenied.value = true
    importError.value = '无权限执行录屏导入（需 live:task_edit 或 live:view），已隐藏导入入口。'
    return
  }
  importError.value = describeApiError(err)
}

const runImportPath = async (dryRun) => {
  const path = importPath.value.trim()
  if (!path) return
  const flag = dryRun ? importDryLoading : importLoading
  flag.value = true
  importError.value = ''
  try {
    const data = await importLiveRecordingPath({
      path,
      dryRun,
      advertiserId: detail.value?.advertiserId || '',
      roomId: detail.value?.roomId || '',
    })
    importResult.value = normalizeImportResult(data)
    if (!dryRun && (importResult.value.imported || importResult.value.exists)) {
      await loadRecordings()
    }
  } catch (err) {
    handleImportError(err)
  } finally {
    flag.value = false
  }
}

const uploadRecording = async (options) => {
  const file = options?.file
  if (!file) return
  uploading.value = true
  importError.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    form.append('source', 'manual')
    if (detail.value?.advertiserId) form.append('advertiserId', detail.value.advertiserId)
    if (detail.value?.roomId) form.append('roomId', detail.value.roomId)
    const data = await uploadLiveRecording(form)
    importResult.value = normalizeImportResult(data)
    ElMessage.success('上传已登记，可在录屏列表查看')
    await loadRecordings()
  } catch (err) {
    handleImportError(err)
  } finally {
    uploading.value = false
  }
}

// ---------- 目标人群画像 ----------
const persona = ref(null)
const personaLoading = ref(false)
const personaError = ref('')
const PERSONA_SOURCE = {
  ai_inferred: { label: 'AI 推断', inferred: true },
  official: { label: '平台官方', inferred: false },
  plugin: { label: '插件采集', inferred: false },
}
const PERSONA_DIM_LABEL = {
  age: '年龄',
  gender: '性别',
  city: '城市',
  consumption: '消费力',
  interest: '兴趣',
  price: '价格带',
}
const personaView = computed(() => {
  const data = persona.value
  if (!data) return null
  const source = PERSONA_SOURCE[data.source] || {
    label: data.source || '来源未标注',
    inferred: false,
  }
  const confidence = Number(data.confidence)
  return {
    source,
    confidenceText:
      data.confidence === null || data.confidence === undefined || !Number.isFinite(confidence)
        ? '—'
        : ratioText(confidence),
    modelVersion: data.modelVersion || '',
  }
})
const personaGroups = computed(() => {
  const dimensions = persona.value?.dimensions
  const toItems = (list) =>
    (Array.isArray(list) ? list : [])
      .filter((item) => item && typeof item === 'object')
      .map((item) => {
        const raw = Number(item.share)
        const ratio = Number.isFinite(raw) ? Math.max(0, Math.min(raw > 1 ? raw / 100 : raw, 1)) : null
        return {
          label: String(item.label ?? item.value ?? item.name ?? '—'),
          shareText: ratio === null ? '—' : ratioText(ratio),
          width: ratio === null ? '0%' : `${(ratio * 100).toFixed(1)}%`,
        }
      })
  const groups = []
  if (Array.isArray(dimensions)) {
    const items = toItems(dimensions)
    if (items.length) groups.push({ key: 'default', label: '维度分布', items })
  } else if (dimensions && typeof dimensions === 'object') {
    Object.keys(dimensions).forEach((key) => {
      const items = toItems(dimensions[key])
      if (items.length) groups.push({ key, label: PERSONA_DIM_LABEL[key] || key, items })
    })
  }
  return groups
})

const loadPersona = async () => {
  const roomId = detail.value?.roomId || props.session?.roomId
  if (!roomId) return
  const seq = loadSeq
  personaLoading.value = true
  personaError.value = ''
  try {
    const data = await fetchPersona({ scope: 'room', scopeId: roomId })
    if (seq !== loadSeq) return
    persona.value = data?.persona || null
  } catch (err) {
    if (seq !== loadSeq) return
    persona.value = null
    personaError.value = describeApiError(err)
  } finally {
    if (seq === loadSeq) personaLoading.value = false
  }
}

const reset = () => {
  detail.value = null
  error.value = ''
  loading.value = false
  loadSeq += 1
  // 录屏 / 拆解 / 画像都按场次独立，关抽屉时清掉，避免下一场串数据
  activeSection.value = 'products'
  recordings.value = []
  recordingsError.value = ''
  recordingsDenied.value = false
  writeDenied.value = false
  bindingId.value = 0
  selectedRecording.value = null
  recordingDetail.value = null
  segmentsError.value = ''
  segmentVersion.value = ''
  segmentSeq += 1
  importResult.value = null
  importError.value = ''
  importPath.value = ''
  persona.value = null
  personaError.value = ''
}

const load = async () => {
  const row = props.session
  if (!row?.roomId || !row?.advertiserId) {
    error.value = '缺少 roomId / advertiserId，无法加载场次详情'
    detail.value = null
    return
  }
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  try {
    // 同一 roomId 可能跨天/同日多场：把列表行的 statDate 与 startAt 一起带上，
    // 后端按它们定位到点开的那一场；都不带时后端退回取最新一场。
    const params = { advertiserId: row.advertiserId }
    if (row.statDate) params.statDate = row.statDate
    if (row.startAt) params.startAt = row.startAt
    const data = await fetchLiveAnalysisSession(
      row.roomId,
      params,
      { silent: true },
    )
    if (seq !== loadSeq) return
    detail.value = data
    // 录屏与画像都是本地库读，不等用户切 tab；各自独立的三态，互不影响
    activeSection.value = 'products'
    loadRecordings()
    loadPersona()
  } catch (err) {
    if (seq !== loadSeq) return
    detail.value = null
    error.value = describeApiError(err)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}
</script>

<style scoped>
.lsd {
  min-height: 240px;
}

.lsd__alert {
  margin-bottom: 12px;
}

.lsd__alert-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
}

.lsd__alert-text {
  flex: 1;
  min-width: 200px;
  line-height: 1.7;
  word-break: break-word;
}

.lsd__caliber {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 14px;
  padding: 10px 14px;
  border: 1px solid rgba(162, 98, 0, 0.36);
  border-left: 3px solid var(--qc-warning);
  border-radius: var(--qc-radius);
  background: var(--qc-warning-soft);
}

.lsd__caliber-icon {
  margin-top: 2px;
  color: var(--qc-warning);
  flex: none;
}

.lsd__caliber-title {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--qc-warning);
}

.lsd__caliber-desc {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.lsd__head {
  display: flex;
  gap: 20px;
  flex-wrap: wrap;
  justify-content: space-between;
  padding-bottom: 12px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--qc-line);
}

.lsd__head-main {
  display: flex;
  align-items: center;
  gap: 10px;
}

.lsd__status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
  font-weight: 700;
  color: var(--qc-ink);
}

.lsd__mismatch {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 0 7px;
  border: 1px solid rgba(179, 38, 30, 0.4);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-danger-soft);
  color: var(--qc-danger);
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
}

.lsd__meta {
  display: grid;
  grid-template-columns: repeat(3, minmax(180px, auto));
  gap: 6px 24px;
  margin: 0;
  font-size: 12px;
}

.lsd__meta div {
  display: flex;
  gap: 8px;
  min-width: 0;
}

.lsd__meta dt {
  flex: none;
  color: var(--qc-ink-3);
}

.lsd__meta dd {
  margin: 0;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink-2);
}

.lsd__metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0;
  border-top: 1px solid var(--qc-line);
  border-bottom: 1px solid var(--qc-line);
}

.lsd__metric {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 14px 10px 0;
  border-right: 1px solid var(--qc-line);
}

.lsd__metric:nth-child(4n) {
  border-right: 0;
  padding-right: 0;
}

.lsd__metric-label {
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--qc-ink-3);
}

.lsd__metric-value {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.15;
}

.lsd__metric-tip {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.lsd__metric-note {
  margin: 8px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lsd__metric-note--warn {
  color: var(--qc-warning);
  font-weight: 600;
}

.lsd__drill {
  margin-top: 16px;
  overflow: hidden;
}

.lsd__drill-meta {
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.lsd__material-title {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink);
}

.lsd__type {
  font-size: 12px;
  color: var(--qc-ink-2);
}

.lsd__bucket {
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}

.lsd__hour-tip {
  max-width: 360px;
  line-height: 1.7;
  white-space: normal;
}

.lsd__hours {
  margin-top: 12px;
  padding: 8px 12px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  font-size: 11.5px;
}

.lsd__hours-summary {
  cursor: pointer;
  color: var(--qc-ink-2);
  list-style: none;
}

.lsd__hours-summary::-webkit-details-marker {
  display: none;
}

.lsd__hours-summary::before {
  content: '▸';
  display: inline-block;
  width: 14px;
  color: var(--qc-ink-3);
}

.lsd__hours[open] .lsd__hours-summary::before {
  content: '▾';
}

.lsd__hours-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 6px;
  margin-top: 8px;
}

.lsd__hour {
  padding: 1px 6px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-card);
  font-variant-numeric: tabular-nums;
  color: var(--qc-ink-2);
}

.lsd__cover-fallback {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 5px;
  background: var(--qc-bg-soft);
  font-size: 10px;
  color: var(--qc-ink-3);
}

/* 商品：单位未标注提示 + 未就绪四态（历史/失败/空/未拉取） */
.lsd__unit-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0 14px 8px;
  padding: 6px 10px;
  border: 1px solid rgba(162, 98, 0, 0.3);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-warning-soft);
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-warning);
}

.lsd__unit-help {
  margin-left: 2px;
  font-size: 11px;
  color: var(--qc-ink-3);
  cursor: help;
  vertical-align: -1px;
}

.lsd__state {
  padding: 10px 2px;
}

.lsd__state-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink-2);
}

.lsd__state-desc {
  margin: 4px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lsd__state-meta {
  margin: 6px 0 0;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  color: var(--qc-ink-3);
}

/* 人群：城市 / 性别 / 年龄三组并排，窄屏自动单列 */
.lsd__aud {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px 16px;
}

.lsd__aud-group {
  min-width: 0;
}

.lsd__aud-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 4px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--qc-line);
}

.lsd__aud-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--qc-ink);
}

.lsd__aud-total {
  font-size: 10.5px;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
}

.lsd__aud-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}

.lsd__aud-table th,
.lsd__aud-table td {
  padding: 3px 4px;
  text-align: left;
  font-weight: 400;
  color: var(--qc-ink-2);
  border-bottom: 1px dashed var(--qc-line);
}

.lsd__aud-table th {
  font-size: 10.5px;
  font-weight: 600;
  color: var(--qc-ink-3);
}

.lsd__aud-table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.lsd__aud-note {
  grid-column: 1 / -1;
  margin: 0;
  font-size: 10.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

@media (max-width: 1100px) {
  .lsd__aud {
    grid-template-columns: 1fr;
  }
}

/* 分组 tab：商品 / 人群 / 录屏与内容用分段按钮收口，避免抽屉过长 */
.lsd__seg {
  display: flex;
  width: fit-content;
  gap: 2px;
  margin-top: 16px;
  padding: 3px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
}

.lsd__seg-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  border: 0;
  border-radius: var(--qc-radius-sm);
  background: transparent;
  font-size: 12px;
  font-weight: 600;
  line-height: 20px;
  color: var(--qc-ink-2);
  cursor: pointer;
}

.lsd__seg-btn:hover {
  color: var(--qc-ink);
}

.lsd__seg-btn--active {
  background: var(--qc-card);
  color: var(--qc-ink);
  box-shadow: inset 0 0 0 1px var(--qc-line-strong);
}

.lsd__seg-count {
  padding: 0 5px;
  border-radius: 8px;
  background: var(--qc-bg-soft);
  font-size: 10.5px;
  font-weight: 600;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
}

/* 录屏与内容：列表 / 导入 / 拆解 / 画像四块用虚线分隔 */
.lsd__rec {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.lsd__rec-block + .lsd__rec-block {
  padding-top: 12px;
  border-top: 1px dashed var(--qc-line);
}

.lsd__rec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}

.lsd__rec-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--qc-ink);
}

.lsd__rec-file {
  font-family: var(--qc-mono);
  font-size: 11px;
  font-weight: 400;
  color: var(--qc-ink-3);
}

.lsd__rec-loading {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 2px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.lsd__match-ok {
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.lsd__match-unmatched {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.lsd__transcript {
  display: block;
  max-width: 560px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lsd__tags {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
}

.lsd__import-row {
  display: flex;
  gap: 8px;
}

.lsd__import-row .el-input {
  flex: 1;
}

.lsd__import-hint {
  margin: 6px 0 0;
  font-size: 11px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lsd__import-error {
  margin-top: 8px;
}

.lsd__import-result {
  margin-top: 8px;
  padding: 8px 10px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  font-size: 11.5px;
}

.lsd__import-counts {
  margin: 0;
  font-weight: 700;
  color: var(--qc-ink-2);
}

.lsd__import-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
  color: var(--qc-ink-2);
}

.lsd__import-list li {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.lsd__import-status {
  color: var(--qc-ink-3);
}

.lsd__import-reason {
  color: var(--qc-warning);
}

.lsd__rec-deny {
  margin: 0;
  padding: 8px 10px;
  border: 1px dashed var(--qc-line-strong);
  border-radius: var(--qc-radius-sm);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lsd__version-select {
  width: 150px;
}

.lsd__upload {
  display: inline-flex;
}

/* 目标人群画像：AI 推断来源单独标注，不写成平台口径 */
.lsd__persona-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  font-size: 11.5px;
  color: var(--qc-ink-2);
}

.lsd__persona-tip {
  margin: 8px 0 0;
  font-size: 11px;
  line-height: 1.7;
  color: var(--qc-warning);
}

.lsd__persona-dims {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px 20px;
  margin-top: 10px;
}

.lsd__persona-group-title {
  margin-bottom: 4px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--qc-line);
  font-size: 12px;
  font-weight: 700;
  color: var(--qc-ink);
}

.lsd__persona-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 2px 0;
  font-size: 11.5px;
}

.lsd__persona-label {
  flex: none;
  width: 64px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink-2);
}

.lsd__persona-bar {
  flex: 1;
  height: 6px;
  overflow: hidden;
  border-radius: 3px;
  background: var(--qc-bg-soft);
}

.lsd__persona-bar i {
  display: block;
  height: 100%;
  background: var(--qc-ink-3);
}

.lsd__persona-share {
  flex: none;
  width: 56px;
  text-align: right;
  color: var(--qc-ink-2);
}

.lsd__notes {
  margin-top: 16px;
  padding-top: 10px;
  border-top: 1px dashed var(--qc-line);
}
.lsd__notes-title {
  margin: 0 0 6px;
  font-size: 12.5px;
  color: var(--qc-ink);
}

.lsd__notes-list {
  margin: 0;
  padding-left: 18px;
  font-size: 11.5px;
  line-height: 1.8;
  color: var(--qc-ink-3);
}

/* 底部固定汇总：平台 / 直播画面 / 视频素材 / AIGC+AI成片 / 素材合计 / 差额 */
.lsd__summary {
  position: sticky;
  bottom: -20px;
  z-index: 2;
  margin: 16px -20px -20px;
  padding: 12px 20px;
  border-top: 1px solid var(--qc-line);
  background: var(--qc-card);
  box-shadow: 0 -6px 12px rgba(17, 22, 26, 0.05);
}

.lsd__summary-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 12px;
}

.lsd__summary-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding-right: 12px;
  border-right: 1px solid var(--qc-line);
}

.lsd__summary-item:last-child {
  padding-right: 0;
  border-right: 0;
}

.lsd__summary-label {
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--qc-ink-3);
}

.lsd__summary-value {
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.2;
  color: var(--qc-ink);
}

.lsd__summary-tip {
  font-size: 10.5px;
  line-height: 1.45;
  color: var(--qc-ink-3);
}

.lsd__summary-warn {
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--qc-danger);
}

.lsd__summary-desc {
  margin: 8px 0 0;
  font-size: 10.5px;
  line-height: 1.65;
  color: var(--qc-ink-3);
}

@media (max-width: 1100px) {
  .lsd__metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .lsd__metric:nth-child(4n) {
    border-right: 1px solid var(--qc-line);
    padding-right: 14px;
  }

  .lsd__metric:nth-child(2n) {
    border-right: 0;
    padding-right: 0;
  }

  .lsd__meta {
    grid-template-columns: repeat(2, minmax(160px, auto));
  }

  .lsd__summary-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .lsd__summary-item:nth-child(3n) {
    padding-right: 0;
    border-right: 0;
  }
}
</style>
