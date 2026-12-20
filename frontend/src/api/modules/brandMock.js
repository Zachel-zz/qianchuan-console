// 品牌管理「界面预览」示例数据（仅在 URL 带 ?mock=1 时启用）。
// 目的：后端品牌接口未合入前也能验证列表、画像换行、账号卡片与主播去重的渲染。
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
    accountCounts: { doudian: 2, qianchuan: 2, matrix: 1 },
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
    accountCounts: { doudian: 0, qianchuan: 0, matrix: 0 },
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
    accountCounts: { doudian: 1, qianchuan: 0, matrix: 1 },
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
    accountCounts: { doudian: 0, qianchuan: 0, matrix: 0 },
    hostCount: 0,
    profile: null,
  },
]

const keiganMatrices = [
  {
    id: 11,
    accountType: 'matrix',
    displayName: '直播号-1',
    awemeId: 'demo_aweme_001',
    externalId: 'demo_aweme_001',
    status: 'active',
    accounts: [
      {
        id: 101,
        accountType: 'doudian',
        externalId: 'demo_shop_001',
        shopId: 'demo_shop_001',
        displayName: '示例一号店',
        status: 'active',
      },
      {
        id: 102,
        accountType: 'qianchuan',
        externalId: 'demo_advertiser_001',
        advertiserId: 'demo_advertiser_001',
        displayName: '示例千川主户',
        authStatus: 'authorized',
        status: 'active',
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
]

const dushuMatrices = [
  {
    id: 31,
    accountType: 'matrix',
    displayName: '直播号-独束',
    awemeId: '',
    externalId: '',
    status: 'active',
    accounts: [
      {
        id: 301,
        accountType: 'doudian',
        externalId: 'demo_shop_031',
        shopId: 'demo_shop_031',
        displayName: '示例大码店',
        status: 'active',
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

const details = {
  1: {
    brand: brands[0],
    summary: { accountCounts: { doudian: 2, qianchuan: 2, matrix: 1 }, hostCount: 2 },
    matrices: keiganMatrices,
    ungroupedAccounts: [
      {
        id: 103,
        accountType: 'doudian',
        externalId: 'demo_shop_002',
        shopId: 'demo_shop_002',
        displayName: '示例二号店（未归组）',
        status: 'active',
      },
      {
        id: 104,
        accountType: 'qianchuan',
        externalId: 'demo_advertiser_002',
        advertiserId: 'demo_advertiser_002',
        displayName: '示例千川二户',
        authStatus: 'pending',
        visible: false,
        status: 'active',
      },
    ],
  },
  2: {
    brand: brands[1],
    summary: { accountCounts: { doudian: 0, qianchuan: 0, matrix: 0 }, hostCount: 0 },
    matrices: [],
    ungroupedAccounts: [],
  },
  3: {
    brand: brands[2],
    summary: { accountCounts: { doudian: 1, qianchuan: 0, matrix: 1 }, hostCount: 1 },
    matrices: dushuMatrices,
    ungroupedAccounts: [],
  },
  4: {
    brand: brands[3],
    summary: { accountCounts: { doudian: 0, qianchuan: 0, matrix: 0 }, hostCount: 0 },
    matrices: [],
    ungroupedAccounts: [],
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

export const mockBrandOptions = () => ({
  advertisers: [
    {
      id: 'demo_advertiser_001',
      name: '示例千川主户',
      authStatus: 'authorized',
      boundBrandId: 1,
      boundBrandName: 'KEIGAN 开间',
    },
    {
      id: 'demo_advertiser_009',
      name: '示例千川待授权户',
      authStatus: 'pending',
      boundBrandId: null,
      boundBrandName: '',
    },
  ],
  hosts: [
    { hostId: 'demo_host_01', name: '示例主播 A', aliases: ['A姐', '小A'], enabled: true },
    { hostId: 'demo_host_02', name: '示例主播 B', aliases: [], enabled: true },
    { hostId: 'demo_host_03', name: '示例主播 C', aliases: ['C'], enabled: true },
  ],
  doudianShops: [],
})
