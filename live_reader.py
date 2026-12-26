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

def _metrics(*args):
    if os.getenv("SAKURA_READER_METRICS") == "1":
        import tempfile
        with open(os.path.join(tempfile.gettempdir(),"sakura-reader-metrics.log"),"a",encoding="utf8") as f:
            print(round(time.monotonic(),2),*args,file=f)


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


def _caption(text):
    """Outside balloons, require stronger evidence of dialogue than a bilingual logo."""
    compact = ''.join(text.split())
    return (_needs_translation(compact)
            and not re.search(r'https?://|www\.|\.(?:com|net|org|cn|jp|kr)\b', compact, re.I)
            and len(_CJK.findall(compact)) >= len(compact) * .55)


def _logo_regions(items):
    """Pair split domain/brand lines, including OCR that drops punctuation."""
    import unicodedata
    for item in items:
        text = unicodedata.normalize('NFKC', item['text']).lower()
        compact = ''.join(text.split())
        latin = ''.join(re.findall('[a-z0-9]', compact))
        if (re.search(r'https?://|www\.|[a-z0-9]\.(com|net|org|cn|jp|kr)\b', compact)
                or (len(latin) >= 6 and latin.endswith(('com','c0m','net','org')))
                or (len(latin) >= 6 and len(latin) > len(_CJK.findall(compact)))):
            x,y,w,h = item['box']
            yield (x,y-h,w,2*h)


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
            stacked = -min(gh,h)*.3 <= gap <= max(6,h*.85) and overlap >= min(w,gw)*.32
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


def _language_hint(title):
    if re.search(r'[\u3041-\u3096\u30a1-\u30fa]',title):return 'ja'
    if re.search(r'[\uac00-\ud7af]',title):return 'ko'
    if re.search(r'[\u3400-\u9fff]',title):return 'zh-Hans-CN'
    return ''


def _letter_area(shape, ink):
    """Grow from the text towards the balloon wall without crossing the outline."""
    x,y,r,b=ink
    for _ in range(52):
        previous=x,y,r,b
        if x>1 and shape.crop((x-1,y,x,b)).getextrema()[0]: x-=1
        if r<shape.width-1 and shape.crop((r,y,r+1,b)).getextrema()[0]: r+=1
        if y>1 and shape.crop((x,y-1,r,y)).getextrema()[0]: y-=1
        if b<shape.height-1 and shape.crop((x,b,r,b+1)).getextrema()[0]: b+=1
        if previous==(x,y,r,b):break
    return x,y,r-x,b-y


def _vertical_groups(lines):
    """Combine adjacent Japanese columns before translation, right to left."""
    groups = []
    for row in sorted(lines, key=lambda r: -r['box'][0]):
        x,y,w,h = row['box']
        if h < 2*w:
            continue
        for group in groups:
            a,b,c,d = group[-1]['box']
            if (0 < a-x <= min(44,3.4*max(w,c)) and abs(y-b) <= 2*max(w,c)
                    and min(y+h,b+d)-max(y,b) >= .5*min(h,d)):
                group.append(row)
                break
        else:
            groups.append([row])
    return groups


