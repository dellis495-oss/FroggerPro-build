#!/bin/sh
# Packages may not start services while kali-full-tools installs. Otherwise allow everything.
[ ! -e /run/kali-full-tools.active ] || exit 101
exit 0
