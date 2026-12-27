const $=s=>document.querySelector(s)
const key='jn-offline-'+snapshot.time
const s={buildingValues:{...snapshot.values}}
if(!live)try{Object.assign(s.buildingValues,JSON.parse(localStorage.getItem(key))?.buildingValues)}catch{}
function save(){
 if(live)return enqueue()
 try{
  const changes=Object.entries(s.buildingValues).filter(([k,v])=>v!==snapshot.values[k])
  localStorage.setItem(key,JSON.stringify({buildingValues:Object.fromEntries(changes)}))
  return true
 }catch{return false}
}
const art=k=>{
 const path='art/'+k+(pngArt.has(k)?'.png':'.webp')
 return '<img draggable="false" src="'+(typeof assets==='undefined'?'assets/'+path:assets[path])+'" alt="">'
}
const btn=(a,t,cls='')=>'<button class="'+cls+'" data-act="'+a+'">'+t+'</button>'
let page=live&&[5,6,8,10,11,12,13,14].includes(snapshot.resumePage)?snapshot.resumePage:11
const modal=$('dialog')
// A second preview window can edit the town register while a picker is open.
window.addEventListener('storage',event=>{
 if(event.key!==key||!event.newValue)return
 const group=officeGroup('AuxiliaryCityLayout')
 const path=officePath('AuxiliaryCityLayout',group,group.fields[0])
 let incoming
 try{incoming=JSON.parse(event.newValue)?.buildingValues}catch{return}
 if(!incoming)return
 let layoutChanged=false,inventoryChanged=false
 for(const k of Object.keys(snapshot.values)){
  const layout=k.startsWith('JiangnanAuxiliaryProductionLayout.production_layout_')&&k.endsWith('.Distribution')
  if(!layout&&!k.startsWith('JiangnanWarehouseInventory.warehouse_'))continue
  const next=incoming[k]??snapshot.values[k]
  if(s.buildingValues[k]!==next){if(layout)layoutChanged=true;else inventoryChanged=true}
  s.buildingValues[k]=next
 }
 const towns=incoming[path]??snapshot.values[path]
 if(towns===s.buildingValues[path]&&!(page===8&&layoutChanged)&&!(page===13&&inventoryChanged))return
 s.buildingValues[path]=towns
 if(page===8){render();if(modal.open)modal.close()}
 const kind=(page===13?$('#page'):modal.open?modal:null)?.querySelector('.desk-body')?.dataset.layout
 if(kind==='Inventory')officeDialog(3)
 if(kind==='Allocation'||kind==='Production')openDistribution('Auxiliary'+kind+'Scan')
})
function show(title,html){
 modal.innerHTML='<h2 id="title">'+title+'</h2>'+btn('close','×','close')+html
 if(!modal.open)modal.showModal()
}

