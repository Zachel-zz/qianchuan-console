<template>
  <div class="audience-target">
    <!-- 地域 -->
    <section class="at-sec">
      <div class="at-sec__head">地域</div>
      <div class="at-region__row">
        <span class="at-region__label">我想</span>
        <el-select v-model="regionAction" style="width: 96px">
          <el-option label="定向" :value="false" />
          <el-option label="排除" :value="true" />
        </el-select>
        <span class="at-region__label">以下人群</span>
        <el-radio-group v-model="regionMode">
          <el-radio-button v-if="!audience.districtType" value="NONE">不限</el-radio-button>
          <el-radio-button value="CITY">按省市</el-radio-button>
          <el-radio-button v-if="!audience.districtType" value="COUNTY">按区县</el-radio-button>
        </el-radio-group>
      </div>

      <div v-if="regionMode !== 'NONE'" class="at-region__summary">
        <span>已选：{{ audience.city.length }} 个{{ regionUnit }}</span>
        <span>地域类型：{{ locationLabel }}</span>
        <el-button link type="primary" size="small" @click="clearRegions">清空</el-button>
      </div>

      <!-- 已选地域：逐个展示，悬停浮出删除，只取消当前项 -->
      <div v-if="regionMode !== 'NONE' && audience.city.length" class="at-region__selected">
        <span v-for="item in selectedRegionItems" :key="item.code" class="at-region__chip">
          <span>{{ item.name }}</span>
          <button type="button" class="at-region__chip-del" @click="removeRegion(item.code)">
            删除
          </button>
        </span>
      </div>

      <el-input
        v-if="regionMode !== 'NONE'"
        v-model="regionKeyword"
        clearable
        size="small"
        placeholder="请输入关键字搜索"
        class="at-region__search"
      />

      <!-- 按省市：地理划分 / 发展划分 -->
      <div v-if="regionMode === 'CITY'" class="at-region__panel">
        <el-tabs v-model="cityTab">
          <el-tab-pane label="地理划分" name="geo">
            <!-- 排除态：官方只给省份一列，点省份下钻到城市 -->
            <div v-if="audience.districtType" class="at-region__cols at-region__cols--one">
              <div class="at-region__col">
                <div class="at-region__col-head">
                  <template v-if="excludeProvince">
                    <el-button link type="primary" size="small" @click="backToProvinces">‹ 省份</el-button>
                    <span>{{ provinceLabel(excludeProvince.name) }}</span>
                  </template>
                  <span v-else>省份</span>
                  <el-checkbox
                    class="at-region__head-check"
                    :model-value="excludeProvince ? cityAllChecked : provinceAllChecked"
                    :indeterminate="excludeProvince ? cityIndeterminate : provinceIndeterminate"
                    :disabled="regionsLoading"
                    @change="excludeProvince ? toggleAllCities($event) : toggleAllProvinces($event)"
                  >
                    全选
                  </el-checkbox>
                </div>
                <div class="at-region__list">
                  <template v-if="excludeProvince">
                    <div v-for="item in filteredCities" :key="item.code" class="at-region__item">
                      <el-checkbox
                        :model-value="audience.city.includes(Number(item.code))"
                        @change="toggleCity(item.code)"
                      />
                      <span>{{ cityLabel(item) }}</span>
                    </div>
                  </template>
                  <template v-else>
                    <div
                      v-for="item in filteredProvinces"
                      :key="item.code"
                      class="at-region__item"
                      :class="{ 'is-active': activeProvince && activeProvince.code === item.code }"
                      @click="openExcludeProvince(item)"
                    >
                      <el-checkbox
                        :model-value="provinceChecked(item)"
                        @click.stop
                        @change="toggleProvince(item)"
                      />
                      <span>{{ provinceLabel(item.name) }}</span>
                      <span class="at-region__arrow">›</span>
                    </div>
                  </template>
                </div>
              </div>
            </div>

            <!-- 定向态：省份 + 城市两列（区县只在「按区县」模式出现） -->
            <div v-else class="at-region__cols">
              <div class="at-region__col">
                <div class="at-region__col-head">
                  <span>省份</span>
                  <el-checkbox
                    class="at-region__head-check"
                    :model-value="provinceAllChecked"
                    :indeterminate="provinceIndeterminate"
                    :disabled="regionsLoading"
                    @change="toggleAllProvinces"
                  >
                    全选
                  </el-checkbox>
                </div>
                <div class="at-region__list">
                  <div
                    v-for="item in filteredProvinces"
                    :key="item.code"
                    class="at-region__item"
                    :class="{ 'is-active': activeProvince && activeProvince.code === item.code }"
                    @click="loadCities(item)"
                  >
                    <el-checkbox
                      :model-value="provinceChecked(item)"
                      @click.stop
                      @change="toggleProvince(item)"
                    />
                    <span>{{ provinceLabel(item.name) }}</span>
                    <span class="at-region__arrow">›</span>
                  </div>
                </div>
              </div>
              <div class="at-region__col">
                <div class="at-region__col-head">
                  <span>城市</span>
                  <el-checkbox
                    class="at-region__head-check"
                    :model-value="cityAllChecked"
                    :indeterminate="cityIndeterminate"
                    @change="toggleAllCities"
                  >
                    全选
                  </el-checkbox>
                </div>
                <div class="at-region__list">
                  <div
                    v-for="item in filteredCities"
                    :key="item.code"
                    class="at-region__item"
                  >
                    <el-checkbox
                      :model-value="cityChecked(item)"
                      @click.stop
                      @change="toggleCity(item.code)"
                    />
                    <span>{{ cityLabel(item) }}</span>
                  </div>
                </div>
              </div>
            </div>
          </el-tab-pane>

          <!-- 发展划分：等级 + 城市两列，等级按配置的城市清单映射成具体 code -->
          <el-tab-pane label="发展划分" name="dev">
            <div class="at-region__cols">
              <div class="at-region__col">
                <div class="at-region__col-head">
                  <span>等级</span>
                  <el-checkbox
                    class="at-region__head-check"
                    :model-value="tierAllChecked"
                    :indeterminate="tierIndeterminate"
                    :disabled="citiesLoading"
                    @change="toggleAllTiers"
                  >
                    全选
                  </el-checkbox>
                </div>
                <div class="at-region__list">
                  <div
                    v-for="tier in CITY_TIERS"
                    :key="tier.value"
                    class="at-region__item"
                    :class="{ 'is-active': activeTier === tier.value }"
                    @click="activeTier = tier.value"
                  >
                    <el-checkbox
                      :model-value="tierChecked(tier)"
                      :indeterminate="tierIndeterminateOf(tier)"
                      @click.stop
                      @change="toggleTier(tier)"
                    />
                    <span>{{ tier.label }}</span>
                    <span class="at-region__count">{{ tierEntries[tier.value].length }}</span>
                    <span class="at-region__arrow">›</span>
                  </div>
                </div>
              </div>
              <div class="at-region__col">
                <div class="at-region__col-head">
                  <span>城市</span>
                  <el-checkbox
                    class="at-region__head-check"
                    :model-value="tierCityAllChecked"
                    :indeterminate="tierCityIndeterminate"
                    :disabled="!activeTier"
                    @change="toggleAllTierCities"
                  >
                    全选
                  </el-checkbox>
                </div>
                <div class="at-region__list">
                  <div v-if="!activeTier" class="at-region__empty">请选择左侧等级</div>
                  <div v-else-if="citiesLoading" class="at-region__empty">城市清单加载中…</div>
                  <div v-else-if="!filteredTierCities.length" class="at-region__empty">
                    当前等级没有匹配到平台城市，请检查映射清单
                  </div>
                  <div v-for="item in filteredTierCities" :key="item.code" class="at-region__item">
                    <el-checkbox
                      :model-value="audience.city.includes(Number(item.code))"
                      @change="toggleTierCity(item.code)"
                    />
                    <span>{{ cityLabel(item) }}</span>
                  </div>
                </div>
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
      </div>

      <!-- 按区县：省 / 市 / 区县 三列，区县可全选或单选 -->
      <div v-else-if="regionMode === 'COUNTY'" class="at-region__panel">
        <div class="at-region__path">
          <span>所属：</span>
          <span>{{ activeProvince ? provinceLabel(activeProvince.name) : '请选择省份' }}</span>
          <template v-if="activeCity">
            <span class="at-region__path-sep">/</span>
            <span>{{ cityLabel(activeCity) }}</span>
          </template>
        </div>
        <div class="at-region__cols at-region__cols--three">
          <div class="at-region__col">
            <div class="at-region__col-head">省份</div>
            <div class="at-region__list">
              <div
                v-for="item in filteredProvinces"
                :key="item.code"
                class="at-region__item"
                :class="{ 'is-active': activeProvince && activeProvince.code === item.code }"
                @click="loadCities(item)"
              >
                <span class="at-region__link">{{ provinceLabel(item.name) }}</span>
                <span class="at-region__arrow">›</span>
              </div>
            </div>
          </div>
          <div class="at-region__col">
            <div class="at-region__col-head">城市</div>
            <div class="at-region__list">
              <div
                v-for="item in filteredCities"
                :key="item.code"
                class="at-region__item"
                :class="{ 'is-active': activeCity && activeCity.code === item.code }"
                @click="loadCounties(item)"
              >
                <span class="at-region__link">{{ cityLabel(item) }}</span>
                <span class="at-region__arrow">›</span>
              </div>
            </div>
          </div>
          <div class="at-region__col">
            <div class="at-region__col-head">
              <span>区县</span>
              <el-checkbox
                class="at-region__head-check"
                :model-value="countyAllChecked"
                :indeterminate="countyIndeterminate"
                @change="toggleAllCounties"
              >
                全选
              </el-checkbox>
            </div>
            <div class="at-region__list">
              <div v-for="item in filteredCounties" :key="item.code" class="at-region__item">
                <el-checkbox
                  :model-value="audience.city.includes(Number(item.code))"
                  @change="toggleCounty(item.code)"
                />
                <span>{{ countyLabel(item) }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div v-if="regionMode !== 'NONE'" class="at-region__locations">
        <span class="at-region__label">地域类型</span>
        <el-radio-group v-model="audience.locationType" :disabled="audience.districtType">
          <el-radio v-if="audience.districtType" value="ALL">该地区内的所有用户</el-radio>
          <template v-else>
            <el-radio v-for="item in LOCATIONS" :key="item.value" :value="item.value">
              {{ item.label }}
            </el-radio>
          </template>
        </el-radio-group>
      </div>
      <p v-if="regionMode !== 'NONE' && !audience.city.length" class="at-region__error">
        请勾选城市或者区县
      </p>
    </section>

    <!-- 性别 -->
    <section class="at-sec">
      <div class="at-sec__head">性别</div>
      <div class="at-seg">
        <button
          type="button"
          class="at-seg__item"
          :class="{ 'is-active': !audience.gender }"
          @click="audience.gender = null"
        >
          不限
        </button>
        <button
          v-for="item in GENDERS"
          :key="item.value"
          type="button"
          class="at-seg__item"
          :class="{ 'is-active': audience.gender === item.value }"
          @click="audience.gender = item.value"
        >
          {{ item.label }}
        </button>
      </div>
    </section>

    <!-- 年龄 -->
    <section class="at-sec">
      <div class="at-sec__head">年龄</div>
      <div class="at-age">
        <button
          type="button"
          class="at-seg__item"
          :class="{ 'is-active': !audience.age.length }"
          @click="audience.age = []"
        >
          不限
        </button>
        <el-checkbox-group v-model="audience.age" class="at-age__group">
          <el-checkbox-button v-for="item in AGES" :key="item.value" :value="item.value">
            {{ item.label }}
          </el-checkbox-button>
        </el-checkbox-group>
      </div>
    </section>

    <!-- 抖音达人：不限 / 自定义（行为层级 + 达人分类 + 指定达人） -->
    <section class="at-sec">
      <div class="at-sec__head">抖音达人</div>
      <div class="at-seg">
        <button
          type="button"
          class="at-seg__item"
          :class="{ 'is-active': !fanCustom }"
          @click="fanCustom = false"
        >
          不限
        </button>
        <button
          type="button"
          class="at-seg__item"
          :class="{ 'is-active': fanCustom }"
          @click="fanCustom = true"
        >
          自定义
        </button>
      </div>

      <template v-if="fanCustom">
        <div class="at-fan__sentence">
          <span>探索与以下达人产生</span>
          <div class="at-fan__select" @click.stop="toggleBehaviorPanel">
            <template v-if="audience.awemeFanBehaviors.length">
              <el-tag
                v-for="value in visibleBehaviorTags"
                :key="value"
                size="small"
                closable
                @close.stop="toggleBehavior(value)"
              >
                {{ behaviorLabel(value) }}
              </el-tag>
              <span v-if="hiddenBehaviorCount" class="at-fan__more">+ {{ hiddenBehaviorCount }}</span>
            </template>
            <span v-else class="at-fan__placeholder">请选择</span>
            <span class="at-fan__caret" :class="{ 'is-open': behaviorPanelVisible }" />
          </div>
          <span>互动的相似用户</span>
          <el-select
            v-if="audience.awemeFanBehaviors.length"
            v-model="audience.awemeFanBehaviorsDays"
            clearable
            placeholder="默认 30 天"
            style="width: 130px"
          >
            <el-option v-for="item in DAYS" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <span v-if="audience.awemeFanBehaviors.length">内发生的行为</span>
        </div>

        <!-- 行为层级：点开才展开，点空白收起；勾选直接写回 audience，不会丢失 -->
        <div v-show="behaviorPanelVisible" class="at-fan__panel" @click.stop>
          <div class="at-region__cols at-fan__cols">
            <div class="at-region__col">
              <div class="at-region__col-head">互动行为</div>
              <div class="at-region__list">
                <div
                  v-for="group in FAN_GROUPS"
                  :key="group.key"
                  class="at-region__item"
                  :class="{ 'is-active': activeFanGroup === group.key }"
                  @click="activeFanGroup = group.key"
                >
                  <el-checkbox
                    :model-value="fanGroupChecked(group)"
                    :indeterminate="fanGroupIndeterminate(group)"
                    @click.stop
                    @change="toggleFanGroup(group)"
                  />
                  <span>{{ group.label }}</span>
                  <span class="at-region__arrow">›</span>
                </div>
              </div>
            </div>
            <div class="at-region__col">
              <div class="at-region__col-head">
                <span>{{ activeGroupLabel }}</span>
                <el-checkbox
                  class="at-region__head-check"
                  :model-value="activeGroupAllChecked"
                  :indeterminate="activeGroupIndeterminate"
                  @change="toggleAllActiveGroup"
                >
                  全选
                </el-checkbox>
              </div>
              <div class="at-region__list">
                <div v-for="item in activeGroupItems" :key="item.value" class="at-region__item">
                  <el-checkbox
                    :model-value="audience.awemeFanBehaviors.includes(item.value)"
                    @change="toggleBehavior(item.value)"
                  />
                  <span>{{ item.label }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
        <p class="audience-target__hint">
          达人行为、行为天数、达人分类/指定达人需同时选择，否则保存会被平台强校验拦下。
        </p>

        <!-- 添加抖音达人：分类 / 达人双 tab + 已添加面板（按官方版面） -->
        <div class="at-add">
          <div class="at-add__summary">
            <span>达人分类：{{ audience.awemeFanCategories.length }} 抖音达人：{{ audience.awemeFanAccounts.length }}</span>
            <el-button link type="primary" size="small" @click="clearFanAll">清空</el-button>
          </div>
          <el-input
            v-model="keyword"
            clearable
            placeholder="支持搜索抖音达人、抖音昵称或抖音达人所在分类"
            @input="onFanSearchInput"
          />
          <div class="at-add__body">
            <div class="at-add__left">
              <div class="at-add__tabs">
                <button
                  type="button"
                  class="at-add__tab"
                  :class="{ 'is-active': fanTab === 'category' }"
                  @click="fanTab = 'category'"
                >
                  添加达人分类
                </button>
                <button
                  type="button"
                  class="at-add__tab"
                  :class="{ 'is-active': fanTab === 'author' }"
                  @click="fanTab = 'author'"
                >
                  添加抖音达人
                </button>
              </div>

              <div v-if="fanTab === 'category'" class="at-add__cols">
                <div class="at-add__col">
                  <div class="at-add__col-head">达人分类</div>
                  <div class="at-add__list">
                    <div class="at-add__row at-add__row--head">
                      <el-checkbox
                        :model-value="rootAllChecked"
                        :indeterminate="rootIndeterminate"
                        @change="toggleAllRoots"
                      >
                        全选
                      </el-checkbox>
                    </div>
                    <div
                      v-for="item in filteredRootCategories"
                      :key="item.id"
                      class="at-add__cat"
                      :class="{ 'is-active': activeCategory && activeCategory.id === item.id }"
                      @click="activeCategory = item"
                    >
                      <el-checkbox
                        :model-value="categoryChecked(item)"
                        @click.stop
                        @change="toggleCategory(item)"
                      />
                      <span class="at-add__cat-meta">
                        <span class="at-add__cat-name">{{ item.name }}</span>
                        <span class="at-add__cat-fans">粉丝数量 {{ item.fansNum || '—' }}</span>
                      </span>
                      <span class="at-region__arrow">›</span>
                    </div>
                  </div>
                </div>
                <div class="at-add__col">
                  <div class="at-add__col-head">
                    <span>{{ activeCategory ? activeCategory.name : '子分类' }}</span>
                    <el-checkbox
                      :model-value="childAllChecked"
                      :indeterminate="childIndeterminate"
                      :disabled="!activeCategory"
                      @change="toggleAllChildren"
                    >
                      全选
                    </el-checkbox>
                  </div>
                  <div class="at-add__list">
                    <div v-if="!activeCategory" class="at-region__empty">请选择左侧分类</div>
                    <div v-for="item in activeCategoryChildren" :key="item.id" class="at-add__cat">
                      <el-checkbox
                        :model-value="childCategoryChecked(item)"
                        @change="toggleChildCategory(item)"
                      />
                      <span class="at-add__cat-meta">
                        <span class="at-add__cat-name">{{ item.name }}</span>
                        <span class="at-add__cat-fans">粉丝数量 {{ item.fansNum || '—' }}</span>
                      </span>
                    </div>
                    <div
                      v-if="activeCategory && !activeCategoryChildren.length"
                      class="at-region__empty"
                    >
                      该分类没有子分类
                    </div>
                  </div>
                </div>
              </div>

              <div v-else class="at-add__author-panel">
                <!-- 官方交互：顶部「全部抖音达人分类」下拉，选分类后按该类目推荐达人 -->
                <div
                  class="at-add__cat-select"
                  :class="{ 'is-open': categoryDropdownVisible }"
                  @click.stop="toggleCategoryDropdown"
                >
                  <span :class="{ 'is-placeholder': !pickedCategoryLabel }">
                    {{ pickedCategoryLabel || '全部抖音达人分类' }}
                  </span>
                  <span class="at-fan__caret" :class="{ 'is-open': categoryDropdownVisible }" />
                </div>
                <div v-show="categoryDropdownVisible" class="at-add__cat-dropdown" @click.stop>
                  <el-input v-model="categoryKeyword" size="small" placeholder="请输入" clearable />
                  <div class="at-add__cat-dropdown-list">
                    <div
                      v-if="dropdownParent"
                      class="at-add__cat-option at-add__cat-option--back"
                      @click="dropdownParent = null"
                    >
                      ‹ 全部抖音达人分类
                    </div>
                    <div
                      v-for="item in dropdownCategories"
                      :key="item.id"
                      class="at-add__cat-option"
                      @click="pickCategory(item)"
                    >
                      <span>{{ item.name }}</span>
                      <span v-if="(item.children || []).length" class="at-region__arrow">›</span>
                    </div>
                    <div v-if="!dropdownCategories.length" class="at-region__empty">没有匹配的分类</div>
                  </div>
                </div>

                <div v-if="searching || recommendLoading" class="at-region__empty">加载中…</div>
                <div v-else-if="results.length" class="audience-target__authors at-add__results">
                  <button
                    v-for="item in results"
                    :key="item.labelId"
                    type="button"
                    class="audience-target__author"
                    :class="{ 'audience-target__author--on': isSelected(item.labelId) }"
                    @click="toggleAuthor(item)"
                  >
                    <img v-if="item.avatar" :src="item.avatar" alt="" class="audience-target__avatar" />
                    <span class="audience-target__meta">
                      <span class="audience-target__name">{{ item.authorName }}</span>
                      <span class="muted audience-target__sub">
                        粉丝 {{ item.fansCount || '—' }} · 覆盖 {{ item.coverCount || '—' }} · {{ item.categoryName || '未分类' }}
                      </span>
                    </span>
                    <span v-if="isSelected(item.labelId)" class="audience-target__check">已选</span>
                  </button>
                </div>
                <div v-else class="at-add__empty">
                  <span class="at-add__empty-icon">▤</span>
                  <span>请推荐抖音达人或直接搜索抖音达人</span>
                </div>
              </div>
            </div>

            <div class="at-add__right">
              <div class="at-add__right-head">还可添加{{ remainingAccounts }}个</div>
              <div class="at-add__table-head">
                <span>全部</span>
                <span>覆盖人数</span>
                <span>操作</span>
              </div>
              <div class="at-add__rows">
                <div v-for="row in selectedAuthors" :key="row.labelId" class="at-add__row">
                  <span class="at-add__author-name">
                    <img v-if="row.avatar" :src="row.avatar" alt="" class="audience-target__avatar-sm" />
                    {{ row.authorName || `达人 ${row.labelId}` }}
                  </span>
                  <span>{{ row.coverCount || '—' }}</span>
                  <el-button link type="danger" size="small" @click="removeAuthor(row.labelId)">删除</el-button>
                </div>
                <div v-if="!selectedAuthors.length" class="at-add__empty">
                  <span class="at-add__empty-icon">▤</span>
                  <span>未添加抖音达人</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </template>
      <p v-else class="audience-target__hint">不限（未设置达人定向）</p>
    </section>

    <section class="at-sec">
      <div class="at-sec__head">新客</div>
      <p class="muted audience-target__hint">
        官方后台支持店铺新客 / 品牌新客 / 抖音号新客，但调控任务 create 接口的 audience 没有对应字段，
        此处不可设置（仅官方后台可设）。
      </p>
    </section>

    <section class="at-sec">
      <div class="at-sec__head">抖音号粉丝</div>
      <p class="muted audience-target__hint">
        官方后台支持「排除抖音号粉丝」，调控任务 create 接口的 audience 没有该字段，此处不可设置。
      </p>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  fetchAudienceCities,
  fetchAudienceRegions,
  fetchAwemeCategories,
  recommendAwemeAuthors,
  searchAwemeAuthors,
} from '@/api/modules/batch'
import { CITY_TIERS } from '@/constants/cityTiers'
import chinaDivisions from '@/constants/chinaDivisions.json'

const props = defineProps({
  audience: { type: Object, required: true },
  advertiserId: { type: String, default: '' },
})

// 与千川控成本追投 create 的 audience 枚举对齐（已真实建单回读验证）
const GENDERS = [
  { value: 'GENDER_MALE', label: '男' },
  { value: 'GENDER_FEMALE', label: '女' },
]

const AGES = [
  { value: 'AGE_BETWEEN_18_23', label: '18-23' },
  { value: 'AGE_BETWEEN_24_30', label: '24-30' },
  { value: 'AGE_BETWEEN_31_40', label: '31-40' },
  { value: 'AGE_BETWEEN_41_49', label: '41-49' },
  { value: 'AGE_ABOVE_50', label: '50+' },
]

const DAYS = [
  { value: 'DAYS_15', label: '近 15 天' },
  { value: 'DAYS_30', label: '近 30 天' },
  { value: 'DAYS_60', label: '近 60 天' },
]

const LOCATIONS = [
  { value: 'CURRENT', label: '正在该地区的用户' },
  { value: 'HOME', label: '居住在该地区的用户' },
  { value: 'TRAVEL', label: '到该地区旅行的用户' },
  { value: 'ALL', label: '该地区内的所有用户' },
]

// 平台返回的是省级简称（内蒙古/新疆），界面按官方后台展示完整名称
const PROVINCE_FULL_NAMES = {
  北京: '北京市',
  上海: '上海市',
  天津: '天津市',
  重庆: '重庆市',
  内蒙古: '内蒙古自治区',
  广西: '广西壮族自治区',
  西藏: '西藏自治区',
  宁夏: '宁夏回族自治区',
  新疆: '新疆维吾尔自治区',
  香港: '香港特别行政区',
  澳门: '澳门特别行政区',
  台湾: '台湾省',
}

const provinceLabel = (name) => {
  const text = String(name || '').trim()
  if (!text) return ''
  if (PROVINCE_FULL_NAMES[text]) return PROVINCE_FULL_NAMES[text]
  if (/(省|市|自治区|特别行政区)$/.test(text)) return text
  return `${text}省`
}

// 市/区县全名：平台返回简称，这里按国标行政区划 code 补全「市 / 区 / 县 / 盟 / 地区 / 自治州」
const cityLabel = (item) => {
  const code = String(item?.code || '')
  const name = String(item?.name || '').trim()
  if (!code) return name
  // 直辖市：110000/310000/120000/500000 直接用省级全名
  if (code.endsWith('0000')) return provinceLabel(name)
  const full = chinaDivisions.cities[code.slice(0, 4)]
  if (full && full !== '市辖区') return full
  return /(市|州|盟|地区)$/.test(name) ? name : `${name}市`
}

const countyLabel = (item) => {
  const code = String(item?.code || '')
  const name = String(item?.name || '').trim()
  if (!code) return name
  // 平台区县 code 不全是 6 位（如 3408820000001），补全名时取国标 6 位前缀
  return chinaDivisions.areas[code] || chinaDivisions.areas[code.slice(0, 6)] || name
}

// 行为层级：官方「关注 / 视频互动 / 直播互动 / 商品互动」四组，落到 audience 的 12 个行为枚举
const FAN_GROUPS = [
  {
    key: 'follow',
    label: '关注',
    items: [{ value: 'FOLLOWED_USER', label: '关注过' }],
  },
  {
    key: 'video',
    label: '视频互动',
    items: [
      { value: 'COMMENTED_USER', label: '评论过' },
      { value: 'LIKED_USER', label: '点赞过' },
      { value: 'SHARED_USER', label: '分享过' },
    ],
  },
  {
    key: 'live',
    label: '直播互动',
    items: [
      { value: 'LIVE_WATCH', label: '直播观看' },
      { value: 'LIVE_EFFECTIVE_WATCH', label: '直播有效观看' },
      { value: 'LIVE_COMMENT', label: '直播评论' },
      { value: 'LIVE_EXCEPTIONAL', label: '直播精彩互动' },
    ],
  },
  {
    key: 'goods',
    label: '商品互动',
    items: [
      { value: 'LIVE_GOODS_CLICK', label: '直播商品点击' },
      { value: 'LIVE_GOODS_ORDER', label: '直播商品下单' },
      { value: 'GOODS_CARTS_CLICK', label: '购物车点击' },
      { value: 'GOODS_CARTS_ORDER', label: '购物车下单' },
    ],
  },
]

const audience = props.audience
const advParams = computed(() => (props.advertiserId ? { advertiserId: props.advertiserId } : {}))

// ---------- 地域：省 / 市 / 区县三级列表 ----------
const provinces = ref([])
const cities = ref([])
const counties = ref([])
const activeProvince = ref(null)
const activeCity = ref(null)
const excludeProvince = ref(null)
const cityTab = ref('geo')
const regionKeyword = ref('')
const regionsLoading = ref(false)
const regionNames = ref({})

const rememberNames = (items, labeler = (item) => item.name) => {
  if (!items.length) return
  const next = { ...regionNames.value }
  items.forEach((item) => {
    next[String(item.code)] = labeler(item)
  })
  regionNames.value = next
}

const regionAction = computed({
  get: () => Boolean(audience.districtType),
  set: (value) => {
    const excluded = Boolean(value)
    audience.districtType = excluded
    if (!excluded) return
    // 平台限制：排除地域只能用「该地区内的所有用户」，且官方只允许按省市
    audience.locationType = 'ALL'
    excludeProvince.value = null
    if (audience.district !== 'CITY') {
      audience.district = 'CITY'
      audience.city = []
    }
  },
})

const regionMode = computed({
  get: () => (audience.district === 'CITY' || audience.district === 'COUNTY' ? audience.district : 'NONE'),
  set: (value) => {
    // 排除态只有按省市一种粒度
    if (audience.districtType && value !== 'CITY') return
    const next = value === 'NONE' ? null : value
    if (next === audience.district) return
    audience.district = next
    audience.city = []
    audience.locationType = next ? 'CURRENT' : null
    excludeProvince.value = null
  },
})

const locationLabel = computed(
  () => LOCATIONS.find((item) => item.value === audience.locationType)?.label || '未设置'
)

// 已选地域逐项展示：名称直接用补全后的全名，删除只移除当前 code
const regionUnit = computed(() => (regionMode.value === 'COUNTY' ? '区县' : '城市'))
const selectedRegionItems = computed(() =>
  audience.city.map((code) => ({
    code,
    name: regionNames.value[String(code)] || String(code),
  }))
)

const removeRegion = (code) => {
  audience.city = audience.city.filter((item) => item !== code)
}

const matchKeyword = (item) =>
  !regionKeyword.value.trim() || String(item.name || '').includes(regionKeyword.value.trim())
const filteredProvinces = computed(() => provinces.value.filter(matchKeyword))
const filteredCities = computed(() => cities.value.filter(matchKeyword))
const filteredCounties = computed(() => counties.value.filter(matchKeyword))

const loadProvinces = async () => {
  if (provinces.value.length || !props.advertiserId) return
  regionsLoading.value = true
  try {
    const data = await fetchAudienceRegions({ parentCode: 'CN', ...advParams.value })
    // 平台返回的不是官方顺序，按行政区划 code 升序即官方顺序（京/津/冀/晋/蒙…）
    provinces.value = (data.items || []).slice().sort((a, b) => Number(a.code) - Number(b.code))
    rememberNames(provinces.value, (item) => provinceLabel(item.name))
  } catch (error) {
    provinces.value = []
    ElMessage.error(`地域候选加载失败：${error?.message || '未知错误'}`)
  } finally {
    regionsLoading.value = false
  }
}

const loadCities = async (province) => {
  activeProvince.value = province
  activeCity.value = null
  cities.value = []
  counties.value = []
  regionsLoading.value = true
  try {
    const data = await fetchAudienceRegions({ parentCode: String(province.code), ...advParams.value })
    cities.value = data.items || []
    rememberNames(cities.value, cityLabel)
  } catch (error) {
    cities.value = []
    ElMessage.error(`城市候选加载失败：${error?.message || '未知错误'}`)
  } finally {
    regionsLoading.value = false
  }
}

const loadCounties = async (city) => {
  activeCity.value = city
  counties.value = []
  regionsLoading.value = true
  try {
    const data = await fetchAudienceRegions({ parentCode: String(city.code), ...advParams.value })
    counties.value = data.items || []
    rememberNames(counties.value, countyLabel)
  } catch (error) {
    counties.value = []
    ElMessage.error(`区县候选加载失败：${error?.message || '未知错误'}`)
  } finally {
    regionsLoading.value = false
  }
}

// 排除态：省份行点进城市列表
const openExcludeProvince = async (province) => {
  excludeProvince.value = province
  activeProvince.value = province
  await loadCities(province)
}

const backToProvinces = () => {
  excludeProvince.value = null
}

const ensureRegionData = async () => {
  if (regionMode.value === 'NONE' || !props.advertiserId) return
  await loadProvinces()
  if (regionMode.value === 'COUNTY') {
    if (!activeProvince.value) {
      if (provinces.value.length) await loadCities(provinces.value[0])
    } else if (!cities.value.length) {
      await loadCities(activeProvince.value)
    }
    if (!activeCity.value && cities.value.length) {
      await loadCounties(cities.value[0])
    }
  }
}

const provinceChecked = (item) => audience.city.includes(Number(item.code))

const provinceAllChecked = computed(
  () =>
    filteredProvinces.value.length > 0 &&
    filteredProvinces.value.every((item) => audience.city.includes(Number(item.code)))
)
const provinceIndeterminate = computed(
  () =>
    !provinceAllChecked.value &&
    filteredProvinces.value.some((item) => audience.city.includes(Number(item.code)))
)

const toggleProvince = (item) => {
  const code = Number(item.code)
  if (audience.city.includes(code)) {
    audience.city = audience.city.filter((item) => item !== code)
    return
  }
  // 选中省份即覆盖该省全部城市，清掉已单独选中的本省城市避免重复
  const provinceCities =
    activeProvince.value && String(activeProvince.value.code) === String(item.code)
      ? cities.value.map((city) => Number(city.code))
      : []
  audience.city = [...audience.city.filter((code) => !provinceCities.includes(code)), code]
}

const toggleAllProvinces = (checked) => {
  const codes = filteredProvinces.value.map((item) => Number(item.code))
  if (checked) {
    audience.city = codes
    return
  }
  audience.city = audience.city.filter((code) => !codes.includes(code))
}

const cityChecked = (item) => {
  const code = Number(item.code)
  const provinceCode = activeProvince.value ? Number(activeProvince.value.code) : null
  return audience.city.includes(code) || (provinceCode !== null && audience.city.includes(provinceCode))
}

const cityAllChecked = computed(
  () =>
    filteredCities.value.length > 0 &&
    filteredCities.value.every((item) => cityChecked(item))
)
const cityIndeterminate = computed(
  () => !cityAllChecked.value && filteredCities.value.some((item) => cityChecked(item))
)

const toggleCity = (code) => {
  const value = Number(code)
  const provinceCode = activeProvince.value ? Number(activeProvince.value.code) : null
  const provinceOn = provinceCode !== null && audience.city.includes(provinceCode)
  if (provinceOn) {
    // 省份整体选中时取消单个城市 → 展开成「本省其余城市」
    const rest = cities.value
      .map((item) => Number(item.code))
      .filter((item) => item !== value)
    audience.city = [...audience.city.filter((item) => item !== provinceCode), ...rest]
    return
  }
  if (audience.city.includes(value)) {
    audience.city = audience.city.filter((item) => item !== value)
    return
  }
  audience.city = [...audience.city, value]
}

const toggleAllCities = (checked) => {
  const provinceCode = activeProvince.value ? Number(activeProvince.value.code) : null
  const codes = filteredCities.value.map((item) => Number(item.code))
  const rest = audience.city.filter(
    (item) => item !== provinceCode && !codes.includes(item)
  )
  audience.city = checked ? [...rest, ...codes] : rest
}

const countyAllChecked = computed(
  () =>
    filteredCounties.value.length > 0 &&
    filteredCounties.value.every((item) => audience.city.includes(Number(item.code)))
)
const countyIndeterminate = computed(
  () =>
    !countyAllChecked.value &&
    filteredCounties.value.some((item) => audience.city.includes(Number(item.code)))
)

const toggleAllCounties = (checked) => {
  const codes = filteredCounties.value.map((item) => Number(item.code))
  const rest = audience.city.filter((item) => !codes.includes(item))
  audience.city = checked ? [...rest, ...codes] : rest
}

const toggleCounty = (code) => {
  const value = Number(code)
  if (audience.city.includes(value)) {
    audience.city = audience.city.filter((item) => item !== value)
    return
  }
  audience.city = [...audience.city, value]
}

const clearRegions = () => {
  audience.city = []
}

// ---------- 发展划分：城市等级 → 城市 code ----------
const allCities = ref([])
const citiesLoading = ref(false)
const activeTier = ref('')

const loadAllCities = async () => {
  if (allCities.value.length || !props.advertiserId) return
  citiesLoading.value = true
  try {
    const data = await fetchAudienceCities(advParams.value)
    allCities.value = data.cities || []
    rememberNames(allCities.value, cityLabel)
  } catch (error) {
    allCities.value = []
    ElMessage.error(`城市清单加载失败：${error?.message || '未知错误'}`)
  } finally {
    citiesLoading.value = false
  }
}

// 名称 → 城市条目（只匹配城市层，避免「海南」这类同名省份串味）
// 同时登记全名与去掉「市/地区/盟/州」后的简称，兼容平台「海南州」这类命名
const cityNameMap = computed(() => {
  const map = new Map()
  allCities.value.forEach((item) => {
    const name = String(item.name || '').trim()
    if (!name) return
    if (!map.has(name)) map.set(name, item)
    const short = name.replace(/(市|地区|盟|州)$/, '').trim()
    if (short && !map.has(short)) map.set(short, item)
  })
  return map
})

// 等级 → 实际命中的平台城市清单（清单在 constants/cityTiers.js，可随时改）
const tierEntries = computed(() => {
  const map = cityNameMap.value
  const seen = new Set()
  const out = {}
  CITY_TIERS.forEach((tier) => {
    out[tier.value] = tier.cities
      .map((name) => map.get(String(name || '').trim()))
      .filter((city) => city && !seen.has(city.code) && seen.add(city.code))
  })
  return out
})

const activeTierCities = computed(() => tierEntries.value[activeTier.value] || [])
const filteredTierCities = computed(() => activeTierCities.value.filter(matchKeyword))

const tierCodes = (tier) => (tierEntries.value[tier.value] || []).map((item) => Number(item.code))
const tierChecked = (tier) => {
  const codes = tierCodes(tier)
  return codes.length > 0 && codes.every((code) => audience.city.includes(code))
}
const tierIndeterminateOf = (tier) => {
  const codes = tierCodes(tier)
  const hit = codes.filter((code) => audience.city.includes(code)).length
  return hit > 0 && hit < codes.length
}

const allTierCodes = computed(() =>
  CITY_TIERS.flatMap((tier) => tierCodes(tier))
)
const tierAllChecked = computed(
  () =>
    allTierCodes.value.length > 0 &&
    allTierCodes.value.every((code) => audience.city.includes(code))
)
const tierIndeterminate = computed(
  () =>
    !tierAllChecked.value &&
    allTierCodes.value.some((code) => audience.city.includes(code))
)

const toggleTier = (tier) => {
  const codes = tierCodes(tier)
  if (!codes.length) return
  if (tierChecked(tier)) {
    audience.city = audience.city.filter((code) => !codes.includes(code))
    return
  }
  const rest = audience.city.filter((code) => !codes.includes(code))
  audience.city = [...rest, ...codes]
}

const toggleAllTiers = (checked) => {
  const codes = allTierCodes.value
  const rest = audience.city.filter((code) => !codes.includes(code))
  audience.city = checked ? [...rest, ...codes] : rest
}

const tierCityAllChecked = computed(
  () =>
    filteredTierCities.value.length > 0 &&
    filteredTierCities.value.every((item) => audience.city.includes(Number(item.code)))
)
const tierCityIndeterminate = computed(
  () =>
    !tierCityAllChecked.value &&
    filteredTierCities.value.some((item) => audience.city.includes(Number(item.code)))
)

const toggleAllTierCities = (checked) => {
  const codes = filteredTierCities.value.map((item) => Number(item.code))
  const rest = audience.city.filter((code) => !codes.includes(code))
  audience.city = checked ? [...rest, ...codes] : rest
}

const toggleTierCity = (code) => {
  const value = Number(code)
  if (audience.city.includes(value)) {
    audience.city = audience.city.filter((item) => item !== value)
    return
  }
  audience.city = [...audience.city, value]
}

watch(cityTab, (tab) => {
  if (tab === 'dev') loadAllCities()
})

// 行为清空后同步清掉行为天数，避免留下孤立字段
watch(
  () => audience.awemeFanBehaviors.length,
  (length) => {
    if (!length) audience.awemeFanBehaviorsDays = null
  }
)

watch(regionAction, () => {
  ensureRegionData()
})

watch(regionMode, () => {
  ensureRegionData()
})

// 回填已有定向时补齐地域类型默认值（官方默认「正在该地区的用户」）
watch(
  () => audience.district,
  (value) => {
    if (value && !audience.locationType) {
      audience.locationType = audience.districtType ? 'ALL' : 'CURRENT'
    }
  },
  { immediate: true }
)

// ---------- 添加抖音达人：分类 / 达人双 tab ----------
const categoryOptions = ref([])
const categoryLoading = ref(false)
const fanTab = ref('category')
const activeCategory = ref(null)
const remainingAccounts = computed(() => Math.max(0, 30 - audience.awemeFanAccounts.length))

// 达人 tab 顶部「全部抖音达人分类」下拉：官方交互是选分类后按该类目推荐达人
const categoryDropdownVisible = ref(false)
const categoryKeyword = ref('')
const dropdownParent = ref(null)
const pickedCategoryLabel = ref('')

const toggleCategoryDropdown = () => {
  categoryDropdownVisible.value = !categoryDropdownVisible.value
  if (!categoryDropdownVisible.value) {
    categoryKeyword.value = ''
    dropdownParent.value = null
  }
}

const dropdownCategories = computed(() => {
  const base = dropdownParent.value ? dropdownParent.value.children || [] : categoryOptions.value
  const text = categoryKeyword.value.trim()
  if (!text) return base
  return base.filter((item) => String(item.name || '').includes(text))
})

const pickCategory = async (item) => {
  if ((item.children || []).length) {
    dropdownParent.value = item
    return
  }
  pickedCategoryLabel.value = item.name
  categoryDropdownVisible.value = false
  categoryKeyword.value = ''
  dropdownParent.value = null
  await loadRecommended(Number(item.id))
}

const loadCategories = async () => {
  categoryLoading.value = true
  try {
    const data = await fetchAwemeCategories(advParams.value)
    categoryOptions.value = data.categories || []
  } catch (error) {
    categoryOptions.value = []
    ElMessage.error(`达人类目加载失败：${error?.message || '未知错误'}`)
  } finally {
    categoryLoading.value = false
  }
}

const categoryIds = () => audience.awemeFanCategories.map(Number)
const categoryChecked = (item) => categoryIds().includes(Number(item.id))
const descendantIds = (item) =>
  (item.children || []).flatMap((child) => [Number(child.id), ...descendantIds(child)])

const filteredRootCategories = computed(() => {
  const text = (keyword.value || '').trim()
  if (!text) return categoryOptions.value
  return categoryOptions.value.filter(
    (item) =>
      String(item.name || '').includes(text) ||
      (item.children || []).some((child) => String(child.name || '').includes(text))
  )
})

const activeCategoryChildren = computed(() => {
  if (!activeCategory.value) return []
  const text = (keyword.value || '').trim()
  const children = activeCategory.value.children || []
  return text ? children.filter((item) => String(item.name || '').includes(text)) : children
})

const rootAllChecked = computed(
  () =>
    filteredRootCategories.value.length > 0 &&
    filteredRootCategories.value.every((item) => categoryChecked(item))
)
const rootIndeterminate = computed(() => {
  const hit = filteredRootCategories.value.filter((item) => categoryChecked(item)).length
  return hit > 0 && hit < filteredRootCategories.value.length
})

const toggleAllRoots = (checked) => {
  const roots = filteredRootCategories.value
  const ids = new Set(roots.map((item) => Number(item.id)))
  const descendants = new Set()
  roots.forEach((item) => descendantIds(item).forEach((id) => descendants.add(id)))
  const rest = categoryIds().filter((id) => !ids.has(id) && !descendants.has(id))
  audience.awemeFanCategories = checked ? [...rest, ...ids] : rest
}

const toggleCategory = (item) => {
  const id = Number(item.id)
  const current = categoryIds()
  if (current.includes(id)) {
    audience.awemeFanCategories = current.filter((value) => value !== id)
    return
  }
  // 选中父级代表整个分类，移除其下已选子分类避免重复
  const descendants = new Set(descendantIds(item))
  audience.awemeFanCategories = [...current.filter((value) => !descendants.has(value)), id]
  activeCategory.value = item
}

const parentOfCategory = (id) =>
  categoryOptions.value.find((parent) =>
    (parent.children || []).some((child) => Number(child.id) === Number(id))
  )

const childCategoryChecked = (item) => {
  if (categoryChecked(item)) return true
  const parent = parentOfCategory(item.id)
  return parent ? categoryChecked(parent) : false
}

const toggleChildCategory = (item) => {
  const id = Number(item.id)
  if (categoryChecked(item)) {
    audience.awemeFanCategories = categoryIds().filter((value) => value !== id)
    return
  }
  const parent = parentOfCategory(item.id)
  if (parent && categoryChecked(parent)) {
    // 父级整体选中时取消单个子分类 → 展开成其余子分类
    const siblings = (parent.children || [])
      .map((child) => Number(child.id))
      .filter((childId) => childId !== id)
    audience.awemeFanCategories = categoryIds()
      .filter((value) => value !== Number(parent.id))
      .concat(siblings)
    return
  }
  audience.awemeFanCategories = [...categoryIds(), id]
}

const childAllChecked = computed(() => {
  const children = activeCategoryChildren.value
  return children.length > 0 && children.every((item) => childCategoryChecked(item))
})
const childIndeterminate = computed(() => {
  const children = activeCategoryChildren.value
  const hit = children.filter((item) => childCategoryChecked(item)).length
  return hit > 0 && hit < children.length
})

const toggleAllChildren = (checked) => {
  const parent = activeCategory.value
  if (!parent) return
  const parentId = Number(parent.id)
  const childIds = (parent.children || []).map((child) => Number(child.id))
  const rest = categoryIds().filter((id) => id !== parentId && !childIds.includes(id))
  audience.awemeFanCategories = checked ? [...rest, ...childIds] : rest
}

const clearFanAll = () => {
  audience.awemeFanCategories = []
  audience.awemeFanAccounts = []
  selectedAuthors.value = []
  results.value = []
  activeCategory.value = null
  pickedCategoryLabel.value = ''
}

const onFanSearchInput = (value) => {
  if (fanTab.value === 'category') {
    results.value = []
    return
  }
  onKeywordInput(value)
}

watch(fanTab, (tab) => {
  categoryDropdownVisible.value = false
  categoryKeyword.value = ''
  dropdownParent.value = null
  if (tab === 'category') {
    results.value = []
    return
  }
  if (keyword.value.trim()) runSearch(keyword.value)
})

// ---------- 达人行为层级 ----------
// 行为面板：点触发框展开，点面板外空白收起；勾选直接写回 audience，不会丢
const behaviorPanelVisible = ref(false)
const toggleBehaviorPanel = () => {
  behaviorPanelVisible.value = !behaviorPanelVisible.value
}
const closeBehaviorPanel = () => {
  behaviorPanelVisible.value = false
  categoryDropdownVisible.value = false
}

const BEHAVIOR_LABELS = Object.fromEntries(
  FAN_GROUPS.flatMap((group) => group.items.map((item) => [item.value, item.label]))
)
const behaviorLabel = (value) => BEHAVIOR_LABELS[value] || value
const visibleBehaviorTags = computed(() => audience.awemeFanBehaviors.slice(0, 3))
const hiddenBehaviorCount = computed(() => Math.max(0, audience.awemeFanBehaviors.length - 3))

const activeFanGroup = ref(FAN_GROUPS[0].key)
const activeGroup = computed(
  () => FAN_GROUPS.find((group) => group.key === activeFanGroup.value) || FAN_GROUPS[0]
)
const activeGroupItems = computed(() => activeGroup.value.items)
const activeGroupLabel = computed(() => activeGroup.value.label)

const groupValues = (group) => group.items.map((item) => item.value)
const fanGroupChecked = (group) =>
  groupValues(group).every((value) => audience.awemeFanBehaviors.includes(value))
const fanGroupIndeterminate = (group) => {
  const values = groupValues(group)
  const hit = values.filter((value) => audience.awemeFanBehaviors.includes(value)).length
  return hit > 0 && hit < values.length
}

const toggleFanGroup = (group) => {
  const values = groupValues(group)
  if (fanGroupChecked(group)) {
    audience.awemeFanBehaviors = audience.awemeFanBehaviors.filter((value) => !values.includes(value))
    return
  }
  audience.awemeFanBehaviors = Array.from(new Set([...audience.awemeFanBehaviors, ...values]))
}

const activeGroupAllChecked = computed(() =>
  activeGroupItems.value.every((item) => audience.awemeFanBehaviors.includes(item.value))
)
const activeGroupIndeterminate = computed(() => {
  const hit = activeGroupItems.value.filter((item) =>
    audience.awemeFanBehaviors.includes(item.value)
  ).length
  return hit > 0 && hit < activeGroupItems.value.length
})

const toggleAllActiveGroup = (checked) => {
  const values = activeGroupItems.value.map((item) => item.value)
  const rest = audience.awemeFanBehaviors.filter((value) => !values.includes(value))
  audience.awemeFanBehaviors = checked ? [...rest, ...values] : rest
}

const toggleBehavior = (value) => {
  if (audience.awemeFanBehaviors.includes(value)) {
    audience.awemeFanBehaviors = audience.awemeFanBehaviors.filter((item) => item !== value)
    return
  }
  audience.awemeFanBehaviors = [...audience.awemeFanBehaviors, value]
}

// 不限 / 自定义：自定义态保留用户选择，切回不限时清空达人定向
const manualFanCustom = ref(false)
const fanCustom = computed({
  get: () =>
    manualFanCustom.value ||
    Boolean(
      audience.awemeFanBehaviors.length ||
        audience.awemeFanCategories.length ||
        audience.awemeFanAccounts.length
    ),
  set: (value) => {
    manualFanCustom.value = Boolean(value)
    if (value) return
    audience.awemeFanBehaviors = []
    audience.awemeFanBehaviorsDays = null
    audience.awemeFanCategories = []
    audience.awemeFanAccounts = []
    selectedAuthors.value = []
    results.value = []
  },
})

// ---------- 指定达人 ----------
const keyword = ref('')
const results = ref([])
const searching = ref(false)
const recommendLoading = ref(false)
const selectedAuthors = ref([])
let searchTimer = null

const isSelected = (labelId) => audience.awemeFanAccounts.includes(Number(labelId))

const toggleAuthor = (item) => {
  const labelId = Number(item.labelId)
  if (isSelected(labelId)) {
    removeAuthor(labelId)
    return
  }
  // 官方「还可添加 30 个」上限
  if (audience.awemeFanAccounts.length >= 30) {
    ElMessage.warning('最多添加 30 个抖音达人')
    return
  }
  audience.awemeFanAccounts = [...audience.awemeFanAccounts, labelId]
  selectedAuthors.value = [...selectedAuthors.value, item]
}

const removeAuthor = (labelId) => {
  const id = Number(labelId)
  audience.awemeFanAccounts = audience.awemeFanAccounts.filter((item) => item !== id)
  selectedAuthors.value = selectedAuthors.value.filter((item) => Number(item.labelId) !== id)
}

const runSearch = async (text) => {
  const value = (text || '').trim()
  if (!value) {
    results.value = []
    return
  }
  searching.value = true
  try {
    const data = await searchAwemeAuthors({ keyword: value, ...advParams.value })
    results.value = data.authors || []
  } catch (error) {
    results.value = []
    ElMessage.error(`达人搜索失败：${error?.message || '未知错误'}`)
  } finally {
    searching.value = false
  }
}

const onKeywordInput = (value) => {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => runSearch(value), 300)
}

