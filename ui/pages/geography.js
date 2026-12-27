let geoTab=0,geoIndex=0
function openScanOffice(){
 geoTab=0
 document.querySelector('[data-act="nav:12"]').click()
}
const geographyMaps=['宁波竹林','松江蟹田','越州商行一楼','越州商行二楼','应天客栈','扬州大运河']
function mountMaps(body,note){
 body.classList.add('map-maintenance')
 body.innerHTML='<div class="geo-tools">'+geographyMaps.map((n,i)=>'<button data-map="'+i+'">'+n+'</button>').join('')+
  '<button class="geo-edit" disabled>编辑布局</button><button class="geo-expand">展开</button></div><div class="geo-frame"></div>'
 const edit=body.querySelector('.geo-edit')
 const host=body.querySelector('.geo-frame'),expand=body.querySelector('.geo-expand')
 const picker=body.querySelectorAll('[data-map]')
 const values=s.buildingValues
 const prefix='JiangnanYangzhouGrandCanal.yangzhou_grand_canal.'
 const routeState=()=>({route:values[prefix+'CustomRoute'],point:values[prefix+'LastPoint']})
 function saveRoute(route){
  const key=prefix+'CustomRoute', before=values[key]
  values[key]=route
  if(save())return true
  values[key]=before
  return false
 }
 expand.onclick=()=>{
  const large=body.classList.toggle('geo-large')
  expand.textContent=large?'收起':'展开'
 }
 let switching=false
 async function load(index){
  if(switching)return
  const previous=host.querySelector('iframe')
  let previousError=''
  if(previous?.flushMap){
   switching=true
   previousError=await previous.flushMap()
   switching=false
   if(!host.isConnected)return
  }else if(previous&&!live){
   previous.contentDocument?.getElementById('viewer')?.flushMapEdits?.()
  }
  previous?.mapPort?.close()
  geoIndex=index
  picker.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)))
  note.textContent=previousError?'上张地图未确认保存 · '+previousError:
   live?(index===4?'桌位保存在当前浏览器':''):'离线样板 · 修改保存在当前浏览器'
  const frame=document.createElement('iframe')
  function updateEdit(active,disabled){
   if(host.firstElementChild!==frame)return
   edit.disabled=disabled
   edit.setAttribute('aria-pressed',String(active))
   edit.textContent=active?'完成编辑':index===5?'编辑路线':'编辑布局'
  }
  edit.onclick=()=>live?frame.mapPort.postMessage({toggleEdit:true}):frame.contentDocument.getElementById('viewer').toggleEdit()
  frame.title=geographyMaps[index]+'地图'
  frame.onload=async()=>{
   if(!frame.isConnected)return
   if(!live){
    initMap(frame.contentDocument,frame.contentWindow,index,mapBundle,values,routeState,saveRoute,note,null,updateEdit)
    return
   }
   const shop=index===2||index===3,slots=shop?[2,3]:[index]
   const key=shop?'shop':index===4?'hotel':index===5?'river':'grid'
   const bundle={[key]:mapBundle[key],seeds:[],theme:mapBundle.theme}
   const versions={}
   try{
    for(const i of slots){
     const source=i===5?{}:await request('map-load',{index:i})
     versions[i]=source.version
     bundle.seeds[i]={...mapBundle.seeds[i],...source}
    }
   }catch(e){note.textContent=e.message;return}
   if(!frame.isConnected)return
   const {port1,port2}=new MessageChannel()
   frame.mapPort=port1
   let chain=Promise.resolve(''), flushReply
   frame.flushMap=()=>new Promise(resolve=>{
    const timeout=setTimeout(()=>{flushReply=null;chain.then(resolve)},3000)
    flushReply=()=>{clearTimeout(timeout);flushReply=null;chain.then(resolve)}
    port1.postMessage({flush:true})
   })
   port1.onmessage=({data})=>{
    if(data.editState)return updateEdit(...data.editState)
    if(data.flushed)return flushReply?.()
    if(typeof data.canalRoute==='string'&&index===5){
     const saved=saveRoute(data.canalRoute)
     port1.postMessage({routeState:routeState(),routeFailed:!saved})
     return
    }
    const {index:i,revision,layout}=data
    if(!slots.includes(i)||i>3)return
    chain=chain.then(async()=>{
     try{
      const reply=await request('map-save',{index:i,layout,version:versions[i]})
      versions[i]=reply.version
      port1.postMessage({index:i,revision,status:'saved',route:reply.layout.route})
      if(frame.isConnected)note.textContent=''
      return ''
     }catch(e){
      if(frame.isConnected)note.textContent=e.message
      port1.postMessage({index:i,revision,status:e.message.includes('别处更新')?'conflict':'failed'})
      return e.message
     }
    })
   }
   const inventory='JiangnanWarehouseInventory.warehouse_shaoxingfu.MerchantInventory'
   frame.contentWindow.postMessage({index,bundle,route:routeState(),values:{[inventory]:values[inventory]}},'*',[port2])
  }
  frame.srcdoc='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>body{margin:0;background:#f5f4ec;font:14px Microsoft YaHei} [hidden]{display:none!important} html{scrollbar-width:thin}</style><body><div id="viewer"></div></body></html>'
  if(live){
   // The nested editor owns its document. Keep both sandbox boundaries intact.
   frame.srcdoc=frame.srcdoc.replace('</body>', '<script>'+initMap.toString()+
    ';window.addEventListener("message",e=>{if(e.source!==parent||!e.ports[0])return;const p=e.ports[0],d=e.data;initMap(document,window,d.index,d.bundle,d.values,()=>d.route,route=>{p.postMessage({canalRoute:route});return true},null,p)},{once:true})<\/script></body>')
  }
  host.replaceChildren(frame)
  updateEdit(false,true)
 }
 picker.forEach((b,i)=>b.onclick=()=>{if(i!==geoIndex)load(i)})
 load(geoIndex)
}

