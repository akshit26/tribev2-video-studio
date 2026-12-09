# Creator Video Studio

Creator-led scriptwriting, reference research and NVIDIA audio-visual video review.

Use Python 3.11+, install FFmpeg, then:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[studio,riva,test]"
.venv/Scripts/python.exe -m uvicorn studio_server:app --host 127.0.0.1 --port 8765
```

Open http://127.0.0.1:8765/writer. Copy `.env.example` to `.env` and configure server-side credentials locally. Never commit keys or private uploads.

The writer starts with a brief designed to take about 30–40 seconds: one required prompt, optional guidelines and sample links, a script type (or recommendation), length and language. Detailed audience, proof, brand and engine settings stay under More options. The selected research engine checks similar public videos first; only metadata with at least 100,000 observed views qualifies, and source URLs, counts and observation dates remain inspectable. Missing or inaccessible qualifying evidence stops a researched job with a clear error. Uncheck the research option to write directly from the supplied brief.

NVIDIA Nemotron 3.5 Super is the default writer and reference-analysis model when the NVIDIA writer key is configured. Studio runs it through the NVIDIA hosted endpoint. Mistral Large 4 is available when `MISTRAL_API_KEY` contains a NVIDIA key with access to `mistralai/mistral-large-4-1t-a52b`. Groq's `openai/gpt-oss-120b` is the independent backup when `GROQ_API_KEY` is configured; it uses Groq's own endpoint and free-plan quotas. Otherwise NVIDIA GPT-OSS remains available. Choosing Mistral or Groq selects that engine for source analysis as well as writing; Nemotron and OpenAI each use their selected model for research, and the remaining writers retain Muse research. Provider names remain visible and models are never silently substituted. Mistral's script stages use low reasoning to reserve room for the requested output; reference analysis uses medium. `MISTRAL_REASONING_EFFORT=medium` or `high` overrides this. Groq uses JSON mode, hidden reasoning, a bounded output budget and a 90-second deadline without automatic resubmission. Keys stay in the ignored local `.env`; never include them in source or logs.

The first generation produces exactly four original hook-and-concept options, with recommended script types. Refine the hook, concept or payoff before selecting one. The chosen opening is kept verbatim through the draft, mechanical self-critique, editor and later refinements. Short, mid and long scripts appear in one editable, automatically expanding text area. Existing ratings remain separate from deterministic approval checks; no fabricated score is displayed. Failed stages retain completed drafts for review. Archived scripts with three interchangeable openings remain supported.

The Mistral editor reserves a 16,384-token output allowance, including reasoning, and receives one JSON schema for the chosen workflow. Smaller Mistral stages that are cut off can recover once with that allowance. Provider cutoffs are shown as **Generation interrupted**, preserving the draft for retry, rather than telling the creator to shorten a correctly sized script. Hook review rejects empty templates and duplicate openings; sparse dry-hair briefs receive four distinct audience conflicts rather than invented ingredient or performance stories.

Reasoning remains enabled. NVIDIA GPT-OSS and Fast Nemotron short/mid drafts use medium effort by default; their long drafts and cognitive simulation retain high effort. GPT-OSS uses the same model and credential for hooks, critique and editing, with low reasoning and a buffered response for the final copy edit. Set `SCRIPT_DRAFT_REASONING_EFFORT=medium` or `high` to override writing effort, including that editor pass. Other writing calls stream through the shared transport with progress heartbeats every 15 seconds. Each API call has a 180-second deadline, including one fresh-client retry for a transient connection failure or HTTP 500/502. A disconnected GPT-OSS stream uses a buffered response on its one retry. Total pipeline time can exceed 180 seconds. NVIDIA availability and reasoning latency still affect completion time.

GPT-OSS requests respect NVIDIA's documented 4,096-token output ceiling, including reasoning, instead of requesting at least 32,768 tokens for every stage. Interrupted streams recover once within the same deadline; incomplete output is retained for review and never treated as approved. Very long output can exceed the provider's ceiling. NVIDIA's developer endpoints provide free prototyping access subject to availability and rate limits; they are not an unlimited production service. See the [GPT-OSS API reference](https://docs.api.nvidia.com/nim/reference/openai-gpt-oss-20b-infer) and [NVIDIA access FAQ](https://docs.api.nvidia.com/nim/docs/product).

The creator reference desk combines book principles, platform guidance and identified editorial heuristics. A cached sparse-vector lookup selects at most two relevant personas from [SCRIPT_PERSONAS.md](SCRIPT_PERSONAS.md). References guide prompts; they do not train model weights. Provide verified product facts and authentic creator experience. Hook options stay under 12 spoken words and may use two short natural beats; short hooks cannot ask questions. Scripts retain at least three physical B-roll cues and visual pacing cues every two to three sentences. Instructions prohibit invented routines, unsupported results, anti-selling and robotic CTAs.

Video review extracts sampled frames and mono 16-bit audio concurrently. Whisper supplies transcript, word timings, WPM and speech-free gaps longer than one second. The actual decoded waveform supplies sound levels, quiet sections and bounded delivery measurements even if transcription fails. Nemotron 3.5 VL receives actual JPEG pixels plus the speech and audio measurements in one unified review; the vision model does not natively hear the MP4 soundtrack. WPM uses the full video duration, including any trailing silence. Missing evidence is explicitly flagged. The dashboard displays attention estimate, arousal state and WPM. Estimates are editorial simulations, not measured emotion, retention or conversion.

An attention score below 70 triggers a three-stage revision and an automatic PDF audit capped at three pages. The PDF contains critique, exact-timestamp FFmpeg screenshots and a side-by-side transcript/revision comparison. Revisions that fail checks remain flagged. Source-video metrics describe the uploaded clip, not the revised script.

Audio uses `GROQ_API_KEY` when configured, otherwise an existing cached Faster Whisper model on CPU. Transcription does not download new models automatically. Missing audio is reported explicitly. Optional NVIDIA Riva Whisper setup is documented in [RIVA_SETUP.md](RIVA_SETUP.md); it is prepared separately and is not automatically invoked by the writer. `COGNITIVE_API_KEY` optionally overrides the NVIDIA key. Raw-frame reviews use Nemotron 3.5 VL; the Ultra override is retained only for legacy text-observation callers.

NVIDIA skills were installed with `npx skills add nvidia/skills --skill <name> --agent codex --yes` for `nemotron-customize`, `rag-blueprint` and `accelerated-computing-cudf`. Their guidance informs integration choices; the app does not deploy NVIDIA's training stack or full RAG Blueprint. This small workload does not require cuDF. See [ARCHITECTURE.md](ARCHITECTURE.md) for contracts and limitations.

Optional local tools: `pip install -e ".[local]"`. No new local reasoning models are required. Saved work, uploads, secrets and model caches are ignored. Existing license and notices remain in LICENSE.

Validation:

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests
```

Browser checks live in `tests/check_*_browser.py` and require the server on port 8765.
