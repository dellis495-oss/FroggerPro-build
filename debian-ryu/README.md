# FroggerPro Debian ARM64 and Phosh candidate

Run from the Android checkout as the normal build user. Only `--build` starts work.

| Command | Effect |
| --- | --- |
| `frogger-build/combined-build-only.sh` | Print the plan |
| `frogger-build/combined-build-only.sh --check` | Read prerequisites, hashes, UUIDs, GPT and current Android sizes |
| `frogger-build/combined-build-only.sh --build --reuse-android` | Build Debian using existing Android images and signing inputs |
| `frogger-build/combined-build-only.sh --build` | Build the user OTA, standalone apps and Debian in sequence |

The full path uses the existing Android combined build wrapper and its SetupWizard branding step, with installclean skipped. It writes regular Android build outputs. It keeps source versions and skips the publish script, release feeds, PC ISO, device commands and slot selection. Reuse mode requires a complete, consistent Android product directory. Wait for other builds to finish.

## Inputs

* `RYU_ROOT` defaults to the sibling `ryu-linux` tree beside `android`. The donor is pinned to `images/ryu-linux-20261216-174430` and kernel `6.6.167-rc1-4k-ns-ryu-g11bfc88bd6e1`, assembled in `kernels/<version>` by `ryu-kernel-root.py`. The script reads the kernel export, firmware, modules, userspace helpers and RyuHeart sources. Updating the kernel requires revalidating these inputs together.
* `NETHUNTER_ROOT` can override the mounted Nethunter folder. Only the non-VT Phosh and seatd drop-ins, panel metadata and display helper come from the NetHunter Pro overlay. The matching Ryu kernel already provides devtmpfs. No Kali apt source, old kernel, userdata image, account or authorized key is imported.
* The host needs Python 3.11+, mmdebstrap with unprivileged user namespaces and subordinate IDs, arch-test, ARM64 binfmt with the F flag on x86, Debian archive keys, e2fsprogs with libarchive tar input, Android host tools and the matching private AVB key. Debian packages come from signed trixie, updates and security repositories. The package list is a minimal mobile selection and tracks repository updates.
* The Debian session runs as `ryu` (UID 1000). Choose its password interactively during the build. For unattended use, `RYU_PASSWORD_HASH_FILE` accepts a protected file containing a single newline-terminated SHA-512 crypt hash. Root login is locked. The local account has sudo access. The Phosh service starts a session automatically. Verify lock-screen behavior on hardware before storing personal data.

## Output and limits

Each invocation creates a private directory under `frogger-build/local-builds/`. A successful run contains `debian/ryu-linux-rootfs.img`, the associated boot chain, checksums, package manifest and filesystem report. The full run also copies the matching OTA and stages the standalone apps. Treat any `debian.partial` directory as incomplete. The output stays outside the Alpine image discovery path.

The image preserves the pinned GPT, ext2 boot partition with initramfs-extra, and both filesystem UUIDs. It replaces all 2,869 MiB of partition 2 with a fresh Debian ext4 filesystem. The original remains unchanged. Both candidates have identical UUIDs and are alternatives for the same logical partition. Never present both to a boot environment simultaneously. Debian uses the existing early boot logic and kernel. Kernel updates through Debian are outside this design.

The build checks the seven Android logical images, 4 MiB alignment, 9,659,482,112-byte group limit, 256 MiB minimum free space inside Debian, filesystem consistency and AVB chain. AVB covers boot artifacts. The writable root filesystem is unencrypted. Keep candidate files private. Read-only checks cannot validate first boot, display, touch, wireless, slot switching or rollback behavior on the phone.