function initMap(doc,win,index,mapBundle,values,routeState,saveRoute,note,port,updateEdit){
   const shop=index===2||index===3
   const editor=shop?mapBundle.shop:index===4?mapBundle.hotel:index===5?mapBundle.river:mapBundle.grid
   const mapHost=doc.getElementById('viewer')
   const mapRoot=shop?mapHost:mapHost.attachShadow({mode:'open'})
   const source=editor.html.replaceAll(':root',':host')
   const theme='<style>'+mapBundle.theme+'</style>'
   const slots=shop?[2,3]:[index]
   mapRoot.innerHTML=slots.map(i=>source.replaceAll('YUEZHOU_MAP_ID','shop'+i)).join('')+theme
   const records=new Map()
   if(index===5)mapHost.saveCanalRoute=saveRoute
   mapHost.flushMapEdits=()=>{
    if(shop)doc.getElementById('shop'+index)?.flushMapEdits?.()
    if(index===5)mapHost.flushCanalRoute?.()
   }
   if(port)port.onmessage=({data})=>{
    if(data.toggleEdit)return mapHost.toggleEdit()
    if(data.flush){
     mapHost.flushMapEdits()
     port.postMessage({flushed:true})
     return
    }
    if(data.routeState){
     mapHost.updateCanalMap?.(data.routeState)
     if(data.routeFailed)mapRoot.getElementById('canal-route-status').textContent='无法保存，请重试。'
     return
    }
    const r=records.get(mapBundle.seeds[data.index]?.key)
    r?.target.layoutSaved(data.revision,data.status,data.route)
   }
   win.WebIO={pushData({revision,layout},id){
    const r=records.get(id)
    if(!r)return
    if(port){
     port.postMessage({index:r.index,revision,layout})
     return
    }
    let status='saved'
    // A road edit does not change the production stops. Never invent a new route for moved plots.
    if(layout.plots){
     const signature=JSON.stringify([layout.marker,layout.plots])
     layout.route=r.routes.get(signature)||[]
    }
    try{
     if(localStorage.getItem(r.key)!==r.last)status='conflict'
     else{
      const raw=JSON.stringify(layout)
      localStorage.setItem(r.key,raw)
      r.last=raw
     }
    }catch{status='error'}
    queueMicrotask(()=>r.target.layoutSaved(revision,status,layout.route))
   }}
   for(const i of slots){
    const seed=structuredClone(mapBundle.seeds[i])
    const mapId='shop'+i,target=shop?doc.getElementById(mapId):mapHost
    if(shop){
     target.hidden=i!==index
     seed.inventory=Object.fromEntries((values['JiangnanWarehouseInventory.warehouse_shaoxingfu.MerchantInventory']||'').split('\n').map(line=>line.split(/[:：]\s*/)).map(([name,v])=>[name,Number(v)]))
    }
    if(i===5)Object.assign(seed,routeState())
    if(seed.callbackId){
     const r={index:i,key:'jn-preview-map:'+seed.key+':'+(seed.original.map||seed.original.version),last:null,target}
     if(!port)try{
      r.last=localStorage.getItem(r.key)
      if(r.last)seed.layout=JSON.parse(r.last)
     }catch{note.textContent='本机地图存储不可用'}
     r.routes=new Map()
     for(const layout of [seed.original,mapBundle.seeds[i].layout,seed.layout]){
      if(layout.plots&&layout.route?.length)r.routes.set(JSON.stringify([layout.marker,layout.plots]),layout.route)
     }
     records.set(seed.key,r)
    }
    win.mapContext={seed,mapId,mapRoot,mapHost,mapSignal:new win.AbortController().signal}
    const script=doc.createElement('script')
    script.textContent='(()=>{const {seed,mapId,mapRoot,mapHost,mapSignal}=window.mapContext;\n'+editor.code+'\n})()'
    doc.body.append(script)
   }
   const button=shop?doc.querySelector('#shop'+index+' [data-action="edit-layout"]'):
    mapRoot.getElementById(index===5?'canal-edit-route':index===4?'edit-tables':'edit-layout')
   mapHost.toggleEdit=()=>button.click()
   function syncEdit(){
    const state=[button.getAttribute('aria-pressed')==='true',button.disabled||button.hidden]
    if(port)port.postMessage({editState:state})
    else updateEdit(...state)
   }
   new win.MutationObserver(syncEdit).observe(button,{attributeFilter:['aria-pressed','disabled','hidden']})
   syncEdit()

}
