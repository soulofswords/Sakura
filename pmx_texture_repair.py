"""Find decodable, unambiguous copies of a PMX texture inside its own package.

No image or PMX bytes are changed. Callers save per-material path overrides.
"""
from pathlib import Path
from stat import FILE_ATTRIBUTE_REPARSE_POINT
from struct import unpack
from PIL import Image


TEXTURE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.bmp', '.tga', '.dds', '.sph', '.spa'}


def package_path(root, relative):
    path = Path(relative)
    if path.anchor or '..' in path.parts or ':' in str(relative):
        raise ValueError('Texture references must stay inside this model package.')
    target = root / path
    part = root
    for component in ('.', *path.parts):
        part = part / component
        try:
            attributes = getattr(part.lstat(), 'st_file_attributes', 0)
        except FileNotFoundError:
            break
        if attributes & FILE_ATTRIBUTE_REPARSE_POINT or part.is_symlink():
            raise ValueError('Texture references cannot cross symbolic links or junctions.')
    return target


def inspect_image(file):
    try:
        if file.stat().st_size > 64 * 1024 * 1024:
            return {'status': 'unchecked', 'message': 'Image exceeds the 64 MB diagnostic limit.'}
        with file.open('rb') as stream:
            header = stream.read(29)
        extension = file.suffix.lower()
        is_bitmap = header.startswith(b'BM')
        # PMX sphere maps often carry PNG bytes under the .spa or .sph suffix.
        if extension in {'.sph', '.spa'} and header.startswith(b'\x89PNG\r\n\x1a\n'):
            extension = '.png'
        if not is_bitmap and extension not in TEXTURE_EXTENSIONS - {'.sph', '.spa'}:
            return {'status': 'invalid', 'message': 'This format is unsupported by the PMX renderer.'}
        if extension == '.png' and not is_bitmap:
            if len(header) != 29 or header[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR':
                return {'status': 'invalid', 'message': 'PNG header is invalid.'}
            width, height, depth, color, compression, filters, interlace = unpack('>IIBBBBB', header[16:29])
            if depth not in (8, 16) or color not in (0, 2, 6) or compression or filters or interlace or max(width, height) > 16384:
                return {'status': 'invalid', 'message': 'Use a non-interlaced 8-bit or 16-bit grayscale, RGB, or RGBA PNG for PMX textures.'}
        with Image.open(file) as image:
            if image.width * image.height > 16777216:
                return {'status': 'unchecked', 'message': 'Image exceeds the 4096 × 4096 diagnostic pixel limit.'}
            image.load()
            return {'status': 'ok', 'width': image.width, 'height': image.height}
    except (OSError, ValueError, Image.DecompressionBombError):
        return {'status': 'invalid', 'message': 'Image could not be decoded.'}


def texture_spellings(name):
    """Recover reversible ZIP encoding mixups without guessing at damaged characters."""
    yield name
    if name.isascii() or len(name) > 1024:
        return
    for original in ('gb18030', 'big5', 'cp932', 'utf-8'):
        for extracted in ('cp437', 'cp850', 'cp1252', 'cp932', 'gb18030', 'utf-8'):
            for source, target in ((original, extracted), (extracted, original)):
                if source == target:
                    continue
                try:
                    candidate = name.encode(source).decode(target)
                    if candidate == name or candidate.encode(target).decode(source) != name:
                        continue
                except (UnicodeError, LookupError):
                    continue
                # An encoding change must never introduce new path components.
                if any(c in candidate for c in (chr(0), chr(92), ':')) or candidate.count('/') != name.count('/'):
                    continue
                if any(part in ('.', '..', '') for part in candidate.split('/')):
                    continue
                yield candidate


class PackageTextures:
    def __init__(self, package):
        self.root = Path(package).parent.resolve()
        self.inventory = None
        self.decoded = {}
        self.recovered = {}

    def inspect(self, file):
        file = Path(file).resolve()
        if file not in self.decoded:
            self.decoded[file] = inspect_image(file)
        return dict(self.decoded[file])

    def recover(self, reference):
        """Only one decodable package-local match qualifies. Prefer exact names."""
        reference = reference.replace(chr(92), '/')
        if not reference or ':' in reference or '..' in reference.split('/') or reference.startswith('/'):
            return None
        original = Path(reference).name
        name = original.casefold()
        if Path(original).suffix.lower() not in TEXTURE_EXTENSIONS:
            return None
        if name in self.recovered:
            return self.recovered[name]
        if self.inventory is None:
            # Never descend into junctions. Publish only a complete index so
            # hitting the limit cannot turn an ambiguous match into a repair.
            inventory = {}
            pending = [self.root]
            count = 0
            while pending:
                folder = pending.pop()
                for file in folder.iterdir():
                    count += 1
                    if count > 10000:
                        raise ValueError('Model folder exceeds the 10,000-entry automatic repair limit.')
                    if file.name == '__MACOSX' or file.name.startswith('._'):
                        continue
                    try:
                        package_path(self.root, file.relative_to(self.root))
                    except ValueError:
                        continue
                    if file.is_dir():
                        pending.append(file)
                    elif file.suffix.lower() in TEXTURE_EXTENSIONS and file.is_file():
                        inventory.setdefault(file.name.casefold(), []).append(file)
            self.inventory = inventory
        matches = self.inventory.get(name, [])
        encoded = not matches
        if encoded:
            alternatives = {candidate.casefold() for candidate in texture_spellings(original)}
            matches = [path for variant in alternatives for path in self.inventory.get(variant, ())]
        if len(matches) > 20:
            self.recovered[name] = None
            return None
        valid = [file for file in matches if self.inspect(file)['status'] == 'ok']
        if not valid:
            self.recovered[name] = None
            return None
        if len(valid) != 1:
            self.recovered[name] = None
            return None
        chosen = min(valid, key=lambda p: (len(p.parts), str(p).casefold()))
        result = {**self.inspect(chosen), 'status': 'repairable',
                  'resolved': chosen.relative_to(self.root).as_posix(),
                  'message': ('Found one matching texture after correcting the filename encoding.'
                              if encoded else 'Found a decodable copy with the exact same filename inside this model folder.')}
        self.recovered[name] = result
        return result
