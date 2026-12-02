import { useState, type ReactNode } from 'react'
import { $api, errorText, type Config, type EngineStatus, type Preset } from '@/api/client'
import { useErrorsUnder } from '@/api/field-errors'
import { engineLabel, isRunning, restartCost, STATE_WORDS, useEngineActions, useStatus } from '@/api/status'
import { Fold } from '@/components/fold'
import { KindIcon } from '@/components/kind-icon'
import { LogDialog } from '@/components/log-dialog'
import { ContextSlider } from '@/components/memory-bar'
import { SectionForm } from '@/components/section-form'
import { StatusLine } from '@/components/status-line'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useConfirm } from '@/hooks/use-confirm'
import { useDrivers } from '@/hooks/use-drivers'
import { amountOf, before, useInstall, type InstallPart } from '@/hooks/use-install'
import type { SettingsState } from '@/hooks/use-settings'
import { capitalize, joinNames, since, size } from '@/lib/format'
import { cn } from '@/lib/utils'
import { applyPreset, CUSTOM, firstSentence, matchPreset, presetFacts, slotSettings, waysOf, type Kind } from '@/lib/presets'
import { allBut, deepEqual, hasFields, isRecord, section, setIn } from '@/lib/schema'

type Props = {
  page: SettingsState
  kind: Kind
  title: string
  presets: Preset[]
  /** The setup wizard: nothing said while the engine is merely stopped, since going on starts it, and no How
   * it runs, since every pick there is a preset (the Brain and Voice pages keep it). */
  setup?: boolean
  children?: ReactNode
}

// Each slot's engine block in the config.
const ENGINES: Record<Kind, string[]> = { llm: ['engines', 'llm'], tts: ['engines', 'tts'], stt: ['engines', 'stt'] }

// The slot's own fields How it runs holds whatever runs it: facts about the server that Runs on sets.
const SERVER: Record<Kind, string[][]> = { llm: [['llm', 'thinking', 'control']], tts: [['tts', 'sample_rate']], stt: [] }

/** A server on your network: an external engine with no address of its own, checked at the API address.
 * Only you know how it works, so its server fields are on the card, not folded away. */
function yours(kind: Kind, config: Config): boolean {
  const e = config.engines?.[kind]
  return e?.driver === 'external' && !e.url
}

/** The slot's fields How it runs holds, by path: also the API address while Winston runs the engine
 * (Docker or Process), beside the port it must match. For a hosted server the address is the choice
 * itself, so it stays on the card. */
function held(kind: Kind, config: Config): string[][] {
  const driver = config.engines?.[kind]?.driver
  const local = driver === 'docker' || driver === 'subprocess'
  return [...(local ? [[kind, 'base_url']] : []), ...(yours(kind, config) ? [] : SERVER[kind])]
}

/** The keys of the slot's own section that its card leaves to How it runs, for the card form's omit. */
// eslint-disable-next-line react-refresh/only-export-components -- what the pages omit, beside the card that holds it
export function runsHere(kind: Kind, config: Config): string[] {
  return held(kind, config)
    .filter((p) => p.length === 2)
    .map((p) => p[1])
}

// What a slot switched off leaves him without.
const OFF: Record<Kind, string> = {
  llm: 'Off, so he cannot answer.',
  tts: 'Off, so he cannot speak aloud.',
  stt: 'Off, so he cannot hear you.',
}

const empty = (v: unknown) => v == null || (Array.isArray(v) && v.length === 0) || (isRecord(v) && Object.keys(v).length === 0)

/** Whether the draft runs the slot exactly as the preset does. A preset names only what it sets, so both
 * engine blocks are compared with the schema's defaults filled in and empty values left out. Whether it
 * starts with Winston is your choice, not how it runs. */
function runsAsPreset(page: SettingsState, kind: Kind, preset: Preset): boolean {
  const fields = section(page.schema, ENGINES[kind]).properties ?? {}
  const full = (engine: unknown) => {
    const e = isRecord(engine) ? engine : {}
    const keys = new Set([...Object.keys(fields), ...Object.keys(e)].filter((k) => k !== 'enabled'))
    return Object.fromEntries([...keys].map((k) => [k, e[k] ?? fields[k]?.default]).filter(([, v]) => !empty(v)))
  }
  return deepEqual(full(page.value.engines?.[kind]), full(preset.engine))
}

