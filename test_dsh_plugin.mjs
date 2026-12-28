// Integration check for the DeepSeek Harness connector (dsh/index.js).
//
// It fakes just enough of the ctx/agent/session API to drive the real plugin
// through one turn with two model steps (as happens when the model calls a
// tool), followed by a fresh turn. The plugin spawns the real bridge.py and
// everthread.py against an isolated EVERTHREAD_HOME.
//
// Usage: node test_dsh_plugin.mjs <empty-home-dir> <python-executable>
// Prints one JSON line; exits non-zero when any check fails.
import { spawn, execFileSync } from 'node:child_process'
import { copyFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const home = process.argv[2]
const python = process.argv[3]
if (!home || !python) {
  console.error('usage: node test_dsh_plugin.mjs <empty-home-dir> <python-executable>')
  process.exit(2)
}

mkdirSync(join(home, '_pkg'), {recursive: true})
copyFileSync(join(here, 'dsh', 'index.js'), join(home, '_pkg', 'index.js'))
writeFileSync(join(home, '_pkg', 'package.json'), JSON.stringify({type: 'module'}))
writeFileSync(join(home, '_pkg', 'local.json'), JSON.stringify({
  home, python, script: join(here, 'bridge.py'),
}))

function cli(...args) {
  return execFileSync(python, ['-s', join(here, 'everthread.py'), ...args], {
    encoding: 'utf8',
    env: {...process.env, EVERTHREAD_HOME: home, PYTHONUTF8: '1'},
  })
}
cli('create', '--project', '桌面宠物', '--style', '耐心老师')
cli('save', '--project', '桌面宠物', '--body', '决定：走路动画需要四帧，禁止上传原图。')

const plugin = await import(pathToFileURL(join(home, '_pkg', 'index.js')).href)
let contextConfig = null
const handlers = {}
const ctx = {
  effect(fn) { fn() },
  systemPrompt: { context(cfg) { contextConfig = cfg } },
  on(event, fn) { (handlers[event] ||= []).push(fn) },
}
plugin.apply(ctx)
const preStep = handlers['agent/pre-step']?.[0]
const onSession = handlers['session/event']?.[0]
if (!preStep || !onSession || !contextConfig) {
  console.error('plugin did not register the expected hooks')
  process.exit(2)
}

const session = {id: 'sess-multistep-test'}
const agent = {session}
const userMsg = {id: 'user-1', source: {kind: 'user'}, content: [{type: 'text', text: '桌宠继续，先帮我看看动画文件'}]}
const messages = [userMsg]
const next = async () => {}

// Step 1: first model request of the turn.
await preStep({agent, turn: 7, messages}, next)
const step1 = contextConfig.text({agent, session}) || ''

// The model called a tool; its result is now part of the history and the
// driver assembles the next step of the SAME turn and calls pre-step again.
messages.push({id: 'asst-1', source: {kind: 'assistant'}, content: [{type: 'text', text: '我先看看文件。'}]})
messages.push({id: 'tool-1', source: {kind: 'tool'}, content: [{type: 'text', text: '已读取动画文件。'}]})
await preStep({agent, turn: 7, messages}, next)
const step2 = contextConfig.text({agent, session}) || ''

// Final answer of the turn -> Stop event should persist the reply.
onSession(session, {type: 'assistant/message', data: {turn: 7, message: {content: [{type: 'text', text: '已完成：四帧动画验证通过。'}]}}})
onSession(session, {type: 'turn/end', data: {turn: 7}})
// The Stop handler runs asynchronously and spawns a Python process; leave a
// generous window for busy Windows runners instead of the old 6s deadline.
const deadline = Date.now() + 15000
let stopSaved = false
await new Promise(r => setTimeout(r, 150))
while (Date.now() < deadline) {
  if (cli('recall', '--project', '桌面宠物').includes('四帧动画验证通过')) {
    stopSaved = true
    break
  }
  await new Promise(r => setTimeout(r, 100))
}

// A new turn must fetch fresh memory (signature changed by a new decision).
cli('save', '--project', '桌面宠物', '--body', '决定：背景色用米色。')
const userMsg2 = {id: 'user-2', source: {kind: 'user'}, content: [{type: 'text', text: '桌宠的背景色用什么？'}]}
await preStep({agent, turn: 8, messages: [userMsg, userMsg2]}, next)
const turn2 = contextConfig.text({agent, session}) || ''

// Concurrent pre-step calls for the same key must share one request.
const concurrentSession = {id: 'sess-concurrent-test'}
const concurrentAgent = {session: concurrentSession}
const concurrentMsgs = [{id: 'cu-1', source: {kind: 'user'}, content: [{type: 'text', text: '桌宠继续'}]}]
await Promise.all([
  preStep({agent: concurrentAgent, turn: 1, messages: concurrentMsgs}, next),
  preStep({agent: concurrentAgent, turn: 1, messages: concurrentMsgs}, next),
])
const concurrentOut = contextConfig.text({agent: concurrentAgent, session: concurrentSession}) || ''

// Earlier opt-out or long user history must not poison later turns.
const historySession = {id: 'sess-history-test'}
const historyAgent = {session: historySession}
const oldOptOut = {id: 'hu-0', source: {kind: 'user'}, content: [{type: 'text', text: '这次别记'}]}
const bigFiller = {id: 'hu-big', source: {kind: 'user'}, content: [{type: 'text', text: 'x'.repeat(8100)}]}
const freshMsg = {id: 'hu-1', source: {kind: 'user'}, content: [{type: 'text', text: '桌宠继续看动画'}]}
await preStep({agent: historyAgent, turn: 1, messages: [oldOptOut, bigFiller, freshMsg]}, next)
const historyOut = contextConfig.text({agent: historyAgent, session: historySession}) || ''

// Steering with a new user message in the same turn must evaluate only the new message.
const steerSession = {id: 'sess-steer-test'}
const steerAgent = {session: steerSession}
const steer1 = {id: 'su-1', source: {kind: 'user'}, content: [{type: 'text', text: '桌宠动画'}]}
await preStep({agent: steerAgent, turn: 3, messages: [steer1]}, next)
const steerOut1 = contextConfig.text({agent: steerAgent, session: steerSession}) || ''
const steer2 = {id: 'su-2', source: {kind: 'user'}, content: [{type: 'text', text: '换个话题，今天吃什么'}]}
await preStep({agent: steerAgent, turn: 3, messages: [steer1, steer2]}, next)
const steerOut2 = contextConfig.text({agent: steerAgent, session: steerSession}) || ''

// Hold a real SQLite write lock beyond the bridge deadline. Step two
// receives no new user message, as with the DSH next-step inbox.
const locker=spawn(python, ['-u','-c',`
import sqlite3,sys
db=sqlite3.connect(sys.argv[1])
db.execute("BEGIN IMMEDIATE")
print("locked",flush=True)
sys.stdin.readline()
db.rollback()
db.close()
`, join(home,'memory.db')],{stdio:['pipe','pipe','inherit']})
const closed=new Promise(resolve=>locker.once('close',resolve))
const retryAgent={session:{id:'retry-db'}}
const retryContext=()=>contextConfig.text({agent:retryAgent}) || ''
let blocked
try {
  await new Promise((resolve,reject)=>{
    locker.stdout.once('data', data=>String(data).includes('locked')?resolve():reject(Error('lock')))
    locker.once('error',reject)
    locker.once('exit',()=>reject(Error('locker exited')))
  })
  await preStep({agent:retryAgent,turn:1,messages:[userMsg]}, next)
  blocked=retryContext()
} finally {
  locker.stdin.end('release\n')
  await closed
}
await preStep({agent:retryAgent,turn:1,messages:[]}, next)
const recovered=retryContext()
await preStep({agent:retryAgent,turn:1,messages:[]}, next)
const retained=retryContext()
await preStep({agent:retryAgent,turn:2,messages:[]}, next)
const emptyNext=retryContext()

const checks = {
  lock_recovery: !blocked && recovered.includes('四帧') && retained===recovered && !emptyNext,
  step1_has_memory: step1.includes('四帧'),
  step2_has_memory: step2.includes('四帧'),
  stop_saved_reply: stopSaved,
  turn2_has_new_memory: turn2.includes('米色'),
  concurrent_keeps_memory: concurrentOut.includes('四帧'),
  history_not_poisoned: historyOut.includes('四帧'),
  steer_drops_old_project: steerOut1.includes('四帧') && !steerOut2.includes('四帧'),
}
console.log(JSON.stringify({
  ...checks,
  lengths: {
    step1: step1.length, step2: step2.length, turn2: turn2.length,
    concurrent: concurrentOut.length, history: historyOut.length,
    steer1: steerOut1.length, steer2: steerOut2.length,
  },
}))
process.exit(Object.values(checks).every(Boolean) ? 0 : 1)
