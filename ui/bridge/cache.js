// Cache Storage is exclusively for static parts. Inventory uses a separate store.
async function loadJiangnan(mount){
 const root=document.getElementById('pywebio-scope-overview')
 if(!root)return
 if(mount){
  if(document.getElementById('jn-host'))return
  window.jnLoading=channel
 }else if(window.jnLoading!==channel||window.jnReceivePart)return
 const active=()=>root.isConnected&&window.jnLoading===channel
 const keys=[...new Set(manifest.flat())], pieces=new Map()
 const mediaKeys=typeof library==='undefined'?[]:Object.values(library).flat()
 if(!mount)keys.push(...new Set(mediaKeys))
 const staticKeys=new Set(keys)
 const keep=new Set([...staticKeys,...mediaKeys])
 if(mount)for(const key of new Set(Object.values(sectionKeys)))if(!staticKeys.has(key))keys.push(key)
 const url=key=>location.origin+'/.jn-static-v1/'+key
 const encoder=new TextEncoder()
 async function valid(key,text){
  const hash=await crypto.subtle.digest('SHA-256',encoder.encode(text))
  return Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,'0')).join('')===key
 }
 let cache,timer,receive
 const notice=document.createElement('div')
 notice.style.cssText='position:fixed;inset:0;z-index:9998;display:grid;place-content:center;background:#f7eed6;color:#244f4a'
 notice.textContent='江南巡抚 · 正在检查本地资源'
 if(mount)document.body.append(notice)
 const observer=new MutationObserver(()=>{if(!active()){notice.remove();observer.disconnect()}})
 observer.observe(document.body,{subtree:true,childList:true})
 try{
  const restored=mount&&restoreSections(valid,pieces)
  if(window.isSecureContext&&crypto.subtle){
   try{
    cache=await caches.open('jn-dashboard-static-v1')
    await Promise.all([...staticKeys].map(async key=>{
     try{
      const hit=await cache.match(url(key))
      if(!hit||!active())return
      const text=await hit.text()
      if(await valid(key,text))pieces.set(key,text)
     }catch{/* A missing or unreadable part is downloaded again. */}
    }))
   }catch{/* Private browsing can disable persistent storage. */}
  }
  await restored
  if(!active())return
  if(!mount&&!cache)return
  const missing=new Set(keys.filter(key=>!pieces.has(key)))
  if(missing.size)await new Promise((resolve,reject)=>{
   function progress(){
    notice.textContent='江南巡抚 · 加载资源 '+pieces.size+' / '+keys.length
    clearTimeout(timer)
    timer=setTimeout(()=>reject(Error('Resource timeout')),60000)
   }
   progress()
   receive=window.jnReceivePart=async(id,key,text)=>{
    if(id!==channel||!missing.has(key)||!active())return
    try{
     if(cache&&!await valid(key,text))throw Error('Resource checksum mismatch')
     missing.delete(key)
     pieces.set(key,text)
     if(cache&&staticKeys.has(key))cache.put(url(key),new Response(text)).catch(()=>{})
     progress()
     if(!missing.size)resolve()
    }catch(error){reject(error)}
   }
   WebIO.pushData([...missing],assetCallback)
  })
  if(!active())return
  const join=list=>list.map(key=>pieces.get(key)).join('')
  if(mount)mount(join(manifest[0])+liveDocument(pieces)+join(manifest[1]),cache,url,valid)
  notice.remove()
  observer.disconnect()
  if(cache)cache.keys().then(entries=>Promise.all(entries.filter(entry=>
   !keep.has(entry.url.split('/').pop())).map(entry=>cache.delete(entry)))).catch(()=>{})
 }catch(error){
  console.warn('Jiangnan UI',error)
  if(!mount){observer.disconnect();return}
  notice.textContent='界面资源加载失败，点击重新加载'
  notice.onclick=()=>location.reload()
 }finally{
  if(!notice.isConnected)observer.disconnect()
  clearTimeout(timer)
  if(window.jnReceivePart===receive)delete window.jnReceivePart
 }
}
