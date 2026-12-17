# 数据合同

## 标准逐字稿 JSON

```json
{
  "source_file": "直播录屏.mp4",
  "segments": [
    {"start": 12.4, "end": 16.8, "text": "原话", "speaker": "主播"}
  ]
}
```

`start`、`end` 单位为秒，必须满足 `0 <= start < end`，并按开始时间升序排列。无法确认的说话人填空字符串，不猜姓名。

## 候选片段 JSON

```json
{
  "schema_version": "1.0",
  "source_video": "/绝对路径/直播录屏.mp4",
  "session_id": "2026-08-16-晚场",
  "sku": "真实 SKU 或待确认",
  "target_platform": "抖音",
  "clips": [
    {
      "id": "clip-001",
      "title": "候选标题",
      "mode": "套切",
      "segments": [{"start": 120.2, "end": 151.7}],
      "original_quote": "逐字稿原话",
      "content_tags": ["卖点", "证据"],
      "fabe": {
        "feature": "资料事实或原直播表达",
        "advantage": "原直播未提供",
        "benefit": "用户原话",
        "evidence": "资料事实或待补证据"
      },
      "selection_reason": "为什么值得剪",
      "risk_flags": ["价格待核实"],
      "approval_status": "pending"
    }
  ]
}
```

规则：

- `mode` 只能是 `套切` 或 `组合切`。
- 套切只能有一个连续片段；组合切至少两个片段，并保持数组顺序渲染。
- `approval_status` 只能是 `pending`、`approved` 或 `rejected`。
- `source_video` 使用绝对路径，渲染前必须与命令行视频解析到同一文件。
- 所有 clip ID 唯一，只用字母、数字、下划线和连字符。
- 计划文件不能保存 Token、Cookie、账号密码或支付信息。

## 素材资产台账 CSV

表头固定为：

```csv
clip_id,session_id,sku,source_video,start_end,mode,quote,fabe_tags,approval_by,final_file,sha256,platform,material_id,published_at,spend,clicks,orders,revenue,manual_edit_minutes,retry_count,failure_reason,result_status,notes
```

没有真实回流的数据保持空白。`result_status` 可用 `待发布`、`已发布待回流`、`已回流`、`淘汰`。

