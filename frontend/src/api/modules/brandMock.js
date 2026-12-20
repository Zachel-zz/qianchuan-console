// 品牌管理「界面预览」示例数据（仅在 URL 带 ?mock=1 时启用）。
// 目的：后端品牌接口未合入前也能验证列表、画像换行、抖音号卡片与主播去重的渲染。
// 注意：这里全部是示例占位内容，不是《四大服饰品牌详细画像报告》的原文，也不代表真实账号/主播。

const SOURCE_URL = 'https://my.feishu.cn/docx/G99rdLpAcow7whxdACuc9PRqnPd'

const profile = (name) => ({
  audience: {
    title: '基础人群画像',
    content: `示例画像（${name}，仅用于前端预览）：\n- 地域分布：示例要点一\n- 年龄区间：示例要点二\n- 职业与收入：示例要点三\n- 消费特征：示例要点四\n- 生活方式：示例要点五`,
  },
  positioning: {
    title: '品牌定位',
    content: `示例画像（${name}）：这里是一段没有换行的长文本，用于验证单段原文按容器宽度自然折行、保留标点与措辞、不做前端二次排版。`.repeat(3),
  },
  tone: {
    title: '品牌调性',
    content: `示例画像（${name}）：\n- 核心风格：示例要点一\n- 视觉气质：示例要点二\n- 精神内核：示例要点三\n- 文化底色：示例要点四`,
  },
  target_customer: {
    title: '目标客户',
    content: `示例画像（${name}）核心客群：\n- 示例要点一\n- 示例要点二\n- 示例要点三\n- 示例要点四\n- 示例要点五`,
  },
})

const brands = [
  {
    id: 1,
    code: 'keigan',
    name: 'KEIGAN 开间',
    subtitle: '中国当代都市女装标杆品牌',
    category: '女装',
    logoUrl: null,
    sourceUrl: SOURCE_URL,
    sortOrder: 1,
    status: 'active',
    profileStatus: 'draft',
    profileUpdatedAt: '2026-12-20T10:00:00',
    updatedAt: '2026-12-20T10:00:00',
    note: '',
    awemeCount: 2,
    hostCount: 2,
    profile: profile('KEIGAN 开间'),
  },
  {
    id: 2,
    code: 'nans',
    name: 'NANS STUDIO',
    subtitle: '本土原创中高端设计师男装品牌',
    category: '男装',
    logoUrl: null,
    sourceUrl: SOURCE_URL,
    sortOrder: 2,
    status: 'active',
    profileStatus: 'empty',
    profileUpdatedAt: null,
    updatedAt: '2026-12-18T09:30:00',
    note: '',
    awemeCount: 0,
    hostCount: 0,
    profile: null,
  },
  {
    id: 3,
    code: 'dushu',
    name: 'DuShu 独束',
    subtitle: '电商原生大码女装头部品牌',
    category: '女装',
    logoUrl: null,
    sourceUrl: SOURCE_URL,
    sortOrder: 3,
    status: 'active',
    profileStatus: 'confirmed',
    profileUpdatedAt: '2026-12-19T16:20:00',
    updatedAt: '2026-12-19T16:20:00',
    note: '',
    awemeCount: 1,
    hostCount: 1,
    profile: profile('DuShu 独束'),
  },
  {
    id: 4,
    code: 'flowersays',
    name: 'Flower says wonderful（FLOWERSAYS）',
    subtitle: '',
    category: '',
    logoUrl: null,
    sourceUrl: SOURCE_URL,
    sortOrder: 4,
    status: 'active',
    profileStatus: 'empty',
    profileUpdatedAt: null,
    updatedAt: null,
    note: '',
    awemeCount: 0,
    hostCount: 0,
    profile: null,
  },
]

