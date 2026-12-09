# Creator Video Studio guide

## Start and configure

Install the dependencies in [README.md](README.md), then use **Start Studio.cmd** or run Uvicorn. Open http://127.0.0.1:8765. The launcher uses the project virtual environment. Keep keys in ignored `.env`; never paste them into the browser or commit them.

## Write a creator-led script

Open **Script Writer** and fill the quick brief in about 30–40 seconds. Only the brief is required. Add guidelines or up to three sample video links if available, choose a script type or let the writer recommend one, and select length/language. Additional audience, proof, brand and engine settings stay collapsed:

- Short: 35–60 words with an immediate hook.
- Mid: 140–170 words with regular visual pacing cues.
- Long: 1,500–1,800 words with 3–5 sections and one action near the end.

By default NVIDIA Nemotron researches similar concepts using public videos with at least 100,000 verified observed views. If no qualifying evidence is available, the researched job stops with a clear message. Uncheck the research option to generate directly from your brief. **Find 4 hooks + concepts** produces four original options. Each has an editable opening, concept and payoff. Choose one to build the script; that exact opening is preserved through later refinements.

NVIDIA Nemotron 3.5 Super is the default when the NVIDIA writer key is configured. Mistral Large 4 is available when its NVIDIA key is configured as `MISTRAL_API_KEY`. Groq GPT-OSS 120B is an independent alternative using `GROQ_API_KEY`; choose a free-plan Groq account and respect its quotas. NVIDIA GPT-OSS remains available. Select the engine under **Audience, proof & more options**. Nemotron, Mistral, Groq and OpenAI each analyze references with their selected connection. The remaining writers use Muse research. The active writer uses a draft, mechanical critique and editor pass, followed by deterministic checks. Reasoning stays enabled. NVIDIA calls have a 180-second deadline with one bounded connection retry; Groq calls have a 90-second deadline and retain saved work if account limits are reached. A full research-and-writing run takes longer than the intake. Failed jobs retain completed drafts. Existing ratings remain available on saved work; rejected output is not presented as approved.

Scripts appear in one expanding text area. Copy, edit, save or export the text. **Suggest changes** creates a new revision using your edited draft and instructions, preserving the original. Manual edits invalidate the displayed approval until reviewed again.

The creator reference desk prioritizes emotional recognition, watchable progression, shareable observations, honest curiosity payoffs and relevant product integration. Principles and applications are passed into generation, and the selected cards appear under **References applied**. Official platform guidance, book summaries and original editorial heuristics are identified separately. References guide inference; they do not fine-tune weights or establish a guarantee of virality. Product claims must come from supplied facts; no fabricated personal routines or results.

Local writing is available with optional local dependencies and downloaded models. Hugging Face writing requires explicit credit-use opt-in. Hosted engines send brief/reference context to the selected provider and are subject to account limits.

## Review a video

Upload an MP4 up to 20 MB through **Video review**. NVIDIA Nemotron receives visual frames, a speech transcript and measurements from actual decoded audio, including delivery levels and quiet sections. The vision model does not natively hear raw sound. Missing audio or transcription is clearly flagged, while available waveform evidence survives transcription failure. Jobs run in the background and report failures explicitly. Scores are uncalibrated editorial estimates, not measured probabilities of virality or sales.

Previously saved reports can be reopened and exported. The separate **AI video review** card on saved reports supports NVIDIA Nemotron and optional Gemma. Model outages do not produce invented scores.

## Research and experiments

Studio searches accessible YouTube, TikTok and Instagram videos and ranks qualifying results by observed view count. Only public metadata snapshots showing at least 100,000 views qualify. View counts and observation dates appear under **Sources, view counts & research notes**. Whisper transcribes actual speech; the selected research engine examines timestamped evidence and reference principles to propose conditional mechanisms. Private, inaccessible, below-threshold or unknown-count sources are skipped. Uploaded samples cannot prove public reach. Observed views do not establish why a clip succeeded.

Record your own experiments with dates, variants, exposure, audience and outcomes. Kumo's optional estimate requires comparable real account history; it remains distinct from the editorial score.

## Prepared Whisper module

NVIDIA Riva Whisper Large V3 is installed for future explicit use. It is not connected to automatic research or writing. See [RIVA_SETUP.md](RIVA_SETUP.md).

## Saved data and diagnostics

Ignored `results/` contains uploads, scripts, research and reports. Ignored `cache/` contains optional model files and SDK examples. `.env` holds local credentials. Keep these when updating source code. Run the Studio unit tests and browser checks described in README.md when changing workflows.

The audio/cognitive audit pipeline and model configuration are described in README.md. Attention estimates below 70 trigger one rewrite and an audit PDF with a hard three-page limit.
