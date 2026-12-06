import type { PageContext } from '../types/aiEngineV2'
export interface TurnBody {conversation_id:string;expected_context_revision:number;query:string;page_context:PageContext|null}
export interface TurnTicket {key:string;body:Readonly<TurnBody>}
export function newTurn(body:TurnBody):TurnTicket {
 // Retain this ticket through a lost POST response; only explicit regeneration
 // gets a new key. A reconnect must use GET events, never newTurn.
 return {key:crypto.randomUUID(),body:structuredClone(body)}
}
export function pageContext(query:Record<string,unknown>, explicitlyAttached=false):PageContext {
 const value=(k:string)=>typeof query[k]==='string'?String(query[k]):null
 return {entity_id:value('entity_id'),snapshot_id:value('snapshot_id'),filter_task_id:value('filter_task_id'),explicitly_attached:explicitlyAttached}
}
export async function postTurn(ticket:TurnTicket,token:string,signal?:AbortSignal):Promise<Response>{
 return fetch('/api/v2/chat/stream',{method:'POST',signal,headers:{'Content-Type':'application/json','Authorization':`Bearer ${token}`,'Idempotency-Key':ticket.key},body:JSON.stringify(ticket.body)})
}
export async function resumeTurn(runId:string,token:string,lastEventId?:string,signal?:AbortSignal):Promise<Response>{
 const headers:Record<string,string>={'Authorization':`Bearer ${token}`}
 if(lastEventId)headers['Last-Event-ID']=lastEventId
 return fetch(`/api/v2/chat/runs/${encodeURIComponent(runId)}/events`,{method:'GET',headers,signal,cache:'no-store'})
}