const loadRecommended = async (categoryId) => {
  const id = Number(categoryId) || audience.awemeFanCategories[0]
  if (!id) return
  recommendLoading.value = true
  try {
    const data = await recommendAwemeAuthors({ categoryId: id, ...advParams.value })
    results.value = data.authors || []
  } catch (error) {
    ElMessage.error(`推荐达人加载失败：${error?.message || '未知错误'}`)
  } finally {
    recommendLoading.value = false
  }
}

watch(
  () => props.advertiserId,
  () => {
    results.value = []
    keyword.value = ''
    selectedAuthors.value = []
    provinces.value = []
    cities.value = []
    counties.value = []
    activeProvince.value = null
    activeCity.value = null
    excludeProvince.value = null
    regionNames.value = {}
    allCities.value = []
    activeTier.value = ''
    if (audience.city.length) excludeProvince.value = null
    loadCategories()
    ensureRegionData()
    if (cityTab.value === 'dev') loadAllCities()
  },
  { immediate: true }
)

onMounted(() => {
  document.addEventListener('click', closeBehaviorPanel)
})

watch(fanCustom, (value) => {
  if (!value) behaviorPanelVisible.value = false
})

onBeforeUnmount(() => {
  document.removeEventListener('click', closeBehaviorPanel)
  if (searchTimer) clearTimeout(searchTimer)
})
</script>

