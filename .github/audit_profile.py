"""Audit every dependency. Scope the temporary ImageMath exception to unused code."""
import datetime
import json
from pathlib import Path
import subprocess
import sys


def audit(profile):
    result = subprocess.run([sys.executable, "-m", "pip_audit", "-r", profile,
                             "--progress-spinner", "off", "--format", "json"], stdout=subprocess.PIPE)
    if result.returncode not in (0, 1):
        raise SystemExit(result.returncode)
    dependencies = json.loads(result.stdout)["dependencies"]
    found = failed = False
    if not dependencies:
        raise RuntimeError("Empty dependency report")
    for package in dependencies:
        if package.get("skip_reason"):
            print("::error::Unaudited dependency", package)
            failed = True
        for vuln in package.get("vulns", []):
            found = True
            info = (package["name"], package["version"], vuln["id"], vuln["fix_versions"])
            # No ImageMath API use in Sakura. The Windows installer excludes the
            # extension. Reassess immediately on a fix, version change or expiry.
            if (info == ("pillow", "13.0.0", "CVE-2026-137940", []) and
                    datetime.date.today() < datetime.date(2027, 1, 26) and
                    not uses_image_math()):
                print("::warning::Pillow 13.0.0 CVE-2026-137940 affects ImageMath. "
                      "Excluded from Windows payload. Source installs still contain this module.")
            else:
                print("::error::Dependency advisory", info)
                failed = True
    return failed or (result.returncode != 0 and not found)


def uses_image_math():
    paths = subprocess.check_output(["git", "ls-files", "-z", "--", "*.py"]).split(b"\0")
    for item in paths:
        if item:
            path = Path(item.decode())
            if path.resolve() != Path(__file__).resolve() and b"imagemath" in path.read_bytes().lower():
                return True
    return False


if __name__ == "__main__":
    sys.exit(int(audit(sys.argv[1])))
