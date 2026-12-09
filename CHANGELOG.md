# Changes

What each release brings, newest first. Winston shows the entries newer than yours on Status before
you update, and `winston update` prints them after.

## 0.1.36 (unreleased)

- On a 24 GB card his brain is now Qwen4-35B-A3B. In the brain trials it got more requests right than
  Qwen3.8-27B and started answering in about half the time. It downloads about 30 GB once and keeps
  11.5 GB of it in the computer's memory, so it needs about 12 GB of RAM free.
- Already on the 24 GB setup? Your brain stays the 27B until you switch: on the Brain page pick
  llama.cpp on NVIDIA under Runs on, choose Replace, and Save. The 27B stays in the Model list; with it,
  set Effort on home requests back to Medium.
- Breeze TTS 2 takes 1.3 GB less of the graphics card, with nothing to change, and a 16 GB card now
  keeps more of the conversation in mind.
- If the brain refuses the thinking effort you picked, he thinks at the model's own default instead of
  not answering, and the log says so.

## 0.1.35 (2026-12-04)

- The Spotify extension is gone. Music plays through Home Assistant: put a media player on his list
  (a Music Assistant player finds music on the services you signed in to there) and ask as before.
  Mixes for a mood, ratings, the sleep timer and the party went with it.
- If you had Spotify switched on: its settings in `config.yaml` are ignored, and its folder
  (`state/extensions/spotify`, with the receiver and its sign-in) and the `SPOTIFY_` lines in `.env`
  can be deleted. A shortcut that ran `spotify.party` no longer runs.

## 0.1.34 (2026-12-03)

- Face works on a fresh install: its mouth model never loaded after a new download, and now does.
- Switching Face on shows its download on every page, with how many MB and a bar, then says Face is
  ready with Open. Its page offers Open Face and Show on the wall display.
- The wall display can show his face in place of the logo: pick Face on the Wall display row in Ways
  to talk, and tap the face to talk.

## 0.1.33 (2026-12-03)

- A hosted voice plays right whatever rate it sends: every OpenRouter speech model speaks at its
  proper speed, live, in the lines read ahead and on the Voice page.
- Hear this voice plays a hosted model you picked before you save it. A model with no voice list
  offers its own voice, and one that clones lists your clips to speak in. A friend's cloned voice is
  never sent to a hosted model.
- The voice's Model list shows each model's price, how soon it starts speaking (OpenRouter's live
  figure) and whether it clones a clip. Changing the model moves Voice to one of its voices.
- Status has a Spending card: what the brain and hearing used this month, a row per model with its
  tokens or minutes heard and what it cost, who asked, and your OpenRouter key's own count and limit.
  `winston usage` prints the same.
- A monthly budget on that card warns you on Status past 80%. It stops nothing: set a hard limit at
  the provider.
- The Face extension shows a head on its own page that moves its mouth with his voice as you hear it.

## 0.1.32 (2026-12-03)

- Home Assistant scripts run as things that keep going: a light show starts without holding up his
  answer, he knows what is running and since when, including a script started from Home Assistant's
  dashboard, and still knows after a restart.
- "Stop the rainbow", "stop that" or Stop on the Home Assistant page ends a script and puts its lights
  back as they were. Each script's edit dialog picks what a stop puts back: what it changed, a scene or
  script of your choice, or nothing.
- Asked to turn off a light a running show uses, he stops the show first. Asked to start a script that
  runs only once at a time and already runs, he says since when.
- A script that fails is said out loud with its reason, and its lights are put back.
- Scripts and scenes come first on the Home Assistant page and in its picker, and setup says how many
  scripts Home Assistant has.
- Saving no longer quietly stops Home Assistant exposing devices your list never had (another install
  sharing your Home Assistant, say): it asks first, and `winston ha expose` does too.
- With a brain on your own computer, a conversation that would overflow its context now starts afresh
  instead of answering nothing.

## 0.1.31 (2026-12-02)

- On the Voice page, Hear this voice and Play a sample speak with the model picked, not only the
  voice, so a hosted model's voices play before you save.
- The setup wizard flashes Winston's firmware only on a board that says it is a Voice PE. Another
  ESP32-S3 board is named for what it is, with a warning that flashing erases it and Flash it anyway.
- A hosted model's list reads row by row: maker and name first, what it can do as labels, then its
  price per million tokens and context lined up at the right to compare.

## 0.1.30 (2026-12-02)

- A hosted brain starts at OpenRouter with DeepSeek V4.1 Flash 1017, as hosted speaking and hearing
  start at OpenRouter, so one key serves all three. Any OpenAI-compatible address still works.

## 0.1.29 (2026-12-02)

- Safer pages: the web UI serves only its own files, a saved key goes only to the server it was saved
  for, and a page reached under a name that is not his (DNS rebinding) can no longer read anything.
