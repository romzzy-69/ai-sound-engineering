# 3. Automatic and AI-assisted mixing

**Status:** built in version 0.2.0 with one provider, Gemini. The automated tests use a stand-in for Google. See [As built](#as-built) for what differs from the design below.

**Decision:** both modes fill in the same brief and use the same local planner and audio engine. An AI model may only return a *proposal*: a small, strictly checked set of values. It never sends audio, code or file paths to the engine.

```
Automatic      style + your choices ───────────────────────┐
                                                           ├─> brief ─> planner ─> plan ─> render ─> new version
AI-assisted    your words + style + measurements           │            (local, rule-based, no network)
                 ─> your AI provider ─> proposal ─> check ─┘
```

Style profiles act in the planner, after the two paths meet, so they work the same way in both modes.

## As built

- **Engine:** `assist.py` describes a song, makes the form, checks an answer and compares briefs. New requests: `describe`, `check_proposal`, `revise_assisted`. A test fails if the engine imports network or AI code.
- **Operations became filters.** One flat shape (`op`, `freq_hz`, `gain_db`, `q`, `reason`) instead of five, because providers support only simple forms. Boosts add up to 8 dB at most for each instrument. A new setting, `attack_ms`, sets how long the compressor waits.
- **`cannot`** was added: what the user asked for that this app cannot do.
- **The user agrees to each suggestion** before anything is mixed.
- **A new song gets an automatic version 1 first**, because the AI needs its measurements.
- **Each request stands alone.** No conversation is kept, so the model's context window does not fill up over time. An eleven-track song is about 14,000 characters. `store` is off, so Google is asked not to keep the exchange for later retrieval.
- **Gemini** is called through the Interactions API. Its errors come in two formats, and sometimes inside a list. `explain` in `gemini.ts` turns them into words.
- **Limits:** Google counts requests by the minute and by the day, for each project and model. Daily ones return at midnight Pacific time, which the app shows in the user's own time. When Google does not say which limit was reached, the app says so.

Still to do: other providers, and a listening test of AI-assisted mixes.

## Requirements against today's code

| Requirement | Today |
|---|---|
| Automatic mode works with no AI, key, account or internet | **Met.** It is the default |
| The engine never depends on AI | **Met.** The engine has no network or AI code |
| Style profiles work in both modes | **Met by design.** Only the planner reads them |
| Every change is structured and validated | **Met.** `brief.py` and `plan.py` reject unknown fields and out-of-range values |
| Revisions are new versions, made from the originals | **Met** |
| Audio stays local | **Met.** All web requests from the app's pages are blocked. The AI code can reach only its provider's address |
| Provider-independent AI layer | **Met.** `electron/ai/provider.ts`. One adapter so far |
| Keys in secure storage | **Met.** `electron/ai/settings.ts` |

## Who does what

| Part | Responsibility | Must not |
|---|---|---|
| Interface | Shows the mode, the request box and the proposed changes | See a saved key, or contact a provider |
| App main process | Keeps the key, calls the provider, passes the proposal to the engine | Change audio, or trust the answer |
| Engine | Describes the song, checks the proposal, plans, renders | Use the network, or know which provider was used |

The provider code belongs in the main process, not in the Python engine. The key then never reaches the engine, and the engine can still be tested and used alone.

## The proposal

The proposal states wanted values, not steps. Anything left out stays as it is. Example, for "warm and spacious, sax clearer but not harsh":

```json
{
  "schema_version": 1,
  "reverb_db": 2.5,
  "parts": [
    {
      "name": "Saxophone",
      "adjust": { "presence_db": 1.0, "harsh_db": -1.0, "warmth_db": 1.0 },
      "operations": [
        { "op": "bell", "freq_hz": 450, "gain_db": -1.5, "q": 1.2, "reason": "Clears a nasal tone." }
      ]
    }
  ],
  "questions": []
}
```

- `adjust` uses the limits already in `brief.py`. `operations` uses the operation list already in `plan.py`, with tighter limits and at most four for each instrument.
- The planner still works out mic blend, levels, compressor settings, headroom and the final limiter. The result is an ordinary plan, checked as usual.
- The proposal has **no fields** for files, timing, sample rate, polarity, the peak ceiling or export. There is no operation that can create, retune, move or replace notes.
- If `questions` is not empty, the app shows them and renders nothing. Automatic mode's requests already work this way.
- The list of changes shown to the user is worked out by comparing the briefs, not taken from the AI's description of itself.

The engine is the single source of the schema. The app asks for it and gives it to the provider.

## What is sent to the provider

Sent, only after the user presses the button: their words, the style and its description, instrument names and roles, measurements (loudness, peaks, tone balance, dynamics, overlap between instruments) and, for a revision, the current settings.

Never sent: audio, file names, folder names, the song name or the key of another provider.

Before the first use, the app shows the exact text it will send. Instrument names can be changed by the user and may contain anything, so they are treated as data. Whatever a model answers, it can only fill in the proposal.

Sending audio to a provider is outside this design. It would need its own decision and a separate, off-by-default choice.

## Provider adapters

```ts
interface AiProvider {
  id: string
  name: string
  needsKey: boolean              // false for a model running on this computer
  hosts: string[]                // the only addresses this adapter may contact
  listModels(key: string | null, signal: AbortSignal): Promise<Model[]>
  propose(request: { instructions: string; context: SongContext; schema: object; model: string },
          key: string | null, signal: AbortSignal): Promise<unknown>
}
```

`propose` returns `unknown` on purpose: the answer is untrusted until the engine has checked it. An adapter only translates between this interface and one provider. Prompts, retries, checks and wording are shared, so adding a provider means one new file and no change to the engine. Gemini, Claude and OpenAI are planned first. A local model such as Ollama fits the same interface.

## Keys

- Encrypted with Electron's `safeStorage`, which uses Windows' own data protection, and stored in the app's data folder. If encryption is unavailable, the key is kept in memory until the app closes. It is never saved as plain text.
- The interface can save, replace, test and delete a key. It cannot read one back.
- Keys never appear in logs, projects, reports, error messages or exports.
- Limit: Windows protects the key from other users of the computer, not from other programs running under the same account. The settings screen should say so.

## When something goes wrong

| Case | What happens |
|---|---|
| No key, no internet, refused key, usage limit | A plain message. Nothing is rendered. Automatic mode is unaffected |
| The answer fails the checks | One retry that includes the errors, then a plain message |
| The user stops | The request is cancelled and nothing is saved |

The app never switches modes by itself. Each request costs the user money, so nothing is sent without a click.

## Versions

Each version will record its mode and, for AI, the provider, the model and the accepted proposal. Rendering or changing it later needs no key, because the result is stored as an ordinary brief. Users can change mode between versions of the same song.

Automatic mode keeps its offline change requests with a fixed vocabulary. They are rules, not AI.

## What the AI phase must add

Five extensions. All add to the current code, and existing projects will still open.

1. **Engine, proposals:** requests can only arrive as text (`create` and `revise` in `service.py`). Add `proposal_schema`, `check_proposal` and `apply_proposal` beside them.
2. **Engine, brief:** it cannot hold specific operations. Add an optional list for each instrument, empty by default.
3. **Engine, song description:** reports contain levels but not tone balance or overlap. The engine already measures both. Add `describe`, which returns them without names of files or folders.
4. **Versions:** add mode and proposal details to `version.json`. Missing means automatic.
5. **App:** add `electron/ai/` (adapters, keys, shared request code), a settings screen and the mode choice. The pages' network block stays as it is. Only the AI code in the main process may connect, and only to the chosen adapter's `hosts`.

**Order:** engine changes first, tested with hand-written proposals and no AI. Then the app flow with a fake provider. Then one real provider, then the others.

**Done when**
- Automatic mode passes every current test with no key and no network.
- A test fails if the engine ever imports network or AI code.
- Invalid, extreme and hostile answers from a fake provider change nothing.
- A test reads every file and log the app writes and finds no key.
- A recorded request contains no audio, file name or folder name.
- An AI version renders again, identically, with the key deleted.
