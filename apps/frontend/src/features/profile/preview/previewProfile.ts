import type { HealthView } from '../types/health.ts'

export function makePreviewProfile(scenario: 'default' | 'personalized'): HealthView {
  if (scenario === 'default')
    return {
      mode: 'default',
      version: null,
      targets: [
        { label: '每日能量参考', value: null, unit: 'kcal', note: '参考目标待设定，未个性化' },
        { label: '每日蛋白质参考', value: null, unit: 'g', note: '参考目标待设定，未个性化' },
      ],
      needs: [
        {
          title: '能量与主要营养',
          description: '关注能量、蛋白质、脂肪与碳水的日常记录；参考与实际摄入分别展示。',
          source: '界面默认分类演示，无个体数值',
          state: 'reference',
        },
        {
          title: '维生素与其他营养',
          description: '保留有来源的目标和摄入资料；未知项目标为待补充。',
          source: '界面默认分类演示，无个体数值',
          state: 'reference',
        },
        {
          title: '饮食限制与偏好',
          description: '尚无已确认的个性化资料，可在冰箱助手中讨论后审阅保存。',
          source: '默认，未个性化',
          state: 'reference',
        },
      ],
      explicit: ['尚未设置明确偏好'],
      restrictions: ['尚未获取已确认的饮食限制'],
      inferred: [],
      sources: ['开发演示参考；不是实际家庭画像，也不提供统一适用的营养数值'],
    }
  return {
    mode: 'personalized',
    version: 3,
    targets: [
      {
        label: '每日能量目标 · 演示',
        value: '2000',
        unit: 'kcal',
        note: '虚构已确认目标，不是个体建议',
      },
      {
        label: '每日蛋白质目标 · 演示',
        value: '80',
        unit: 'g',
        note: '虚构已确认目标，不是个体建议',
      },
    ],
    needs: [
      {
        title: '倾向清淡的家常菜',
        description: '可能偏好清淡烹饪，仍需你确认；不自动修改明确设置。',
        source: '虚构对话：“最近想吃得清淡些。”',
        state: 'pending',
      },
      {
        title: '希望准备省时的一餐',
        description: '可能更关注工作日晚餐的制作时间，暂作为讨论线索。',
        source: '虚构对话：“下班后想快一点做好饭。”',
        state: 'pending',
      },
      {
        title: '营养资料仍有缺口',
        description: '维生素和冰箱外饮食记录尚不完整，无法表示全天完整摄入。',
        source: '开发演示覆盖说明',
        state: 'reference',
      },
    ],
    explicit: ['偏好家常菜（虚构已确认设置）'],
    restrictions: ['未提供明确限制（演示，不代表无过敏）'],
    inferred: ['可能偏好清淡口味', '可能偏好省时的晚餐'],
    sources: ['虚构对话与画像，仅供前端交互审查', '目标、偏好、来源均未读取真实健康数据'],
  }
}
