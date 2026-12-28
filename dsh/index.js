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
      try {
        const response=JSON.parse(out)
        resolve({ok:!response.retryable,context:response.hookSpecificOutput?.additionalContext || ''})
      }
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
      const lastUser=messages.filter(m=>m.source?.kind==='user').at(-1)
      let state=states.get(session)
      if(state && (state.turn!==turn || (lastUser && lastUser.id==null))){
        states.delete(session)
        state=undefined
      }
      if(lastUser?.id!=null && turn!=null && session?.id){
        const key=String(turn)+':'+lastUser.id
        if(state?.key!==key){
          state={turn,key,context:'',answer:'',pending:null,attempts:0,
                 request:{session_id:session.id,turn_id:key,
                          hook_event_name:'UserPromptSubmit',prompt:textOf(lastUser)}}
          states.set(session,state)
        }
      }
      // The host can send an empty claimed-message batch after a tool call.
      // Retry once at the next step, not within the failed step. An intentional
      // empty result is final. Never resend the user prompt on every step.
      if(state?.request && !state.pending){
        const current=state
        current.attempts++
        current.pending=ask(current.request).then(res=>{
          if(res.ok) current.context=res.context
          if(res.ok || current.attempts>=2) current.request=null
        }).finally(()=>{ current.pending=null })
      }
      if(state?.pending) await state.pending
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