def _column_end(image, left, right, bottom, glyph):
    """Recover clipped vertical endings up to two glyphs, stopping at whitespace or a border."""
    glyph=max(8,min(32,glyph))
    strip=image.crop((left,bottom,right,min(image.height,bottom+2*glyph))).convert("L")
    last=-1
    for y in range(strip.height):
        ink=sum(strip.crop((0,y,strip.width,y+1)).histogram()[:145])
        if ink>=strip.width*.8 or y-last>max(4,glyph//2):break
        if ink:last=y
    return bottom+last+1


def _inner_regions(candidates):
    """Reject large areas of white panel enclosing another detected balloon."""
    for candidate in candidates:
        x,y,w,h = candidate[1]
        if min(w,h) < 23:
            continue
        if any(24 <= min(s,t) and s*t < .75*w*h and
               x <= a+s*.5 <= x+w and y <= b+t*.5 <= y+h
               for _,(a,b,s,t),_ in candidates):
            continue
        yield candidate


def comic_regions(data, *, layout=False, limit=12):
    """Find bounded light speech bubbles and enlarge their ink for vision."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
    with Image.open(io.BytesIO(data)) as source:
        image = source.convert("RGB")
    width, height = image.size
    factor = max(2, (max(width, height) + 639) // 640)
    small = image.convert("L").resize((max(1, width // factor), max(1, height // factor)))
    # Pale coloured backgrounds (notably yellow) can be bright enough to pass
    # a luminance threshold. Don't paint a white balloon over the artwork.
    red, green, blue = image.resize(small.size).split()
    neutral = ImageChops.darker(ImageChops.darker(red, green), blue)
    mask = ImageChops.multiply(small.point(lambda value: 255 if value >= 224 else 0),
                               neutral.point(lambda value: 255 if value >= 209 else 0))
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
                    or right-left > 520 / factor or bottom-top > 520 / factor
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
            darkness = sum(histogram[:146]) / (inside.width * inside.height)
            bright = sum(histogram[237:]) / (inside.width * inside.height)
            if not .005 <= darkness <= .38 or bright < .60:
                continue
            # Fill the glyph holes inside the light component while removing nearby art.
            shape = ImageOps.expand(component, border=1)
            ImageDraw.floodfill(shape, (0, 0), 127)
            shape = shape.point(lambda value: 0 if value == 127 else 255)
            shape = shape.crop((1, 1, shape.width-1, shape.height-1)).resize(region.size, Image.Resampling.NEAREST)
            shape = shape.filter(ImageFilter.MinFilter(7))
            ink = ImageChops.multiply(shape, gray.point(lambda value: 255 if value < 151 else 0))
            glyphs = ink.getbbox()
            if not glyphs:
                continue
            gx, gy, gr, gb = glyphs
            if gr-gx < 7 or gb-gy < 7 or sum(ink.histogram()[1:]) < 26:
                continue
            pad = 9
            crop_box = (max(0, gx-pad), max(0, gy-pad), min(w, gr+pad), min(h, gb+pad))
            crop = Image.composite(region, Image.new("RGB", region.size, "white"), shape).crop(crop_box)
            lx,ly,lw,lh=_letter_area(shape,glyphs) if layout else (gx,gy,gr-gx,gb-gy)
            box = (left*factor+lx, top*factor+ly, lw,lh)
            candidates.append((bright + min(darkness,.15) + (w*h)**.5 / 720, box, crop))
    if layout:
        candidates = _inner_regions(candidates)
    for _, box, crop in sorted(candidates, key=lambda item: -item[0])[:limit]:
        scale = min(4, max(1, 640 / max(crop.size)))
        yield box, crop.resize(tuple(round(edge*scale) for edge in crop.size), Image.Resampling.LANCZOS)


def _prepare_ink(crop):
    """Increase local contrast for faint strokes without hard thresholding furigana."""
    from PIL import ImageOps, ImageFilter
    gray = crop.convert("L")
    if gray.getextrema()[1] - gray.getextrema()[0] < 25:
        return crop
    return ImageOps.autocontrast(gray, cutoff=(0.2,0)).filter(
        ImageFilter.UnsharpMask(radius=1.6, percent=85, threshold=5))


def _thumbnail_hash(data, browser=False):
    """A cheap change signal: forty by forty pixels is enough to notice a new page."""
    try:
        import hashlib
        from PIL import Image
        from contextlib import nullcontext
        with (nullcontext(data) if isinstance(data,Image.Image) else Image.open(io.BytesIO(data))) as image:
            if browser and image.height > 300:
                image = image.crop((0,78,image.width,image.height))
            tiny = image.convert("L").resize((40, 40), reducing_gap=2.0)
        return hashlib.blake2b(tiny.tobytes(), digest_size=8).hexdigest()
    except Exception:
        return screen_reader.frame_hash(data)


class LiveReader:
    """Reads the picked window over and over and keeps an overlay in step with it."""

    INTERVAL = 0.20
    SETTLE = 0.11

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
        self.language = self.pick_language(language or _language_hint(info.get('title','')))
        self.browser = bool(re.search(r'Edge|Chrome|Firefox|Brave|Opera',info.get('title',''),re.I))
        self.reader_title = info.get('title','') if self.browser else ''
        if not self.language and not self.read_comic:
            return {"error": "Select a vision model or install a Windows OCR language pack.", "reason": "no-pack"}
        from overlay_window import OverlayWindow
        self.handle = chosen
        self._signature = ""
        self.error = ""
        self.frames = 0
        self.updates = 0
        if self.language.startswith('ja') and getattr(getattr(self.read_comic,'__self__',None),'provider',None)=='ollama':
            def warm_reader():
                try:
                    from comic_japanese import get_reader
                    get_reader()
                except Exception as exc:
                    _metrics("manga warmup skipped",type(exc).__name__)
            threading.Thread(target=warm_reader, daemon=True).start()
        self.overlay = OverlayWindow(chosen).start()
        self._running = True
        self._thread = threading.Thread(target=self._loop, args=(self.overlay,), daemon=True)
        self._thread.start()
        return {"ok": True, **info, "language": self.language}

    def _loop(self, overlay):
        failed_signature = None
        while self._running and self.overlay is overlay:
            started = time.monotonic()
            try:
                self._tick(overlay)
            except Exception as exc:
                with self._lock:
                    if self.overlay is overlay:
                        self.error = str(exc)[:160] or exc.__class__.__name__
                        if self._signature and failed_signature != self._signature:
                            failed_signature = self._signature
                            self._signature = ""
                time.sleep(1)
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
        def clear_page(message=""):
            # Once the overlay is cleared the last signature is no longer
            # displayed, even if the next stable page is the previous one.
            with self._lock:
                if self.overlay is not overlay:
                    return
                overlay.set_content([], (info["width"], info["height"]))
                self._signature = ""
                self.rows = []
                self.error = message

        if self.reader_title and info.get('title') != self.reader_title:
            clear_page("Return to the selected page or choose the reader window again.")
            return
        data = screen_reader.capture(handle,as_image=True)
        if not data:
            clear_page("Waiting for a readable frame. Bring the reader window into view.")
            return
        signature = _thumbnail_hash(data,self.browser)
        if signature == self._signature:
            return
        clear_page()
        time.sleep(self.SETTLE)
        if not self._running or self.overlay is not overlay:
            return
        stable = screen_reader.capture(handle,as_image=True)
        if not stable or _thumbnail_hash(stable,self.browser) != signature:
            return
        if self.reader_title and screen_reader.describe(handle).get('title') != self.reader_title:
            return
        # Only encode the settled page. Polling and stale-frame checks
        # compare pixels directly instead of repeatedly compressing PNGs.
        if isinstance(stable,bytes):
            data=stable
        else:
            output=io.BytesIO()
            stable.save(output,format="PNG",compress_level=1)
            data=output.getvalue()
        del stable
        self._signature = signature
        self.frames += 1
        _metrics("start", self.frames)
        rows, reader, boxes = self._read(data, overlay, signature)
        if not self._running or self.overlay is not overlay:
            return
        latest = screen_reader.capture(handle,as_image=True)
        if (not latest or _thumbnail_hash(latest,self.browser) != signature or
                (self.reader_title and screen_reader.describe(handle).get('title') != self.reader_title)):
            clear_page()
            return
        image_w, image_h = _image_size(data)
        with self._lock:
            if not self._running or self.overlay is not overlay:
                return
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
                drawn.append({"english": row.get("english", ""), "box": mapped,
                              "bubble":row.get("bubble",False),"dark":row.get("dark",False)})
            overlay.set_content(drawn, (info["width"], info["height"]))
            if os.getenv("SAKURA_READER_METRICS"):
                _metrics("reader",self.language,self.debug,[(d["box"],d["bubble"],len(d["english"])) for d in drawn])

    def _read(self, data, overlay, signature=None):
        """Keep each balloon together. OCR captions and missed bubbles independently."""
        from PIL import Image
        image = Image.open(io.BytesIO(data)).convert("RGB")
        margin = min(78, image.height // 6) if getattr(self,'browser',False) else 0
        rows, pending = [], []
        def active():
            return self._running and self.overlay is overlay
        last_check = time.monotonic()
        published = 0
        def current():
            nonlocal last_check, published
            if not active():return False
            if not signature or time.monotonic()-last_check < (.95 if fast else .45):return True
            last_check = time.monotonic()
            info = screen_reader.describe(overlay.target)
            if self.reader_title and info.get('title') != self.reader_title:
                overlay.set_content([],image.size)
                return False
            latest = screen_reader.capture(overlay.target,as_image=True)
            if not latest or _thumbnail_hash(latest,self.browser) != signature:
                overlay.set_content([],image.size)
                return False
            if active() and len(rows)>published and image.size==(info['width'],info['height']):
                overlay.set_content(list(rows),image.size)
                published=len(rows)
            return active()
        def read_crop(raw, source):
            if self.language.startswith('ja') and getattr(self.read_comic,'__name__','')=='translate_bubble':
                return self.read_comic(raw,language=self.language,hint=source)
            return self.read_comic(raw)
        def overlaps(a,b):
            x,y,w,h=a
            u,v,s,t=b
            return (min(x+w,u+s)>max(x,u) and min(y+h,v+t)>max(y,v))
        def add_ocr(text,box,bubble=False):
            x,y,w,h=box
            shade=image.crop((x,y,x+w,y+h)).convert("L")
            pending.append(dict(source=text,box=box,bubble=bubble,
                                dark=not bubble and sum(shade.histogram()[:125])>w*h*.5))
        def recognize(raw):
            if not self.language:return []
            return ocr.lines_with_boxes(raw,".png",self.language)["rows"]
        failures=[]
        engine = getattr(self.read_comic,'__self__',None)
        japanese = (self.language.startswith('ja') and self.translate_lines and
                    getattr(engine,'provider',None)=='ollama' and
                    not engine.model.startswith('sakura-native:') and
                    callable(getattr(engine,'japanese_dialogue',None)))
        batch=[]
        recognized=[]
        fast=None
        scan = None
        if japanese:
            # Windows OCR and the manga encoder use different engines. Start
            # the full-page pass during model setup and balloon segmentation.
            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=2)
            try:
                scan = pool.submit(recognize, data)
                latin = pool.submit(ocr.lines_with_boxes, data, ".png", "en-US") if ocr.supports("en-US") else None
            finally:
                pool.shutdown(wait=False)
            try:
                from comic_japanese import get_reader
                fast=get_reader()
            except Exception as exc:
                _metrics('optional manga engine unavailable',type(exc).__name__)
        def flush():
            if not batch or not active():return
            if fast:
                try:
                    from concurrent.futures import ThreadPoolExecutor
                    # Start longer columns first to reduce the wait for the last one.
                    batch.sort(key=lambda b:b[1][2]*b[1][3],reverse=True)
                    with ThreadPoolExecutor(max_workers=min(5,max(1,(os.cpu_count() or 2)//2))) as workers:
                        readings=list(workers.map(fast.recognize,[b[0] for b in batch]))
                    for (raw,box,key,hint),source in zip(batch,readings):
                        if not active():return
                        if not source and _needs_translation(hint):
                            source=hint
                        if source and not hint and not any(overlaps(box,r['box']) for r in recognized):
                            # A manga recognizer can confidently invent words on
                            # hair and furniture. Require corroboration on outliers.
                            from comic_japanese import sound_effect
                            w,h=box[2:]
                            if (w>1.8*h or w*h<1700 or len(source)<3) and not sound_effect(source) and not re.search('[!?！？]',source):
                                source=''
                        if source:
                            pending.append(dict(source=source,box=box,bubble=True,dark=False,cache_id=key))
                        elif len(self.vision_cache)<MAX_CACHE:
                            self.vision_cache[key]=''
                    batch.clear()
                    return
                except Exception as exc:
                    _metrics('manga OCR fallback',type(exc).__name__)
            try:
                translated=engine.japanese_dialogue([item[0] for item in batch])
            except Exception as exc:
                failures.append(exc)
                translated=['']*len(batch)
            if not active():return
            for (raw,box,key,hint),english in zip(batch,translated):
                if not english and _needs_translation(hint):
                    try:
                        english=read_crop(raw,hint)
                    except Exception as exc:
                        failures.append(exc)
                if not active():return
                if not english and _needs_translation(hint):
                    add_ocr(hint,box,True)
                    continue
                if len(self.vision_cache)>=MAX_CACHE:self.vision_cache.pop(next(iter(self.vision_cache)))
                if english or not failures:self.vision_cache[key]=english
                if english:rows.append(dict(english=english,box=box,bubble=True))
            batch.clear()
        def queue(raw,box,key,hint):
            batch.append((raw,box,key,hint))
            if not fast and len(batch)>= (4 if rows else 2):flush()

        regions = list(comic_regions(data,layout=True,limit=22 if fast else 12))
        if self.language.startswith('ja'):
            regions.sort(key=lambda item:(item[0][1]//110,-item[0][0]))
        for box,crop in regions:
            if box[1]<margin:continue
            if not current():return [],"vision",True
            key=screen_reader.frame_hash(crop.tobytes())
            if any(overlaps(box,r['box']) for r in rows) or any(overlaps(box,r[1]) for r in batch):
                continue
            if key in self.vision_cache:
                if self.vision_cache[key]:
                    rows.append(dict(english=self.vision_cache[key],box=box,bubble=True))
                continue
            buf=io.BytesIO()
            if fast:
                crop = crop.convert("L")
                crop.thumbnail((448,448))
            _prepare_ink(crop).save(buf,format="PNG",compress_level=1)
            words=recognize(buf.getvalue()) if (self.language.startswith('ja') and not fast) or not self.read_comic else []
            vertical=crop.height>crop.width*1.45
            if vertical:
                words.sort(key=lambda r:(-r['box'][0],r['box'][1]))
            source=_compact(' '.join(item['text'] for item in words))
            _metrics('region',box,len(source),len(_CJK.findall(source)))
            if japanese:
                if min(box[2:])>210 and len(_CJK.findall(source))<6:continue
                if not fast and not source and min(box[2:])<50 and max(box[2:])<65:continue
                queue(buf.getvalue(),box,key,source)
                continue
            english=''
            if self.read_comic:
                try:
                    english=read_crop(buf.getvalue(),source)
                    if not english and not words:
                        words=recognize(buf.getvalue())
                        source=_compact(' '.join(item['text'] for item in words))
                    if not english and not _needs_translation(source) and active():
                        if len(self.vision_cache)>=MAX_CACHE:self.vision_cache.pop(next(iter(self.vision_cache)))
                        self.vision_cache[key]=''
                except Exception as exc:
                    failures.append(exc)
                    if not words:source=_compact(' '.join(i['text'] for i in recognize(buf.getvalue())))
            if not active():return [],"vision",True
            # A few guessed letters must not white out an entire manga panel.
            if min(box[2:]) > 210 and len(english or '') < 12:
                continue
            if english:
                _metrics('vision',len(english))
                self.vision_cache[key]=english
                if len(self.vision_cache)>MAX_CACHE:self.vision_cache.pop(next(iter(self.vision_cache)))
                rows.append(dict(english=english,box=box,bubble=True))
            elif _needs_translation(source):
                add_ocr(source,box,True)
        if not fast:flush()
        if not current():return [],"vision",True
        lines=[]
        covered=[]
        recognized = scan.result() if scan is not None else recognize(data)
        # OCR splits a site logo into a CJK line and a Latin domain underneath.
        # Exclude both halves when the domain touches the caption.
        logos = list(_logo_regions(recognized))
        # CJK OCR can read a domain as ideographs. Check Latin text independently
        # before placing any loose captions. Balloon translation stays independent.
        if recognized and ocr.supports("en-US"):
            try:
                latin_rows = (latin.result() if scan is not None and latin is not None else ocr.lines_with_boxes(data, ".png", "en-US"))["rows"]
                logos.extend(_logo_regions(latin_rows))
            except (OSError, RuntimeError, ValueError):
                pass
        for item in recognized:
            box=item['box']
            if box[1]<margin:continue
            if any(overlaps(box,logo) for logo in logos):continue
            if any(overlaps(box,r['box']) for r in rows+pending):continue
            # Recognized effects may be mostly punctuation (e.g. ドン!!!).
            # Keep the logo and overlap checks, but do not demand sentence length.
            if fast:
                from comic_japanese import sound_effect
                effect=sound_effect(item['text'])
                if effect and not any(overlaps(box,r[1]) for r in batch):
                    rows.append(dict(english=effect,box=box,bubble=False))
                    continue
            if not _caption(item['text']):continue
            if fast:
                if self.browser and (re.search(r'コメントを見る|^ポスト$|^シェア$',_compact(item['text'])) or
                                     (box[1] > image.height*.94 and _compact(item['text']) == 'ホスト')):continue
                # Tiny horizontal newspaper type often produces spurious kana.
                if box[3] < 16 and box[2] > 3*box[3]:continue
            if len(_CJK.findall(item['text'])) < 3 and box[2] < 50 and box[3] < 36:
                continue
            if 2.5 <= box[2]/max(1,box[3]) <= 9 and box[3] >= 26:
                # A boxed mark often combines an icon, a short brand name and
                # a small Latin address that even English full-frame OCR misses.
                x,y,w,h=box
                from PIL import ImageOps
                strip=image.crop((x,y+h//2,min(image.width,x+w+h),y+h+4)).convert('L')
                strip=ImageOps.autocontrast(strip.resize((strip.width*3,strip.height*3)))
                if strip.histogram() and sum(strip.histogram()[:128])>strip.width*strip.height*.5:
                    strip=ImageOps.invert(strip)
                if ocr.supports('en-US'):
                    buf=io.BytesIO()
                    strip.save(buf,format='PNG')
                    try:
                        address=ocr.lines_with_boxes(buf.getvalue(),'.png','en-US')['rows']
                    except (OSError, RuntimeError, ValueError):
                        address=[]
                    if list(_logo_regions(address)):continue
            target = covered if fast and any(overlaps(box,r[1]) for r in batch) else lines
            target.append(dict(text=_compact(item['text']),box=box))
        if self.language.startswith("ja"):
            for columns in _vertical_groups(lines[:MAX_LINES]):
                left=min(r['box'][0] for r in columns)
                top=min(r['box'][1] for r in columns)
                right=max(r['box'][0]+r['box'][2] for r in columns)
                bottom=max(r['box'][1]+r['box'][3] for r in columns)
                # Single columns also need enough width for English words.
                pad=max(4,(54-(right-left))//2)
                x=max(0,left-pad)
                y=max(0,top-3)
                if fast:
                    bottom=_column_end(image,left,right,bottom,columns[-1]['box'][2])
                box=(x,y,min(image.width,right+pad)-x,min(image.height,bottom+3)-y)
                if any(overlaps(box,r['box']) for r in rows+pending) or any(overlaps(box,r[1]) for r in batch):
                    continue
                source=''.join(r['text'] for r in columns)
                if not current():return [],"vision",True
                if self.read_comic:
                    clip=image.crop((x,y,x+box[2],y+box[3]))
                    key=screen_reader.frame_hash(clip.tobytes())
                    if key not in self.vision_cache:
                        buf=io.BytesIO()
                        clip.thumbnail((640,640))
                        scale=min(4,640/max(clip.size))
                        _prepare_ink(clip.resize(tuple(round(n*scale) for n in clip.size),Image.Resampling.LANCZOS)).save(buf,format='PNG',compress_level=1)
                        if japanese:
                            queue(buf.getvalue(),box,key,source)
                            continue
                        try:
                            result=read_crop(buf.getvalue(),source)
                            if not active():return [],"vision",True
                            if len(self.vision_cache)>=MAX_CACHE:self.vision_cache.pop(next(iter(self.vision_cache)))
                            self.vision_cache[key]=result
                        except Exception as exc:
                            failures.append(exc)
                    if self.vision_cache.get(key):
                        rows.append(dict(english=self.vision_cache[key],box=box,bubble=True))
                        continue
                add_ocr(source,box)
            flush()
            # The full-page pass can still recover lettering when the neural
            # reader rejected the enclosing balloon. Preserve right-to-left order.
            fallback=[]
            for columns in _vertical_groups(covered[:MAX_LINES]):
                x=min(c['box'][0] for c in columns)
                y=min(c['box'][1] for c in columns)
                right=max(c['box'][0]+c['box'][2] for c in columns)
                bottom=max(c['box'][1]+c['box'][3] for c in columns)
                pad=max(3,(54-right+x)//2)
                box=(max(0,x-pad),y,min(image.width,right+pad)-max(0,x-pad),bottom-y)
                if any(overlaps(box,r['box']) for r in rows+pending+fallback):continue
                source=''.join(c['text'] for c in columns)
                clip=image.crop((box[0],y,box[0]+box[2],bottom))
                key=screen_reader.frame_hash(clip.tobytes())
                if self.vision_cache.get(key):
                    rows.append(dict(english=self.vision_cache[key],box=box,bubble=True))
                    continue
                buf=io.BytesIO()
                scale=min(4,640/max(clip.size))
                _prepare_ink(clip.resize(tuple(max(1,round(n*scale)) for n in clip.size),Image.Resampling.LANCZOS)).save(buf,format='PNG',compress_level=1)
                fallback.append(dict(box=box))
                queue(buf.getvalue(),box,key,source)
            flush()
            lines.extend(covered)
            lines=[r for r in lines if r["box"][3] < 2*r["box"][2]]
        for group in _group(lines[:MAX_LINES]):
            if not any(overlaps(group['box'],r['box']) for r in rows+pending):
                add_ocr(group['text'],group['box'])
        if pending and current():
            _metrics('ocr',[(r['box'],len(r['source'])) for r in pending])
            sources=[r['source'] for r in pending]
            if fast:
                try:
                    # Reuse matching text even when scrolling changes the crop.
                    missing=list(dict.fromkeys(t for t in sources if t not in self.cache))
                    fresh=dict(zip(missing,fast.translate(missing))) if missing else {}
                    translations=[fresh[t] if t in fresh else self.cache.get(t,'') for t in sources]
                    with self._lock:
                        if active():
                            self.cache.update({k:v for k,v in fresh.items() if v})
                            while len(self.cache)>MAX_CACHE:self.cache.pop(next(iter(self.cache)))
                    _metrics("local manga",len(sources))
                except Exception as exc:
                    _metrics('manga translation fallback',type(exc).__name__)
                    translations=self._translate(sources)
            else:
                translations=self._translate(sources)
            if not active():return [],"vision",True
            for r,t in zip(pending,translations):
                key=r.pop('cache_id',None)
                if key and t:
                    if len(self.vision_cache)>=MAX_CACHE:self.vision_cache.pop(next(iter(self.vision_cache)))
                    self.vision_cache[key]=t
            _metrics('translations',list(map(len,translations)))
            rows.extend(dict(r,english=t) for r,t in zip(pending,translations) if t)
        if not rows and failures:raise failures[0]
        rows.sort(key=lambda r:(r['box'][1],r['box'][0]))
        return rows, "vision" if any('source' not in r for r in rows) else "ocr", True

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
        if self.reader == "ocr":
            if not self.rows:return "No readable text detected. Try zooming in or scrolling."
            return "Reading " + self.language + " · English appears over the page."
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
