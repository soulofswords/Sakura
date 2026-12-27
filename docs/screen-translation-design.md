# Screen translation overlay (option A)

Status: design v3, awaiting approval. Scope: Windows Companion (Python app). Phone later.

## What it does

A **Translate** button in Companion. While a Japanese, Korean or Chinese manga/manhwa/manhua
page is open in any viewer, English replaces the bubbles **in place, like Google Translate's
image mode** — but continuous: scroll, stop, and 2 seconds later the newly visible bubbles are
English, the ones already read stay as they are, and nothing has to be re-shot.

Rules the user set: **nothing is kept**, **the whole screen is never captured**, and the vision
model is not fed a full-screen screenshot.

## The finding that shapes this

`ocr.py` already runs **Windows OCR offline**, and it already carries what option A needs most:
word boxes in source pixels (`locate()` maps them back through `_decoder_payload`'s scale) and a
language switch. So the default path does not need a vision model at all:

- OCR the reader window locally → text plus real boxes, no network, no image leaves the machine;
- translate the **extracted text only** — an ordinary text request, not a screenshot;
- draw the English into those exact boxes.

That is better than Google's own image mode on three counts: the boxes are measured rather than
guessed, the original never leaves the device unless the fallback is used, and it updates itself
as you scroll instead of needing a fresh photo.

**Constraint found on this machine:** Windows OCR has `en-GB`, `en-US`, `ja` installed. Japanese
works today; Korean and Chinese need their language packs added in Settings → Language. Until
then those two use the vision fallback. (Adding a pack is a one-time install, not code.)

### Pipeline

| Step | Japanese (pack installed) | Korean / Chinese (or OCR finds nothing) |
|---|---|---|
| Read | `ocr.py`, ~100 ms, offline | vision model, reader window only, native pixels |
| Boxes | measured word/line boxes | model-reported boxes, normalised 0-1 |
| Translate | text-only request | same model call returns English |
| Cost | negligible, no upload | one image of the window, not the screen |

Either way the picture of the page is never written to disk and the result is RAM-only.

## Rule 1 — the reader's window is captured, never the desktop

`screen_snapshot()` grabs the whole desktop and shrinks it to 1600x1200, which destroys small
lettering and is the exact thing we were told not to do. Reading mode instead targets **one
window**:

- Pressing Translate starts a 3 second countdown — click your manga window. Whatever is
  foreground when it ends is the target; Sakura's own window is rejected.
- Captured with `PrintWindow(PW_RENDERFULLCONTENT)` through the pywin32 already in `venv`, at
  native size, downscaled only above 2560 px.
- Falls back to `BitBlt` of that window's rect if a GPU-composited viewer returns black, and says
  so once rather than drawing nothing.
- The handle lives in memory for the session and is dropped on stop.

Because the desktop is never captured, the overlay cannot appear in its own input and the reader
may sit underneath the overlay and still be read correctly. The `WDA_EXCLUDEFROMCAPTURE`
workaround from v1 is not needed and is dropped.

## Rule 2 — nothing survives

| Layer | Kept where | Lifetime |
|---|---|---|
| Captured frame | one in-memory image | dropped as soon as the step returns |
| Bubble text and English | JavaScript array in the page | cleared on stop, page turn and exit |
| Window handle, frame hash | memory | cleared on stop |

- **No files.** No screenshots, cache, thumbnails, transcripts or JSON on disk, ever.
- **No memory.** It must not go through `/api/chat`, which is where `screen-memory.js` sends
  frames today and where screen observations become durable notes. The overlay gets its own
  endpoint that never touches conversation memory, personas, the relationship store or the
  agent's notes.
- **No history.** Nothing is written where the Agent panel or the transcript can read it back.
- **No content in logs.** Failures log an error code and a size, never the image or the text.
- Hard cap on the in-memory map so a long session cannot grow without bound.

## How it works

1. **Watch.** Reading mode expands the window to full screen, stays transparent and switches to
   click-through (`WindowTransparentForInput`, `desktop.py:952`), so the viewer keeps scrolling
   underneath. A cheap hash of the target window is taken every 400 ms; when it changes a 2 s
   quiet timer starts and the pipeline runs once the scrolling stops.
2. **Match.** Lines are matched to the previous pass by text hash plus vertical drift. Matched
   ones are repositioned with no model or OCR cost; only unseen text is read again. A large
   change (page turn, zoom, chapter switch) clears the overlay and starts fresh.
3. **Draw.** `static/js/translate-overlay.js` draws one plate per bubble over the source text,
   background sampled from the pixels around it, body text auto-shrunk to fit — Google's look,
   fitted to the page instead of a hard black box. New plates fade in; existing ones stay put.
   Hold to peek at the original art; release to restore.
4. **Stop.** The button, Esc, or closing reading mode restores window size, click-through, and
   drops every frame, line and handle.

## The risk that matters

Windows OCR is fast and gives real boxes, but manga lettering — bold, outlined, vertical, often
over texture — is harder than a scanned page. Expect misses on Japanese. The design therefore
never depends on OCR succeeding: whatever OCR cannot read falls through to the vision model for
that pass, and if more than half the bubbles fail, the session says once that this page needs the
vision fallback and stays on it for that page.

## Decisions taken

- Overlay lives in Sakura's existing WebEngine page, not a second native window: it reuses the
  transparent, always-on-top, click-through and placement code that already exists.
- OCR first where a language pack exists, vision fallback elsewhere; provider stays whatever is
  configured.
- 2 s debounce and frame hashing mean idle pages cost nothing.

## Not in this change

- Phone (Unity client) — later, same endpoint.
- Reading aloud, selection, dictionary or furigana.
- Anything other than JP/KR/ZH comic text.
- Keeping any record of what was read.