<style scoped>
.audience-target {
  margin-top: 8px;
}

.at-sec {
  margin-bottom: 22px;
}

.at-sec__head {
  margin-bottom: 10px;
  font-size: 15px;
  font-weight: 700;
  color: var(--qc-ink-1);
}

.at-seg {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px;
}

.at-seg__item {
  min-width: 64px;
  height: 34px;
  padding: 0 16px;
  border: 0;
  border-radius: 6px;
  background: #f2f4f7;
  color: var(--qc-ink-2);
  font-size: 13px;
  cursor: pointer;
}

.at-seg__item.is-active {
  background: #fff;
  color: var(--qc-ink-1);
  box-shadow: 0 0 0 1px var(--el-color-primary) inset;
}

.at-age {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.at-age__group {
  display: inline-flex;
}

.at-age__group :deep(.el-checkbox-button__inner) {
  border-radius: 6px;
  border-left: 0;
  margin-right: 8px;
  background: #f2f4f7;
  color: var(--qc-ink-2);
  box-shadow: none;
}

.at-age__group :deep(.el-checkbox-button.is-checked .el-checkbox-button__inner) {
  background: #fff;
  color: var(--qc-ink-1);
  box-shadow: 0 0 0 1px var(--el-color-primary) inset;
}

.at-region__row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}