/** Hearing on a model of your own (any onnx-asr repo, set in config.yaml): it runs the way of the preset it
 * matches, which names another model. A voice preset names no model, so a voice never is. */
// eslint-disable-next-line react-refresh/only-export-components -- the Voice page omits Model's field by it
export function ownModel(kind: Kind, config: Config, preset: Preset | undefined): boolean {
  const model = preset ? slotSettings(preset, kind).model : undefined
  return kind === 'stt' && !!model && model !== config.stt?.model
}

type Choice = { value: string; icon?: string | null; title: string; line: string; disabled?: boolean }

/** A dropdown of choices with an icon and a second line each; the trigger shows the title alone. A value no
 * choice has is named by `custom` (or Custom), not picked. */
function Choices({ id, value, onChange, items, custom }: { id: string; value: string; onChange: (v: string) => void; items: Choice[]; custom?: string }) {
  const chosen = items.find((c) => c.value === value)
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger id={id} className="w-full">
        <SelectValue>
          {chosen ? (
            <>
              <KindIcon name={chosen.icon} />
              {chosen.title}
            </>
          ) : (
            custom ?? 'Custom'
          )}
        </SelectValue>
      </SelectTrigger>
      <SelectContent position="popper" className="max-w-(--radix-select-trigger-width)">
        {items.map((c) => (
          <SelectItem key={c.value} value={c.value} disabled={c.disabled && c.value !== value}>
            {/* The second line starts under the title, not under the icon. */}
            <KindIcon name={c.icon} className="mt-0.5 self-start" />
            <span className="flex flex-col gap-0.5">
              {c.title}
              <span className="text-xs text-muted-foreground">{c.line}</span>
            </span>
          </SelectItem>
        ))}
        {/* Only to name a config no choice matches; nothing to pick. */}
        {chosen ? null : (
          <SelectItem value={value} disabled>
            {custom ?? 'Custom'}
          </SelectItem>
        )}
      </SelectContent>
    </Select>
  )
}

/** One slot (brain, speaking, hearing): what it runs on as a dropdown of presets, each with what it needs
 * (for speaking and hearing, the way it runs and then its Model, the presets that run that way), then the
 * slot's own controls and, last, its closed How it runs. Picking a preset rewrites the engine
 * block and the settings that go with it, after asking when the engine block was changed by hand. */
