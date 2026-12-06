import type { Intake, IntakeSummaryView } from '../types/recipes.ts'
import { sumKnownDecimals } from '../../../shared/nutrition/nutrition.ts'

// Local aggregation for the development preview only; production totals come
// from GET /intakes/summary so records outside the loaded pages still count.
export function intakeSummary(
  intakes: Intake[],
  range: { start: string; end: string },
): IntakeSummaryView {
  const items = intakes.filter((item) => item.date >= range.start && item.date <= range.end)
  return {
    count: items.length,
    energy: sumKnownDecimals(items.map((item) => item.nutrition.energy)),
    protein: sumKnownDecimals(items.map((item) => item.nutrition.protein)),
    fat: sumKnownDecimals(items.map((item) => item.nutrition.fat)),
    carbs: sumKnownDecimals(items.map((item) => item.nutrition.carbs)),
    missingEnergy: items.filter((item) => item.nutrition.energy === null).length,
  }
}
