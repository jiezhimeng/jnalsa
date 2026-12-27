// Prioritize visible components over speculative downloads. Keep media outside the control queue.
function connectResources(frame,port,cache,url,valid){
 const inflight=new Map(),memory=new Map(),queue=new Set()
 let scheduled=false,closed=false
 function pump(){
  scheduled=false
  if(closed||!frame.isConnected)return
  const keys=[...queue].slice(0,6)
  keys.forEach(key=>queue.delete(key))
  if(keys.length)WebIO.pushData(keys,mediaCallback)
  if(queue.size)setTimeout(pump,20)
 }
 function fetchPart(key){
  if(memory.has(key))return Promise.resolve(memory.get(key))
  if(inflight.has(key))return inflight.get(key).promise
  const entry={}
  inflight.set(key,entry)
  entry.promise=(async()=>{
   try{
    const hit=await cache?.match(url(key))
    if(hit){
     const text=await hit.text()
     if(await valid(key,text))return text
    }
   }catch{}
   if(closed||!frame.isConnected)throw Error('Page closed')
   return new Promise((resolve,reject)=>{
    entry.resolve=resolve
    entry.reject=reject
    entry.timer=setTimeout(()=>reject(Error('Media timeout')),30000)
    queue.add(key)
    if(!scheduled){scheduled=true;queueMicrotask(pump)}
   })
  })().finally(()=>{clearTimeout(entry.timer);inflight.delete(key)})
  return entry.promise
 }
 const receive=window.jnMedia=async(id,key,text)=>{
  if(id!==channel||closed)return
  const entry=inflight.get(key)
  if(!entry?.resolve)return
  try{
   if(window.isSecureContext&&crypto.subtle&&!await valid(key,text))throw Error('Invalid media')
   try{
    if(cache)await cache.put(url(key),new Response(text))
    else memory.set(key,text)
   }catch{memory.set(key,text)}
   entry.resolve(text)
  }catch(error){entry.reject(error)}
 }
 async function request(resource){
  if(!Object.hasOwn(library,resource))return
  try{
   const chunks=await Promise.all(library[resource].map(fetchPart))
   if(!closed)port.postMessage({resource,content:chunks.join('')})
  }catch{if(!closed)port.postMessage({resource})}
 }
 async function preload(){
  if(!cache||navigator.connection?.saveData)return
  const known=new Set((await cache.keys()).map(item=>item.url))
  const keys=Object.entries(library).sort(([a],[b])=>Number(a==='maps')-Number(b==='maps'))
   .flatMap(([,list])=>list).filter(key=>!known.has(url(key)))
  while(keys.length&&!closed&&frame.isConnected){
   if(document.hidden){await new Promise(r=>setTimeout(r,1500));continue}
   await Promise.all(keys.splice(0,3).map(fetchPart))
   await new Promise(r=>setTimeout(r,35))
  }
 }
 frame.addEventListener('load',()=>setTimeout(()=>preload().catch(()=>{}),200),{once:true})
 return {request,close(){
  closed=true
  for(const entry of inflight.values())entry.reject?.(Error('Page closed'))
  if(window.jnMedia===receive)delete window.jnMedia
 }}
}
