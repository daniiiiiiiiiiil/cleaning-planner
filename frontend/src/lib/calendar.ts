import type { DayColor } from './types'

export interface DayPresentation {
  label: string
  hint: string
  dot: string
  legend: string
}

// Цвета статусов уже используются системой (DayColor): новых не вводим.
export const DAY_PRESENTATION: Record<DayColor, DayPresentation> = {
  blue: {
    label: 'Запланирована',
    hint: 'есть незавершённая уборка',
    dot: 'bg-sky-500',
    legend: 'bg-sky-500',
  },
  green: {
    label: 'Завершена',
    hint: 'все пункты выполнены',
    dot: 'bg-emerald-500',
    legend: 'bg-emerald-500',
  },
  yellow: {
    label: 'Завершена с пропусками',
    hint: 'есть пропущенные пункты',
    dot: 'bg-amber-400',
    legend: 'bg-amber-400',
  },
  red: {
    label: 'Не проведена',
    hint: 'есть непроведённая уборка',
    dot: 'bg-rose-500',
    legend: 'bg-rose-500',
  },
  grey: {
    label: 'Отменена',
    hint: 'все уборки отменены',
    dot: 'bg-slate-400',
    legend: 'bg-slate-400',
  },
}

export const DAY_COLOR_ORDER: DayColor[] = ['blue', 'green', 'yellow', 'red', 'grey']

export function dayPresentation(color: DayColor | undefined): DayPresentation {
  return DAY_PRESENTATION[color ?? 'blue'] ?? DAY_PRESENTATION.blue
}
