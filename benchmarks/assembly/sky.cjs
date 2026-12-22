const {linux} = require('/opt/opensky/app/linux.js')
const fs = require('node:fs')
if (process.env.DISPLAY !== ':91' || !fs.existsSync('/run/.containerenv') || fs.readdirSync('/sys/class/net').join() !== 'lo') throw Error("Offline guest required")
const driver = linux()
const xid = process.argv[3]
async function run() {
  for await (const line of require('node:readline').createInterface({input: process.stdin})) {
    const {x,y} = JSON.parse(line)
    if (!driver.x11 || await driver.keyboardTarget() !== xid || !(0 <= x && x < 1440 && y >= 19 && y < 900)) throw Error('Target changed')
    await driver.move({x,y})
    await new Promise(resolve=>setTimeout(resolve,50))
    if (await driver.keyboardTarget() !== xid) throw Error('Target lost')
    await driver.click(null,'left',1)
    console.log('{"ok":true}')
  }
}
run().catch(e => { console.error(e.message);process.exitCode=1 })
