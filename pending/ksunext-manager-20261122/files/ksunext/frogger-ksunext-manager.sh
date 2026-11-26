#!/system/bin/sh
# Install the KernelSU-Next manager that ships in the ROM (started by init.frogger-ksunext.rc).
#
# KernelSU-Next only recognizes a manager under /data/app, so the ROM carries the APK in
# /system_ext/etc/froggerpro/ and installs it here. It installs when the ROM's APK differs from
# the one last installed (first boot after a wipe, or a ROM with a newer manager). If you
# uninstall the manager yourself it stays uninstalled until the ROM ships a different APK;
# delete /data/local/froggerpro/ksunext-manager.sha256 and reboot to get it back.

APK=/system_ext/etc/froggerpro/KernelSU_Next.apk
PKG=com.rifsxd.ksunext
DIR=/data/local/froggerpro
LOG="$DIR/ksunext-manager.log"
STAMP="$DIR/ksunext-manager.sha256"

mkdir -p "$DIR" && chmod 0700 "$DIR"
exec >>"$LOG" 2>&1
echo "== $(date '+%F %T') frogger-ksunext-manager"

[ -f "$APK" ] || { echo "no $APK in this ROM; nothing to do"; exit 0; }
want=$(sha256sum "$APK" | cut -d' ' -f1)
have=$(cat "$STAMP" 2>/dev/null)

if [ "$want" = "$have" ]; then
    if pm path "$PKG" >/dev/null 2>&1; then
        echo "manager $want already installed"
    else
        echo "manager $want was installed before and has been removed; delete $STAMP to reinstall"
    fi
    exit 0
fi

# boot_completed is set before every package manager command is ready on some boots.
i=0
while [ "$i" -lt 60 ] && ! pm path android >/dev/null 2>&1; do sleep 2; i=$((i + 1)); done

if out=$(pm install -r "$APK" 2>&1); then
    echo "$out"
    echo "$want" > "$STAMP"
    echo "installed $PKG from $APK"
else
    echo "$out"
    case "$out" in
        *UPDATE_INCOMPATIBLE*)
            echo "A $PKG signed with a different key is installed. Uninstall it" \
                 "(pm uninstall $PKG) and reboot to get the ROM's manager." ;;
    esac
    exit 1
fi
