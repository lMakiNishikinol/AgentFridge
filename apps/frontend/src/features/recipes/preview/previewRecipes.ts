import { ApiResponseError } from '../../../shared/api/apiResponse.ts'
import {
  recipeWorkspaceSchema,
  type Recipe,
  type RecipeFilters,
  type RecipeWorkspace,
  type RecipesGateway,
} from '../types/recipes.ts'
import { businessDate } from '../../../shared/utils/businessTime.ts'
import { createPreviewRepository } from '../../../shared/utils/createPreviewRepository.ts'
import { intakeSummary } from '../utils/intakeSummary.ts'

/** Preview has no server; it applies the same q/status semantics in memory. */
function matchesFilters(recipe: Recipe, filters: RecipeFilters): boolean {
  const q = filters.q.trim().toLowerCase()
  return (
    (filters.status === 'all' || recipe.status === filters.status) &&
    (!q || recipe.name.toLowerCase().includes(q))
  )
}

const repository = createPreviewRepository(
  'agentfridge.preview.recipes.v1',
  recipeWorkspaceSchema,
  () => {
    const now = Date.now()
    const at = (hours: number) =>
      new Date(now + hours * 3_600_000).toISOString()
    const riceNutrition = {
      energy: '420',
      protein: '24',
      fat: '12',
      carbs: '54',
      sodium: '620',
      basis: '每份（虚构样例）',
      source: '开发演示配餐数据，非真实计算',
    }
    const tomatoNutrition = {
      energy: '286',
      protein: '16.5',
      fat: '18',
      carbs: '15',
      sodium: null,
      basis: '每份（虚构样例）',
      source: '开发演示配餐数据，非真实计算',
    }
    return {
      recipes: [
        {
          id: 'demo-rice-recipe',
          name: '香菇鸡肉饭',
          createdAt: at(-1),
          status: 'eaten',
          mode: '日常新做',
          duration: '25 分钟',
          photo: '/static/images/fridge/demo-rice.svg',
          description: '一份简单的家常饭，把已有食材组合在一起。',
          ingredients: [
            '鸡肉 100g（示例批次）',
            '香菇 50g（示例批次）',
            '米饭 150g',
          ],
          steps: [
            '核对食材、份量及保存信息。',
            '将鸡肉、香菇分别处理并烹熟。',
            '搭配米饭装盘，核对实际食用份量。',
          ],
          nutrition: riceNutrition,
          sources: [
            '虚构菜谱，仅供前端排版与流程演示',
            '未经过真实工具计算或 AgentArts 复核',
          ],
        },
        {
          id: 'demo-tomato-recipe',
          name: '番茄炒蛋',
          createdAt: at(-2),
          status: 'accepted',
          mode: '优先使用临期食材',
          duration: '15 分钟',
          photo: '/static/images/fridge/demo-tomato.svg',
          description: '记录一份已经接受、尚未确认食用的菜谱。',
          ingredients: ['番茄 200g（示例）', '鸡蛋 2 枚（示例）'],
          steps: [
            '先核对食材保存情况。',
            '番茄切块，鸡蛋打散，分别烹制。',
            '合炒装盘；接受菜谱不会自动新增摄入。',
          ],
          nutrition: tomatoNutrition,
          sources: ['虚构菜谱与营养示例，非食用建议'],
        },
        {
          id: 'demo-remake-recipe',
          name: '蔬菜米饭饼',
          createdAt: at(-26),
          status: 'prepared',
          mode: '剩饭改造',
          duration: '20 分钟',
          photo: '/static/images/fridge/demo-rice.svg',
          description: '将已核对保存条件的剩饭与新鲜食材搭配。',
          ingredients: ['剩米饭 100g（示例）', '蔬菜 80g（示例）', '鸡蛋 1 枚'],
          steps: [
            '先确认剩饭制作时间与保存条件；资料不足时停止。',
            '混合已核对的食材，分成小份。',
            '充分烹制后记录本次实际食用量。',
          ],
          nutrition: null,
          sources: ['虚构改造模板，营养资料不足'],
        },
        {
          id: 'demo-greens-recipe',
          name: '清炒时蔬',
          createdAt: at(-50),
          status: 'eaten',
          mode: '日常新做',
          duration: '10 分钟',
          photo: '/static/images/fridge/demo-greens.svg',
          description: '保留历史制作与食用状态，便于审查记录。',
          ingredients: ['青菜 200g（历史示例）'],
          steps: ['核对食材。', '清洗处理并烹熟。'],
          nutrition: null,
          sources: ['虚构历史记录，未提供营养值'],
        },
      ],
      intakes: [
        {
          id: 'demo-intake-rice',
          recipeId: 'demo-rice-recipe',
          name: '香菇鸡肉饭',
          date: businessDate(),
          portion: '1 份（示例）',
          origin: 'recipe',
          nutrition: { ...riceNutrition, basis: '本次记录总量' },
        },
        {
          id: 'demo-intake-snack',
          recipeId: null,
          name: '燕麦饼干',
          date: businessDate(),
          portion: '40g（示例）',
          origin: 'outside',
          nutrition: {
            energy: '186',
            protein: '3.2',
            fat: '7',
            carbs: '27',
            sodium: '120',
            basis: '本次记录总量',
            source: '虚构标签示例',
          },
        },
        {
          id: 'demo-intake-greens',
          recipeId: 'demo-greens-recipe',
          name: '清炒时蔬',
          date: businessDate(at(-50)),
          portion: '1 份（示例）',
          origin: 'recipe',
          nutrition: {
            energy: null,
            protein: null,
            fat: null,
            carbs: null,
            sodium: null,
            basis: '份量未核对',
            source: '营养资料不足',
          },
        },
      ],
    } satisfies RecipeWorkspace
  },
)

