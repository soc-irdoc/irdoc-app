import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { FilenamePatternModal } from '../FilenamePatternModal'
import { patternProblem, previewFilename } from '@/lib/reportFilename'
import { filenameFromHeader } from '@/hooks/useReports'

describe('file name of downloaded reports (#201)', () => {
  it('checks placeholders like the server', () => {
    expect(patternProblem('{incident_ref} - {template_name}.pdf')).toBeNull()
    expect(patternProblem('{{braces}} {date}')).toBeNull()
    expect(patternProblem('{sevrity}')).toBe('Unknown placeholder {sevrity}')
    expect(patternProblem('{incident_ref!r}')).toBe('Unknown placeholder {incident_ref!r}')
    expect(patternProblem('{incident_ref')).toMatch(/Check the braces/)
  })

  it('previews the name', () => {
    expect(previewFilename('', 'Executive Summary')).toBe('INC-2026-0021 - Executive Summary.pdf')
    expect(previewFilename('{date} {incident_ref}: {severity}', 'T')).toBe('2026-10-08 INC-2026-0021- high.pdf')
    // An unusable pattern shows what the server would use instead
    expect(previewFilename('{sevrity}', 'T')).toBe('INC-2026-0021 - T.pdf')
  })

  it('reads the name the server chose', () => {
    const header = `attachment; filename="INC-1 - Raport sef.pdf"; filename*=UTF-8''INC-1%20-%20Raport%20%C8%99ef.pdf`
    expect(filenameFromHeader(header, 'x.pdf')).toBe('INC-1 - Raport șef.pdf')
    expect(filenameFromHeader('attachment; filename="INC-1.pdf"', 'x.pdf')).toBe('INC-1.pdf')
    expect(filenameFromHeader(undefined, 'x.pdf')).toBe('x.pdf')
  })

  it('inserts a placeholder and saves', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined)
    const onClose = vi.fn()
    render(<FilenamePatternModal initial="" templateName="Legal" readOnly={false} onSave={onSave} onClose={onClose} />)
    fireEvent.click(screen.getByRole('button', { name: '{incident_ref}' }))
    fireEvent.click(screen.getByRole('button', { name: '{version}' }))
    expect(screen.getByLabelText('Pattern')).toHaveValue('{incident_ref}{version}')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith('{incident_ref}{version}'))
    expect(onClose).toHaveBeenCalled()
  })

  it('refuses an unknown placeholder before saving', () => {
    render(<FilenamePatternModal initial="{sevrity}" templateName="T" readOnly={false} onSave={vi.fn()} onClose={vi.fn()} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Unknown placeholder {sevrity}')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('built-in templates only show the default', () => {
    render(<FilenamePatternModal initial="" templateName="T" readOnly onSave={vi.fn()} onClose={vi.fn()} />)
    expect(screen.getByLabelText('Pattern')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  })
})
