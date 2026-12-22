---
section: Connectivity
---
# Voice messages

Talk instead of typing - in the browser with the mic button, and from your phone with Telegram voice
notes. Harness reads the transcript.

## Choose a model (Settings -> Voice)

Choose a model and connection together. A check mark marks downloaded Whisper models.
Selecting another local model starts a download. Cloud models send your audio to the selected
service and may incur charges. Use **Add a connection** for a missing API key.

If the Keys vault already contains `OPENROUTER_API_KEY`, select a model labeled **OpenRouter**.
Even an OpenAI model on this route uses your OpenRouter account. The list comes from the
public transcription catalog. Key detection does not check credit or model access.
If the catalog is unavailable, the saved model and two common choices remain available.
Changing connections always takes a selection. Real-time calls have separate settings below.

| Engine | Pros | Cons |
|---|---|---|
| **On this server** (Whisper, `faster-whisper`) | private (audio never leaves the server), free, no key | slower on small servers, ~0.5-1 GB RAM while in use, ~150-500 MB download |
| **OpenRouter** | multiple transcription models with one key | audio sent through OpenRouter, pricing varies by model |
| **Groq** (`whisper-large-v3-turbo`) | fastest and most accurate, about $0.04 per hour of audio | needs a `GROQ_API_KEY`, audio sent to Groq |
| **OpenAI** (`gpt-4o-mini-transcribe`) | accurate, about $0.18 per hour of audio | needs an `OPENAI_API_KEY`, audio sent to OpenAI |
| **Off** | - | no mic button; Telegram voice notes get a short hint |

API keys are stored in the Keys vault (you can paste them directly in Settings -> Voice).

### Local engine: models and speed
Pick the model in Settings -> Voice, then **Install / Download** (runs in the background, with
progress; you can leave the page). Without a download, the first voice message downloads the model.

| Model | Download | Notes |
|---|---|---|
| tiny | ~75 MB | very fast, rough |
| base | ~145 MB | default on servers with less than 4 GB RAM - good for English, ok for other languages |
| small | ~485 MB | **default** - very good in English and French |
| medium | ~1.5 GB | best, needs 2+ GB free RAM and patience on small CPUs |

Order of magnitude on 2 vCPUs: a 1-minute message takes ~15 s with `base`, ~30-60 s with `small`
(faster with more cores). The model stays in memory for 10 minutes after the last message, then is
unloaded. One message is transcribed at a time; the others wait their turn.

**Language:** automatic detection works well for normal speech. Fix the language (Settings -> Voice ->
Language) if you always speak the same one, or for very short or noisy notes.

## In the browser
- The **mic button** sits next to *Send* in every session and in an agent's conversation (the same voice
  messages; in an agent group, the transcript is put in the box). You do not use it? Settings -> Voice ->
  **Preferences** hides the mic button and the voice mode button, from every message box on every
  device.
- **Tap** to start, tap ✓ to stop; or **hold** to talk and release to stop (push-to-talk). Slide left
  while holding, press **Esc** or ✕ to cancel. While you record, only the bottom bar of the box becomes the
  recorder (✕, timer, live level, ✓ where *Send* is): your text, pictures and quotes stay in view.
- In **Settings -> Voice -> After recording**, choose what happens when you finish a recording.
  **Keep text in the box** inserts the transcript at the cursor and waits for you to send it.
  **Send audio immediately** sends the entire draft, including text and attachments, as soon as the
  recording uploads. Transcription starts in the conversation after sending. **Send transcribed text**
  waits for transcription first and then sends the text. Agent groups only support text.
- With **Attach audio to draft** (the default), **the voice message joins the box** as a chip beside the attached files: play it, see its
  length, or remove it with ✕. It uploads at once (a failed upload blocks *Send*, like a file). Type more, add
  pictures, then **Send** (or Enter) sends **one message**: your text, files, quotes, @ mentions and the voice.
  A message can hold one voice message: send or remove it to record another. The chip is kept with the draft
  (reload, another session) and comes back if the send is refused.
- In the conversation the message reads as one: the pictures on top, then one bubble with your text and, under
  it, the voice (a round button to listen) with its transcript once the server has made it. Claude gets your text,
  then the transcript. The recording is saved in the topic (`attachments/YYYY-MM/voice-….webm`).
