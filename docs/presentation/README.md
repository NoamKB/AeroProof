# ReguAir staff review: presentation (2026-12-15)

ReguAir was called AeroProof until 2026-12-14 (decisions R24); the deck's file name keeps the old name.

A 20-minute review with the course staff: about 17 minutes planned, slides in English, the talk in Hebrew. The course brief asks to use the system, not watch slides, so the deck is short and a live assessment runs on the deployed system while the talk goes on.

## Files

| Path | In Git | What |
|---|---|---|
| `docs/presentation/aeroproof-presentation.html` | yes | The deck: one self-contained file (fonts, styles, script, data inside); works offline from `file://` |
| `docs/presentation/local/presenter-guide.md` | no | Hebrew presenter guide: timing, live-run steps, demo scenarios, fallbacks |
| `docs/presentation/local/manual-structure.png` | no | Screenshot of a real manual page for slide 4. Without it the slide shows a placeholder |
| `docs/presentation/local/demo-recording.mp4` | no | Backup recording of the demo, made at rehearsal |

`docs/presentation/local/` is git-ignored: real-manual content and the operator's name stay out of Git (decisions D1). Everything in the deck comes from the synthetic evaluation set, the repository and the recorded results.

## Using the deck

Open the HTML file in Chrome. Keys: `→` / `Space` next, `←` back, `1`–`9` jump to a slide, `E` opens the slide's first Explorer view, `Esc` (or a click outside it) closes it, `F` full screen. Clickable items carry a magenta tick and open the Explorer: a near-full-screen panel with a diagram, a real example or code. While it is open, slide keys are paused and `←` / `→` step the trace replay or move between the view's tabs. The `localhost:3080` links on slides 1 and 6 open the live app in a new tab. To print a PDF backup, use the browser's Print (one slide per landscape page; the Explorer is not printed).

Slides are plain HTML sections. Each Explorer view is an entry `V["id"]` in the script (title, optional tabs, HTML), opened by an element with `data-x="id"`; the trace data (C10 search ranks, per-turn tokens, replay steps) sit in `SEARCH1`, `TURNS` and `REPLAY`. Optional slide-1 introduction lines go in `CONTENT.intro` at the top of the script (empty: the introduction is spoken). The prompt files are inlined verbatim in the `prompt-files` JSON block; the fonts are at the end of the file.

## Design

- **Storyboard (9 slides):** each slide has a technical title and a one-line subtitle with its takeaway. 1 ReguAir — Aviation Compliance · 2 The Compliance Challenge: one requirement's evidence spread across manuals, then start the live run on `https://reguair.com` · 3 System Architecture & Data Flow · 4 RAG: Document Ingestion & Retrieval, shown as two separate groups (ingestion once per manual; retrieval on each tool call) · 5 Agentic RAG: Assessment Workflow ("The agent investigates. The API validates. The reviewer decides.") · 6 Live Demo: From Request to Findings (back to the run started after slide 2) · 7 Evaluation & Prompt Optimization · 8 Performance & Cost Optimization: prompt caching, $0.135 → $0.097 per requirement, with the Simple RAG comparison one click away · 9 Limitations & Future Improvements: current limitations, engineering tradeoffs, next steps (including regulatory-change monitoring, not built).
- **Look:** the app's approach-chart identity (`frontend/src/app/globals.css`): navy ink, IBM Plex Sans, annunciator lamp colours for statuses only. Slides 1, 6 and 9 are dark navy; the others use tinted surfaces instead of borders. Colour carries meaning throughout: magenta = the LLM proposes, blue = Python code in the API enforces, teal = the reviewer decides, indigo = data, slate = infrastructure. Each slide has a briefing strip like an approach plate's header. Slide 5's approach profile is the one bold visual: the agent descends to a "minimums" line, below which the API and the reviewer take over.
- **Explorer:** detail stays off the main slides. Each architecture component (callers, auth, data flows), each ingestion step (hybrid search with the real ranks of C10's first search and the RRF arithmetic), each agent step (the loop and its two exits, tool inputs and outputs, quote verification, an interactive status rule, review), a step-by-step replay of a real evaluation trace (case C10, `assess_v2` with caching, run 5), the agent-loop code, the prompts V1 → V2 as verbatim excerpts with the change marked (full files in a tab), prompt caching (growing context first; token accounting, code and real-manual numbers in tabs), the baseline comparison and the full result tables. Illustrative items are labelled as such.
- **Claims:** every number is taken from `evals/results/`, `docs/decisions.md` (A25, A27, A28), `docs/implementation-plan.md` or the Langfuse evaluation traces. The deck never claims the agent is more accurate than Simple RAG: both scored 15/15 on 15 synthetic cases. Production cache use stays "pending" until a production trace shows cache reads.

## Build and check plan

1. Write the deck (slides in HTML, drill-down content in one `CONTENT` object, vanilla JS/CSS, no network requests).
2. Inline the IBM Plex fonts from the app's own build and the prompt files from `ai-worker/prompts/` verbatim.
3. Check in a browser: layout at 1280×720 and 1920×1080, keyboard navigation, every Explorer view and tab (nothing clipped or scrolling except the full prompt files), the prompt excerpts against the files, the trace replay, offline (no request leaves the page), print.
4. Write the Hebrew presenter guide (git-ignored) and check its right-to-left rendering.
