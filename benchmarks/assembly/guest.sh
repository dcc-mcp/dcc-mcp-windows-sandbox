#!/bin/bash
set -eu
umask 077
mkdir -m 700 "$XDG_RUNTIME_DIR" /tmp/result
touch "$XAUTHORITY"
xauth -f "$XAUTHORITY" add "$DISPLAY" . "$(mcookie)"
Xvfb "$DISPLAY" -auth "$XAUTHORITY" -screen 0 1440x900x24 -nolisten tcp -noreset > /tmp/x.log 2>&1 &
for i in $(seq 1 100); do
    test -S /tmp/.X11-unix/X91 && break
    sleep .1
done
dwm >/tmp/wm.log 2>&1 &
wm=$!
dccmcp cua -- host-ensure >/tmp/host.log
kill -0 "$wm"
blender=/opt/blender-5.1.1-linux-x64/blender
"$blender" -b --factory-startup --disable-autoexec --python-exit-code 9 --python-expr 'import bpy; bpy.ops.wm.read_factory_settings(use_empty=True); bpy.context.preferences.view.show_splash=False; bpy.ops.wm.save_userpref(); bpy.ops.wm.save_as_mainfile(filepath="/tmp/fixture.blend")' >/tmp/prefs.log
python3 -c 'import time;print(time.monotonic_ns())' >/tmp/start.ns
"$blender" --disable-autoexec -p 60 50 1320 800 /tmp/fixture.blend --python-exit-code 10 --python /tmp/panel.py -- "$1" >/tmp/blender.log 2>&1 &
app=$!
echo "$app" >/tmp/blender.pid
wait "$app"
