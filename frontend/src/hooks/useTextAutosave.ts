import { useCallback, useEffect, useRef, useState } from 'react'
import { isAxiosError } from 'axios'
import type { Editor } from '@tiptap/core'
import { useUpdateIncident } from '@/hooks/useIncident'
import { getErrorMessage } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useUIStore } from '@/stores/uiStore'
import type { RichTextField } from '@/types/incident'

/**
 * Autosave for a Summary text field (#223).
 *
 * The editor owns the text while it is open: answers to our own saves never
 * change it. Each save says which stored version it was based on, and the
 * server refuses it (409) when someone else saved since. The user then picks
 * which text stays; nothing is overwritten without asking.
 *
 * One save runs at a time, always with the latest text. Unsaved text is kept
 * in sessionStorage, so a reload or a crash of the tab doesn't lose it, and it
 * is gone when the browser tab is closed (incident data doesn't stay behind on
 * a shared computer).
 */

export type SaveState = 'idle' | 'dirty' | 'saving' | 'saved' | 'error' | 'conflict'
export interface OtherVersion { text: string; version: string }

export const SAVE_DELAY_MS = 1000
const RETRY_DELAY_MS = 5000
const SAVED_SHOWN_MS = 3000

/** Tiptap writes an empty editor as an empty paragraph */
function normalize(html: string): string {
  return html === '<p></p>' ? '' : html
}

interface Draft { text: string; base: string }

function draftKey(userId: string, incidentId: string, field: string) {
  return `irdoc:draft:${userId}:${incidentId}:${field}`
}

function readDraft(key: string): Draft | null {
  try {
    const draft = JSON.parse(sessionStorage.getItem(key) ?? 'null')
    return draft && typeof draft.text === 'string' && typeof draft.base === 'string' ? draft : null
  } catch {
    return null
  }
}

function writeDraft(key: string, draft: Draft | null) {
  try {
    if (draft) sessionStorage.setItem(key, JSON.stringify(draft))
    else sessionStorage.removeItem(key)
  } catch {
    // Full or not available: the text is still in the editor and being saved
  }
}

interface Options {
  incidentId: string
  field: RichTextField
  /** What the server has stored, and its version */
  serverText: string
  serverVersion: string
}

