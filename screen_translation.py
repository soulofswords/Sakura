"""Translate a reader window in place. Frames and text live in RAM only and are never written to disk."""
import io

import ocr
import screen_reader

MAX_LINES = 80
READER_LANGUAGES = ('ja', 'ko', 'zh-Hans-CN', 'zh-Hant-TW')


class ReaderSession:
    """One reader window, held for the length of a reading session and then dropped."""

    def __init__(self, translate_lines=None, read_comic=None):
        self.translate_lines = translate_lines
        self.read_comic = read_comic
        self.handle = 0
        self.language = ''
        self.last_hash = ''

    def target(self, handle=0, own=0):
        """Point at a window. Anything Sakura itself owns is refused."""
        chosen = int(handle or 0) or screen_reader.foreground_handle(0)
        if own and chosen == int(own):
            return {'error': 'That is Sakura itself. Pick your reader window.'}
        if not chosen:
            return {'error': 'No reader window was picked.'}
        info = screen_reader.describe(chosen)
        if not info['width']:
            return {'error': 'That window cannot be read. Try another one.'}
        self.handle = chosen
        self.last_hash = ''
        self.language = self.pick_language()
        return {'ok': True, **info, 'language': self.language}

    def pick_language(self, preferred=''):
        """First installed pack, preferring the one the reader asked for."""
        for language in ([preferred] if preferred else []) + list(READER_LANGUAGES):
            if language and ocr.supports(language):
                return language
        return ''

    def stop(self):
        self.handle = 0
        self.last_hash = ''
        self.language = ''
        return {'ok': True}

    def translate(self, language=''):
        """Read the window now and return English for each line, with its box in image pixels."""
        if not self.handle:
            return {'error': 'Pick a reader window first.'}
        if not self.translate_lines:
            return {'error': 'Translation is not available yet.'}
        data = screen_reader.capture(self.handle)
        if not data:
            return {'error': 'The reader window returned no image. Scroll it into view and try again.'}
        chosen = self.pick_language(language or self.language)
        if not chosen:
            return {'error': 'Add a Japanese, Korean or Chinese text pack in Windows Settings.', 'reason': 'no-pack'}
        self.language = chosen
        found = ocr.lines_with_boxes(data, '.png', chosen)
        lines = [row for row in found['rows'] if len(row['text'].strip()) > 1][:MAX_LINES]
        digest = screen_reader.frame_hash(data)
        if not lines:
            self.last_hash = digest
            return {'rows': [], 'language': chosen, 'unchanged': False, 'empty': True}
        if len(lines) < 3 and self.read_comic:
            # Text recognition finds nothing usable on hand-lettered pages, so read the art instead.
            try:
                read = self.read_comic(data, chosen)
            except Exception:
                read = []
            if read:
                self.last_hash = digest
                return {'rows': read, 'language': chosen, 'reader': 'vision', 'boxes': False,
                        'unchanged': False, 'empty': False}
        english = self.translate_lines([row['text'] for row in lines])
        rows = [{'source': line['text'], 'english': text, 'box': line['box']}
                for line, text in zip(lines, english) if text]
        self.last_hash = digest
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
        except Exception:
            width, height = 0, 0
        return {'rows': rows, 'language': chosen, 'reader': 'ocr', 'boxes': True, 'width': width,
                'height': height, 'unchanged': False, 'empty': False}


session = ReaderSession()