- If the transcription fails (or nothing was heard), the recording stays in the conversation and
  nothing is sent to Claude; send it again or type your message.
- Browsers only give access to the microphone on **HTTPS** pages (or `localhost`). With a domain
  (Caddy) it just works; over plain `http://<tailscale-ip>` it does not - use an HTTPS access mode or
  an SSH tunnel to `localhost`.
- Works on iPhone (Safari) and Android (Chrome). Allow the microphone when the browser asks; if you
  refused once, re-allow it in the site settings (the lock icon in the address bar).
- Several microphones (a headset, a USB microphone)? **Settings -> Voice -> Microphone** chooses the one that
  records on this device; browsers show their names once the microphone is allowed (**Show the microphones**).
  The choice stays in this browser, and the default microphone records while the chosen one is unplugged.
- Recordings are limited to 15 minutes.
- **Record a test** in Settings -> Voice shows the transcript, the detected language and the time it
  took.

## Listen to an answer
**Right click** an answer (a **long press** on a phone) -> **Listen**. Harness reads it aloud with Piper, the voice of
this server (install Piper in Settings -> Voice -> Speech synthesis), in the language of the answer
- English, French, German, Spanish or Chinese - with the voice you chose for that language, else the default one. The
voice is downloaded the first time a language is read (about 60 MB; the message tells you and offers to install it).
- It starts after a second or two and goes on while the rest is prepared; a card with **Stop** shows while it reads
  (or choose *Stop listening* in the menu again). Starting another answer stops the first.
- Code blocks, tables and addresses are skipped, links are read as their text. Only the first 6 000 characters are read.
- **Japanese** has no voice: the only free one forbids commercial use, so the item says so and does nothing.
- **Settings -> Voice -> Preferences -> Listen item** hides the item.

## On Telegram
Send a **voice note** or a **round video note** in a session thread (an audio file sent as a file - music, a recording - is passed as an attachment, not transcribed):
1. the bot replies with `🎤 <transcript>`,
2. the transcript is sent to the topic's session as your message (the audio file is attached, saved
   under `<topic>/attachments/voice/YYYY-MM/`),
3. Harness answers as usual.

If voice messages are off, the bot replies with a short hint instead.

**The bot can answer by voice too** (off by default): Settings -> Voice -> Preferences -> *Answer with a voice note
on Telegram*. *After a voice note of mine* answers a voice note with a voice note (a typed message gets text only);
*Always* adds a voice note to every answer. The text comes first, in full, then the voice note (sent without a
second notification). A long answer is spoken from its start - about a minute and a half - and the text has the rest.
Code blocks and addresses are skipped. It uses the local voice of Settings -> Voice -> Speech synthesis (Piper must be
installed there), in the language of the answer; nothing is sent if the voice is not ready.