export function SlotCard({ page, kind, title, presets, setup, children }: Props) {
  const ask = useConfirm()
  const current = matchPreset(kind, page.value, presets)
  const preset = presets.find((p) => p.id === current)
  const presetsAll = $api.useQuery('get', '/api/presets').data
  const have = presetsAll?.have
  const ways = waysOf(kind, presets)
  const way = ways.find((w) => w.way === preset?.way)
  const own = ownModel(kind, page.value, preset)
  const choose = async (id: string) => {
    const p = presets.find((x) => x.id === id)
    if (!p) return
    const edited = preset ? !runsAsPreset(page, kind, preset) : !!page.value.engines?.[kind]
    if (edited) {
      const choice = await ask({
        title: 'Replace your changes to how it runs?',
        lines: [`${p.title} comes with its own way to run.`],
        choices: [{ label: 'Replace', value: 'yes', destructive: true }],
      })
      if (!choice) return
    }
    page.update((c) => applyPreset(c, kind, p))
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent className="grid grid-cols-1 gap-4">
        <div className="grid gap-2">
          <Label htmlFor={`${kind}-engine`}>Runs on</Label>
          {ways.length ? (
            <Choices
              id={`${kind}-engine`}
              value={way?.way ?? CUSTOM}
              onChange={(w) => void choose(ways.find((x) => x.way === w)?.presets[0].id ?? '')}
              items={ways.map((w) => {
                // No NVIDIA card answers: greyed, saying why, unless it is the saved pick (a config from another computer).
                const noCard = w.way === 'gpu' && !!have && !have.includes('cuda')
                return { value: w.way, icon: w.icon, title: w.title, line: noCard ? 'Needs an NVIDIA card, and none answers on his computer.' : w.hint, disabled: noCard }
              })}
            />
          ) : (
            <Choices
              id={`${kind}-engine`}
              value={current}
              onChange={(id) => void choose(id)}
              items={presets.map((p) => ({ value: p.id, icon: p.icon, title: p.title, line: presetFacts(p) }))}
            />
          )}
          {/* A local voice or hearing: the models that run that way, the first recommended. A hosted one's model
              is the provider's name for it, typed in the form below. */}
          {way && way.way !== 'hosted' ? (
            <>
              <Label htmlFor={`${kind}-model`} className="mt-2">
                Model
              </Label>
              <Choices
                id={`${kind}-model`}
                value={own ? CUSTOM : current}
                onChange={(id) => void choose(id)}
                items={way.presets.map((p, i) => ({
                  value: p.id,
                  icon: p.icon,
                  title: p.name ?? p.title,
                  line: `${i === 0 && way.presets.length > 1 ? 'Recommended. ' : ''}${firstSentence(p.hint)}`,
                }))}
                custom={own ? String(page.value.stt?.model) : undefined}
              />
            </>
          ) : null}
          <p className="text-sm text-muted-foreground">{(own ? way?.hint : preset?.hint) ?? 'Your own setup; change it under How it runs below.'}</p>
          <Lacking needs={preset?.needs ?? []} have={have} />
          <NotSpoken speaks={preset?.speaks} language={page.value.assistant?.language} />
          {page.value.engines?.[kind]?.enabled === false ? (
            <StatusLine
              tone="muted"
              action={{ label: 'Turn on', onClick: () => page.update((c) => setIn(c, ['engines', kind, 'enabled'], true)) }}
            >
              {OFF[kind]}
            </StatusLine>
          ) : null}
        </div>
        {children}
        {kind === 'llm' && presetsAll ? <ContextSlider page={page} presets={presetsAll} /> : null}
        {/* A nested server field (how thinking is switched) is not in the card's own form: drawn here. */}
        {yours(kind, page.value)
          ? SERVER[kind]
              .filter((p) => p.length > 2)
              .map((p) => <SectionForm key={p.join('.')} page={page} path={p.slice(0, -1)} omit={allBut(page.schema, p.slice(0, -1), p.slice(-1))} />)
          : null}
        <InstallLine page={page} kind={kind} />
        <HowItRuns page={page} kind={kind} presets={presets} setup={setup} />
      </CardContent>
    </Card>
  )
}

// What setup installs as root, in words; a card without its driver it cannot install.
const SYSTEM: Record<string, string> = { docker: 'Docker', nvidia: "NVIDIA's container toolkit", ollama: 'Ollama' }

/** When the pick needs something this computer does not have yet: what, and the one command that installs it,
 * since a page cannot run anything as root. */
function Lacking({ needs, have }: { needs: string[]; have?: string[] }) {
  if (!have) return null
  if (needs.includes('cuda') && !have.includes('cuda'))
    return <StatusLine tone="warning">This needs an NVIDIA graphics card with its driver, and none answers on his computer.</StatusLine>
  const lacking = needs.filter((n) => n in SYSTEM && !have.includes(n)).map((n) => SYSTEM[n])
  if (!lacking.length) return null
  return (
    <StatusLine tone="warning">
      {`${joinNames(lacking)} ${lacking.length > 1 ? 'are' : 'is'} not on his computer yet, and installing ${lacking.length > 1 ? 'them' : 'it'} needs root. Save, then in a terminal on it run: winston setup system`}
    </StatusLine>
  )
}

/** A voice that does not speak the reply language, matched by its English name as the server matches it
 * ("en-GB" is English). Nothing for a voice whose languages are not known. */
export function NotSpoken({ speaks, language }: { speaks?: string[] | null; language?: string }) {
  const said = language?.trim() ?? ''
  const word = said.toLowerCase().split(/\s+/)[0] ?? ''
  if (!speaks || !word || speaks.some((s) => s.toLowerCase() === (word.startsWith('en') ? 'english' : word))) return null
  return <StatusLine tone="warning">{`This voice does not speak ${said}, his reply language, and reads it badly. It speaks ${joinNames(speaks)}.`}</StatusLine>
}

/** "the model, 6.2 of 16.4 GB" during a download. */
const during = ({ title, size: n, done = 0 }: InstallPart) => (n ? `${title}, ${size(Math.min(done, n))} of ${size(n)}` : done ? `${title}, ${size(done)} so far` : title)

