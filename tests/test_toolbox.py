"""Exercise the exact backup shell embedded in RyuHeart, including Android toybox."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "device/nothing/FroggerPro/apps/RyuHeart/src/org/froggerpro/ryuheart"
def fixture():
    source = (SRC / "Backup.kt").read_text()
    block = source[source.index("phone_hashes() ("):source.index("# verify_tar <file>")]
    return block.replace("§", "$") + r"""
set -eu
P=$(mktemp -d "${TMPDIR:-/tmp}/kaeru-test.XXXXXX")
trap 'rm -rf -- "$P"' EXIT
mkdir "$P/apps"
echo data > "$P/apps/test file"
echo test > "$P/MANIFEST"
phone_hashes "$P" > "$P/INTEGRITY.sha256"
phone_hashes "$P" | cmp -s - "$P/INTEGRITY.sha256"
echo changed >> "$P/apps/test file"
if phone_hashes "$P" | cmp -s - "$P/INTEGRITY.sha256"; then exit 2; fi
ln -s MANIFEST "$P/link"
if phone_hashes "$P" >/dev/null; then exit 3; fi
echo 'Backup verification passed'
"""
def test_backup():
    subprocess.run(["bash"], input=fixture(), text=True, check=True)

if __name__ == "__main__":
    print(fixture())
