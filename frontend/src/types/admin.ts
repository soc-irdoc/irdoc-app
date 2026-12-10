export interface OrgUser {
  id: string
  email: string
  full_name: string
  role: 'admin' | 'senior_analyst' | 'analyst' | 'viewer'
  is_active: boolean
  mfa_enabled: boolean
  auth_provider: 'local' | 'oidc' | 'ldap'
  /** Tied to one Entra identity; other identities with the same email are refused. */
  sso_linked: boolean
  created_at: string
}

export interface UserInvite {
  id: string
  email: string
  role: string
  expires_at: string
  accepted_at: string | null
  invited_by_name: string
}

export interface OrgSettings {
  id: string
  name: string
  slug: string
  plan: string
  allow_registration: boolean
  mfa_required?: boolean
  logo_url?: string
  accent_color?: string
  // Session timeouts (#123); unset means the server default. Send 0 to reset.
  session_idle_minutes?: number
  session_max_hours?: number
  session_defaults?: { idle_minutes: number; max_hours: number }
}

export interface StorageConfigOut {
  backend: 'local' | 's3' | 'azure_blob' | 'gcs'
  is_active: boolean
  created_at: string
}

export interface SSOConfig {
  id: string
  org_id: string
  is_enabled: boolean
  tenant_id: string | null
  client_id: string | null
  // client_secret is never returned by the API
  role_mappings: Record<string, string>
  /** Look up group membership via Microsoft Graph at sign-in (#172) */
  graph_group_lookup: boolean
  /** The callback URL the backend uses, built from BASE_URL */
  redirect_uri: string | null
}

export interface SSOConfigUpdate {
  tenant_id: string | null
  client_id: string | null
  /** Required on every save */
  client_secret: string
  role_mappings: Record<string, string>
  is_enabled: boolean
  graph_group_lookup: boolean
}

export interface SSOTestResult {
  ok: boolean
  step: 'tenant' | 'credentials' | 'network' | 'done'
  message: string
  redirect_uri: string
}

export interface LDAPSettings {
  preset: 'ad' | 'openldap'
  /** Tried in order */
  servers: string[]
  security: 'ldaps' | 'starttls' | 'none'
  ca_certificate: string | null
  bind_dn: string
  base_dn: string
  group_base_dn: string | null
  user_filter: string
  email_attribute: string
  name_attribute: string
  id_attribute: string
  /** Group DN → role */
  role_mappings: Record<string, string>
  /** For directory users in no mapped group; null = they can't sign in */
  default_role: string | null
}

// The service account's password is never returned by the API
export interface LDAPConfig extends LDAPSettings {
  id: string
  is_enabled: boolean
}

export interface LDAPConfigInput extends LDAPSettings {
  /** null keeps the saved one */
  bind_password: string | null
  accept_unencrypted: boolean
}

export interface LDAPTestResult {
  ok: boolean
  step: 'network' | 'certificate' | 'credentials' | 'search' | 'user' | 'done'
  message: string
  user: { dn: string; email: string; full_name: string; groups: string[]; role: string | null } | null
}

export interface AuditLogEntry {
  id: string
  action: string
  entity_type: string | null
  entity_id: string | null
  entity_label?: string | null
  user_id: string | null
  api_key_id: string | null
  actor_label?: string | null
  ip_address: string | null
  created_at: string
  diff?: Record<string, unknown> | null
}

export const ROLE_LABELS: Record<string, string> = {
  admin: 'Admin',
  senior_analyst: 'Senior Analyst',
  analyst: 'Analyst',
  viewer: 'Viewer',
}

export const ROLE_COLORS: Record<string, string> = {
  admin: 'chip-red',
  senior_analyst: 'chip-yellow',
  analyst: 'chip-blue',
  viewer: 'chip-muted',
}