.at-region__label {
  font-size: 13px;
  color: var(--qc-ink-2);
}

.at-region__summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.at-region__summary .el-button {
  margin-left: auto;
}

/* 已选地域：整块边框 + 逐项悬停删除 */
.at-region__selected {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 4px;
  margin-bottom: 8px;
  padding: 6px 8px;
  border: 1px solid var(--qc-line);
  border-radius: 6px;
  background: #fff;
}

.at-region__chip {
  position: relative;
  display: inline-flex;
  align-items: center;
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 12px;
  color: var(--qc-ink-1);
  white-space: nowrap;
}

.at-region__chip:hover {
  background: #f2f4f7;
}

.at-region__chip-del {
  display: none;
  position: absolute;
  left: 50%;
  bottom: calc(100% + 4px);
  transform: translateX(-50%);
  z-index: 5;
  padding: 3px 10px;
  border: 1px solid var(--qc-line);
  border-radius: 4px;
  background: #fff;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12);
  font-size: 12px;
  color: var(--qc-ink-1);
  white-space: nowrap;
  cursor: pointer;
}

.at-region__chip:hover .at-region__chip-del {
  display: inline-block;
}

.at-region__chip-del:hover {
  color: var(--el-color-primary);
}

.at-region__search {
  max-width: 420px;
  margin-bottom: 8px;
}

