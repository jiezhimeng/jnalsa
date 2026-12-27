// Run in the dashboard session. The sandbox receives only this dedicated port.
(()=>{
 const root=document.getElementById('pywebio-scope-overview')
 if(!root||document.getElementById('jn-host'))return
 const host=document.createElement('section')
 host.id='jn-host'
 host.style.cssText='position:fixed;inset:0;z-index:9999;background:#f7eed6;display:grid;grid-template-rows:minmax(0,1fr)'
 // Alas overlays the entire first 51 CSS pixels with its draggable title bar.
 // Keep even modal close buttons outside that area by sizing the iframe itself.
 let content=markup
 if(navigator.userAgent.includes('Electron/')||window.electron||document.body.classList.contains('jn-desktop')){
  host.style.gridTemplateRows='51px minmax(0,1fr)'
  const title=document.createElement('div')
  title.textContent='江南巡抚'
  title.style.cssText='display:flex;align-items:center;gap:9px;padding:0 200px 0 12px;white-space:nowrap;overflow:hidden;box-sizing:border-box;color:#244f4a;font:26px/50px STXingkai,KaiTi,serif;letter-spacing:2px;border-bottom:1px solid #b79962;background:#f7eed6'
  const portrait=markup.match(/<link rel="icon" href="(data:image[/]png;base64,[^"]+)"/)
  if(portrait){
   const img=new Image(40,40)
   img.alt=''
   img.draggable=false
   img.style.cssText='flex:none;pointer-events:none'
   img.src=portrait[1]
   title.prepend(img)
  }
  host.append(title)
  content=markup.replace('<html lang="zh-CN">','<html lang="zh-CN" class="jn-window">')
 }
 const frame=document.createElement('iframe')
 frame.title='江南巡抚'
 frame.sandbox='allow-scripts allow-downloads'
 frame.style.cssText='width:100%;height:100%;border:0'
 const {port1,port2}=new MessageChannel()
 const reply=(key,data)=>{
  if(key!==channel||!host.isConnected||disconnected)return
  if(data.sections){
   Object.assign(data.patch,mergeSections(data.sections,data.removed))
   delete data.sections
   delete data.removed
  }
  port1.postMessage(data)
 }
 window.jnReply=reply
 // Mirror only what the authenticated overview has already received.
 const shot=root.querySelector('#alas-monitor-screenshot')
 const log=root.querySelector('#pywebio-scope-log')
 let watching=false,logTimer,lastLogs
 function sendLogs(){
  logTimer=null
  if(!watching||document.hidden||!log)return
  const text=log.textContent.slice(-80000).split('\n').slice(-500).join('\n')
  if(lastLogs!==text)port1.postMessage({inspection:'log',text})
  lastLogs=text
 }
 const changes=new MutationObserver(()=>{
  if(!logTimer)logTimer=setTimeout(sendLogs,300)
 })
 async function sendFrame(){
  const url=shot?.dataset.objectUrl
  if(!watching||document.hidden||!url?.startsWith('blob:'))return
  try{
   const image=await (await fetch(url)).blob()
   if(watching&&url===shot.dataset.objectUrl&&image.type.startsWith('image/')){
    port1.postMessage({inspection:'frame',image,time:Number(shot.dataset.captureTime)})
   }
  }catch{ /* The overview may revoke a frame while replacing it. */ }
 }
 function watch(on){
  if(shot){shot.dataset.watching=String(on);shot.syncWatch?.()}
  if(watching!==on&&typeof watchCallback!=='undefined'&&!disconnected&&host.isConnected)
   WebIO.pushData(on,watchCallback)
  watching=on
  changes.disconnect()
  clearTimeout(logTimer)
  logTimer=null
  lastLogs=null
  shot?.removeEventListener('load',sendFrame)
  if(!on)return
  if(log)changes.observe(log,{childList:true,subtree:true,characterData:true})
  shot?.addEventListener('load',sendFrame)
  sendFrame()
  sendLogs()
 }
 // Keep the rendered frame readable until a fresh authenticated session is possible.
 let disconnected=false,retryTimer,delay=4000,checking=false
 async function reconnect(){
  if(checking||!disconnected||!host.isConnected)return
  clearTimeout(retryTimer)
  checking=true
  const abort=new AbortController()
  const timeout=setTimeout(()=>abort.abort(),6000)
  try{
   if(navigator.onLine){
    const response=await fetch('/map-theme.css',{cache:'no-store',signal:abort.signal})
    if(host.isConnected&&(response.ok||[401,403].includes(response.status))){
     location.reload()
     return
    }
   }
  }catch{/* No server yet. Keep the last confirmed view. */}
  finally{checking=false;clearTimeout(timeout)}
  delay=Math.min(delay*2,30000)
  retryTimer=setTimeout(reconnect,delay)
 }
 function disconnect(){
  if(disconnected||!root.isConnected||!host.isConnected)return
  disconnected=true
  window.reload=0
  watch(false)
  port1.postMessage({disconnected:true})
  retryTimer=setTimeout(reconnect,delay)
 }
 WebIO._state.CurrentSession.on_session_close(disconnect)
 window.addEventListener('offline',disconnect)
 window.addEventListener('online',reconnect)
 const media=typeof connectResources==='function'?connectResources(frame,port1,mediaCache,mediaUrl,verifyMedia):null
 port1.onmessage=({data})=>{
  if(data.resource){media?.request(data.resource);return}
  if(data.resumePage){
   try{sessionStorage.setItem('jn-resume-'+profileKey,String(data.resumePage))}catch{}
   return
  }
  if(disconnected||!navigator.onLine)return
  if(data.inspection==='watch'){watch(data.on);return}
  if(host.isConnected&&root.isConnected)WebIO.pushData(data,callback_id)
 }
 frame.onload=()=>frame.contentWindow.postMessage('jn-control','*',[port2])
 const url=URL.createObjectURL(new Blob([content],{type:'text/html;charset=UTF-8'}))
 frame.src=url
 host.append(frame)
 document.body.append(host)
 document.title='江南巡抚'
 const cleanup=new MutationObserver(()=>{
  if(host.isConnected&&root.isConnected)return
  clearTimeout(retryTimer)
  window.removeEventListener('offline',disconnect)
  window.removeEventListener('online',reconnect)
  if(disconnected)window.reload=1
  URL.revokeObjectURL(url)
  host.remove()
  cleanup.disconnect()
  watch(false)
  media?.close()
  port1.close()
  if(window.jnReply===reply)delete window.jnReply
 })
 cleanup.observe(document.body,{subtree:true,childList:true})
})()
