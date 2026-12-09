# Studio setup and verification — 11 November 2026

Studio is running at http://127.0.0.1:8765/writer. The configured default for new scripts and source analysis is NVIDIA Nemotron 3.5 Super VL 120B A12B through the NVIDIA hosted endpoint. Video review also uses this model. Existing saved jobs retain their engine selection. Optional local GPU workers are separate from this hosted setup.

| Check | Observed result |
| --- | --- |
| Automated suite | All 452 tests passed. |
| Edge browser workflows | All eight passed, including writer, quick brief, multi-format revisions, actor/critic, brand feedback, cognitive review, saved PDF/report and optional model review. Generation calls in browser fixtures are simulated. |
| Installation | Wheel built and installed into a temporary folder. Both pages, writer assets and research configuration loaded outside the source checkout. Dependency consistency check passed. |
| Live NVIDIA writer | Four reviewed hook options for a single-sock adoption kit. The first run lost its connection during critique. After the transport fix, the retry reused the draft and finished critique and editing. The final script preserved the selected opening and showed the sock being named and placed in its sleeve. Studio marked it ready. |
| Live video upload and retry | A generated five-second test pattern with a tone completed through the running server on retry. Speech measurement reported zero words. The triggered three-page audit PDF opened and downloaded. The suggested rewrite did not pass its editorial checks and remained flagged. |
| Verified public-video discovery | The kitchen-gadget search returned zero qualifying public clips. No verified-research script was produced from that query. The browser test confirmed that generation stops in this mode and that explicitly disabling research permits brief-only writing. |
| Optional local GPU workflows | Restored the missing media helper imported by the local workers. Telugu, Tamil and Hindi speech probes did not complete within the GPU temperature limits. The brand-model probe also stopped when the GPU did not cool in time. These local paths remain unverified on this machine. |

The test run also identified punctuation-only ASR output counted as speech. Studio now excludes such tokens. The NVIDIA transport handles the raw TLS disconnect seen in the live writer, with one bounded retry. Nothing was published. No credentials are included in this report.

## Follow-up verification

The kitchen-gadget search failure was reproduced and fixed. Recovery now searches a short product phrase, extracts candidate IDs from public Shorts result cards and verifies each video separately. Studio uses yt-dlp 2026.10.26 with its supported JavaScript components and Deno. Long-form popularity results, search snippets and videos with unverifiable views do not count as evidence.

The live app completed research job 5bd0c876c33c4764aa9fa5ef86948ffb using NVIDIA Nemotron. The saved report contains three verified sources and five cited rules. The writer's normal input validator accepted three sources and selected three rules for its bounded context. A separate live hook-generation call was not submitted because automatic approval review reached its usage limit. Source analysis now uses direct JSON output and can repair a malformed answer once, with the same citation checks.

All 455 automated tests passed. The quick-brief Edge check passed. The configured hosted speech path transcribed Telugu, Tamil and Hindi fixtures. Their normalized character-sequence similarities against the supplied reference text were 0.81, 0.92 and 0.99 respectively. These are single-clip checks. A cached small CPU model produced damaged Telugu text; damaged transcripts are now rejected before scoring.

The optional local GPU path remains limited by hardware headroom. Reducing the speech model did not prevent thermal stops, and partial GPU offload for brand analysis left only 0.6 GB of available RAM. Neither experimental setting was retained as a default. Local speech checks for cooling before additional inference windows instead of delaying publication of already decoded segments. The existing temperature and memory cutoffs remain active.

Upstream references: [yt-dlp JavaScript support](https://github.com/yt-dlp/yt-dlp/wiki/EJS), [NVIDIA Nemotron model card](https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16), [CTranslate2 performance guidance](https://opennmt.net/CTranslate2/performance.html).