.at-region__panel {
  margin-top: 4px;
}

.at-region__path {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.at-region__path-sep {
  color: #c0c4cc;
}

.at-region__cols {
  display: grid;
  grid-template-columns: repeat(2, minmax(230px, 1fr));
  gap: 12px;
  height: 300px;
}

.at-region__cols--one {
  grid-template-columns: minmax(0, 1fr);
}

.at-region__cols--three {
  grid-template-columns: repeat(3, minmax(190px, 1fr));
}

.at-region__col {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  background: #fff;
}

.at-region__col-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--qc-line);
  font-size: 12px;
  font-weight: 600;
  color: var(--qc-ink-1);
}

.at-region__head-check {
  margin-left: auto;
}

.at-region__list {
  flex: 1;
  min-height: 0;
  padding: 4px;
  overflow-y: auto;
}

.at-region__item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 6px;
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
}

/* 名称完整展示：不省略、不换行、不参与压缩 */
.at-region__item > span:not(.at-region__arrow):not(.at-region__count) {
  flex: 1 0 auto;
  white-space: nowrap;
}

.at-region__item:hover {
  background: #f5f8ff;
}

.at-region__item.is-active {
  background: #eef4ff;
  color: var(--el-color-primary);
}

.at-region__link {
  flex: 1;
  min-width: 0;
}