## Voice mode (talk with Harness)
The **voice mode** button (sound waves, in the bar of a session, or next to *Send* on an agent's page) starts a call. A voice answers you at once and
talks with you; anything real (look something up, check, change, create...) it hands to the session - the session keeps its files and tools - **in your own words**, and tells you the outcome when the session is done.
Everything handed over appears in the session as your messages, so nothing happens out of sight.

- **While it works**, keep talking: ask where it is at, or add something ("also check the blog"): what you add
  joins the work in progress. Now and then the voice tells you what it is doing. Say **"stop"** to stop the work.
- **One language per call**: the one of your first sentence. It changes when you ask ("speak English") or when you
  clearly speak another language.
- **Cut the voice by speaking**: as soon as you speak it lowers its volume; once it is sure it is you (under a
  second of real speech) it stops and listens to the end. If it was only noise, its own echo or a mere "yeah", it
  says its sentence again. While you speak it says nothing new: what you add joins what you said before and gets one
  answer. **Tapping the call** cuts it too.
- **Pause before your sentence ends** (Settings -> Voice -> Voice mode): how long a silence lasts before the voice
  answers (1.8 s by default; raise it if you get cut while thinking).
- A short rising tone tells you the call is connected, a falling one that it ended.
- **Hang up** with the red button.
- In **Settings -> Voice -> Voice mode**, choose how calls work.
  - **Standard** (default) uses the selected transcription service, the session engine and your reply voice. Under **Reply voice provider**, choose Piper (default) or OpenRouter. OpenRouter uses your OpenRouter key and bills speech synthesis separately. Select a model and voice, then preview it in your interface language. The browser streams the MP3 as each sentence plays.
    Cloud transcription sends audio to that service. The conversation model receives text and can incur
    charges according to its provider. The model is selected when the call connects.
    **Automatic** follows the session engine and model, using the engine default when no model is selected.
    Without a session, the server default applies. **Fast** uses the engine's small model if available,
    otherwise the same model as Automatic. You can also pick a configured model or favorite. It only
    applies to sessions using that engine. Other engines keep Automatic. The model that does the work
    in the session stays unchanged.
    In **Speech synthesis**, install Piper (about 150 MB), choose its voice and speed, and use
    **Preview voice** to hear a sample. These settings also apply to reading answers and Telegram voice
    replies. Available voices include French, English, German, Spanish and Chinese (about 60 MB each,
    Chinese 210 MB) and its **speed**. The voice always matches the language of what it says. There is **no Japanese
    voice**: the only free one forbids commercial use, so Japanese text is not read aloud (use a cloud voice for a call in Japanese).
  - **Cloud (realtime)** uses OpenAI Realtime or Gemini Live with your own API key. The provider handles
    speech directly and bills usage. The standard transcription and Piper settings do not apply to these calls. Harness finds the keys in the Keys vault (`OPENAI_API_KEY`,
    `GEMINI_API_KEY`, or any key whose name contains OPENAI / GEMINI) and asks which one to use when there are
    several. Your key never leaves the server: each call gets a short-lived token. The audio goes to that provider.
    A long call goes on by itself when the provider renews its connection (Gemini every 10 minutes or so), and
    tapping the call cuts the voice for good.

### Let the voice see and use a device (live mode)

With **Devices** on (Settings -> Features) and a computer or a phone of the session online in **Control** mode, a
screen button appears in the call. Pick the device: the call starts again with it.

- **Cloud voice**: the voice sees the screen (a picture about once a second, only when it changed; every 2 seconds
  at most with OpenAI, which bills each picture) and does simple things itself while you talk: "click Send", "scroll
  down", "type hello and press Enter", "open Notes". Anything longer still goes to the session. It never types a
  password, pays, sends, deletes or changes an account without your clear OK in the call.
- **Local voice**: short phrases are done at once, without any model: "scroll down", "a bit more", "next tab", "go
  back", "reload", "page down", "press ctrl shift t", "open Calculator", "type see you tomorrow" (also in French:
  "descends", "encore un peu", "onglet suivant", "retour", "tape à demain"). A phrase with more in it ("open the
  settings and turn on dark mode") goes to the session as before.

Every action goes through the same checks as Claude's own (the device in Control mode, not paused, not in your hands,
not used by another session) and is listed in **Recent actions** (Settings -> Devices). The pictures go to the voice's
provider, like your voice. The screen button again -> **Stop sharing the screen**.

### Wake word

**Settings -> Voice -> Voice mode -> Wake word** (off by default): choose a phrase (1 to 5 words, in any language),
turn it on, and saying it starts the voice mode of the session open in front of you, hands free. What you say right
after the phrase ("Hey Harness, what is on my list today?") is your first message of the call.

- It listens only while a Harness tab is **visible** and the microphone was allowed (turning it on asks once).
- It needs the **local dictation** (Whisper on this server, Settings -> Voice): each burst of speech goes to your
  server only, is heard there and deleted at once. Nothing goes to an outside service, nothing is kept or logged.
- A noisy room may start it now and then: choose a phrase of 2 or 3 words that you do not say otherwise.

## From the terminal
```
maxxing voice status                 # engine, model, readiness
maxxing voice set --engine local --model small --language auto
maxxing voice download [model]       # pre-download a local model
maxxing voice transcribe note.ogg    # test a file
```
`maxxing doctor` reports the voice status. To install the local engine by hand:
`cd /opt/claude-maxxing/server && uv sync --extra voice` (then `maxxing update` keeps it).

## Troubleshooting
- *Mic button greyed out* - voice is off or not ready: open Settings -> Voice.
- *"Browsers only allow the microphone on HTTPS pages"* - see above.
- *"ffmpeg is missing"* - `apt-get install -y ffmpeg`.
- *Wrong language / gibberish* - fix the language, or use a bigger model.
- *Slow* - use `base`, or switch to Groq.
