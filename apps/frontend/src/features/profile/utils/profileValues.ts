const fieldLabels: Record<string, string> = {
  name: '名称',
  label: '内容',
  value: '数值',
  unit: '单位',
  summary: '摘要',
  calories: '热量',
  sodium: '钠',
  protein: '蛋白质',
  source: '来源',
  source_text: '原始描述',
  excluded_foods: '排除食材',
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '待补充'
  if (typeof value === 'string') return value || '待补充'
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) return value.length ? value.map(formatValue).join('、') : '暂无记录'
  if (typeof value === 'object')
    return Object.entries(value)
      .map(([key, item]) => `${fieldLabels[key] ?? key}：${formatValue(item)}`)
      .join('；')
  return '待补充'
}

export function profileValues(value: unknown): string[] {
  if (value === null || value === undefined) return ['待补充']
  if (Array.isArray(value)) return value.length ? value.map(formatValue) : ['暂无记录']
  if (typeof value === 'object')
    return Object.entries(value).length
      ? Object.entries(value).map(
          ([key, item]) => `${fieldLabels[key] ?? key}：${formatValue(item)}`,
        )
      : ['暂无记录']
  return [formatValue(value)]
}
