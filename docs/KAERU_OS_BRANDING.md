# Ryū KaeruOS branding (started 2026-11-22; named Kaeru OS until 19:10)

![Ryū KaeruOS](../device/nothing/FroggerPro/branding/art/ryu-kaeruos-art-2000.jpg)

Ryū KaeruOS ("dragon frog") is its own ROM; LineageOS 24.0 is the base. Rule of thumb: rename what is ours, keep
LineageOS where something really is Lineage's (license/legal attribution, the SDK API level,
features that talk to LineageOS servers).

## Done (in tree, takes effect on the next build)

| What | Where |
|---|---|
| Flat emblem (fallback / small sizes), SVG + PNG, wordmark | `device/nothing/FroggerPro/branding/` (regenerate everything: `python3 make-branding.py`, run from that directory) |
| Logo artwork (master) | `branding/art/ryu-kaeruos-art-2000.jpg` (2048x2048, background #060a0d); earlier `kaeru-logo-art-2000.jpg`; animation reference `ryu-kaeruos-reference.gif` |
| Full-screen boot animation from the artwork, styled on the reference GIF: art at full width melting into a backdrop built from its own edges, 1.2 s fade/settle, 2 s seamless loop (fire along the dragon ring, embers rising up the whole screen, heat glow from the bottom, glint up the blade, dragon eye pulse), fade out. Frames 945x2100 RGBA WebP stretched by the GPU to 1260x2800 (desc.txt), so the loop's textures stay ~476 MB instead of ~850 MB; RGBA keeps 8-bit colour (opaque frames decode as RGB565 and band) | `branding/bootanimation.zip` + content-named copy `bootanimation-<hash>.zip` (what the build uses: Lineage's rule doesn't notice a changed file at the same path), `TARGET_BOOTANIMATION` + `TARGET_SCREEN_*` in `BoardConfig.mk` |
| Default wallpaper (1260x2800, art centred on #060a0d; nodpi + xxhdpi + xxxhdpi so it beats Lineage's own) | `overlay/FroggerFrameworkOverlay/res/drawable-*/default_wallpaper.jpg` |
| Chroots app adaptive launcher icon (emblem, wordmark cropped off) | `apps/RyuHeart/res/mipmap-*`, `values/colors.xml` |
| Package name `RyuKaeruOS-<version>-<date>-FroggerPro.zip` | `TARGET_ROM_PACKAGE_NAME` in `ryukaeruos_FroggerPro.mk`, `patches/0014-lineage-bacon-rom-package-name.patch` |
| Version 0.1: `ro.kaeru.name=RyuKaeruOS`, `ro.kaeru.version`, `ro.kaeru.base=LineageOS` | `ryukaeruos_FroggerPro.mk` (`KAERU_VERSION`) |
| `RyuKaeruOS` in the base version string | `TARGET_UNOFFICIAL_BUILD_ID` |
| About phone: "Ryū KaeruOS version" | `overlay/FroggerLineageOverlay/res/values/strings.xml` |
| LineageParts title: "Ryū KaeruOS settings" | `overlay/FroggerLineagePartsOverlay/` |
| Updater never contacts download.lineageos.org (server URL -> 127.0.0.1); local zip installs still work; header "Ryū KaeruOS (based on LineageOS 24.0)" | `overlay/FroggerUpdaterOverlay/` |
| LineageOS statistics can't upload (stats URL -> 127.0.0.1; already opt-in and off by default) | `overlay/FroggerLineagePartsOverlay/` |

Kept as LineageOS on purpose: "LineageOS legal", "LineageOS API level", "LineageOS statistics"
(reports to LineageOS servers).

## Next layers (suggested order)

1. **Ryū KaeruOS update feed**: host a JSON list of `{datetime, filename, id, romtype, size, url,
   version}` over HTTPS (GitHub releases + a raw JSON file work) and put its URL in
   `overlay/FroggerUpdaterOverlay/res/values/strings.xml` (`updater_server_url`). Use the
   overlay, not the `lineage.updater.uri` property: `updater_app` cannot read unlabeled props.
2. **Own version in About phone**: show "Ryū KaeruOS 0.1 (based on LineageOS 24.0)" instead of
   the Lineage display string; small patch to `vendor/lineage/config/version.mk` or a
   Settings preference reading `ro.kaeru.version`.
3. **AERA recovery splash: done** (`patches/aera/0004`, image `branding/aera/ryu_kaeruos_splash.inc`, applied by `/mnt/frogger/aera-16.0/build-froggerpro.sh`). Still to do: setup wizard welcome with the artwork. (The KernelSU manager icon cannot change: it is KernelSU's signed APK.)
4. **Source and license housekeeping** if it is shared: a Ryū KaeruOS manifest repo, NOTICE
   with LineageOS/AOSP/GPL sources, the GPL source offers already noted in `prebuilts/*/SOURCE.md`.