- His log keeps INFO and up, so what was said, his memory and his persona no longer go to the journal.
- A request held for your confirmation tells the conversation how it ended: he no longer says it is
  still waiting after you declined it.
- With Home Assistant down he still answers, and says he cannot reach the house, instead of every
  message failing. A new Home Assistant address or token applies without a restart.
- Hosted hearing defaults to OpenRouter, as hosted speaking does, and its Model lists the provider's
  transcription models rather than its chat models.
- A device's name from Home Assistant can no longer add instructions to his prompt, and a list that
  cannot be read says why instead of failing.
- On Talk, a new conversation in another room says which room. On the Voice page, The graphics card
  is greyed out on a computer without one. A missing key reads as a missing key.

## 0.1.28 (2026-12-02)

- A hosted voice's Model lists the provider's speech models, and Voice lists the voices of the model
  picked, on the Voice page and in the setup wizard. Before, Voice offered only your clips, which a
  provider cannot use.

## 0.1.27 (2026-12-02)

- In the setup wizard, picking a hosted service for Speaking or Hearing asks for its address, key and
  model, as the Voice page does.

## 0.1.26 (2026-12-02)

- A hosted brain's Model on the Brain page lists the provider's models to search. On OpenRouter each
  shows its price per million tokens, what it is, its context and whether it sees images or thinks
  first, and the models that cannot use actions are greyed.
- At the first conversation of the day he answers, then asks whether you want the briefing, and gives
  it only on a yes. Asking what's new still gets it at once.
- While music plays, a room box stops listening sooner after its wake word.
- On the Brain and Voice pages the pinned memory strip spans the page, not just the cards.

## 0.1.25 (2026-11-27)

- Speaking and Hearing on the Voice page ask two things: Runs on picks the processor, the graphics
  card or a hosted service, and Model lists the models that run that way, the recommended one first.
  Your current voice and hearing keep their choice.
- Adding a room box asks for one Room, picked from Home Assistant's areas or typed; the Home Assistant
  area is asked only for a room that is not one of them.
- On the Brain and Voice pages the memory card scrolls away with the page, and a slim bar with its
  verdict stays at the top.
- The setup wizard no longer shows "This page hit a problem" on its first step in current Chrome.

## 0.1.24 (2026-11-27)

- Check on the Brain page asks his brain one tiny question with your key and model, and says whether it
  works and how fast it answered, or why not: the key refused, credit run out, a model the provider does
  not have.
- A hosted brain that refuses no longer reads Running: a refused key, credit run out or a missing model
  shows on Brain and Status with the reason, from the first conversation or warm-up that meets it, until
  one works again. Its Log lists each check, failure and recovery, and voice and the room boxes still
  start while it refuses.
- The Breeze and Pocket voice presets start in Winston's own voice, which now comes with Winston, so
  older installs can pick it too.
- History says nothing is recorded yet when recordings are on and none have been kept.

## 0.1.23 (2026-11-27)

- Lockdown, for evenings when people you do not trust are over: say "lock down", or turn it on from
  Status or with `winston lockdown on`. While it is on, an action asked for near a room box waits for
  you to confirm it on your phone, he keeps what he knows about you to himself, and only his computer
  opens his pages. Only you can turn it off.
- Tell him what to call you and your pronouns under Who he is, so he addresses you as you like and
  refers to you rightly in his diary.
- In another reply language, the lines Winston says itself ("One moment.", a correction, an
  extension's filler, a reminder's plain line) are said in that language too, and clock times are no
  longer read out in English words.
- Swedish and German work for what acts at once: "sluta" or "hör auf" ends a conversation or stops the
  music, "tänd lamporna" is a home request, "vad är nytt?" asks for the briefing, and "hej Winston" in
  a room with a box is left to the box.
