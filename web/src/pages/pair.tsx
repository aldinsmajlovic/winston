import { useState, type FormEvent } from 'react'
import { $api, errorText } from '@/api/client'
import { useTitle } from '@/components/page'
import { Presence } from '@/components/presence'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

/** Another device's way in (api/devices.py): the code made on his computer, under Devices on Status or with
 * `winston devices add`. Opened without a key, so nothing else here can be read yet; paired, the answer sets the
 * device's cookie and Talk opens. */
export default function PairPage() {
  useTitle('Pair this device')
  const [code, setCode] = useState('')
  const pair = $api.useMutation('post', '/api/devices/pair', {
    onSuccess: () => window.location.assign('/'),
    meta: { showsErrors: true },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    pair.mutate({ body: { code: code.trim() } })
  }
  return (
    <div className="flex min-h-svh flex-col items-center">
      <header className="flex w-full max-w-md items-center gap-3 px-4 pt-8 pb-6 sm:gap-4">
        <Presence state="idle" className="size-11 shrink-0 sm:size-13" />
        <h1 className="text-xl font-bold">Pair this device</h1>
      </header>
      <main className="flex w-full max-w-md flex-col gap-4 px-4 pb-10">
        <p className="text-muted-foreground">
          On the computer Winston runs on, select Add a device under Devices on Status, or run winston devices add there. Type the code it shows.
        </p>
        <form onSubmit={submit} className="flex flex-col gap-2">
          <Label htmlFor="pair-code">Code</Label>
          <div className="flex gap-2">
            <Input
              id="pair-code"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={12}
              autoFocus
            />
            <Button type="submit" disabled={!code.trim() || pair.isPending}>
              Pair
            </Button>
          </div>
          {pair.error ? <p className="text-sm text-destructive">{errorText(pair.error)}</p> : null}
        </form>
      </main>
    </div>
  )
}
