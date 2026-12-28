import {execFile} from 'node:child_process'
import {readFileSync} from 'node:fs'

export const name = 'everthread'
export const inject = ['systemPrompt']

// Every call has its own stdin. Never put a message in a shell command or log.
async function ask(payload) {
  const cfg = JSON.parse(readFileSync(new URL('./local.json', import.meta.url),'utf8'))
  return new Promise(resolve => {
    const child = execFile(cfg.python, ['-E','-s',cfg.script,'dsh'], {
      timeout:4500, windowsHide:true, maxBuffer:512000,
      env:{...process.env,EVERTHREAD_HOME:cfg.home}
    }, (err,out)=>{
      if(err){ resolve({ok:false,context:''}); return }
      try { resolve({ok:true,context:JSON.parse(out).hookSpecificOutput?.additionalContext || ''}) }
      catch { resolve({ok:false,context:''}) }
    })
    child.stdin.on('error',()=>{})
    child.stdin.end(JSON.stringify(payload))
  })
}
const textOf = msg => (msg?.content||[]).filter(x=>x.type==='text').map(x=>x.text).join('\n')

export function apply(ctx) {
  const states=new WeakMap()
  ctx.effect(()=>ctx.systemPrompt.context({
    name:'everthread:notes',order:925,interpolate:false,
    text:({agent,session})=>states.get(agent?.session||session)?.context||''
  }))
  ctx.on('agent/pre-step',async ({agent,turn,messages},next)=>{
    const session=agent.session
    try {
      const user=messages.filter(m=>m.source?.kind==='user')
      const lastUser=user.at(-1)
      if(lastUser && lastUser.id!=null && turn!=null && session?.id){
        const key=String(turn)+':'+lastUser.id
        const previous=states.get(session)
        // One turn can have several steps (model -> tool -> model ...).
        // The bridge only answers the first step, so keep that packet for
        // every remaining step of the same turn. A new user message or a new
        // turn has a different key and starts with a fresh state. Concurrent
        // pre-step calls for the same key share one in-flight request.
        const state=previous?.key===key ? previous : {turn,context:'',answer:'',key,fetched:false,pending:null}
        states.set(session,state)
        if(!state.fetched){
          if(!state.pending){
            state.pending=ask({session_id:session.id,turn_id:state.key,
              hook_event_name:'UserPromptSubmit',prompt:textOf(lastUser)}).then(res=>{
              state.pending=null
              if(res.ok){
                state.context=res.context
                state.fetched=true
              } else {
                state.context=''
              }
            })
          }
          await state.pending
        }
      }
    } catch { states.delete(session) }
    return next()
  })
  ctx.on('session/event',(session,event)=>{
    const state=states.get(session)
    if(!state || event.data?.turn!==state.turn)return
    if(event.type==='assistant/message')state.answer=textOf(event.data.message)
    if(event.type==='turn/end'){
      states.delete(session)
      if(state.answer)ask({session_id:session.id,turn_id:state.key,
        hook_event_name:'Stop',last_assistant_message:state.answer}).catch(()=>{})
    }
  })
}