const scriptStatus=$('#script-status'),logoutButton=$('#game-logout')
const embedded=window.parent!==window
let controlPort,controlTimer,requestId=0,pending=false
function displayControl(state){
 const active=state==='running'||state==='busy'
 const label={running:'运行中',stopped:'已停止',logout:'登出中',busy:'任务执行中',connecting:'连接中',lost:'未连接',loggedOut:'已登出'}[state]
 scriptStatus.setAttribute('aria-checked',String(active))
 scriptStatus.querySelector('b').textContent=active?'停止':'启动'
 scriptStatus.disabled=!['running','stopped','loggedOut','busy'].includes(state)
 logoutButton.disabled=scriptStatus.disabled||state==='loggedOut'||state==='busy'
 scriptStatus.toggleAttribute('data-preview',!embedded)
 scriptStatus.querySelector('span').textContent=label
 scriptStatus.title=(embedded?'alas · ':'仅离线演示 · ')+(scriptStatus.disabled?label:active?'停止脚本':'启动脚本')
}
function controlRequest(action){
 if(live&&offline&&action!=='status')return feedback('连接已断开，操作未发送',true)
 if(!controlPort||pending&&action==='status')return
 clearTimeout(controlTimer)
 pending=true
 if(action!=='status'&&!action.startsWith('monitor-')){
  scriptStatus.disabled=logoutButton.disabled=true
  scriptStatus.querySelector('span').textContent={start:'启动中',stop:'停止中',logout:'登出中'}[action]
 }
 controlPort.postMessage({action,id:++requestId})
 controlTimer=setTimeout(()=>{
  pending=false
  if(live)setOffline(true)
  displayControl('lost')
  inspectionState('lost')
 },8000)
}
if(embedded){
 displayControl('connecting')
 const connect=e=>{
  if(e.source!==parent||e.data!=='jn-control'||!e.ports[0])return
  window.removeEventListener('message',connect)
  controlPort=e.ports[0]
  controlPort.onmessage=({data})=>{
   if(data.disconnected){
    controlPort.postMessage({resumePage:page})
    clearTimeout(controlTimer)
    setOffline(true)
    displayControl('lost')
    inspectionState('lost')
    return
   }
   if(data.rpc){replies.get(data.rpc)?.(data);return}
   if(data.patch)syncLive(data.patch)
   if(data.inspection){receiveInspection(data);return}
   if(data.id!==requestId)return
   clearTimeout(controlTimer)
   pending=false
   if(live)setOffline(data.state==='lost')
   displayControl(data.state)
   inspectionState(data.state,data.monitor)
   if(data.error&&data.state==='lost')feedback('暂时无法同步，请检查连接',true)
   else if(data.error)show('操作未完成','<p class="script-panel">'+escapeHtml(data.error)+'</p>')
  }
  if(page===9)subscribeInspection()
  controlRequest('status')
  if(live)restoreWhale()
  setInterval(()=>{if(!document.hidden)controlRequest('status')},2000)
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)controlRequest('status')})
 }
 window.addEventListener('message',connect)
}else displayControl('stopped')
scriptStatus.onclick=()=>{
 const active=scriptStatus.getAttribute('aria-checked')==='true'
 if(embedded)controlRequest(active?'stop':'start')
 else displayControl(active?'stopped':'running')
}
logoutButton.onclick=()=>{
 const note=embedded?'确认登出当前游戏账号？':'当前为离线预览，模拟登出不会影响正在运行的脚本或游戏。'
 show('登出游戏','<div class="script-panel"><p>脚本登出会中止当前任务，退出游戏账号并关闭游戏。</p><p class="note">'+note+'</p><div class="script-options">'+btn('close','取消')+'<button id="preview-logout">'+(embedded?'确认登出':'模拟登出')+'</button></div></div>')
 $('#preview-logout').onclick=()=>{
  modal.close()
  if(embedded)controlRequest('logout')
  else displayControl('loggedOut')
 }
}

const navArt={5:'玉印',6:'铁锤',8:'宝船船队',9:'案卷',10:'展开名册',11:'官署',12:'舆图',13:'仓库',14:'机务'}
for(const button of document.querySelectorAll('nav button')){
 const id=Number(button.dataset.act.split(':')[1])
 button.innerHTML=art(navArt[id])+'<span>'+button.textContent+'</span>'
}
const mobileNav=matchMedia('(max-width:760px)')
const departments=$('#departments')
function fitNav(){
 if(mobileNav.matches)departments.setAttribute('popover','auto')
 else departments.removeAttribute('popover')
}
fitNav()
mobileNav.addEventListener('change',fitNav)
departments.addEventListener('click',e=>{
 if(e.target.closest('button')&&departments.matches(':popover-open'))departments.hidePopover()
})
function render(){
 listLifetime?.abort()
 $('#transit-mode').hidden=page!==8
 stopInspection()
 for(const button of document.querySelectorAll('nav button')){
  button.setAttribute('aria-pressed',String(button.dataset.act==='nav:'+page))
 }
 $('h1').textContent=$('nav [aria-pressed=true]').textContent
 if(page===14)return mountMachine()
 if(page===9)return mountInspection()
 if(page===13)return officeDialog(3,storageTab)
 if(page===12)return officeDialog(2,geoTab)
 if(page===11)return mountGovernor()
 if(page===10)return residentEditor($('#page'))
 if(page===8)return transitPage()
 directory()
}
document.addEventListener('click',e=>{
 const action=e.target.closest('[data-act]')?.dataset.act
 if(!action)return
 const [type,val]=action.split(':'),i=+val
 if(type==='close'){modal.close();return}
 if(type==='nav'){
  if(page===i)return
  page=i
  if(live&&offline)controlPort?.postMessage({resumePage:page})
  render()
  return
 }
 if(type==='town'){townDialog(val);return}
 if(type==='civil'){officeDialog(1,i);return}
 if(type==='office'){officeDialog(i);return}
 if(type==='building')buildingDialog(i)
})
modal.onclick=e=>{
 const r=modal.getBoundingClientRect()
 if(e.target===modal&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))modal.close()
}
render()