.at-region__arrow {
  margin-left: auto;
  color: #bbb;
}

.at-region__count {
  margin-left: auto;
  font-size: 11px;
  color: #999;
}

.at-region__count + .at-region__arrow {
  margin-left: 4px;
}

.at-region__empty {
  padding: 24px 10px;
  text-align: center;
  font-size: 12px;
  color: #999;
}

.at-region__locations {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.at-region__error {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--el-color-danger);
}

.at-fan__sentence {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 13px;
  color: var(--qc-ink-2);
}

.at-fan__cols {
  height: 220px;
}

/* 行为触发框：点开才展开层级面板 */
.at-fan__select {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  min-width: 200px;
  max-width: 420px;
  min-height: 32px;
  padding: 2px 8px;
  border: 1px solid var(--qc-line);
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
}

.at-fan__placeholder {
  font-size: 13px;
  color: #a8abb2;
}

.at-fan__more {
  font-size: 12px;
  color: var(--qc-ink-2);
}

.at-fan__caret {
  margin-left: auto;
  width: 0;
  height: 0;
  border-left: 4px solid transparent;
  border-right: 4px solid transparent;
  border-top: 5px solid #a8abb2;
  transition: transform 0.2s;
}

.at-fan__caret.is-open {
  transform: rotate(180deg);
}

