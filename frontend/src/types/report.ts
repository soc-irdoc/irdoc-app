import type { IconType } from 'react-icons'
import {
  FaAlignLeft, FaBullseye, FaChartColumn, FaCircleNodes, FaClock, FaFileCirclePlus, FaFileLines, FaFilePen,
  FaHeading, FaMinus, FaPaperclip, FaRobot, FaSquareCheck, FaTag, FaTimeline,
} from 'react-icons/fa6'

// ─── Report Types ─────────────────────────────────────────────────────────────

export type ReportFormat = 'markdown' | 'html' | 'pdf' | 'docx'
export type ReportStatus = 'pending' | 'generating' | 'ready' | 'failed'

export interface Report {
  id: string
  incident_id: string
  report_template_id: string | null
  pdf_template_id: string | null
  report_type: string
  destination: string | null
  format: ReportFormat
  classification: string
  generated_by: string | null
  is_ai_assisted: boolean
  version_number: number
  status: ReportStatus
  error_message: string | null
  storage_path: string | null
  sharepoint_url: string | null
  generated_at: string | null
  created_at: string
}

export interface ReportGenerateRequest {
  report_template_id?: string
  pdf_template_id?: string
  format: ReportFormat
  classification: string
  include_ai: boolean
}

export const FORMAT_LABELS: Record<ReportFormat, string> = {
  markdown: 'Markdown',
  html: 'HTML',
  pdf: 'PDF',
  docx: 'Word (DOCX)',
}

export const FORMAT_MIME: Record<ReportFormat, string> = {
  markdown: 'text/markdown',
  html: 'text/html',
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
}

// ─── Report Template / Block Types ────────────────────────────────────────────

export type BlockType =
  | 'cover'
  | 'section'
  | 'stat_row'
  | 'timeline'
  | 'ioc_table'
  | 'task_list'
  | 'evidence_register'
  | 'text_block'
  | 'divider'
  | 'page_break'
  | 'header'
  | 'tag_list'
  | 'ai_strategy'
  | 'graph_snapshot'
  | 'time_spent'

export interface ReportBlock {
  id: string          // client-only; not persisted
  type: BlockType
  label?: string
  field?: string
  filter?: string
  stats?: string[]
  columns?: string[]
  show_attachments?: boolean
  show_completed?: boolean
  max_entries?: number
  watermark?: string
  fields?: string[]
  text?: string
  content?: string        // text_block: template-authored rich text (HTML)
  show_sha256?: boolean
  show_uploader?: boolean
  // time_spent (#165)
  show_effort_table?: boolean
  show_effort_chart?: boolean
  show_activity_chart?: boolean
  premium?: boolean
}

export interface ReportTemplate {
  id: string
  org_id: string | null
  name: string
  destination: string
  description: string | null
  is_system: boolean
  is_default: boolean
  ai_auto_generate: boolean
  is_hidden: boolean
  schema_json: Omit<ReportBlock, 'id'>[]
  logo_data_uri: string | null
  primary_colour: string | null
  company_name: string | null
  filename_pattern?: string | null
  created_at: string
  updated_at: string
}

