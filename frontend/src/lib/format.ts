/** Formatowanie liczb, jednostek i dat w konwencji polskiej. */

const currency = new Intl.NumberFormat('pl-PL', {
  style: 'currency',
  currency: 'PLN',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const decimal = (digits: number) =>
  new Intl.NumberFormat('pl-PL', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });

const dateTime = new Intl.DateTimeFormat('pl-PL', {
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
});

const dayMonth = new Intl.DateTimeFormat('pl-PL', {
  day: '2-digit',
  month: '2-digit',
});

const clock = new Intl.DateTimeFormat('pl-PL', {
  hour: '2-digit',
  minute: '2-digit',
});

export const formatPln = (value: number): string => currency.format(value);

export const formatNumber = (value: number, digits = 2): string =>
  decimal(digits).format(value);

export const formatKw = (value: number, digits = 2): string =>
  `${decimal(digits).format(value)} kW`;

export const formatKwh = (value: number, digits = 1): string =>
  `${decimal(digits).format(value)} kWh`;

export const formatTemp = (value: number, digits = 1): string =>
  `${decimal(digits).format(value)} \u00b0C`;

/** Cena w PLN/kWh - cztery miejsca po przecinku, jak w cenniku sprzedawcy. */
export const formatPrice = (value: number): string =>
  `${decimal(4).format(value)} zl/kWh`;

export const formatPercent = (value: number, digits = 1): string =>
  `${decimal(digits).format(value)}%`;

/** Udzial podany jako ulamek 0-1 zamieniany na procenty. */
export const formatShare = (value: number, digits = 1): string =>
  formatPercent(value * 100, digits);

export const formatDateTime = (value: string | Date): string =>
  dateTime.format(typeof value === 'string' ? new Date(value) : value);

export const formatClock = (value: string | Date): string =>
  clock.format(typeof value === 'string' ? new Date(value) : value);

export const formatDay = (value: string | Date): string =>
  dayMonth.format(typeof value === 'string' ? new Date(value) : value);

export function formatDuration(minutes: number): string {
  if (minutes < 60) {
    return `${Math.round(minutes)} min`;
  }
  const hours = Math.floor(minutes / 60);
  const rest = Math.round(minutes % 60);
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/** Data w formacie wymaganym przez pole ``<input type="date">``. */
export function toDateInput(value: Date): string {
  const offset = value.getTimezoneOffset() * 60_000;
  return new Date(value.getTime() - offset).toISOString().slice(0, 10);
}

/** Znak roznicy uzywany przy prezentacji oszczednosci. */
export const signed = (value: number, digits = 2): string =>
  `${value > 0 ? '+' : ''}${formatNumber(value, digits)}`;
