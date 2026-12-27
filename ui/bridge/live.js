// Requests use the authenticated page's private port. Offline documents never submit edits.
const live=typeof liveSession!=='undefined'&&liveSession===true
let offline=false
function setOffline(value){
 if(offline===value)return
 offline=value
 if(!value){document.getElementById('jn-disconnect')?.remove();return}
 clearTimeout(saveTimer)
 const note=document.createElement('div')
 note.id='jn-disconnect'
 note.style.cssText='position:fixed;bottom:8px;left:50%;transform:translateX(-50%);z-index:99999;background:#713d21;color:white;padding:7px 14px;border-radius:6px;pointer-events:none;font-size:13px;white-space:nowrap'
 note.textContent='离线浏览 · 上次同步 '+snapshot.time.slice(11,19)+' · 暂停提交'
 document.body.append(note)
 for(const reply of [...replies.values()])reply({error:'连接中断，请重连后核对结果'})
}
const replies=new Map()
let seq=0,saveTimer,saving=false,saveBlocked=false
function request(action,params={}){
 return new Promise((resolve,reject)=>{
  if(offline)return reject(new Error('连接已断开，操作未发送'))
  if(!controlPort)return reject(new Error('连接尚未就绪'))
  const rpc=++seq
  const timeout=setTimeout(()=>{replies.delete(rpc);reject(new Error('未收到确认，请刷新核对'))},20000)
  replies.set(rpc,data=>{
   clearTimeout(timeout)
   replies.delete(rpc)
   if(data.error)reject(new Error(data.error))
   else resolve(data)
  })
  controlPort.postMessage({...params,rpc,action})
 })
}
function feedback(message,failed=false){
 const parent=modal.open?modal:document.body
 let box=document.getElementById('jn-feedback')
 if(!box){box=document.createElement('div');box.id='jn-feedback';box.role='status'}
 parent.append(box)
 box.textContent=message
 box.classList.toggle('failed',failed)
 clearTimeout(box.timer)
 if(!failed)box.timer=setTimeout(()=>box.remove(),2300)
 const hint=(modal.open?modal:document.getElementById('page')).querySelector('.note[role=status],.machine-status [role=status],.staff-note')
 if(hint&&hint.textContent.includes('正在保存'))hint.textContent=message
}
const dirty=()=>Object.keys(snapshot.values).filter(k=>s.buildingValues[k]!==snapshot.values[k])
function enqueue(){
 if(offline){saveBlocked=true;feedback('离线期间修改不会提交，请重连后重新编辑',true);return false}
 if(saveBlocked){feedback('尚有未保存的修改，请刷新核对后重试',true);return false}
 clearTimeout(saveTimer)
 saveTimer=setTimeout(commit,420)
 return true
}
async function commit(){
 const keys=dirty()
 if(!keys.length||saving||saveBlocked)return
 const changes=Object.fromEntries(keys.map(k=>[k,s.buildingValues[k]]))
 const base=Object.fromEntries(keys.map(k=>[k,snapshot.values[k]]))
 saving=true
 try{
  const result=await request('save',{base,changes})
  for(const [k,v] of Object.entries(result.values)){
   if(s.buildingValues[k]===(Object.hasOwn(changes,k)?changes[k]:snapshot.values[k]))s.buildingValues[k]=v
  }
  snapshot.values=result.values
  feedback('已保存到脚本')
 }catch(e){
  saveBlocked=true
  feedback('未保存 · '+e.message,true)
 }finally{
  saving=false
  if(!saveBlocked&&dirty().length)enqueue()
 }
}
if(live)window.addEventListener('beforeunload',e=>{
 if(saving||dirty().length){e.preventDefault();e.returnValue=''}
})
function syncLive(patch){
 const {values,...rest}=patch
 Object.assign(snapshot,rest)
 if(values){
  const edited=new Set(dirty())
  for(const [k,v] of Object.entries(values)){
   if(edited.has(k))continue
   s.buildingValues[k]=snapshot.values[k]=v
  }
 }
 if(patch.prefs)delete s.buildingValues['preview.bag']
 if(page===13&&storageTab>0){
  if(patch.bag||patch.prefs){
   const body=$('.desk-body'),offset=body.scrollTop
   const filters=[...body.querySelectorAll('select,input[type=search]')].map(el=>el.value)
   officeDialog(3,storageTab)
   const next=$('.desk-body')
   next.querySelectorAll('select,input[type=search]').forEach((el,i)=>{
    if(filters[i]!==undefined&&(el.tagName!=='SELECT'||[...el.options].some(o=>o.value===filters[i])))el.value=filters[i]
   })
   $('.bag-items')?.refreshBalances?.()
   next.scrollTop=offset
  }else if(patch.balances)$('.bag-items')?.refreshBalances?.()
 }
 if(page===11){
  if(patch.queue)refreshGovernor()
  $('.dispatch>small').textContent='同步于 '+snapshot.time.slice(11,19)
 }
 if(modal.open||document.activeElement?.matches('input,textarea,select')||saving||saveBlocked)return
 if(page===8&&$('.transit')&&(patch.jobs||patch.shipments||values))render()
 if(page===13&&storageTab===0&&(values||patch.checks||patch.inputs||patch.capacities)){
  const top=$('.desk-body').scrollTop
  if(!$('.heat-scroll')?.refreshInventory?.())officeDialog(3,0)
  $('.desk-body').scrollTop=top
 }
 if((page===5||page===6)&&(values||patch.queue)){
  const rows=$('.results'),offset=rows.scrollTop
  $('.lookup input').dispatchEvent(new Event('input'))
  rows.scrollTop=offset
 }
}
async function runScan(kind){
 try{
  const result=await request('scan',{kind})
  feedback({started:'扫描已启动',queued:'扫描已排队',busy:'任务忙，稍后重试'}[result.scan]||'请查看日志')
 }catch(e){feedback(e.message,true)}
}
