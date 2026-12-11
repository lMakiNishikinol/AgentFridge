import { z } from 'zod'
import { foodSchema, type Food, type FridgeGateway } from '../types/fridge.ts'
import { createPreviewRepository } from '../../../shared/utils/createPreviewRepository.ts'
import { businessDate } from '../../../shared/utils/businessTime.ts'

const repository = createPreviewRepository(
  'agentfridge.preview.fridge.v1',
  z.array(foodSchema),
  () => {
    const now = Date.now()
    const at = (hours: number) =>
      new Date(now + hours * 3_600_000).toISOString()
    const base = {
      quantity: '1',
      unit: '份',
      storedAt: at(-24),
      cookedAt: null,
      openedAt: null,
      expiresAt: at(72),
      longStored: false,
      photo: null,
      illustration: true,
      nutrition: null,
      gaps: [],
      version: 1,
      purchasedAt: null,
      note: '',
    }
    return [
      {
        ...base,
        id: 'demo-tomato',
        name: '番茄',
        category: 'fresh',
        quantity: '450',
        unit: 'g',
        photo: '/static/images/fridge/demo-tomato.svg',
        expiresAt: at(20),
        nutrition: {
          energy: '20',
          protein: '0.9',
          fat: '0.2',
          carbs: '3.5',
          sodium: null,
          basis: '每 100g',
          source: '开发演示样例，非实测营养数据',
        },
      },
      {
        ...base,
        id: 'demo-rice',
        name: '香菇鸡肉饭',
        category: 'leftover',
        cookedAt: at(-28),
        expiresAt: at(12),
        photo: '/static/images/fridge/demo-rice.svg',
        nutrition: {
          energy: '420',
          protein: '24',
          fat: '12',
          carbs: '54',
          sodium: '620',
          basis: '每份（示例）',
          source: '开发演示配餐样例',
        },
      },
      {
        ...base,
        id: 'demo-greens',
        name: '青菜',
        category: 'fresh',
        quantity: '200',
        unit: 'g',
        storedAt: at(-120),
        expiresAt: at(-2),
        longStored: true,
        photo: '/static/images/fridge/demo-greens.svg',
      },
      {
        ...base,
        id: 'demo-eggs',
        name: '鸡蛋',
        category: 'fresh',
        quantity: '6',
        unit: '枚',
        storedAt: at(-168),
        expiresAt: at(120),
        longStored: true,
        photo: '/static/images/fridge/demo-eggs.svg',
        nutrition: {
          energy: '72',
          protein: '6.3',
          fat: '4.8',
          carbs: '0.4',
          sodium: null,
          basis: '每枚（示例）',
          source: '开发演示参考，未核对规格',
        },
      },
      {
        ...base,
        id: 'demo-snack',
        name: '燕麦饼干',
        category: 'snack',
        quantity: '1',
        unit: '袋',
        storedAt: at(-72),
        expiresAt: null,
        photo: '/static/images/fridge/demo-snack.svg',
        nutrition: {
          energy: '186',
          protein: '3.2',
          fat: '7',
          carbs: '27',
          sodium: '120',
          basis: '每份 40g（示例）',
          source: '虚构包装标签，仅供界面演示',
        },
      },
      {
        ...base,
        id: 'demo-unknown',
        name: '待识别的袋装食物',
        category: 'unknown',
        quantity: null,
        unit: null,
        expiresAt: null,
        photo: '/static/images/fridge/demo-bag.svg',
        gaps: ['食品名称', '份量', '保存信息'],
      },
    ] satisfies Food[]
  },
)

export const previewFridgeGateway: FridgeGateway = {
  remove: async (input) => {
    repository.write(repository.read().filter((item) => item.id !== input.id))
  },
  list: async (_cursor, _signal, filters) => {
    // Mirror the server filter semantics so the preview shows the same results.
    const query = filters?.q?.trim().toLocaleLowerCase()
    const items = repository
      .read()
      .filter(
        (item) =>
          (!filters?.category || item.category === filters.category) &&
          (!query || item.name.toLocaleLowerCase().includes(query)),
      )
    return { version: 1, items, nextCursor: null }
  },
  update: async (input) => {
    const items = repository.read()
    const food = items.find((item) => item.id === input.id)
    if (!food || food.version !== input.expectedVersion)
      throw new Error('PREVIEW_VERSION_CONFLICT')
    if (input.name.trim()) food.name = input.name.trim()
    food.category = input.category
    food.quantity = input.quantity || null
    food.unit = input.unit.trim() || null
    food.purchasedAt = input.purchasedAt || null
    food.note = input.note.trim()
    if (input.cookedAt !== (food.cookedAt ? businessDate(food.cookedAt) : ''))
      food.cookedAt = input.cookedAt || null
    if (input.openedAt !== (food.openedAt ? businessDate(food.openedAt) : ''))
      food.openedAt = input.openedAt || null
    if (input.energy)
      food.nutrition = {
        energy: input.energy,
        protein: null,
        fat: null,
        carbs: null,
        sodium: null,
        basis: input.basis,
        source: '本次手动演示输入，尚未上传或核对',
      }
    food.version += 1
    food.gaps =
      food.category === 'unknown' ? ['仍需核实食品内容和保存信息'] : []
    repository.write(items)
    return food
  },
}
