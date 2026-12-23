// Only the upstream X11 input driver. No Electron account, cloud service or overlay.
import { openX11 } from '/opt/valen/desktop/x11.mjs';
import { createInterface } from 'node:readline';
import { existsSync, readdirSync } from 'node:fs';

if (!existsSync('/run/.containerenv') || process.env.DISPLAY !== ':91' ||
    readdirSync('/sys/class/net').join() !== 'lo') throw Error('Offline guest required');
const [pid, hwnd] = process.argv.slice(2).map(Number);
const driver = openX11({}, {scaleFactor: 1});
try {
  for await (const line of createInterface({input: process.stdin})) {
    const {x, y} = JSON.parse(line);
    if (driver.foreground() !== hwnd || driver.focusPid(hwnd) !== pid) throw Error('Target changed');
    const bounds = driver.windowBounds(hwnd);
    if (!bounds || x < bounds.x || y < bounds.y ||
        x >= bounds.x + bounds.width || y >= bounds.y + bounds.height) throw Error('Out of bounds');
    driver.move({x, y});
    driver.sample();
    await new Promise(resolve => setTimeout(resolve, 50));
    if (driver.foreground() !== hwnd || driver.focusPid(hwnd) !== pid) throw Error('Target changed');
    driver.button('left', true);
    driver.button('left', false);
    console.log('{"ok":true}');
  }
} finally { driver.close(); }
