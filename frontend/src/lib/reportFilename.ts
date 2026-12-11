/** File names of downloaded reports (#201). Same rules as the backend's report_filename.py. */
export const DEFAULT_FILENAME_PATTERN = '{incident_ref} - {template_name}.pdf'

export const PLACEHOLDERS: { key: string; label: string; example: string }[] = [
  { key: 'incident_ref', label: 'Incident reference', example: 'INC-2026-0021' },
  { key: 'incident_title', label: 'Incident title, first 50 characters', example: 'Phishing campaign targeting finance' },
  { key: 'template_name', label: 'Template name', example: '' },
  { key: 'severity', label: 'Severity', example: 'high' },
  { key: 'status', label: 'Incident status when the report was generated', example: 'contained' },
  { key: 'date', label: 'Date the report was generated (YYYY-MM-DD)', example: '2026-10-08' },
  { key: 'version', label: 'Report version number', example: '3' },
]

// Control characters too: a name must never break a header or a file system
// eslint-disable-next-line no-control-regex
const ILLEGAL = /["*:<>?/\\|\u0000-\u001f\u007f]/g

export function patternProblem(pattern: string): string | null {
  if (pattern.length > 200) return 'Use at most 200 characters'
  // {{ and }} are literal braces
  const rest = pattern.replace(/\{\{|\}\}/g, '')
  const fields = rest.match(/\{[^{}]*\}/g) ?? []
  if (rest.replace(/\{[^{}]*\}/g, '').match(/[{}]/)) return 'Check the braces: each placeholder looks like {incident_ref}'
  for (const field of fields) {
    const name = field.slice(1, -1)
    if (!PLACEHOLDERS.some((p) => p.key === name)) return `Unknown placeholder ${field}`
  }
  return null
}

export function previewFilename(pattern: string, templateName: string): string {
  const values: Record<string, string> = Object.fromEntries(PLACEHOLDERS.map((p) => [p.key, p.example]))
  values.template_name = templateName || 'Incident Report'
  const source = pattern.trim() && !patternProblem(pattern.trim()) ? pattern.trim() : DEFAULT_FILENAME_PATTERN
  let name = source
    .replace(/\{(\w+)\}/g, (_, key: string) => values[key] ?? '')
    .replace(/\{\{/g, '{')
    .replace(/\}\}/g, '}')
    .replace(ILLEGAL, '-')
    .replace(/\s+/g, ' ')
    .replace(/^[ .]+|[ .]+$/g, '')
  if (name.toLowerCase().endsWith('.pdf')) name = name.slice(0, -4).replace(/[ .]+$/, '')
  return `${name.slice(0, 200) || values.incident_ref}.pdf`
}
