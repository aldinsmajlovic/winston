import { $api, type Presets } from '@/api/client'
import { ClonedVoices } from '@/components/cloned-voices'
import { MemoryBar } from '@/components/memory-bar'
import { PageSkeleton } from '@/components/page'
import { SectionForm } from '@/components/section-form'
import { runsHere, SlotCard } from '@/components/slot-card'
import { SettingsPage } from '@/components/templates/settings-page'
import { useSettings, type SettingsState } from '@/hooks/use-settings'
import { useVoiceFollowsModel } from '@/hooks/use-voice-follows-model'
import { useVoicePreviews } from '@/hooks/use-voice-previews'
import { matchPreset } from '@/lib/presets'
import { setIn } from '@/lib/schema'

const TTS = ['tts']
const STT = ['stt']

/** How he sounds and hears: what runs speaking and its voice, the voices cloned by asking, what runs
 * hearing and the names it should get right; how each runs folded at the bottom of its card. */
export default function VoicePage() {
  const s = useSettings()
  const presets = $api.useQuery('get', '/api/presets')
  if (s.loading || !presets.data) return <PageSkeleton title="Voice" />
  return <Voice page={s.page} presets={presets.data} />
}

function Voice({ page, presets }: { page: SettingsState; presets: Presets }) {
  const previews = useVoicePreviews(page)
  useVoiceFollowsModel(page)
  // A local hearing's model is the card's Model dropdown; a hosted or custom one's is the form's own field.
  const hearing = presets.stt.find((p) => p.id === matchPreset('stt', page.value, presets.stt))
  const modelOnCard = hearing?.way === 'cpu' || hearing?.way === 'gpu' ? ['model'] : []
  return (
    <SettingsPage title="Voice" intro="How he sounds and how he hears you." page={page}>
      <MemoryBar page={page} presets={presets} />
      <SlotCard page={page} kind="tts" title="Speaking" presets={presets.tts}>
        <SectionForm page={page} path={TTS} omit={runsHere('tts', page.value)} adornments={previews} />
      </SlotCard>
      <ClonedVoices current={page.value.tts?.voice} onUse={(voice) => page.update((c) => setIn(c, ['tts', 'voice'], voice))} />
      <SlotCard page={page} kind="stt" title="Hearing" presets={presets.stt}>
        <SectionForm page={page} path={STT} omit={[...runsHere('stt', page.value), ...modelOnCard]} />
      </SlotCard>
    </SettingsPage>
  )
}
