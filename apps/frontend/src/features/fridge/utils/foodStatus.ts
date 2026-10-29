import type { Food, InventoryPage } from '../types/fridge.ts'

export function foodStatus(food: Pick<Food, 'expiresAt' | 'longStored' | 'riskState'>, now = Date.now()) {
  if (food.riskState === 'expired')
    return { kind: 'expired', label: '已过期', danger: true } as const
  if (food.riskState === 'expiring')
    return { kind: 'soon', label: '一天内到期', danger: true } as const
  if (food.riskState && food.riskState !== 'unknown')
    return { kind: 'risk', label: '保存风险待核对', danger: true } as const
  const expiry = food.expiresAt === null ? NaN : Date.parse(food.expiresAt)
  if (Number.isFinite(expiry)) {
    const remaining = expiry - now
    if (remaining <= 0) return { kind: 'expired', label: '已过期', danger: true } as const
    if (remaining <= 86_400_000) return { kind: 'soon', label: '一天内到期', danger: true } as const
  }
  if (food.longStored) return { kind: 'long', label: '存放较久', danger: false } as const
  if (!Number.isFinite(expiry))
    return { kind: 'unknown', label: '保存信息待补充', danger: false } as const
  return { kind: 'dated', label: '已记录保存时间', danger: false } as const
}

export function mergeInventoryPages(pages: InventoryPage[]) {
  const version = pages[0]?.version
  const consistent = pages.every((page) => page.version === version)
  return {
    consistent,
    items: consistent
      ? [...new Map(pages.flatMap((page) => page.items).map((item) => [item.id, item])).values()]
      : [],
  }
}