const keiganAwemes = [
  {
    awemeId: 'demo_aweme_001',
    nickname: '示例开间直播号',
    avatarUrl: null,
    hostCount: 2,
    qianchuanAccounts: [
      {
        advertiserId: 'demo_advertiser_001',
        name: '示例千川主户',
        authStatus: 'authorized',
      },
    ],
    hosts: [
      {
        hostId: 'demo_host_01',
        name: '示例主播 A',
        aliases: ['A姐', '小A', 'A1', 'A2'],
        isPrimary: true,
        status: 'active',
        enabled: true,
      },
      {
        hostId: 'demo_host_02',
        name: '示例主播 B',
        aliases: [],
        isPrimary: false,
        status: 'active',
        enabled: true,
      },
    ],
  },
  {
    awemeId: 'demo_aweme_002',
    nickname: '示例开间内容号',
    avatarUrl: null,
    hostCount: 1,
    qianchuanAccounts: [
      {
        advertiserId: 'demo_advertiser_002',
        name: '示例千川二户',
        authStatus: 'pending',
        visible: false,
      },
    ],
    hosts: [
      {
        hostId: 'demo_host_03',
        name: '示例主播 C',
        aliases: ['C'],
        isPrimary: true,
        status: 'active',
        enabled: true,
      },
    ],
  },
]

const dushuAwemes = [
  {
    awemeId: 'demo_aweme_031',
    nickname: '示例大码直播号',
    avatarUrl: null,
    hostCount: 1,
    qianchuanAccounts: [],
    hosts: [
      {
        hostId: 'demo_host_04',
        name: '示例主播 D',
        aliases: ['D'],
        isPrimary: true,
        status: 'active',
        enabled: true,
      },
    ],
  },
]

const details = {
  1: {
    brand: brands[0],
    summary: { awemeCount: 2, hostCount: 2 },
    awemes: keiganAwemes,
  },
  2: {
    brand: brands[1],
    summary: { awemeCount: 0, hostCount: 0 },
    awemes: [],
  },
  3: {
    brand: brands[2],
    summary: { awemeCount: 1, hostCount: 1 },
    awemes: dushuAwemes,
  },
  4: {
    brand: brands[3],
    summary: { awemeCount: 0, hostCount: 0 },
    awemes: [],
  },
}

const includesKeyword = (brand, keyword) => {
  if (!keyword) return true
  const text = `${brand.name} ${brand.code} ${brand.subtitle}`.toLowerCase()
  return text.includes(keyword.toLowerCase())
}

export const mockBrandList = (params = {}) => {
  const { keyword = '', category = '', profileStatus = '', status = 'active', hasHost = false } = params
  const items = brands.filter(
    (brand) =>
      (!status || status === 'all' || brand.status === status) &&
      (!category || brand.category === category) &&
      (!profileStatus || brand.profileStatus === profileStatus) &&
      (!hasHost || brand.hostCount > 0) &&
      includesKeyword(brand, keyword),
  )
  return { items, total: items.length, page: 1, pageSize: 20 }
}

export const mockBrandDetail = (brandId) => {
  const detail = details[String(brandId)] || details[1]
  return JSON.parse(JSON.stringify(detail))
}

export const mockAwemeOptions = () => ({
  awemes: [
    {
      awemeId: 'demo_aweme_009',
      nickname: '示例未绑定抖音号',
      avatarUrl: null,
      qianchuanAccounts: [
        {
          advertiserId: 'demo_advertiser_009',
          name: '示例千川待授权户',
          authStatus: 'pending',
        },
      ],
      boundBrandId: null,
      boundBrandName: '',
    },
    {
      awemeId: 'demo_aweme_010',
      nickname: '示例已绑定抖音号',
      avatarUrl: null,
      qianchuanAccounts: [
        {
          advertiserId: 'demo_advertiser_010',
          name: '示例千川三户',
          authStatus: 'authorized',
        },
      ],
      boundBrandId: 1,
      boundBrandName: 'KEIGAN 开间',
    },
  ],
})

export const mockSyncResult = () => ({
  created: 1,
  updated: 2,
  skipped: 0,
  total: 3,
  message: '已识别并同步 3 个抖音号（示例数据）',
})

export const mockLiveHosts = () => ({
  items: [
    { hostId: 'demo_host_01', name: '示例主播 A', aliases: ['A姐', '小A'], enabled: true },
    { hostId: 'demo_host_02', name: '示例主播 B', aliases: [], enabled: true },
    { hostId: 'demo_host_03', name: '示例主播 C', aliases: ['C'], enabled: true },
    { hostId: 'demo_host_04', name: '示例主播 D', aliases: ['D'], enabled: true },
  ],
})
