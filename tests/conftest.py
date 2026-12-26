"""Keep backend tests away from the signed-in user's persistent Windows profile."""
import os
import tempfile
from pathlib import Path

_profile = tempfile.TemporaryDirectory(prefix="sakura-test-", ignore_cleanup_errors=True)
for _var in ("LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME"):
    _path = Path(_profile.name, _var)
    _path.mkdir()
    os.environ[_var] = str(_path)