export function useTextAutosave({ incidentId, field, serverText, serverVersion }: Options) {
  const addToast = useUIStore((s) => s.addToast)
  const userId = useAuthStore((s) => s.user?.id ?? 'anonymous')
  const update = useUpdateIncident(incidentId)
  const key = draftKey(userId, incidentId, field)

  const [state, setStateValue] = useState<SaveState>('idle')
  /** The server refused our save: someone else saved first */
  const [conflict, setConflict] = useState<OtherVersion | null>(null)
  /** Someone else saved while we have unsaved text or are typing */
  const [remote, setRemote] = useState<OtherVersion | null>(null)

  const editorRef = useRef<Editor | null>(null)
  const stateRef = useRef<SaveState>('idle')
  const baseRef = useRef(serverVersion) // the stored version our text is based on
  const unsavedRef = useRef<string | null>(null) // null: nothing to save
  const savingRef = useRef(false)
  const timerRef = useRef<ReturnType<typeof setTimeout>>()
  const savedTimerRef = useRef<ReturnType<typeof setTimeout>>()
  const serverRef = useRef({ text: serverText, version: serverVersion })
  serverRef.current = { text: serverText, version: serverVersion }

  const setState = useCallback((next: SaveState) => {
    stateRef.current = next
    setStateValue(next)
  }, [])

  // The text to open with: unsaved text from before a reload, or the stored one
  const [initial] = useState(() => {
    const draft = readDraft(key)
    if (draft && draft.text !== serverText) {
      unsavedRef.current = draft.text
      baseRef.current = draft.base // a different base than the stored one ends in a conflict
      return { text: draft.text, restored: true }
    }
    if (draft) writeDraft(key, null)
    return { text: serverText, restored: false }
  })

  const replaceText = useCallback((text: string) => {
    editorRef.current?.commands.setContent(text, { emitUpdate: false })
  }, [])

  const save = useCallback(async () => {
    clearTimeout(timerRef.current)
    const text = unsavedRef.current
    if (text === null || savingRef.current || stateRef.current === 'conflict') return
    savingRef.current = true
    clearTimeout(savedTimerRef.current)
    setState('saving')
    writeDraft(key, { text, base: baseRef.current })
    try {
      const incident = await update.mutateAsync({ [field]: text, base_versions: { [field]: baseRef.current } })
      baseRef.current = incident.text_versions[field]
      setRemote(null)
      if (unsavedRef.current === text) {
        unsavedRef.current = null
        writeDraft(key, null)
        setState('saved')
        savedTimerRef.current = setTimeout(() => {
          if (stateRef.current === 'saved') setState('idle')
        }, SAVED_SHOWN_MS)
      } else {
        // Typed more while saving: that goes in the next save
        setState('dirty')
        timerRef.current = setTimeout(() => void save(), SAVE_DELAY_MS)
      }
    } catch (err) {
      const detail = isAxiosError(err) ? err.response?.data?.detail : undefined
      if (isAxiosError(err) && err.response?.status === 409 && detail?.code === 'text_conflict') {
        setConflict({ text: detail.current, version: detail.version })
        setRemote(null)
        setState('conflict')
      } else {
        addToast(getErrorMessage(err, 'Failed to save changes'), 'error')
        setState('error')
        timerRef.current = setTimeout(() => void save(), RETRY_DELAY_MS)
      }
    } finally {
      savingRef.current = false
    }
  }, [addToast, field, key, setState, update])

  const saveRef = useRef(save)
  saveRef.current = save

  function onChange(html: string) {
    unsavedRef.current = normalize(html)
    if (stateRef.current !== 'conflict') setState('dirty')
    clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => void saveRef.current(), SAVE_DELAY_MS)
  }

  /** Save now: leaving the card, the tab or the page */
  const flush = useCallback(() => {
    if (unsavedRef.current === null) return
    writeDraft(key, { text: unsavedRef.current, base: baseRef.current })
    void saveRef.current()
  }, [key])

  // Restored text from before a reload goes to the server like typed text
  useEffect(() => {
    if (!initial.restored) return
    addToast('Restored text that was not saved yet', 'info')
    setState('dirty')
    void saveRef.current()
  }, [initial.restored, addToast, setState])

  // Someone else saved this field
  useEffect(() => {
    if (serverVersion === baseRef.current || savingRef.current) return
    const editor = editorRef.current
    if (unsavedRef.current === null && stateRef.current !== 'conflict' && !editor?.isFocused) {
      // Nothing of ours to lose, and nobody is typing here: just show it
      baseRef.current = serverVersion
      replaceText(serverText)
      setRemote(null)
      return
    }
    if (stateRef.current !== 'conflict') setRemote({ text: serverText, version: serverVersion })
  }, [serverVersion, serverText, replaceText])

  // Leaving: the browser tab is hidden or closed, or the card goes away
  useEffect(() => {
    const onHidden = () => { if (document.visibilityState === 'hidden') flush() }
    const onUnload = (e: BeforeUnloadEvent) => {
      if (unsavedRef.current === null) return
      flush()
      e.preventDefault() // the browser asks whether to leave
    }
    document.addEventListener('visibilitychange', onHidden)
    window.addEventListener('beforeunload', onUnload)
    return () => {
      document.removeEventListener('visibilitychange', onHidden)
      window.removeEventListener('beforeunload', onUnload)
      clearTimeout(timerRef.current)
      clearTimeout(savedTimerRef.current)
      flush()
    }
  }, [flush])

  /** Conflict: save our text over the other version */
  function keepMine() {
    if (!conflict) return
    baseRef.current = conflict.version
    setConflict(null)
    setState('dirty')
    void save()
  }

  /** Conflict or remote change: drop our unsaved text and load the other version */
  function loadTheirs() {
    const other = conflict ?? remote
    if (!other) return
    clearTimeout(timerRef.current)
    unsavedRef.current = null
    writeDraft(key, null)
    baseRef.current = other.version
    replaceText(other.text)
    setConflict(null)
    setRemote(null)
    setState('idle')
  }

  const onEditor = useCallback((editor: Editor | null) => {
    editorRef.current = editor
  }, [])

  return { initialText: initial.text, state, conflict, remote, onChange, flush, keepMine, loadTheirs, onEditor }
}
