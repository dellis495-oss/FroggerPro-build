"""Replay the interactive parser failure on a script copy with no build stages."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class Prompt(unittest.TestCase):
    def test_edit_during_prompt(self):
        script = Path(__file__).resolve().parents[1] / "combined-build-only.sh"
        source = script.read_text()
        start = source.index("WORK=$(mktemp")
        end = source.index("exec > >(tee")
        # Only the original parse boundary, temp cleanup, prompt and validation.
        test = source[:source.index("FB=$(")] + """
RUN=$1
public=0
LINUX_USER=ryu
unset RYU_PASSWORD_HASH_FILE
openssl() {
    echo waiting >&2
    read -r fake
    printf '%s\\n' "$fake" | command openssl passwd -6 -stdin
}
""" + source[start:end] + 'echo validated\n' + source[source.rindex("exit 0\n}"):]
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "prompt.sh"
            copy.write_text(test)
            with subprocess.Popen(["bash", copy, tmp], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as proc:
                self.assertEqual(proc.stderr.readline().strip(), "waiting")
                copy.write_text("# shifted after prompt\n" * 100 + test)
                out, err = proc.communicate("dummy-only\n", timeout=5)
                self.assertEqual(proc.returncode, 0, err)
                self.assertIn("validated", out)
            self.assertFalse(list(Path(tmp).glob(".work-*")))


if __name__ == "__main__":
    unittest.main()
