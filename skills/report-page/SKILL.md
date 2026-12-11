---
name: report-page
description: Turn research, a plan, an analysis or a status update into one clean HTML page a busy person can scan in a minute. Bottom line up front, Minto pyramid structure, reading time shown. Writes with web-writing, cleans with unslop and zinsser-english-style, builds from the bundled template, then publishes. Use for /report-page, any report, research write-up, plan, comparison, audit or findings page meant for a person to read.
disable-model-invocation: true
---

# report-page

One job: put findings on a page a tired reader understands in a minute. The page is built HTML, never markdown shown in a viewer.

Default publish target, for every repo and every agent: **`https://yeoux.net`** through **`yeoshare`**. The hub runs 100% on Rat Stack via **`sf-companion`**. Explorations, quick HTML drafts (including pstack HTML drafts) and wireframes go up as plain standalone HTML, exactly as written, without Rat Stack styling or template wrapping. A formal report builds from `template.html`, and `sf-companion` auto-styles plain `--report` uploads with the Rat Stack header and theme as a safety net. Two exceptions: HT Product Lead / Hypertask agents may use `hypertask.app` and Hypertask's own surfaces, and a repo that already has an established client-facing portal keeps that portal (for example Funeral Prints on `crolab.org`).

Prior art: pstack `technical-writing` covers doc modes and `unslop` cuts AI tells; neither builds and publishes a scannable HTML page. This skill adds that page and its template.

## Save the reader's time: BLUF and the Minto pyramid

The reader should be able to stop after any layer and still have what they need. Structure every page as a pyramid (Barbara Minto, "The Pyramid Principle") with the bottom line up front (BLUF, the US military briefing rule).

1. **Bottom line.** Put the one-sentence answer and the reader's action (or "no action needed") in the top callout. A reader who stops here has the decision.
2. **Key points.** Two to four reasons support the bottom line, without overlap or gaps (Minto's MECE: mutually exclusive, collectively exhaustive). Each becomes a one-sentence section heading. A reader who stops here knows why.
3. **Evidence (the base).** Numbers, sources, examples and method under each key point. Only the reader who doubts a point reads this layer.

Rules that follow from the pyramid:
- **Answer first, then reasons, then evidence.** Never build up to the conclusion.
- **Headings are statements, not topics.** "Claude Code videos get 17x normal views", not "Video demand".
- **Every item supports the layer above it.** Anything that doesn't is cut or moved to the method section.
- **If context is needed, keep it to SCQA in two lines max** (Situation, Complication, Question, Answer), placed after the bottom line, never before it.
- **Show the time cost.** Put the reading time next to the date ("2 min read", at about 200 words a minute), and keep most pages under 3 minutes.

## Steps

1. **Find the bottom line.** Write the one-sentence answer and the one action before anything else. If you can't, the research isn't done.
2. **Build the pyramid.** Pick 2 to 4 key points that prove it. Give at most 3 top items section headings. Put other items in one short table or omit them. Method and evidence go last.
3. **Write with `../web-writing/SKILL.md`** (read it, the Skill tool refuses a hidden skill). Conclusion first, about half the words of a normal draft, one idea per paragraph, bold keywords, plain headings, no hype.
4. **Clean with pstack `unslop`**, then **`../zinsser-english-style/SKILL.md`**, read with the Read tool. Use `../schneider-deutsch-stil/SKILL.md` instead for a German page.
5. **Build the page.** A formal report builds from `template.html` in this folder. Match [yeoux.net](https://yeoux.net) explorations (Rat Stack): inline rat-site.css in `<style>` (never link hashed /assets/ CSS), keep the Software Factory Companion header, then one `<main>`.
   - BLUF in a div.callout at the top (accent left border).
   - Sections use `h2` / `h3` / `p` / `ul`; proof lines use p.meta.
   - Every table sits in `<div class="table-wrapper">`; wide tables also `table-wide`. Put `data-label` on each `td` from its column header for phone layout.
   - Optional warning: another div.callout. Method last, two or three sentences.
   A quick HTML draft, an exploration or a wireframe needs none of this: upload the standalone file as written.
6. **Images inline.** Shrink to about 640px wide JPEG, then embed as base64 so the page is one file. Look at every image yourself before it goes on the page.
7. **Publish to `https://yeoux.net` with `yeoshare`**, the default hub for every repo and agent, running on Rat Stack via `sf-companion`:
   - Explorations and quick HTML drafts: `yeoshare --project <repo> --title "<Title>" <file.html>`
   - Formal reports: `yeoshare --report --project <repo> --title "<Title>" <file.html>` (build from `template.html`; `sf-companion` auto-styles plain uploads as a safety net)
   - Wireframes: `yeoshare --wireframe --project <repo> --title "<Title>" <file.html>`
   Exceptions only: HT Product Lead / Hypertask agents may use `hypertask.app` and Hypertask's own surfaces, and a repo with an established client-facing portal keeps it (Funeral Prints on `crolab.org`). Never leave the page as a local `.html` path, a localhost preview or a throwaway pages site.
   Then open the printed URL and check: it loads, images show, it reads well at phone width, dark mode works.

## Rules

- **The page answers a question.** The first screen tells the reader what to do or believe. No intro, no "this report covers".
- **Evidence is a link, not a paragraph.** One number plus a source link beats three sentences of caveats. Keep caveats that change the decision; cut the rest.
- **No internal notes for the writer.** Leave out quota counts, file paths, tool names, "nothing was posted" disclaimers and process logs unless the reader needs them to act.
- **Links are full URLs** on the visible text that names the thing ("See it", the video title, the ticket title), never bare ids.
- **No secrets, tokens or private customer data** on the page.
- **Phone first:** Rat grid side margins, horizontal scroll inside .table-wrapper, stacked rows via `data-label` on `td` (not `hide-mobile`).

## Final check

- Does the top callout alone tell the reader what to do? (BLUF)
- Does each key point support the bottom line, without overlap? (Minto)
- Are the headings statements a reader could quote back?
- Is the reading time shown, and under 3 minutes?
- Could you cut another 20% without losing a decision?
- Does reading only headings, bold words and first lines still give the whole story?
- Is every number sourced and every link working?
