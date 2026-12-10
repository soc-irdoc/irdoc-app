export const ROLE_OPTIONS = ['viewer', 'analyst', 'senior_analyst', 'admin']

export interface RoleMapping { group: string; role: string }

export function mappingsToObject(rows: RoleMapping[]): Record<string, string> {
  const obj: Record<string, string> = {}
  rows.forEach(({ group, role }) => { if (group.trim()) obj[group.trim()] = role })
  return obj
}

export function mappingsToRows(mappings: Record<string, string> | null | undefined): RoleMapping[] {
  return Object.entries(mappings ?? {}).map(([group, role]) => ({ group, role }))
}

export function sameMappings(a: Record<string, string>, b: Record<string, string>): boolean {
  const ka = Object.keys(a)
  return ka.length === Object.keys(b).length && ka.every((k) => b[k] === a[k])
}
