import type { IconType } from 'react-icons'
import {
  FaBurst,
  FaCircleCheck,
  FaComment,
  FaFilePen,
  FaFlagCheckered,
  FaHeartPulse,
  FaMagnifyingGlass,
  FaMicroscope,
  FaPaperclip,
  FaScaleBalanced,
  FaShieldHalved,
  FaWrench,
} from 'react-icons/fa6'

export type EntryType =
  | 'detection' | 'analysis' | 'containment' | 'evidence' | 'comms' | 'note'
  // Later incident stages (#225)
  | 'remediation' | 'recovery' | 'validation' | 'decision' | 'impact' | 'closure'

export interface Attachment {
  id: string
  original_name: string
  mime_type: string | null
  file_size: number | null
  sha256: string
}

export interface TimelineEntry {
  id: string
  incident_id: string
  author_id: string
  author_name?: string
  entry_type: EntryType
  occurred_at: string
  description: string
  source: string | null
  is_pinned: boolean
  metadata: Record<string, unknown>
  // Effort in minutes (#165); null = not tracked
  time_spent_minutes?: number | null
  created_at: string
  attachments?: Attachment[]
}

export interface CreateTimelineEntryPayload {
  entry_type: EntryType
  occurred_at: string
  description: string
  source?: string
  time_spent_minutes?: number | null
}

export interface UpdateTimelineEntryPayload {
  entry_type?: EntryType
  occurred_at?: string
  description?: string
  source?: string
  // null clears it
  time_spent_minutes?: number | null
}

export const ENTRY_TYPE_CONFIG: Record<EntryType, {
  label: string
  dotClass: string
  badgeClass: string
  icon: IconType
}> = {
  detection: {
    label: 'Detection',
    dotClass: 'dot-detection',
    badgeClass: 'badge-detection',
    icon: FaMagnifyingGlass,
  },
  analysis: {
    label: 'Analysis',
    dotClass: 'dot-analysis',
    badgeClass: 'badge-analysis',
    icon: FaMicroscope,
  },
  containment: {
    label: 'Containment',
    dotClass: 'dot-containment',
    badgeClass: 'badge-containment',
    icon: FaShieldHalved,
  },
  evidence: {
    label: 'Evidence',
    dotClass: 'dot-evidence',
    badgeClass: 'badge-evidence',
    icon: FaPaperclip,
  },
  comms: {
    label: 'Comms',
    dotClass: 'dot-comms',
    badgeClass: 'badge-comms',
    icon: FaComment,
  },
  note: {
    label: 'Note',
    dotClass: 'dot-note',
    badgeClass: 'badge-note',
    icon: FaFilePen,
  },
  remediation: {
    label: 'Remediation',
    dotClass: 'dot-remediation',
    badgeClass: 'badge-remediation',
    icon: FaWrench,
  },
  recovery: {
    label: 'Recovery',
    dotClass: 'dot-recovery',
    badgeClass: 'badge-recovery',
    icon: FaHeartPulse,
  },
  validation: {
    label: 'Validation',
    dotClass: 'dot-validation',
    badgeClass: 'badge-validation',
    icon: FaCircleCheck,
  },
  decision: {
    label: 'Decision',
    dotClass: 'dot-decision',
    badgeClass: 'badge-decision',
    icon: FaScaleBalanced,
  },
  impact: {
    label: 'Impact',
    dotClass: 'dot-impact',
    badgeClass: 'badge-impact',
    icon: FaBurst,
  },
  closure: {
    label: 'Closure',
    dotClass: 'dot-closure',
    badgeClass: 'badge-closure',
    icon: FaFlagCheckered,
  },
}

// Every type in display order, for pickers and filters.
export const ENTRY_TYPES = (Object.keys(ENTRY_TYPE_CONFIG) as EntryType[]).map((value) => ({
  value,
  label: ENTRY_TYPE_CONFIG[value].label,
}))
