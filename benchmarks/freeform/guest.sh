#!/bin/bash
set -eu
umask 077
mkdir -m 700 "$XDG_RUNTIME_DIR" /tmp/result
touch "$XAUTHORITY"
xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
Xvfb "$DISPLAY" -auth "$XAUTHORITY" -screen 0 1440x900x24 -nolisten tcp -noreset >/tmp/x.log 2>&1 &
for i in $(seq 1 100); do
    test -S /tmp/.X11-unix/X91 && break
    sleep .1
done
dwm >/tmp/wm.log 2>&1 &
wm=$!
dcc-cua host-ensure >/tmp/host.log
kill -0 "$wm"
blender=/opt/blender-5.1.1-linux-x64/blender
# Untouched empty document. Stock preferences with splash disabled.
mkdir -p "$HOME/.config/blender/5.1/config"
cp /tmp/userpref.blend "$HOME/.config/blender/5.1/config/userpref.blend"
cp /tmp/blank.blend /tmp/fixture.blend
chmod 600 /tmp/fixture.blend
sha256sum /tmp/fixture.blend >/tmp/result/original.sha256
date +%s%N >/tmp/started.ns
"$blender" --disable-autoexec -t 6 -p 60 50 1320 800 /tmp/fixture.blend >/tmp/blender.log 2>&1 &
app=$!
echo "$app" >/tmp/blender.pid
wait "$app"