- Reminders, "later" and follow-ups understand Swedish and German times ("om tio minuter", "på fredag
  halv sex", "morgen um halb sieben"), and a day in something he remembers ("på lördag") becomes a date.
- Pocket TTS and Qwen3-TTS speak the reply language when they can, Pocket in English, French, German,
  Italian, Portuguese and Spanish, and the Voice page and setup say when your voice does not speak it.
  The voice previews play in the reply language.
- Cloning a voice works in his reply language: he says the consent line in it, and you say it back.
- In a Swedish or German home, ordinary words in device names are no longer hint words, so they cannot
  change what you said, and names with ø, æ or ß are matched rightly.
- News fetches Krisinformation's crisis alerts in Swedish when he answers in Swedish, and Ask Claude
  answers in his reply language.
- A room box's firmware is built on ESPHome 2026.11.1, which brings the current Sendspin, the protocol
  Music Assistant plays to speakers in sync with.

## 0.1.22 (2026-11-27)

- The brain's Model is easier to choose from: each model draws a small memory bar of how it would fit,
  Fits and Sees images narrow the list, and Use this model takes your pick, so a stray Enter no longer
  swaps it.
- The memory bar says less: whether it fits is one short line with an icon.
- Setting up a room box gives it a key of Winston's, and can hand Home Assistant the same key, so both
  reach the box while Winston keeps its microphone.
- Without a graphics card, setup recommends a hosted brain: on the processor, every brain that fits took
  over a minute to its first word.
- Ollama keeps his model loaded between conversations, so his first word does not wait for it to load
  again, and lets the old model go when you switch brains.
- A model downloading from the Hub's newer storage moves steadily instead of standing still and jumping.
- On a phone, notices sit at the top, clear of Save and the setup buttons, and each closes with a tap.
- Known issues lists what does not work yet and what to do instead.

## 0.1.21 (2026-11-26)

- His mark says more about what he is doing: while he thinks, a bright arc circles its ring, and while he
  speaks, the middle of the W rises and falls with his voice.
- A room box's reply shows him speaking on Talk and the wall display while it plays, and Ready once it
  has played; before, he looked to be thinking through the whole reply.

## 0.1.20 (2026-11-26)

- Claude can be his brain, through Anthropic's own API: pick Claude (Anthropic API) under Runs on and
  give it a key. His instructions are cached between requests, and spoken requests think as little as
  they can, so he answers quickly.
- Downloading, installing and starting a part of Winston shows a notice with its progress on every page,
  and a part that fails or stops answering says why.
- Retraining Okay Winston on your own voice is one script, `services/voice-pe/wake.py`: record takes,
  train, and flash the box.
- A skipped setup step holds a dash in its circle instead of pushing the last step onto a second line.
  Motion is calmer and follows reduce motion, and a save rings each card it changed.

## 0.1.19 (2026-11-26)

- The brain's Model opens a dialog of models to choose by: each with the memory it needs at your context
  and whether it fits, where it comes from, its size, context, license, downloads and last update.
- A brain the computer stopped for want of memory says so, on Talk, in Home Assistant and on its status,
  instead of saying it could not reach his brain while Status said healthy. It no longer reloads in a loop.
- A link to a setting (Turn on recordings, Set your phone) scrolls to it and rings its card for a moment.
- The room picker shows how many of each room's entities are exposed, and Status lists only the parts
  that are on.
- Settings follow what you picked, not what was saved: a hosted brain's Model no longer talks of
  downloads, and lists for a new engine or address no longer show the old one's while they load.
- Setup explains installing on Unraid or Proxmox: in a Debian or Ubuntu virtual machine, and what to
  give it.

## 0.1.18 (2026-11-26)

- Winston has a colour of his own, petrol: on his mark, buttons, switches and the page you are on. Save
  stays grey until there is something to save, and on a phone every button and field is easier to tap.
- Setup shows its picks for your computer in one card, with how much there is to download against the
  free space, and every step after the first has Back. Its last step gives the address to open on a phone.
- Finishing setup now starts the brain when Brain and voice was skipped; before, every request failed
  while Talk said Ready.
- Home Assistant without a token yet is a step under Set up next rather than an error, and Talk no
  longer counts on it until it answers.
- Talk is first in the Settings sidebar. An extension's page says what it can reach right under its
  switch, an action that uses the internet says so, and settings that belong to a switch stay folded
  while it is off.
- Ways to talk has one From Home Assistant card for the integration and Assist, saying which to use,
  with a warning once Assist's open port is on.
- Clearer wording throughout: "his computer" where "this computer" was wrong on a phone, add buttons
  that say what they add, and what he did in the past tense.

## 0.1.17 (2026-11-26)

- The memory bar follows vLLM's share of the card as set in How it runs, as the model search already did,
  instead of always assuming 70%.

## 0.1.16 (2026-11-26)

- The memory bar no longer counts a running vLLM brain twice, once as the brain and again as other
  programs, which made a setup that runs fine read as not fitting.

## 0.1.15 (2026-11-26)

- Restart on Status restarts all of Winston from the page: every part, and the settings that wait for
  his own restart.
- Status's graphics memory says which parts run on the card, hearing included, and leaves out a voice
  on the processor.

## 0.1.14 (2026-11-25)

- The memory bar now also works without an NVIDIA card: on an AMD card it shows the card's memory, and
  on a computer with no graphics card the computer's own, and setup sizes the brain to it.
- On an AMD card the brain can run on llama.cpp too (llama.cpp on AMD). It is new and not yet tried on
  an AMD card; Ollama remains the sure way there.
- A computer with two NVIDIA cards shows its graphics memory again.

## 0.1.13 (2026-11-25)

- A graphics memory bar on the Brain and Voice pages and in the setup wizard shows how full your card
  would be with your picks, in green, amber or red, as you change them.
- How much he keeps in mind is now a slider on the Brain page. Setup gives a card with memory to spare
  longer conversations, and the wizard can take you back to the picks recommended for your card.

## 0.1.12 (2026-11-25)

- Setup picks the brain and voice to fit your graphics card: 8, 12 and 16 GB NVIDIA cards now each get
  their own picks, so a smaller card no longer gets a brain that does not fit, and a 12 or 16 GB card
  speaks with a voice on the card instead of the processor.

## 0.1.11 (2026-11-25)

- Home Assistant's app, Assist chat and voice satellites can talk to Winston through his integration,
  with his reply streamed so a satellite starts speaking sooner. Pick Winston as the conversation agent
  in a voice assistant pipeline. Its satellites also speak his announcements and reminders, as with
  Assist.
- Adding the integration is two buttons on Ways to talk, also offered in the setup wizard: Download in
  Home Assistant opens it in Home Assistant's Marketplace or HACS, and Add to Home Assistant adds him
  there with no code to type. Pairing with a code still works.
- Home Assistant shows the integration's real version, the same as Winston's.

## 0.1.10 (2026-11-25)

- `winston update` no longer stops with an error after installing, and restarts the running service
  again. Updating from 0.1.9 or earlier still shows that error once; the new release is installed
  all the same.

## 0.1.9 (2026-11-25)

- A setting you changed but have not saved says so under it, with the value still in effect ("Not
  saved yet: still 512 tokens"), and the page header counts unsaved changes beside Save.

## 0.1.8 (2026-11-24)

- Searching for a vLLM brain model shows each model's size, and greys out one too big for the
  graphics memory vLLM may use, saying so. Before, it could be picked and the brain failed to start.
- When the brain or another engine fails to start because graphics memory ran out, Status says so and
  which setting to change, instead of "see docker logs".
- Check now on Status scrolls to the Updates card when it finds a release and the card moves to the
  top of the page.

## 0.1.7 (2026-11-24)

- Setup no longer asks to save and restart at every step. Each step saves as you go, and Finish
  restarts whatever needs it.
- Downloads show a bar that moves as they go. A Docker image says when it is unpacking, which can take
  minutes after the download, instead of sitting at "8.7 GB of 8.7 GB".

## 0.1.6 (2026-11-24)

- Check now on Status's Updates card looks for a new release at once.

## 0.1.5 (2026-11-24)

- Searching for a brain model on the Brain page and in setup shows what it finds; it said Nothing
  found before.
- Sign in to Home Assistant checks the address first and says why it cannot use it, instead of
  opening a dead page. The login opens in a new tab and closes itself when done.
- Saving a long list names the first three entries and how many more, not every one.
- On phones, the Talk page's header keeps the same side gap as the microphone row.
- The example personality no longer mentions locks and alarms, which could make a small brain refuse
  "wake me at 7".

## 0.1.4 (2026-11-24)

- Setup no longer asks which setup you want in the terminal: you pick the brain, voice and hearing on
  the setup page. If a pick needs something installed first, like Ollama or Docker, its card says so
  and the one command that installs it.
- Setup, update and uninstall read better in the terminal: grouped, in colour, with what is missing
  marked.

## 0.1.3 (2026-11-24)

- Winston checks for a new release on his own and shows it on Status with what changed, and Update
  installs it and restarts him.
- Each release has notes you can read here, on GitHub and on Status.
- Hearing is now Fluid Speech Pro, a retrained Parakeet that makes far fewer mistakes when other people
  are talking, still on the CPU. Parakeet stays a choice under Hearing.
- One profile for a 24 GB NVIDIA card: the 27B brain with Breeze TTS 2, which setup installs in full. The
  9B on vLLM and Chatterbox stay choices on the Brain and Voice pages.
- The Ollama profile's brain is now Granite 4.2 8B, which got every request right in Winston's trials.

## 0.1.2 (2026-11-24)

- The brain can run on another computer on your network (Ollama, vLLM, llama.cpp or any
  OpenAI-compatible server): pick A server on your network under Runs on. No key is needed unless
  that server asks for one.
- Signing in to Home Assistant from the setup wizard works from another device too.

## 0.1.1 (2026-11-24)

- A Home Assistant integration: each room box's state, whether each part runs, his announcements and
  your extensions' entities show up in Home Assistant.
- The brain's model field searches as you type, on Hugging Face or in Ollama's library.
- The setup wizard is clearer: no key asked for a brain on this computer, plainer download sizes, and
  Finish says where it goes.
- Opening Winston's address while setup is under way goes to the wizard.
- Setting up a Voice PE over USB works on a real box.

## 0.1.0 (2026-11-23)

- The first release: one line installs Winston on Linux, and a setup wizard in the browser picks his
  brain and voice, signs in to Home Assistant, names him and sets up a room box.
