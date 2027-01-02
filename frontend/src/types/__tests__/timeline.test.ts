import { describe, it, expect } from 'vitest'
import { ENTRY_TYPE_CONFIG, ENTRY_TYPES } from '../timeline'

describe('timeline entry types', () => {
  it('lists all twelve types in display order (#225)', () => {
    expect(ENTRY_TYPES.map((t) => t.value)).toEqual([
      'detection', 'analysis', 'containment', 'evidence', 'comms', 'note',
      'remediation', 'recovery', 'validation', 'decision', 'impact', 'closure',
    ])
  })

  it('gives every type a label and an icon', () => {
    for (const { value, label } of ENTRY_TYPES) {
      expect(label).toBe(ENTRY_TYPE_CONFIG[value].label)
      expect(label.length).toBeGreaterThan(0)
      expect(typeof ENTRY_TYPE_CONFIG[value].icon).toBe('function')
    }
  })

  it('keeps the existing labels', () => {
    expect(ENTRY_TYPE_CONFIG.comms.label).toBe('Comms')
    expect(ENTRY_TYPE_CONFIG.note.label).toBe('Note')
  })
})
