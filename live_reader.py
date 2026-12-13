"""Frame-by-frame translation of one window. Every new frame is read and drawn over it, and nothing is kept."""
import io
import os
import threading
import time

import ocr
import screen_reader

MAX_LINES = 80
MAX_CACHE = 400
MAX_FRAME_BYTES = 4_000_000
MAX_FRAME_EDGE = 4000
READER_LANGUAGES = ("ja", "ko", "zh-Hans-CN", "zh-Hant-TW")


def _image_size(data):
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:
        return 0, 0


import re

_CJK_RUN = "\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef"
_CJK = re.compile("[" + _CJK_RUN + "]")
_SPACED = re.compile(r"(?<=[" + _CJK_RUN + r"])\s+(?=[" + _CJK_RUN + r"])")


def _compact(text):
    """Windows OCR splits Japanese and Korean into spaced characters; glue them back together."""
    text = " ".join(str(text or "").split())
    for _ in range(12):
        glued = _SPACED.sub("", text)
        if glued == text:
            break
        text = glued
    return text


def _needs_translation(text):
    """Skip lines that are already English, a URL or a UI label; the overlay must not cover them."""
    compact = _compact(text)
    letters = [char for char in compact if not char.isspace()]
    if len(letters) < 2:
        return False
    cjk = len(_CJK.findall(compact))
    return cjk >= 2 and cjk >= len(letters) * 0.3


def _cache_key(text):
    """OCR jitters the spaces between glyphs, so the same sentence must not cost a second request."""
    compact = str(text or "")
    letters = [character for character in compact if not character.isspace()]
    if not letters:
        return compact
    cjk = len(_CJK.findall(compact))
    return "".join(letters) if cjk >= len(letters) * 0.3 else compact


def _group(lines):
    """One bubble often arrives as several OCR lines; a single plate per bubble reads better."""
    groups = []
    for line in sorted(lines, key=lambda row: (row["box"][1], row["box"][0])):
        x, y, w, h = [int(value) for value in line["box"]]
        merged = False
        for group in groups:
            gx, gy, gw, gh = group["box"]
            gap = y - (gy + gh)
            overlap = min(gx + gw, x + w) - max(gx, x)
            v_overlap = min(gy + gh, y + h) - max(gy, y)
            same_line = v_overlap >= min(gh, h) * 0.5 and overlap > 0
            stacked = gap <= max(18, h * 2) and (overlap >= min(w, gw) * 0.12
                                                  or min(w, gw) <= max(w, gw) * 0.55)
            if same_line or stacked:
                # Japanese, Korean and Chinese do not space their words: joining a wrapped
                # line with a space leaves "会 う" that the model reads as two words.
                group["text"] = _compact(group["text"] + " " + line["text"])
                left, top = min(gx, x), min(gy, y)
                group["box"] = [left, top, max(gx + gw, x + w) - left, max(gy + gh, y + h) - top]
                merged = True
                break
        if not merged:
            groups.append({"text": line["text"], "box": [x, y, w, h]})
    return groups


