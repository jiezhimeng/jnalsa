 // 黄公望《富春山居图·无用师卷》局部
 // https://commons.wikimedia.org/wiki/File:富春山居圖(無用師卷).jpg
let inspection=null
function subscribeInspection(){
 if(!inspection||!controlPort)return
 controlPort.postMessage({inspection:'watch',on:!document.hidden})
}
document.addEventListener('visibilitychange',subscribeInspection)
function stopInspection(){
 if(!inspection)return
 controlPort?.postMessage({inspection:'watch',on:false})
 if(inspection.url)URL.revokeObjectURL(inspection.url)
 inspection=null
}
function mountInspection(){
 const offline=!embedded
 inspection={url:null,text:'',follow:true,enabled:null,connected:false}
 $('#page').innerHTML='<div class="inspection">'+
  '<section class="watch-panel"><div class="watch-head"><h2>实时监控</h2><time id="watch-time"></time><button id="watch-toggle" disabled>开启监控</button><button id="watch-expand" disabled>放大</button></div>'+
  '<div class="watch-screen"><img id="watch-image" hidden alt="游戏最近一次画面"><div id="watch-empty">'+(offline?'离线预览 · 未连接游戏画面':'正在连接运行看板')+'</div></div></section>'+
  '<section class="journal"><div class="watch-head"><h2>运行日志</h2><button id="watch-follow" aria-pressed="true">自动滚动</button></div>'+
  '<div class="journal-search"><input type="search" placeholder="搜索日志" aria-label="搜索日志"><select aria-label="日志级别"><option value="">全部</option><option value="warn">警告</option><option value="error">错误</option></select></div>'+
  '<div id="watch-lines" tabindex="0" aria-label="最近 500 行运行日志"></div></section></div>'
 const view=$('.inspection')
 if(live){
  const button=document.createElement('button')
  button.textContent='任务调试'
  $('.journal .watch-head').append(button)
  button.onclick=()=>{
   const choices=snapshot.debug.filter(command=>definitions[command.slice(8)]).map(command=>
    '<option value="'+escapeHtml(command)+'">'+escapeHtml(definitions[command.slice(8)].name)+'</option>')
   show('任务调试','<div class="script-panel"><select aria-label="调试任务">'+choices.join('')+'</select><p>调度器停止后可单独执行一次所选任务，会实际操作游戏。</p><button class="scan-all">执行一次</button></div>')
   modal.querySelector('.scan-all').onclick=async()=>{
    try{
     await request('debug',{task:modal.querySelector('select').value})
     modal.close();controlRequest('status')
    }catch(e){feedback(e.message,true)}
   }
  }
 }
 $('#watch-expand').onclick=()=>{
  const full=view.classList.toggle('enlarged')
  $('#watch-expand').textContent=full?'还原':'放大'
 }
 $('#watch-toggle').onclick=()=>{
  $('#watch-toggle').disabled=true
  controlRequest(inspection.enabled?'monitor-off':'monitor-on')
 }
 $('#watch-follow').onclick=()=>{
  inspection.follow=!inspection.follow
  $('#watch-follow').setAttribute('aria-pressed',String(inspection.follow))
  if(inspection.follow)$('#watch-lines').scrollTop=$('#watch-lines').scrollHeight
 }
 $('.journal-search input').oninput=drawJournal
 $('.journal-search select').onchange=drawJournal
 drawJournal()
 subscribeInspection()
 if(controlPort)controlRequest('status')
}
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&$('.inspection.enlarged'))$('#watch-expand').click()
})
function drawJournal(){
 const lines=$('#watch-lines'),offset=lines.scrollTop
 const q=$('.journal-search input').value.trim().toLowerCase(),level=$('.journal-search select').value
 const fragment=document.createDocumentFragment()
 for(const line of inspection.text.split(/\r?\n/)){
  if(!line.trim()||!line.toLowerCase().includes(q))continue
  const kind=/\b(ERROR|CRITICAL|EXCEPTION|FATAL)\b|错误|异常/i.test(line)?'error':/\bWARN(ING)?\b|警告/i.test(line)?'warn':'info'
  if(level&&kind!==level)continue
  const item=document.createElement('div')
  item.className=kind
  item.textContent=line
  fragment.append(item)
 }
 if(!fragment.childNodes.length){
  const empty=document.createElement('p')
  empty.textContent=!embedded?'从运行看板打开「江南巡抚」后，可查看实时画面和日志。':inspection.text?'没有匹配的日志':'等待运行日志'
  fragment.append(empty)
 }
 lines.replaceChildren(fragment)
 lines.scrollTop=inspection.follow?lines.scrollHeight:offset
}
function inspectionState(state,enabled){
 if(!inspection)return
 const connected=state!=='lost'
 inspection.connected=connected
 inspection.enabled=enabled
 const toggle=$('#watch-toggle')
 toggle.disabled=!connected
 toggle.textContent=enabled?'关闭监控':'开启监控'
 if(!enabled||!connected){
  if(inspection.url)URL.revokeObjectURL(inspection.url)
  inspection.url=null
  $('#watch-image').hidden=true
  $('#watch-image').removeAttribute('src')
  $('#watch-time').textContent=''
  $('.inspection').classList.remove('enlarged')
  $('#watch-expand').textContent='放大'
  $('#watch-expand').disabled=true
 }
 $('#watch-empty').hidden=!!inspection.url
 $('#watch-empty').textContent=!connected?'与运行看板的连接已断开':!enabled?'监控已关闭':state==='stopped'?'脚本已停止，暂无画面':'等待游戏画面'
}
function receiveInspection(data){
 if(!inspection)return
 if(data.inspection==='log'){
  inspection.text=data.text
  drawJournal()
 }else if(data.inspection==='frame'&&inspection.enabled!==false){
  const old=inspection.url
  inspection.url=URL.createObjectURL(data.image)
  const image=$('#watch-image')
  image.src=inspection.url
  image.hidden=false
  if(old)URL.revokeObjectURL(old)
  $('#watch-empty').hidden=true
  $('#watch-expand').disabled=false
  $('#watch-time').textContent=data.time?'最近画面 '+new Date(data.time*1000).toLocaleTimeString('zh-CN',{hour12:false}):'最近画面'
 }
}
