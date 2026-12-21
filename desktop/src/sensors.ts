export interface SensorInfo { type: number; name: string; maximum_range: number }

const names: Record<number, string> = {
  1: '加速度计', 2: '磁场', 3: '方向', 4: '陀螺仪', 5: '光线', 6: '气压', 8: '接近距离',
  9: '重力', 10: '线性加速度', 11: '旋转向量', 12: '相对湿度', 13: '环境温度',
  14: '磁场（未校准）', 15: '游戏旋转向量', 16: '陀螺仪（未校准）',
  19: '计步器', 20: '地磁旋转向量', 36: '铰链角度'
}
const units: Record<number, string> = {
  1: 'm/s²', 2: 'μT', 3: '°', 4: 'rad/s', 5: 'lx', 6: 'hPa', 8: 'cm', 9: 'm/s²',
  10: 'm/s²', 12: '%', 13: '°C', 14: 'μT', 16: 'rad/s', 19: '步', 36: '°'
}

export function sensorName(sensor: SensorInfo) {
  return (names[sensor.type] || sensor.name) + (units[sensor.type] ? ' · ' + units[sensor.type] : '')
}

export function sensorFields(type: number) {
  if (!names[type]) return []
  if ([5, 6, 8, 12, 13, 19, 36].includes(type)) return ['数值']
  if (type === 3) return ['方位', '俯仰', '横滚']
  if (type === 14 || type === 16) return ['X', 'Y', 'Z', 'X 偏差', 'Y 偏差', 'Z 偏差']
  return ['X', 'Y', 'Z']
}

export function sensorError(sensor: SensorInfo, values: (number | string)[]) {
  const { type, maximum_range: max } = sensor
  const count = sensorFields(type).length
  if (!count) return '仅支持读取此传感器'
  if (values.length !== count || !values.every(Number.isFinite)) return '请填入每一项数值'
  const v = values as number[]
  if (v.some(x => Math.abs(x) > max)) return '超出量程，最大绝对值为 ' + max
  if ([5, 6, 8, 12, 19, 36].includes(type) && v[0] < 0) return '数值不能为负'
  if (type === 19 && !Number.isInteger(v[0])) return '步数应为整数'
  if ([11, 15, 20].includes(type) && Math.hypot(...v) > 1.0000004) return '旋转向量的长度不能超过 1'
  return ''
}

export function matchesReading(values: number[], actual: number[]) {
  return values.length > 0 && values.every((x, i) => Number.isFinite(actual[i]) &&
    Math.abs(x - actual[i]) <= Math.max(0.0001, Math.abs(x) * 1e-7))
}
