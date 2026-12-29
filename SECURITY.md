# Security procedures

Ryū KaeruOS (Android) and Ryu Linux for the Nothing Phone (4a) Pro.

## Report a problem

Write to reaper@reapingonline.org. Please do not open a public issue for something that can be used against
people's phones before a fix is out. Say which version (Settings, or RyuHeart) and what you did.

## Rules for the code

* **Root always asks.** `50-ryu-control.rules` may list only exact commands that lock something, show something or
  drive a light. Never a general tool: `systemctl`, `nft -f`, `podman` or a shell there gives every app the phone.
* **The firewall comes first.** `ryu-posture.service` runs before the first network connection. Incoming connections
  are blocked in every posture. RyuHeart has the switch.
* **Fail closed.** A posture that cannot be restored at boot leaves the network closed. A lock that fails is
  reported as failed.
* **SSH stays off.** If it is turned on: keys only, and passwords only over the USB cable.
* **Nothing downloaded runs unchecked.** Packages need a signature, single files a SHA-256 written in our source.
* **Text and calls:** services may react to them, never read who or what.

## Before a commit

    frogger-build/security-check.sh --quick

Private and never in git: `vendor/lineage-priv/keys/`, `.android-certs/`, `host.local.conf`, `private-words.local`,
`cameras.json`, `local-builds/`.

## Before a release

1. `frogger-build/security-check.sh`. Both publishing scripts run it too, and stop if it fails.
2. Build public images with `--public`. `check-public.py` refuses logins, device keys, phone data, vendor files and
   rules that give out root.
3. Check that Android and Linux have the same key and the same rollback number, and flags 0.
4. Try the release on a phone before it goes into the update feed.
5. Publish the checksums with the files.

## When something goes wrong

1. **Stop.** Take the release out of the feed first. Do not reuse its version number.
2. **Protect people.** Say what is affected and give a step they can take today, before the fix is ready.
3. **Fix and test.** Add a test that fails without the fix.
4. **Release** a new version and say plainly what it fixes.
5. **A leaked key or token:** revoke it at the service at once, then make a new one. Removing it from git is not
   enough. A leaked signing key cannot be swapped quietly: locked phones trust only that key, so owners must be told
   and will have to unlock and install again.

## Backups

The signing keys cannot be made again. Keep two encrypted copies in different places, and keep each passphrase away
from the PC. Try restoring one now and then.
