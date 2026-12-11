export function businessDate(value: Date | string = new Date()): string {
  const date = typeof value === 'string' ? new Date(value) : value
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date)
  return ['year', 'month', 'day']
    .map((key) => parts.find((part) => part.type === key)?.value)
    .join('-')
}

export function displayTime(value: string | null): string {
  if (!value || !Number.isFinite(Date.parse(value))) return '待补充'
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value.replaceAll('-', '/')
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(value))
}

export function dateRange(days: 1 | 7 | 30 | 90, now = new Date()) {
  const end = businessDate(now)
  const start = businessDate(new Date(now.getTime() - (days - 1) * 86_400_000))
  return { start, end }
}