export const previewRecipesGateway: RecipesGateway = {
  exportRecords: async () => repository.read(),
  getRecipe: async (id) => {
    const recipe = repository.read().recipes.find((item) => item.id === id)
    if (!recipe) throw new ApiResponseError('NOT_FOUND', '')
    return recipe
  },
  list: async (filters) =>
    repository.read().recipes.filter((recipe) => matchesFilters(recipe, filters)),
  changeRecipe: async ({ recipe, deleting, name, description, status }) => {
    const state = repository.read()
    const row = state.recipes.find((item) => item.id === recipe.id)
    if (!row) return
    if (deleting)
      state.recipes = state.recipes.filter((item) => item.id !== recipe.id)
    else {
      row.name = name ?? row.name
      row.description = description ?? row.description
      if (status) row.status = status
      row.version = (row.version ?? 0) + 1
    }
    repository.write(state)
  },
  changeIntake: async ({ intake, deleting, input }) => {
    const state = repository.read()
    const row = state.intakes.find((item) => item.id === intake.id)
    if (!row) return
    if (deleting)
      state.intakes = state.intakes.filter((item) => item.id !== intake.id)
    else if (input) {
      row.name = input.name
      row.date = input.date
      row.portion = input.portion
      row.nutrition = {
        ...row.nutrition,
        energy: input.energy || null,
        protein: input.protein || null,
        fat: input.fat || null,
        carbs: input.carbs || null,
        sodium: input.sodium || null,
      }
      row.version = (row.version ?? 0) + 1
    }
    repository.write(state)
  },
  read: async () => repository.read(),
  summary: async (range) => intakeSummary(repository.read().intakes, range),
  recordIntake: async (input) => {
    const workspace = repository.read()
    const intake = {
      id: crypto.randomUUID(),
      recipeId: input.recipeId,
      name: input.name.trim(),
      date: input.date,
      portion: input.portion.trim(),
      origin: input.recipeId ? ('recipe' as const) : ('outside' as const),
      nutrition: {
        energy: input.energy || null,
        protein: input.protein || null,
        fat: input.fat || null,
        carbs: input.carbs || null,
        sodium: input.sodium || null,
        basis: '本次记录总量',
        source: '用户手动演示输入，未核对',
      },
    }
    workspace.intakes.unshift(intake)
    repository.write(workspace)
    return intake
  },
}
