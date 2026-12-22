export const MONTHS_NOMINATIVE = [
  'Январь',
  'Февраль',
  'Март',
  'Апрель',
  'Май',
  'Июнь',
  'Июль',
  'Август',
  'Сентябрь',
  'Октябрь',
  'Ноябрь',
  'Декабрь',
]

export const MONTHS_GENITIVE = [
  'января',
  'февраля',
  'марта',
  'апреля',
  'мая',
  'июня',
  'июля',
  'августа',
  'сентября',
  'октября',
  'ноября',
  'декабря',
]

export const WEEKDAYS_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
export const WEEKDAYS_FULL = [
  'Понедельник',
  'Вторник',
  'Среда',
  'Четверг',
  'Пятница',
  'Суббота',
  'Воскресенье',
]

export function pad2(value: number): string {
  return value < 10 ? `0${value}` : String(value)
}

export function isoFromParts(year: number, month0: number, day: number): string {
  return `${year}-${pad2(month0 + 1)}-${pad2(day)}`
}

export function isoToDate(iso: string): Date {
  return new Date(`${iso}T00:00:00Z`)
}

export function dateToIso(value: Date): string {
  return `${value.getUTCFullYear()}-${pad2(value.getUTCMonth() + 1)}-${pad2(value.getUTCDate())}`
}

export function addDaysIso(iso: string, days: number): string {
  const d = isoToDate(iso)
  d.setUTCDate(d.getUTCDate() + days)
  return dateToIso(d)
}

/** 0 = понедельник ... 6 = воскресенье */
export function weekdayIndex(iso: string): number {
  return (isoToDate(iso).getUTCDay() + 6) % 7
}

export function weekdayLabel(iso: string): string {
  return WEEKDAYS_FULL[weekdayIndex(iso)]
}

export function weekdayShort(iso: string): string {
  return WEEKDAYS_SHORT[weekdayIndex(iso)]
}

export function daysInMonth(year: number, month0: number): number {
  return new Date(Date.UTC(year, month0 + 1, 0)).getUTCDate()
}

/** Первый день месяца, 0 = понедельник. */
export function firstWeekdayOffset(year: number, month0: number): number {
  return (new Date(Date.UTC(year, month0, 1)).getUTCDay() + 6) % 7
}

export function monthStartIso(year: number, month0: number): string {
  return isoFromParts(year, month0, 1)
}

export function monthEndIso(year: number, month0: number): string {
  return isoFromParts(year, month0, daysInMonth(year, month0))
}

export function dayMonthFromIso(iso: string): string {
  const d = isoToDate(iso)
  return `${d.getUTCDate()} ${MONTHS_GENITIVE[d.getUTCMonth()]}`
}

export function fullDateFromIso(iso: string): string {
  const d = isoToDate(iso)
  return `${d.getUTCDate()} ${MONTHS_GENITIVE[d.getUTCMonth()]} ${d.getUTCFullYear()}`
}

export function monthTitle(year: number, month0: number): string {
  return `${MONTHS_NOMINATIVE[month0]} ${year}`
}

export function parseIso(iso: string): { year: number; month: number; day: number } {
  const [y, m, d] = iso.split('-').map(Number)
  return { year: y, month: m - 1, day: d }
}

export function pluralRu(n: number, one: string, few: string, many: string): string {
  const mod100 = Math.abs(n) % 100
  if (mod100 >= 11 && mod100 <= 19) return many
  const mod10 = mod100 % 10
  if (mod10 === 1) return one
  if (mod10 >= 2 && mod10 <= 4) return few
  return many
}