export const BLOCK_LIBRARY: {
  type: BlockType
  label: string
  icon: IconType
  description: string
  premium?: boolean
  /** Needs AI; greyed out in the builder while AI is disabled. */
  requiresAi?: boolean
  defaultConfig: Partial<Omit<ReportBlock, 'id' | 'type'>>
}[] = [
  {
    type: 'cover',
    label: 'Cover Page',
    icon: FaFileLines,
    description: 'Title page with incident metadata',
    defaultConfig: {
      // incident.disposition is only shown once set (#124)
      fields: ['incident.title', 'incident.ref', 'incident.severity', 'incident.status', 'incident.disposition', 'generated_at'],
      watermark: 'CONFIDENTIAL',
    },
  },
  {
    type: 'stat_row',
    label: 'Stat Row',
    icon: FaChartColumn,
    description: 'Horizontal row of metric cards',
    defaultConfig: { stats: ['severity', 'status', 'duration', 'affected_users'] },
  },
  {
    type: 'section',
    label: 'Section',
    icon: FaFilePen,
    description: 'Text from an incident Summary field',
    defaultConfig: { label: 'Executive Summary', field: 'incident.executive_summary' },
  },
  {
    type: 'timeline',
    label: 'Timeline',
    icon: FaTimeline,
    description: 'Chronological list of entries',
    defaultConfig: { label: 'Full Incident Timeline', filter: 'all', show_attachments: true, max_entries: 0 },
  },
  {
    type: 'ioc_table',
    label: 'IOC Table',
    icon: FaBullseye,
    description: 'Table of indicators of compromise',
    defaultConfig: { label: 'Indicators of Compromise', filter: 'all', columns: ['type', 'value', 'status'] },
  },
  {
    type: 'task_list',
    label: 'Task List',
    icon: FaSquareCheck,
    description: 'Response task checklist',
    defaultConfig: { label: 'Response Tasks', filter: 'all', show_completed: true },
  },
  {
    type: 'evidence_register',
    label: 'Evidence Register',
    icon: FaPaperclip,
    description: 'Table of uploaded files with hashes',
    defaultConfig: { label: 'Evidence Register', show_sha256: true, show_uploader: false },
  },
  {
    type: 'time_spent',
    label: 'Time Spent',
    icon: FaClock,
    description: 'Effort recorded on timeline entries, and when each kind of work happened',
    defaultConfig: { label: 'Time Spent', show_effort_table: true, show_effort_chart: true, show_activity_chart: true },
  },
  {
    type: 'text_block',
    label: 'Text Block',
    icon: FaAlignLeft,
    description: 'Your own text, same in every report',
    defaultConfig: { label: '', content: '' },
    premium: false,
  },
  {
    type: 'header',
    label: 'Header',
    icon: FaHeading,
    description: 'Section heading text',
    defaultConfig: { text: 'Section Heading' },
  },
  {
    type: 'tag_list',
    label: 'Tag List',
    icon: FaTag,
    description: 'Renders array fields as chips',
    defaultConfig: { label: 'Attack Vectors', field: 'incident.attack_vector' },
  },
  {
    type: 'divider',
    label: 'Divider',
    icon: FaMinus,
    description: 'Visual separator',
    defaultConfig: {},
  },
  {
    type: 'page_break',
    label: 'Page Break',
    icon: FaFileCirclePlus,
    description: 'Forces page break in PDF',
    defaultConfig: {},
  },
  {
    type: 'ai_strategy',
    label: 'AI Strategy Summary',
    icon: FaRobot,
    description: 'AI-generated strategic incident summary (evidence-grounded, coming soon)',
    requiresAi: true,
    defaultConfig: {},
  },
  {
    type: 'graph_snapshot',
    label: 'Graph Snapshot',
    icon: FaCircleNodes,
    description: 'Embeds a white-paper-ready snapshot of the incident relationship graph',
    defaultConfig: { label: 'Incident Graph' },
  },
]

export const DESTINATION_OPTIONS = [
  { value: 'management', label: 'Management' },
  { value: 'analyst', label: 'Analyst' },
  { value: 'legal', label: 'Legal / Compliance' },
  { value: 'custom', label: 'Custom' },
]

export const CLASSIFICATION_OPTIONS = [
  { value: 'confidential', label: 'CONFIDENTIAL' },
  { value: 'restricted', label: 'RESTRICTED' },
  { value: 'internal', label: 'INTERNAL' },
  { value: 'public', label: 'PUBLIC' },
]

// ─── Sync Policy Types ─────────────────────────────────────────────────────────

export interface SyncPolicy {
  id: string
  incident_id: string
  destination: string
  report_template_id: string | null
  is_active: boolean
  trigger_type: string
  debounce_seconds: number
  last_synced_at: string | null
  last_sync_status: string | null
  last_error: string | null
  created_by: string | null
  created_at: string
}

export interface SyncPolicyCreate {
  destination: string
  report_template_id: string | null
  trigger_type: string
  debounce_seconds: number
  destination_config: Record<string, string>
}
