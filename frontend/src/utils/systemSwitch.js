/**
 * 顶栏运行开关四态：只做展示，不推断。
 * 后端字段缺失（undefined / null / 非布尔）时必须是「未知」，不能回落成 false 显示「关闭」。
 */

export const readSourceState = (value) => {
  const text = String(value ?? '').toLowerCase()
  if (!text) return { value: '未知', tone: 'unknown', raw: '未下发', state: 'unknown' }
  if (text === 'mock') return { value: '模拟', tone: 'safe', raw: value, state: 'mock' }
  if (text === 'qianchuan' || text === 'real') {
    return { value: '真实', tone: 'real', raw: value, state: 'real' }
  }
  return { value: String(value), tone: 'unknown', raw: value, state: 'unknown' }
}

export const readFlagState = (value, name) => {
  if (value === true) return { value: '开启', tone: 'real', raw: `${name}=true`, state: 'enabled' }
  if (value === false) return { value: '关闭', tone: 'off', raw: `${name}=false`, state: 'disabled' }
  return { value: '未知', tone: 'unknown', raw: `${name}=未下发`, state: 'unknown' }
}

/** 与运维发布检查单字段同名同义：DATA_SOURCE / EXECUTOR / BOOST_REAL_EXECUTE / AUTO_BOOST_REAL_EXECUTE */
export const buildSwitchStates = (meta = {}) => {
  const source = readSourceState(meta.dataSource)
  const executor = readSourceState(meta.executor)
  const boost = readFlagState(meta.boostRealExecute, 'BOOST_REAL_EXECUTE')
  const autoBoost = readFlagState(meta.autoBoostRealExecute, 'AUTO_BOOST_REAL_EXECUTE')
  return [
    {
      key: 'dataSource',
      testId: 'qc-state-data-source',
      field: 'DATA_SOURCE',
      label: '数据源',
      value: source.value,
      state: source.state,
      tone: source.tone,
      tip: `DATA_SOURCE=${source.raw}：mock=模拟数据源，qianchuan=真实千川数据源`,
    },
    {
      key: 'executor',
      testId: 'qc-state-executor',
      field: 'EXECUTOR',
      label: '批量执行器',
      value: executor.value,
      state: executor.state,
      tone: executor.tone,
      tip: `EXECUTOR=${executor.raw}：mock=只改本地库，qianchuan=调用真实执行接口`,
    },
    {
      key: 'boostRealExecute',
      testId: 'qc-state-boost-real-execute',
      field: 'BOOST_REAL_EXECUTE',
      label: '调控真实执行',
      value: boost.value,
      state: boost.state,
      tone: boost.tone,
      tip: `${boost.raw}：调控任务是否调用千川真实下单`,
    },
    {
      key: 'autoBoostRealExecute',
      testId: 'qc-state-auto-boost-real-execute',
      field: 'AUTO_BOOST_REAL_EXECUTE',
      label: '自动追投真实执行',
      value: autoBoost.value,
      state: autoBoost.state,
      tone: autoBoost.tone,
      tip:
        autoBoost.state === 'unknown'
          ? 'AUTO_BOOST_REAL_EXECUTE 未下发：按「未知」展示，不推断为关闭'
          : `${autoBoost.raw}：自动追投是否真实建任务（还需调控真实执行同时开启）`,
    },
  ]
}
