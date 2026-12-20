// 主播信息库「界面预览」示例数据（仅在 URL 带 ?mock=1 时启用）。
// 全部为示例占位内容，不代表真实主播。

export const mockHostList = () => ({
  items: [
    {
      hostId: 'host_demo_01',
      name: '示例主播 A',
      aliases: ['A姐', '小A', 'A1', 'A2'],
      advertiserIds: ['demo_advertiser_001'],
      avatarUrl: null,
      bio: '示例简介：女装主力主播，可串场多个直播间。',
      tags: ['主力', '女装'],
      status: 'active',
      enabled: true,
      note: '示例备注',
      updatedAt: '2026-12-20T10:00:00',
    },
    {
      hostId: 'host_demo_02',
      name: '示例主播 B',
      aliases: [],
      advertiserIds: ['demo_advertiser_001', 'demo_advertiser_002'],
      avatarUrl: null,
      bio: '',
      tags: ['代播'],
      status: 'disabled',
      enabled: false,
      note: '示例：已停用',
      updatedAt: '2026-12-18T09:00:00',
    },
    {
      hostId: 'host_demo_03',
      name: '示例主播 C',
      aliases: ['C'],
      advertiserIds: [],
      avatarUrl: null,
      bio: '',
      tags: [],
      status: 'active',
      enabled: true,
      note: '',
      updatedAt: null,
    },
  ],
})
