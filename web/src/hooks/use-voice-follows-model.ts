import { useEffect, useRef } from 'react'
import { useOptions } from '@/hooks/use-options'
import type { SettingsState } from '@/hooks/use-settings'
import { setIn } from '@/lib/schema'

/** A hosted voice belongs to its model: when the draft's model changes and its voice is not one of the new
 * model's, the voice moves to the new model's first (its own voice, for a model that names none). Waits for the
 * new model's list, so the old one shown meanwhile is never taken for it. */
export function useVoiceFollowsModel(page: SettingsState) {
  const model = page.value.tts?.model
  const voice = page.value.tts?.voice
  const { choices, loading, problem } = useOptions('voices')
  const last = useRef(model)
  const pending = useRef(false)
  useEffect(() => {
    if (last.current === model) return
    last.current = model
    pending.current = true
  }, [model])
  useEffect(() => {
    if (!pending.current || loading || problem) return
    pending.current = false
    const usable = choices.filter((c) => !c.disabled)
    if (usable.length && !usable.some((c) => c.value === voice)) page.update((c) => setIn(c, ['tts', 'voice'], usable[0].value))
  }, [loading, problem, choices, voice, page])
}