def comic_regions(data):
    """Find bounded light speech bubbles and enlarge their ink for vision."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
    with Image.open(io.BytesIO(data)) as source:
        image = source.convert("RGB")
    width, height = image.size
    factor = max(2, (max(width, height) + 639) // 640)
    small = image.convert("L").resize((max(1, width // factor), max(1, height // factor)))
    mask = small.point(lambda value: 255 if value >= 224 else 0)
    candidates = []
    step = max(5, 20 // factor)
    for y in range(step, mask.height - step, step):
        for x in range(step, mask.width - step, step):
            if mask.getpixel((x, y)) != 255:
                continue
            ImageDraw.floodfill(mask, (x, y), 127)
            bounds = mask.point(lambda value: 255 if value == 127 else 0)
            left, top, right, bottom = bounds.getbbox()
            area = (right - left) * (bottom - top)
            component = bounds.crop((left, top, right, bottom))
            mask.paste(0, (left, top, right, bottom), component)
            if (right-left < 35 / factor or bottom-top < 35 / factor
                    or right-left > 350 / factor or bottom-top > 460 / factor
                    or min(left, top, mask.width-right, mask.height-bottom) < max(3, 10 / factor)
                    or area < (48 / factor) ** 2):
                continue
            # A viewport may clip a white box flush against browser chrome. For a
            # straight top edge, require black ink immediately above it (its border).
            edge = component.crop((0, 0, component.width, 1)).histogram()
            if edge[255] > component.width * .75:
                above = image.crop((left*factor, top*factor-7, right*factor, top*factor)).convert("L")
                if sum(above.histogram()[:100]) < above.width * 1.2:
                    continue
            region = image.crop((left*factor, top*factor, right*factor, bottom*factor))
            gray = region.convert("L")
            # Center ink must be present. Blank highlights and background rectangles are common.
            w, h = region.size
            inside = gray.crop((w//5, h//6, w-w//5, h-h//6))
            histogram = inside.histogram()
            darkness = sum(histogram[:105]) / (inside.width * inside.height)
            bright = sum(histogram[237:]) / (inside.width * inside.height)
            if not .014 <= darkness <= .36 or bright < .66:
                continue
            # Fill the glyph holes inside the light component while removing nearby art.
            shape = ImageOps.expand(component, border=1)
            ImageDraw.floodfill(shape, (0, 0), 127)
            shape = shape.point(lambda value: 0 if value == 127 else 255)
            shape = shape.crop((1, 1, shape.width-1, shape.height-1)).resize(region.size, Image.Resampling.NEAREST)
            shape = shape.filter(ImageFilter.MinFilter(7))
            ink = ImageChops.multiply(shape, gray.point(lambda value: 255 if value < 92 else 0))
            glyphs = ink.getbbox()
            if not glyphs:
                continue
            gx, gy, gr, gb = glyphs
            pad = 9
            crop_box = (max(0, gx-pad), max(0, gy-pad), min(w, gr+pad), min(h, gb+pad))
            crop = Image.composite(region, Image.new("RGB", region.size, "white"), shape).crop(crop_box)
            box = (left*factor+gx, top*factor+gy, gr-gx, gb-gy)
            candidates.append((bright + min(darkness,.15) + (w*h)**.5 / 720, box, crop))
    for _, box, crop in sorted(candidates, key=lambda item: -item[0])[:4]:
        scale = min(4, max(1, 640 / max(crop.size)))
        yield box, crop.resize(tuple(round(edge*scale) for edge in crop.size), Image.Resampling.LANCZOS)


def _thumbnail_hash(data):
    """A cheap change signal: forty by forty pixels is enough to notice a new page."""
    try:
        import hashlib
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            tiny = image.convert("L").resize((40, 40))
        return hashlib.blake2b(tiny.tobytes(), digest_size=8).hexdigest()
    except Exception:
        return screen_reader.frame_hash(data)


class LiveReader:
    """Reads the picked window over and over and keeps an overlay in step with it."""

    INTERVAL = 0.28
    SETTLE = 0.3

    def __init__(self):
        self.translate_lines = None
        self.read_comic = None
        self._lock = threading.RLock()
        self._thread = None
        self._running = False
        self.overlay = None
        self.handle = 0
        self.language = ""
        self.reader = ""
        self.rows = []
        self.cache = {}
        self.error = ""
        self.frames = 0
        self.updates = 0
        self.last_update = 0.0
        self._signature = ""
        self.vision_cache = {}

    def pick_language(self, preferred=""):
        for language in ([preferred] if preferred else []) + list(READER_LANGUAGES):
            if language and ocr.supports(language):
                return language
        return ""

    def start(self, handle=0, language=""):
        """Begin watching one window. The handle stays in RAM and is dropped by stop()."""
        self.stop()
        chosen = int(handle or 0)
        if not chosen:
            # The panel presses Start while Sakura itself is in front, so the last picked
            # window is the only honest default. Never fall back to the foreground window.
            import screen_translation
            chosen = int(getattr(screen_translation.session, "handle", 0) or 0)
        if not chosen or not any(window["handle"] == chosen
                                 for window in screen_reader.list_windows(os.getpid())["windows"]):
            return {"error": "Pick an open reader window first."}
        info = screen_reader.describe(chosen)
        if not info["width"]:
            return {"error": "That window cannot be read. Try another one."}
        self.language = self.pick_language(language)
        if not self.language and not self.read_comic:
            return {"error": "Select a vision model or install a Windows OCR language pack.", "reason": "no-pack"}
        from overlay_window import OverlayWindow
        self.handle = chosen
        self._signature = ""
        self.error = ""
        self.frames = 0
        self.updates = 0
        self.overlay = OverlayWindow(chosen).start()
        self._running = True
        self._thread = threading.Thread(target=self._loop, args=(self.overlay,), daemon=True)
        self._thread.start()
        return {"ok": True, **info, "language": self.language}

    def _loop(self, overlay):
        while self._running and self.overlay is overlay:
            started = time.monotonic()
            try:
                self._tick(overlay)
            except Exception as exc:
                with self._lock:
                    if self.overlay is overlay:
                        self.error = str(exc)[:160] or exc.__class__.__name__
            time.sleep(max(0.05, self.INTERVAL - (time.monotonic() - started)))

    def _tick(self, overlay):
        handle = overlay.target
        info = screen_reader.describe(handle)
        if not info["width"]:
            if self.overlay is overlay:
                self.stop()
                with self._lock:
                    self.error = "The reader window closed."
            return
        data = screen_reader.capture(handle)
        if not data:
            with self._lock:
                if self.overlay is overlay:
                    self.error = "Waiting for a readable frame. Bring the reader window into view."
            return
        signature = _thumbnail_hash(data)
        if signature == self._signature:
            return
        overlay.set_content([], (info["width"], info["height"]))
        time.sleep(self.SETTLE)
        if not self._running or self.overlay is not overlay:
            return
        stable = screen_reader.capture(handle)
        if not stable or _thumbnail_hash(stable) != signature:
            return
        data = stable
        self._signature = signature
        self.frames += 1
        rows, reader, boxes = self._read(data, overlay)
        if not self._running or self.overlay is not overlay:
            return
        latest = screen_reader.capture(handle)
        if not latest or _thumbnail_hash(latest) != signature:
            self._signature = ""
            return
        image_w, image_h = _image_size(data)
        with self._lock:
            self.debug = "capture %dx%d rows %d" % (image_w, image_h, len(rows))
            self.rows = rows
            self.reader = reader
            self.updates += 1
            self.last_update = time.monotonic()
            self.error = ""
        if overlay:
            scale_x = (info["width"] / image_w) if image_w else 1.0
            scale_y = (info["height"] / image_h) if image_h else 1.0
            drawn = []
            for row in rows:
                box = row.get("box")
                mapped = None
                if box and boxes:
                    mapped = [int(box[0] * scale_x), int(box[1] * scale_y),
                              int(box[2] * scale_x), int(box[3] * scale_y)]
                drawn.append({"english": row.get("english", ""), "box": mapped})
            overlay.set_content(drawn, (info["width"], info["height"]))

    def _read(self, data, overlay):
        """Text for one frame: OCR boxes first, the vision reader only when the page defeats them."""
        rows = []
        if self.read_comic:
            for box, crop in comic_regions(data):
                if not self._running or self.overlay is not overlay:
                    return [], "vision", True
                key = screen_reader.frame_hash(crop.tobytes())
                if key not in self.vision_cache:
                    buffer = io.BytesIO()
                    crop.save(buffer, format="JPEG", quality=94)
                    try:
                        english = self.read_comic(buffer.getvalue())
                    except Exception:
                        break
                    if not self._running or self.overlay is not overlay:
                        return [], "vision", True
                    self.vision_cache[key] = english
                    if len(self.vision_cache) > MAX_CACHE:
                        self.vision_cache.pop(next(iter(self.vision_cache)))
                if english := self.vision_cache[key]:
                    rows.append({"english": english, "box": box})
        if rows:
            return rows, "vision", True
        if not self.language:
            return [], "vision", True
        found = ocr.lines_with_boxes(data, ".png", self.language)
        lines = [{"text": _compact(row["text"]), "box": row["box"]} for row in found["rows"]
                 if _needs_translation(row["text"])][:MAX_LINES]
        groups = _group(lines)
        english = self._translate([row["text"] for row in groups])
        rows = [{"source": line["text"], "english": text, "box": line["box"]}
                for line, text in zip(groups, english) if text]
        return rows, "ocr", True

    def _translate(self, lines):
        """Only unseen lines cost a request; repeats come straight from the session cache."""
        if not self.translate_lines:
            raise RuntimeError("Translation is not available yet.")
        keys = {line: _cache_key(line) for line in lines}
        with self._lock:
            missing = [line for line in dict.fromkeys(lines) if keys[line] not in self.cache]
        if missing:
            for line, text in zip(missing, self.translate_lines(missing)):
                if text:
                    with self._lock:
                        self.cache[keys[line]] = text
            with self._lock:
                while len(self.cache) > MAX_CACHE:
                    self.cache.pop(next(iter(self.cache)))
        with self._lock:
            return [self.cache.get(keys[line], "") for line in lines]

    def status(self):
        with self._lock:
            info = screen_reader.describe(self.handle) if self.handle else {"title": "", "width": 0, "height": 0}
            return {"running": bool(self._running), "preview": [row.get("english", "") for row in self.rows[:14]],
                    "title": info.get("title", ""),
                    "width": info.get("width", 0), "height": info.get("height", 0),
                    "language": self.language, "reader": self.reader, "lines": len(self.rows),
                    "frames": self.frames, "updates": self.updates, "error": self.error,
                    "age": round(time.monotonic() - self.last_update, 2) if self.last_update else 0.0,
                    "note": self._note()}

    def _note(self):
        """Only worth a line when the reader had to fall back or the overlay complains."""
        over = self.overlay
        if over is not None and over.error:
            return "Overlay: " + over.error[:70]
        if self.frames and not self.updates:
            return "Reading the first frame. A local model can take a moment to load."
        if self.reader == "vision":
            return "Speech bubbles read with the vision model."
        return ""

    def stop(self):
        self._running = False
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        self._thread = None
        if self.overlay:
            self.overlay.close()
            self.overlay = None
        with _FRAME_LOCK:
            _FRAME_CACHE.clear()
        with self._lock:
            self.handle = 0
            self.rows = []
            self.cache = {}
            self.vision_cache = {}
            self._signature = ""
            self.reader = ""
            self.debug = ""
            self.error = ""
            self.frames = 0
            self.updates = 0
            self.last_update = 0.0
        return {"ok": True}


_FRAME_CACHE = {}
_FRAME_LOCK = threading.Lock()


def read_frame(data, language=""):
    """Read one picture sent from the phone: English lines with boxes in image pixels.

    Same reader, same grouping, same cache as the desktop overlay, so the phone and the
    desktop translate a page identically. Everything stays in RAM.
    """
    if not data:
        return {"error": "No picture came with the request."}
    if len(data) > MAX_FRAME_BYTES:
        return {"error": "That frame is too large."}
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as probe:
            if max(probe.size) > MAX_FRAME_EDGE:
                return {"error": "That frame is too large."}
    except Exception:
        return {"error": "That frame was not an image."}
    chosen = live.pick_language(language)
    if not chosen:
        return {"error": "Add a Japanese, Korean or Chinese text pack in Windows Settings.",
                "reason": "no-pack"}
    found = ocr.lines_with_boxes(data, ".png", chosen)
    lines = [{"text": _compact(row["text"]), "box": row["box"]} for row in found["rows"]
             if _needs_translation(row["text"])][:MAX_LINES]
    if not lines:
        return {"rows": [], "language": chosen, "empty": True}
    groups = _group(lines)
    keys = {row["text"]: _cache_key(row["text"]) for row in groups}
    with _FRAME_LOCK:
        pending = [text for text in dict.fromkeys(row["text"] for row in groups)
                   if text and keys[text] not in _FRAME_CACHE]
    if pending and live.translate_lines:
        translated = list(live.translate_lines(pending))
        for text, english in zip(pending, translated):
            if english:
                with _FRAME_LOCK:
                    _FRAME_CACHE[keys[text]] = english
        with _FRAME_LOCK:
            while len(_FRAME_CACHE) > MAX_CACHE:
                _FRAME_CACHE.pop(next(iter(_FRAME_CACHE)))
    rows = []
    for group in groups:
        english = _FRAME_CACHE.get(keys[group["text"]], "")
        if english:
            rows.append({"source": group["text"], "english": english, "box": group["box"]})
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
    except Exception:
        width, height = 0, 0
    return {"rows": rows, "language": chosen, "reader": "ocr", "width": width, "height": height,
            "empty": False}


live = LiveReader()
