// Only the native keyboard transports are loaded. There is no shell or model tool API.
const fs=require('node:fs')
const {createInterface}=require('node:readline')
if (!fs.existsSync('/run/.containerenv') || process.env.DISPLAY!==':91' ||
    fs.readdirSync('/sys/class/net').join()!=='lo') throw Error('not an offline guest')
const [name,pid,xid]=process.argv.slice(2)
async function main(){
  const sky=name==='opensky'?require('/opt/opensky/app/linux.js').linux():null
  const native=sky?null:(await import('/opt/valen/desktop/bench-x11.mjs')).x11Api()
  const symbols={".":"period","-":"minus",ctrl:"Control_L",shift:"Shift_L"}
  for await (const line of createInterface({input:process.stdin})){
    const keys=JSON.parse(line)
    if(keys.length>64)throw Error("long sequence")
    for(const chord of keys){
      if(sky) {
        if(await sky.keyboardTarget()!==xid)throw Error("focus changed")
        await sky.press(chord.toLowerCase())
      }else{
        if(native.foreground()!==+xid || native.focusPid(+xid)!==+pid)throw Error('not the indicated window')
        const codes=chord.toLowerCase().split('+').map(k=>native.scanCode(symbols[k]||k))
        if(codes.some(x=>!x))throw Error('key not available')
        try { for(const c of codes) native.key(c,true) }
        finally {for(const c of codes.reverse())native.key(c,false);native.flush()}
      }
      await new Promise(done=>setTimeout(done,22))
    }
    console.log('ok')
  }
  native?.close()
}
main().catch(e=>{console.error(e.message);process.exitCode=1})
