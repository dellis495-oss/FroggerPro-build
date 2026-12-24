@echo off
rem SPDX-FileCopyrightText: 2026 ReapinOnline ^<reaper@reapingonline.org^>
rem SPDX-License-Identifier: GPL-3.0-only
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\wsl.exe" -d kali-linux -u root -- /home/reaps/ryu/ryukaeru.sh %*
exit /b %errorlevel%