/** While the slot's pick lacks something on this computer: what it needs with its size against the free
 * space and Download, the download as it goes, or why it failed. It downloads in the background, so the
 * engine that runs now keeps running; a saved engine that still lacks something gets it when it starts. */
function InstallLine({ page, kind }: { page: SettingsState; kind: Kind }) {
  const ask = useConfirm()
  const { body, plan, download, missing } = useInstall(page, kind)
  if (!missing.length) return null
  const running = missing.filter((p) => p.state === 'running')
  const failed = missing.filter((p) => p.state === 'error')
  const amount = amountOf(missing)
  // Nothing to get, only to make (his copy of an Ollama model at his context): seconds, so no question first.
  const makeOnly = missing.every((p) => p.size === 0)
  const go = async () => {
    if (makeOnly) return download.mutate({ body })
    const choice = await ask({
      title: `Download what ${engineLabel(kind)} needs?`,
      lines: [`${capitalize(amount)}${amount ? 'of ' : ''}${joinNames(missing.map(before))}.`, 'It downloads in the background, and what runs now keeps running.'],
      choices: [{ label: 'Download', value: 'yes' }],
    })
    if (choice) download.mutate({ body })
  }
  if (download.error) return <StatusLine tone="error">{errorText(download.error)}</StatusLine>
  if (running.length)
    return (
      <div className="flex flex-col gap-3">
        {running.map((p) => {
          const what = `${p.stage === 'unpacking' ? 'Unpacking' : 'Downloading'} ${during(p)}`
          return (
            <div key={p.key} className="flex flex-col gap-2">
              <span className="text-sm">{`${what}.`}</span>
              {/* Polled every second: the bar glides over each step, and pulses while unpacking, which
                  containerd's image store counts by layer, not by byte. */}
              {p.size ? (
                <Progress
                  value={Math.min(100, ((p.done ?? 0) / p.size) * 100)}
                  aria-label={what}
                  className={cn(
                    '*:data-[slot=progress-indicator]:duration-1000 *:data-[slot=progress-indicator]:ease-linear',
                    p.stage === 'unpacking' && '*:data-[slot=progress-indicator]:animate-pulse',
                  )}
                />
              ) : null}
            </div>
          )
        })}
      </div>
    )
  if (failed.length)
    return (
      <StatusLine tone="error" action={{ label: 'Try again', onClick: () => void go() }}>
        {`Download failed: ${failed.map((p) => `${p.title}: ${p.error}`).join('; ')}.`}
      </StatusLine>
    )
  if (plan.data?.short) return <StatusLine tone="warning">{`Not enough space: it ${plan.data.short}.`}</StatusLine>
  const free = plan.data?.free != null ? ` ${size(plan.data.free)} free.` : ''
  return (
    <StatusLine tone="muted" action={{ label: makeOnly ? 'Prepare' : 'Download', onClick: () => void go() }}>
      {makeOnly ? `Still to prepare: ${joinNames(missing.map(before))}.` : `Still to download: ${joinNames(missing.map(before))}.${free}`}
    </StatusLine>
  )
}

const TONES = { healthy: 'ok', installing: 'muted', starting: 'muted', unhealthy: 'warning', stopped: 'muted', error: 'error' } as const

/** "Running, up 15 min", "Starting, 40 s of about 2 min", "Starting: downloading, 1.2 GB so far" or "Failed:
 * exited with 1". */
function stateText(e: EngineStatus): string {
  if (e.state === 'healthy') return `Running, up ${since(e.since)}`
  if (e.state === 'starting' && !e.detail) return `Starting, ${since(e.since)} of ${restartCost(e)}`
  return e.detail ? `${STATE_WORDS[e.state]}: ${e.detail}` : STATE_WORDS[e.state]
}

/** The bottom of a slot card. While its engine is on but not Running, its state with Log and Restart or
 * Start, so a problem is never folded away. Then a closed How it runs, its driver beside it: open, the
 * state while Running, the engine form for its driver ("Reset to the preset" on the command line while
 * the block differs from the preset it matches), then the slot's fields it holds. It is there when the
 * slot has an engine block or one of those fields to draw, and an error from a refused save under it
 * opens it. In setup only the state line. */
