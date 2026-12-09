const ARABIC_DIGITS = /[٠-٩]/g

/** Normalizes what people type (Arabic digits, thousands separators) and validates it locally. */
export function normalizeTurnover(raw: string): string | null {
  const ascii = raw
    .replace(ARABIC_DIGITS, (d) => String(d.charCodeAt(0) - 0x0660))
    .replace(/٫/g, '.')
    .replace(/[,\s٬'’_]/g, '')
  return /^\d{1,15}(\.\d{1,2})?$/.test(ascii) ? ascii : null
}
