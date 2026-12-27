// This script runs only inside the web dashboard's sandbox.
const libraryRequests=new Map()
let libraryPort
function getLibrary(name){
 if(!libraryRequests.has(name)){
  const promise=new Promise((resolve,reject)=>{
   libraryRequests.set(name,{resolve,reject})
   libraryPort?.postMessage({resource:name})
  })
  libraryRequests.get(name).promise=promise
 }
 return libraryRequests.get(name).promise
}
function attachLibrary(event){
 if(event.source!==parent||event.data!=='jn-control'||!event.ports[0])return
 window.removeEventListener('message',attachLibrary)
 libraryPort=event.ports[0]
 libraryPort.addEventListener('message',({data})=>{
  const entry=libraryRequests.get(data.resource)
  if(!entry)return
  libraryRequests.delete(data.resource)
  if(data.content)entry.resolve(data.content)
  else entry.reject(Error('资源加载失败'))
 })
 for(const name of libraryRequests.keys())libraryPort.postMessage({resource:name})
}
window.addEventListener('message',attachLibrary)

function createLibrary(images,groups){
 const loading=new Set()
 const placeholder='data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22/%3E#jn-'
 function request(group){
  if(loading.has(group))return
  loading.add(group)
  getLibrary(group).then(payload=>{
   Object.assign(images,JSON.parse(payload))
   for(const image of document.querySelectorAll('img[src^="data:image/svg+xml,"][src*="#jn-"]')){
    const name=decodeURIComponent(image.getAttribute('src').slice(placeholder.length))
    if(images[name])image.src=images[name]
   }
  }).catch(()=>feedback('部分图片未加载，重新进入页面时将重试',true))
   .finally(()=>loading.delete(group))
 }
 return new Proxy(images,{get(target,name){
  if(target[name]||!Object.hasOwn(groups,name))return target[name]
  request(groups[name])
  return placeholder+encodeURIComponent(name).replaceAll("'",'%27')
 }})
}
async function mountMaps(body,note){
 if(!mapBundle.seeds){
  body.textContent='正在读取地图…'
  try{
   Object.assign(mapBundle,JSON.parse(await getLibrary('maps')))
  }catch{
   if(body.isConnected){
    body.innerHTML='<button type="button">地图加载失败，点击重试</button>'
    body.firstChild.onclick=()=>mountMaps(body,note)
   }
   return
  }
 }
 if(body.isConnected){body.textContent='';mountReadyMaps(body,note)}
}