.at-fan__panel {
  margin-bottom: 8px;
}

/* 添加抖音达人：分类/达人双 tab + 已添加面板 */
.at-add {
  margin-top: 12px;
}

.at-add__summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
  font-size: 13px;
  color: var(--qc-ink-1);
}

.at-add__body {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(240px, 1fr);
  gap: 12px;
  margin-top: 10px;
}

.at-add__left {
  min-width: 0;
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  background: #fff;
}

.at-add__tabs {
  display: flex;
  gap: 4px;
  padding: 0 10px;
  border-bottom: 1px solid var(--qc-line);
}

.at-add__tab {
  padding: 10px 4px;
  margin-bottom: -1px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: none;
  font-size: 13px;
  color: var(--qc-ink-2);
  cursor: pointer;
}

.at-add__tab.is-active {
  color: var(--el-color-primary);
  border-bottom-color: var(--el-color-primary);
  font-weight: 600;
}

.at-add__cols {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.at-add__col {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border-right: 1px solid var(--qc-line);
}

.at-add__col:last-child {
  border-right: 0;
}

.at-add__col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--qc-line);
  background: #fafbfc;
  font-size: 12px;
  font-weight: 600;
}

.at-add__list {
  height: 250px;
  padding: 4px;
  overflow-y: auto;
}

