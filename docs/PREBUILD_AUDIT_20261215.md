# Ryū KaeruOS Pre-Build Readiness & Repository Audit · FroggerPro · 15 December 2026

Read-only verification of repository state, Git LFS coverage, `prebuilts/kaeru-ai`, SELinux, partition headroom, and privacy APK provisioning. No builds, compiles, flashes, wipes, or publishes were executed.

## 1. Repository Boundaries & Untracked State

| Repo | Root | Branch / HEAD | Notes |
| --- | --- | --- | --- |
| Device tree | `device/nothing/FroggerPro` | `kaeru-assistant` (`1a698ca`) | Dirty working tree + dirty `prebuilts` submodule + untracked Assistant/config/patch files. Preserve untracked files before any `git clean` or branch switch. |
| Prebuilts submodule | `device/nothing/FroggerPro/prebuilts` | `main` (`897385d`, ahead 2 of origin) | Unstaged `.gitattributes` LFS additions; untracked `kaeru-ai/*`, `privacy/Termux.apk`, `privacy/WhisperPlus.apk{,.meta}`. 1 unpushed LFS object (`privacy/FirefoxFocus.apk`). |
| Frameworks | `frameworks/base` | Detached (`a50a09ec6066`, `m/lineage-24.0`) | Uncommitted GmsCompat/Kaeru framework patches + `systemui-frogger-prompt-feedback.patch` already applied in-tree (do not reapply). |
| Build/ops scripts | `frogger-build` | `main` (`1c33114`, ahead 1 of origin) | Updated pins, fetch script, docs, tests, and `generate-kaeru-app-feed.sh`. `backups/kaeru-prep-20261215/` (186 MiB) is ignored by `.gitignore` and preserved. |

## 2. Git LFS Staging Order (`prebuilts`)

- `device/nothing/FroggerPro/prebuilts/.gitattributes` adds LFS rules for `privacy/Termux.apk` (109 MiB), `kaeru-ai/*.gguf` (469 MiB), and `kaeru-ai/lib/*.so` (157 MiB).
- **Action before committing `prebuilts`**: stage/commit `.gitattributes` **first** before `git add`ing `privacy/Termux.apk` and `kaeru-ai/` so Git LFS clean/smudge filters apply cleanly.
- `privacy/WhisperPlus.apk` (35.1 MiB) is untracked with no LFS rule (consistent with other 35–92 MiB APKs tracked directly in `prebuilts`).
- Hygiene note: `prebuilts/privacy/Dolphy.apk.meta` is an orphan tracked metadata file (already backed up in `frogger-build/backups/kaeru-prep-20261215/`); `Cromite.apk` (309 MiB, LFS) and `GPSTest.apk` (3.3 MiB) remain in `prebuilts/privacy/` unused by `Android.bp`/`privacy.mk`/`apps.list`.

## 3. Offline AI Payload (`prebuilts/kaeru-ai/`)

- **Integrity**: `sha256sum -c SHA256SUMS` passes 10/10 (`Qwen.LICENSE` Apache-2.0, `llama.LICENSE` MIT, `model.gguf`, `bin/llama-completion`, 6 `.so` libraries).
- **Size**: `655,922,696` bytes (`625.54 MiB`) installed ROM payload (`491,400,032` B GGUF v3 model + `164,522,664` B ELFs).
- **ELF & ABI**: All 7 ELFs are AArch64, Android API 28, NDK r29, `BIND_NOW`. `DT_NEEDED` closure is complete (Android `libc`/`libm`/`libdl` + bundled `kaeru-ai/lib/*.so`). `libggml-cpu-android_armv8.0_1.so` is a dlopen plugin (`check_elf_files: false` in `Android.bp:51`), loaded via `GGML_BACKEND_PATH` as verified in `ggml_backend_load_all_from_path`.
- **Linkerconfig**: `/system_ext/bin/` uses the `system` default namespace, which allows `LD_LIBRARY_PATH` and `dlopen()` under `/system_ext/lib64/kaeru-ai`.
- **Soong modules & install paths**: `kaeru_llama_completion` (`/system_ext/bin/kaeru-ai/llama-completion`), `libkaeru_*` (`/system_ext/lib64/kaeru-ai/*.so`), and `kaeru_offline_model` (`/system_ext/etc/kaeru-ai/model.gguf`). Zero module name or stem collisions in `device/nothing/FroggerPro`. Wired in `device.mk:142`.
- **SELinux**: `KaeruAssistant` runs as `untrusted_app` (`appdomain`); `/system_ext/bin/kaeru-ai/llama-completion` & `model.gguf` carry `system_file` and `.so`s carry `system_lib_file`. Base AOSP `app.te` / `domain.te` / `untrusted_app_all.te` permit `execute_no_trans`, `read`, `open`, `getattr`, and `map` without custom sepolicy rules. Runtime verification under installed app UID still required post-build.
- **Optimization note (non-blocking)**: All 7 ELFs are unstripped (`strip: { none: true }`), carrying ~143.4 MiB of DWARF debug info. Preserves verbatim upstream `SHA256SUMS` and fits easily within partition headroom.

## 4. Super Partition Headroom

- `BOARD_SUPER_PARTITION_SIZE`: `9,663,676,416` B (`9,216.00 MiB`); `BOARD_QUALCOMM_DYNAMIC_PARTITIONS_SIZE`: `9,659,482,112` B (`9,212.00 MiB`); Virtual A/B enabled; EROFS (`lz4hc,9`) on all 7 dynamic partitions (`system`, `system_ext`, `product`, `vendor`, `odm`, `system_dlkm`, `vendor_dlkm`).
- Dec 13 built images sum (`out/target/product/FroggerPro`, prior to `kaeru-ai`): `5,636,870,144` B (`5,375.74 MiB`), leaving `3,836.26 MiB` free.
- Adding `kaeru-ai` (`≤625.54 MiB`, smaller after EROFS compression) + ~`6.3 MiB` AVB hashtree + `+25.28 MiB` privacy APK delta leaves **~3,179 MiB (~3.10 GiB) headroom**. No partition-size blocker.

## 5. Provisioning & Signing Checks

- `Termux.apk` (`com.termux` 0.118.3), `TermuxAPI.apk` (`com.termux.api` 0.54.1), and `WhisperPlus.apk` (`org.woheller69.whisperplus` 2.1) match `frogger-build/privacy-app-pins.tsv` SHA-256, F-Droid signing certs, and non-debuggable checks.
- `overlay/FroggerLauncherOverlay` is removed and backed up; zero stale `Dolphy.apk` or `FroggerLauncherOverlay` build references remain in `device.mk`, `Android.bp`, `privacy.mk`, or `apps.list`.
- `frogger-build/release.sh --check-only` passed (releasekey + legal files verified).