function HowItRuns({ page, kind, presets, setup }: Omit<Props, 'children' | 'title'>) {
  const status = useStatus()
  const actions = useEngineActions()
  const ask = useConfirm()
  const drivers = useDrivers()
  const install = useInstall(page, kind)
  const [log, setLog] = useState(false)
  const lines = $api.useQuery('get', '/api/engines/{name}/log', { params: { path: { name: kind }, query: { lines: 300 } } }, { enabled: log })
  const check = $api.useMutation('post', '/api/engines/llm/check')
  const paths = held(kind, page.value)
  const errors = useErrorsUnder([ENGINES[kind], ...paths])
  const block = page.value.engines?.[kind]
  // Each held field as its own one-field form on its section, when the draft draws it there.
  const fields = paths
    .map((p) => ({ key: p.join('.'), parent: p.slice(0, -1), omit: allBut(page.schema, p.slice(0, -1), p.slice(-1)) }))
    .filter(({ parent, omit }) => hasFields(section(page.schema, parent), page.schema, { omit, config: page.value, path: parent }))
  if (!block && !fields.length) return null
  const preset = presets.find((p) => p.id === matchPreset(kind, page.value, presets))
  const engine = block ? status.data?.engines.find((e) => e.name === kind) : undefined
  // Installing is said once, by the download line above with its progress; stopped, in setup, not at all.
  const downloading = install.missing.some((p) => p.state === 'running')
  const quiet = (e: EngineStatus) => (e.state === 'installing' && downloading) || (setup && e.state === 'stopped')
  const byName = { params: { path: { name: kind } } }

  const restart = async (e: EngineStatus) => {
    const choice = await ask({
      title: `Restart ${engineLabel(kind)}?`,
      lines: [capitalize(restartCost(e))],
      choices: [{ label: 'Restart', value: 'yes' }],
    })
    if (choice) actions.restart.mutate(byName)
  }
  // The brain's Check: one tiny question with the saved key and model, answered under the state line.
  const checkAction = kind === 'llm' ? [{ label: check.isPending ? 'Checking' : 'Check', onClick: () => check.mutate({}) }] : []
  const stateLine = (e: EngineStatus) => (
    <>
      <StatusLine
        tone={TONES[e.state]}
        action={[
          ...checkAction,
          { label: 'Log', onClick: () => setLog(true) },
          isRunning(e) ? { label: 'Restart', onClick: () => void restart(e) } : { label: 'Start', onClick: () => actions.start.mutate(byName) },
        ]}
      >
        {stateText(e)}
      </StatusLine>
      {kind === 'llm' && check.data ? <StatusLine tone={check.data.ok ? 'ok' : 'error'}>{check.data.text}</StatusLine> : null}
      {kind === 'llm' && check.isError ? <StatusLine tone="error">{errorText(check.error)}</StatusLine> : null}
    </>
  )
  // The preset's engine block only: its settings (the model, the voice) and Start with Winston stay as chosen.
  const reset =
    block && preset && !runsAsPreset(page, kind, preset) ? (
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={() => page.update((c) => applyPreset(c, kind, { ...preset, engine: { ...preset.engine, enabled: block.enabled }, settings: {} }))}
      >
        Reset to the preset
      </Button>
    ) : null
  return (
    <>
      {engine && engine.state !== 'healthy' && block?.enabled !== false && !quiet(engine) ? stateLine(engine) : null}
      {setup ? null : (
      <Fold title="How it runs" summary={drivers.find((d) => d.value === block?.driver)?.label} forceOpen={errors}>
        <div className="flex flex-col gap-4 pt-2">
          {engine?.state === 'healthy' ? stateLine(engine) : null}
          {/* Each driver has one of these: arguments (Docker), a command (Process) or an address (External). */}
          {block ? <SectionForm page={page} path={ENGINES[kind]} adornments={reset ? { args: reset, cmd: reset, url: reset } : undefined} /> : null}
          {fields.map(({ key, parent, omit }) => (
            <SectionForm key={key} page={page} path={parent} omit={omit} />
          ))}
        </div>
      </Fold>
      )}
      <LogDialog title={`Log of ${engineLabel(kind)}`} open={log} onOpenChange={setLog} lines={lines.data?.lines} loading={lines.isLoading} />
    </>
  )
}