.at-add__row--head {
  display: block;
  padding: 4px 6px 6px;
}

.at-add__cat {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px;
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
}

.at-add__cat:hover {
  background: #f5f8ff;
}

.at-add__cat.is-active {
  background: #eef4ff;
}

.at-add__cat-meta {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
}

.at-add__cat-name {
  white-space: nowrap;
  color: var(--qc-ink-1);
}

.at-add__cat-fans {
  font-size: 11px;
  color: #9aa3b2;
  white-space: nowrap;
}

.at-add__author-panel {
  position: relative;
  min-height: 250px;
  padding: 8px 10px 0;
}

.at-add__cat-select {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--qc-line);
  border-radius: 6px;
  font-size: 13px;
  color: var(--qc-ink-1);
  cursor: pointer;
}

.at-add__cat-select.is-open {
  border-color: var(--el-color-primary);
}

.at-add__cat-select .is-placeholder {
  color: var(--qc-ink-1);
}

.at-add__cat-dropdown {
  position: absolute;
  z-index: 20;
  left: 10px;
  right: 10px;
  top: 46px;
  padding: 6px;
  border: 1px solid var(--el-color-primary);
  border-radius: 6px;
  background: #fff;
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.12);
}

.at-add__cat-dropdown-list {
  max-height: 210px;
  margin-top: 6px;
  overflow-y: auto;
}

.at-add__cat-option {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  font-size: 13px;
  color: var(--qc-ink-1);
  cursor: pointer;
}

.at-add__cat-option:hover {
  background: #f5f8ff;
}

.at-add__cat-option > span:first-child {
  flex: 1;
}

.at-add__cat-option--back {
  color: var(--el-color-primary);
}

.at-add__results {
  max-height: 250px;
  margin: 0;
  padding: 8px;
}

.at-add__right {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  background: #fff;
}

.at-add__right-head {
  padding: 8px 10px;
  border-bottom: 1px solid var(--qc-line);
  background: #fafbfc;
  font-size: 12px;
  font-weight: 600;
}

.at-add__table-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 72px 44px;
  gap: 6px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--qc-line);
  font-size: 12px;
  color: var(--qc-ink-2);
}

.at-add__rows {
  height: 250px;
  overflow-y: auto;
}

.at-add__row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 72px 44px;
  gap: 6px;
  align-items: center;
  padding: 8px 10px;
  border-bottom: 1px solid #f2f4f7;
  font-size: 12px;
}

.at-add__author-name {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.at-add__empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 100%;
  min-height: 200px;
  font-size: 12px;
  color: #9aa3b2;
}

.at-add__empty-icon {
  font-size: 44px;
  line-height: 1;
  color: #d8dde6;
}

.audience-target__avatar-sm {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  object-fit: cover;
  flex: none;
}

.audience-target__hint {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
}

.audience-target__authors {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 220px;
  overflow-y: auto;
  margin-bottom: 8px;
}

.audience-target__author {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  background: #fff;
  text-align: left;
  cursor: pointer;
}

.audience-target__author--on {
  border-color: var(--el-color-primary);
  background: #f2f7ff;
}

.audience-target__avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  object-fit: cover;
  flex: none;
}

.audience-target__meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.audience-target__name {
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink-1);
}

.audience-target__sub {
  font-size: 12px;
}

.audience-target__check {
  margin-left: auto;
  font-size: 12px;
  color: var(--el-color-primary);
}
</style>
