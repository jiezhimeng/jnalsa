// Public script definitions are exported by catalog.py. All edits stay in preview storage.
const escapeHtml=value=>String(value??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const drawing=i=>art(catalog[i].art)
function matchingBuildings(list,query){
 const word=query.trim().toLowerCase()
 if(!word)return list
 const exact=list.filter(p=>p.name===word||p.products?.includes(word)||p.aliases?.includes(word))
 if(exact.length)return exact
 return list.filter(p=>[p.name,...(p.products||[]),...(p.aliases||[]),
  ...p.ids.flatMap(id=>[id,definitions[id].name,...definitions[id].groups.map(g=>g.name)])
 ].some(value=>value.toLowerCase().includes(word)))
}
function directory(container){
 const production=page===6
 const {query:q,results,note}=listPage(production?'搜索设施或产物':'搜索建筑、任务或城市',container)
 const switches=production?[['Enable','启用'],['UseSpecialTask','使用特殊人物']]:[]
 const entries=catalog.filter(p=>Boolean(p.district)===production)
 if(!production){
  // Sort the filtered copy only. Building actions still use the original catalog indices.
  const order=['物资调配','朝暮鼓','税课司','仓库','驿站','应天客栈','应天老字号','杭州商栈',
   '徽州议事堂','徽州竹笋','扬州大运河','绍兴商行','绍兴家具铺','宁波商船','白雪镇温泉']
  const cityProduction=['州府生产','宁波竹林','松江蟹田']
  const rank=p=>p.group==='专项生产'?Infinity:
   cityProduction.includes(p.name)?order.length+1+cityProduction.indexOf(p.name):
   order.includes(p.name)?order.indexOf(p.name):order.length
  entries.sort((a,b)=>rank(a)-rank(b))
  entries.unshift(
   {name:'每日任务',art:'每日任务',ids:['Signin','BagScan','TaskReward'],aliases:['签到','行囊扫描','任务奖励'],action:'civil:0'},
   {name:'定时重启',art:'计时',ids:['Restart'],action:'civil:1'},
   {name:offices[0][0],art:offices[0][1],ids:['DispatchSettings','TaskTiers','TaskPriority'],aliases:[...offices[0][2],'优先级','分档','库存分界线'],action:'office:0',global:true}
  )
 }
 function update(){
  const list=matchingBuildings(entries,q.value)
  const schedule=production?[]:schedulePreview()
  note.textContent=list.length+' / '+entries.length+' 项'+(production?' · 表头勾选仅影响当前列表':'')
  const headings=switches.map(([k,label])=>'<th><label><input type="checkbox" data-batch="'+k+'" aria-label="当前列表全部'+label+'">'+label+'</label></th>').join('')
  const body=list.map(p=>{
   const action=p.action||'building:'+catalog.indexOf(p),name=p.name
   const cells=switches.map(([k,label])=>{
    const id=p.ids[0],g=definitions[id].groups.find(x=>x.fields.some(f=>f.key===k))
    const path='Jiangnan'+id+'.'+g.id+'.'+k
    const checked=s.buildingValues[path]??g.fields.find(f=>f.key===k).value
    return '<td><input type="checkbox" data-option="'+k+'" data-path="'+path+'" aria-label="'+name+' · '+label+'"'+(checked?' checked':'')+'></td>'
   }).join('')
   const tasks=schedule.filter(t=>p.ids.includes(t.id))
   const status=tasks.length===0?'已停用':tasks.length===p.ids.length?'已启用':tasks.length+' / '+p.ids.length+' 项启用'
   const info=p.global?'<td colspan="2">调度策略 · 任务分档 · 档内优先级</td>':production?'<td class="outputs">'+p.products.map(n=>cargo(n)).join(' ')+'</td>':
    '<td>'+status+'</td><td>'+(tasks[0]?.time||'—')+'</td>'
   return '<tr><th scope="row">'+btn(action,art(p.art)+'<span>'+name+'</span>')+'</th>'+info+cells+'<td>'+btn(action,'设置')+'</td></tr>'
  }).join('')
  results.innerHTML=body?'<table><thead><tr><th>'+(production?'设施':'任务与建筑')+'</th>'+(production?'<th>产物</th>':'<th>任务状态</th><th>最近计划时间</th>')+headings+'<th>操作</th></tr></thead><tbody>'+body+'</tbody></table>':'<p>没有匹配的项目</p>'
  sync()
 }
 modal.addEventListener('close',()=>{if(results.isConnected)update()},{signal:listLifetime.signal})
 function optionsFor(el){return [...results.querySelectorAll('[data-option="'+el.dataset.batch+'"]')]}
 function sync(){
  for(const el of results.querySelectorAll('[data-batch]')){
   const inputs=optionsFor(el),n=inputs.filter(x=>x.checked).length
   el.indeterminate=n>0&&n<inputs.length
   el.checked=n===inputs.length
  }
 }
 results.onchange=e=>{
  const el=e.target
  if(!el.matches('[data-option],[data-batch]'))return
  for(const item of el.dataset.batch?optionsFor(el):[el]){
   item.checked=el.checked
   s.buildingValues[item.dataset.path]=el.checked
  }
  sync()
  note.textContent=save()?'已保存在本机样板':'浏览器无法保存，修改仅在本页有效'
 }
 q.oninput=()=>{results.scrollTop=0;update()}
 update()
}
// Preserve the original script group IDs for both individual and shared settings.
const shopPrefixes={HangzhouTradePost:'hangzhou_trade_post_',HuizhouMerchantSale:'huizhou_merchant_hall_',YingtianTimeHonoredShops:'yingtian_shop_'}
function shopRows(id){
 const prefix=shopPrefixes[id]
 if(!prefix)return null
 return definitions[id].groups.filter(g=>g.id.startsWith(prefix)&&g.fields.some(f=>f.key==='Enable')).map(g=>{
  const name=g.name.split('（')[0]
  const art=illustrations.includes(name)?name:id==='HangzhouTradePost'?'商栈':'议事堂'
  return {group:g,name:({HangzhouTradePost:'杭州',HuizhouMerchantSale:'徽州',YingtianTimeHonoredShops:'应天'})[id]+name,art}
 })
}
// Each row keeps the task and group that own its original config values.
function scheduleTable(ids,parts){
 const id=ids[0]
 const station=ids.every(k=>k.endsWith('PostStation'))
 const production=ids.length>1&&ids.every(k=>k.endsWith('Production'))
 const multi=station||production
 const switches={WarehouseInventory:{Scan:'扫描'},DockHarvest:{Export:'运出',Import:'运入'}}
 if(!multi&&!switches[id]&&!['ChaomuDrum','TaxHarvest','NingboMerchantShip'].includes(id))return
 const columns=switches[id]||{Enable:'启用'}
 const entries=multi?ids.map(key=>{
  const task=definitions[key],group=task.groups.find(g=>g.id==='Scheduler')
  return {key,group,label:task.name,extras:task.groups.filter(g=>g!==group)}
 }):parts.filter(g=>g.fields.some(f=>f.key==='NextRun')).map(group=>{
  if(id==='DockHarvest'){
   const route=definitions.CityAllocation.groups.find(g=>g.id===group.id.slice('dock_'.length))
   const fields=route.fields.filter(f=>!(f.key in columns)&&f.key!=='NextRun')
   return {key:id,group,label:group.name+"码头",route,extras:[{...route,name:group.name+'调配',fields}]}
  }
  const fields=group.fields.filter(f=>!(f.key in columns)&&f.key!=='NextRun')
  return {key:id,group,label:id==='NingboMerchantShip'?'宁波'+group.name:group.name.replace(/库存$/,'')+({WarehouseInventory:'仓库',ChaomuDrum:'朝暮鼓',TaxHarvest:'税课司'}[id]||''),extras:fields.length?[{...group,fields}]:[]}
 })
 const shared=multi?[]:parts.filter(g=>!entries.some(r=>r.group===g))
 const heading=production?'生产任务':'建筑'
 return {entries,shared,columns,heading,multi}
}
function buildingDialog(i,parentIndex=null){
 const {ids,name}=catalog[i]
 const id=ids[0],task=definitions[id]
 const general=task.groups.filter(g=>['Scheduler','ProductionFacilitySettings'].includes(g.id))
 const parts=task.groups.filter(g=>!general.includes(g))
 const rows=shopRows(id),schedule=scheduleTable(ids,parts)
 const dock=id==='DockHarvest'
 const floors=id==='ShaoxingTradeHouse'
 const groups=schedule?(schedule.multi?[]:general.concat(schedule.shared)):rows?general:task.groups
 const values=s.buildingValues??={}
 const fields=[]
 // One visible setting drives both script keys. Prefer an existing allocation value.
 const paired=new Map()
 if(dock){
  paired.set('JiangnanCityAllocation.Scheduler.Enable','JiangnanDockHarvest.Scheduler.Enable')
  for(const {group,route} of schedule.entries){
   paired.set('JiangnanCityAllocation.'+route.id+'.Import','JiangnanDockHarvest.'+group.id+'.Enable')
  }
 }
 function setValue(key,value){
  values[key]=value
  if(paired.has(key))values[paired.get(key)]=value
 }
 function field(f,group,rowName,owner=id){
  const key='Jiangnan'+owner+'.'+group.id+'.'+f.key
  const value=values[key]??values[paired.get(key)]??f.value
  const attr=' data-field="'+fields.length+'"'
  fields.push({key,f})
  let input
  if(f.type==='checkbox')input='<input type="checkbox"'+attr+(value?' checked':'')+'>'
  else if(f.type==='select')input='<select'+attr+'>'+f.options.map(([v,t],j)=>'<option value="'+j+'" '+(v===value?'selected':'')+'>'+escapeHtml(t)+'</option>').join('')+'</select>'
  else if(f.type==='textarea')input='<textarea rows="'+(f.key==='CustomRoute'?8:3)+'"'+attr+'>'+escapeHtml(value)+'</textarea>'
  else if(f.type==='datetime')input='<input type="datetime-local" required step="1"'+attr+' value="'+escapeHtml(String(value).replace(' ','T'))+'">'
  else input='<input type="text"'+attr+' value="'+escapeHtml(value)+'">'
  return input.replace(' data-field=', ' aria-label="'+escapeHtml(rowName+' · '+f.name)+'" data-field=')
 }
 function matrix(headers,body,cls=''){
  return '<table class="config-grid '+cls+'"><thead><tr>'+headers.map(h=>'<th scope="col">'+escapeHtml(h)+'</th>').join('')+'</tr></thead><tbody>'+body.map(([label,...cells])=>'<tr><th scope="row">'+escapeHtml(label)+'</th>'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table>'
 }
 function cell(f,g,owner=id){
  return field(f,g,g.name,owner)+(f.help?'<small>'+escapeHtml(f.help)+'</small>':'')
 }
 function settings(g,owner=id){
  const priority=g.fields.filter(f=>/Priority[1-4]$/.test(f.key))
  const rest=g.fields.filter(f=>!priority.includes(f))
  const plain=rest.length?matrix([g.name,'设置'],rest.map(f=>[f.name,cell(f,g,owner)]),'key-values'):''
  if(!priority.length)return plain
  const choices=priority.filter(f=>f.key.endsWith('1'))
  return plain+matrix(['生产顺位',...choices.map(f=>choices.length===1?'生产档位':f.name.replace(/第1顺位$/,''))],
   [1,2,3,4].map(n=>['第 '+n+' 顺位',...choices.map(f=>field(priority.find(v=>v.key===f.key.slice(0,-1)+n),g,g.name,owner))]),'priority-grid')
 }
 const intro=dock?{name,help:'运出时提交调配，运入时收获到港物资。展开可设置调配策略和目标库存范围。'}:floors?{name,help:'两层分别设置迎客、补货和下次运行时间。'}:schedule?.multi?{name:name+' · '+schedule.entries.length+' 项',help:i===2?'各城独立启用。展开设置粮草、运行间隔和探险地图。':'按城镇勾选常规生产，具体设施和产物在「百工司」中设置。'}:task
 const title='<div class="intro">'+drawing(i)+'<div><b>'+escapeHtml(name)+'</b><p>'+escapeHtml(intro.help)+'</p></div></div>'
 let form=''
 if(dock){
  const allocation=definitions.CityAllocation.groups
  const controls=[['物资调配','CityAllocation',allocation.find(g=>g.id==='Scheduler')],['使用特殊人物','CityAllocation',allocation.find(g=>g.id==='AllocationSettings')]]
  form=matrix(['调配设置','启用'],controls.map(([label,owner,g])=>[label,field(g.fields[0],g,label,owner)]),'switch-grid')
 }else if(floors){
  const levels=ids.map(k=>definitions[k].groups.flatMap(g=>g.fields.map(f=>({g,f}))))
  form=matrix(['设置项','一楼','二楼'],levels[0].map(({f,g})=>[f.name,...levels.map((items,j)=>{
   const entry=items.find(t=>t.g.id===g.id&&t.f.key===f.key)
   return field(entry.f,entry.g,j?'二楼':'一楼',ids[j])
  })]),'floor-grid')
  form+='<details class="floor-help"><summary>运行与补货说明</summary>'+levels[0].filter(({f})=>f.help).map(({f})=>'<p>'+escapeHtml(f.name)+'　'+escapeHtml(f.help)+'</p>').join('')+'</details>'
 }else if(schedule||rows){
  if(groups.length)form=matrix(['共用设置','当前值'],groups.flatMap(g=>g.fields.map(f=>[f.name,cell(f,g)])),'key-values')
 }else if(catalog[i].district){
  const switches=groups.flatMap(g=>g.fields.filter(f=>f.type==='checkbox').map(f=>[f.name,field(f,g,g.name)]))
  const notes=groups.flatMap(g=>g.fields.filter(f=>f.type==='checkbox'&&f.help).map(f=>'<p>'+escapeHtml(f.name)+'　'+escapeHtml(f.help)+'</p>'))
  form=matrix(['生产与产物','启用'],switches,'switch-grid')
  for(const g of groups){
   const remaining=g.fields.filter(f=>f.type!=='checkbox')
   if(remaining.length)form+=settings({...g,fields:remaining})
  }
  if(notes.length)form+='<details class="floor-help"><summary>生产说明</summary>'+notes.join('')+'</details>'
 }else{
  form=groups.map(g=>settings(g)).join('')
 }
 if(catalog[i].facilities){
  const facilities=catalog[i].facilities.map(k=>{
   const index=catalog.findIndex(p=>p.district&&p.ids[0]===k)
   return [catalog[index].name,'<button type="button" data-related="'+index+'">'+drawing(index)+'设置 ›</button>']
  })
  form+=matrix(['所属设施','百工司'],facilities,'related-list')
 }
 if(parentIndex!==null)form='<button type="button" class="back-production">‹ 返回'+catalog[parentIndex].name+'</button>'+form
 if(schedule){
  const {entries,columns,heading}=schedule
  const time=entries[0].group.fields.find(f=>f.key==='NextRun')
  const times=dock?['下次运出时间','下次运入时间']:time?[time.name]:[]
  const expandable=entries.some(r=>r.extras.length)
  const colspan=1+Object.keys(columns).length+times.length+Number(expandable)
  form+='<table class="schedule-list'+(dock?' dock-list':'')+'"><thead><tr><th scope="col">'+heading+'</th>'
  for(const [k,label] of Object.entries(columns)){
   form+='<th scope="col"><label><input type="checkbox" data-all="'+k+'" aria-label="全部'+label+'">'+label+'</label></th>'
  }
  for(const title of times)form+='<th scope="col" class="time-heading">'+title+'</th>'
  if(expandable)form+='<th scope="col">设置</th>'
  form+='</tr></thead>'
  for(const {key,group,label,extras,route} of entries){
   const cell=(k,g=group)=>field(g.fields.find(f=>f.key===k),g,label,g===group?key:'CityAllocation')
   const cityKey=Object.keys(townsInfo.tasks).find(city=>townsInfo.tasks[city]==='Jiangnan'+key)
   const icon=cityKey?townIcon(townsInfo.cities[cityKey]):schedule.heading==='生产任务'?drawing(i):''
   form+='<tbody><tr><th scope="row">'+(icon?'<span class="schedule-icon">'+icon+'</span>':'')+escapeHtml(label)+'</th>'
   for(const k of Object.keys(columns))form+='<td data-col="'+k+'">'+cell(k,route||group)+'</td>'
   for(const [index,title] of times.entries()){
    const outbound=dock&&index===0
    const source=outbound?route:group
    const timer=source.fields.find(f=>f.key==='NextRun')
    form+='<td class="when" data-label="'+title+'">'+field({...timer,name:title},source,label,outbound?'CityAllocation':key)+'</td>'
   }
   if(expandable)form+='<td><button class="shop-more" aria-label="'+label+'详细设置" aria-expanded="false">展开</button></td>'
   form+='</tr>'
   if(extras.length)form+='<tr hidden class="shop-extra"><td colspan="'+colspan+'">'+extras.map(g=>settings(g,route?'CityAllocation':key)).join('')+'</td></tr>'
   form+='</tbody>'
  }
  form+='</table>'
 }
 if(rows){
  const tier=id!=='YingtianTimeHonoredShops',halls=id==='HuizhouMerchantSale'
  const columns=3+Number(tier)+Number(halls)
  form+='<table class="shop-list"><thead><tr><th scope="col">'+name+'</th><th scope="col"><label><input type="checkbox" data-all="Enable" aria-label="全部启用">启用</label></th>'+(tier?'<th scope="col">售卖档位</th>':'')+'<th scope="col">'+(halls?'预计收获时间':'下次运行时间')+'</th>'+(halls?'<th scope="col">货物</th>':'')+'</tr></thead>'
  for(const {group:g,name:label,art:icon} of rows){
   const cell=k=>field(g.fields.find(f=>f.key===k),g,label)
   form+='<tbody><tr><th scope="row">'+art(icon)+'<span>'+label+'</span></th><td data-col="Enable">'+cell('Enable')+'</td>'
   if(tier)form+='<td>'+cell(halls?'SaleTier':'Tier')+'</td>'
   form+='<td class="shop-time">'+cell('NextRun')+'</td>'
   if(halls)form+='<td><button type="button" class="shop-more" aria-label="'+label+'货物设置" aria-expanded="false">展开</button></td>'
   form+='</tr>'
   if(halls)form+='<tr hidden class="shop-extra"><td colspan="'+columns+'">'+settings({...g,fields:g.fields.filter(f=>!['Enable','NextRun','SaleTier'].includes(f.key))})+'</td></tr>'
   form+='</tbody>'
  }
  form+='</table>'
  for(const shared of parts.filter(g=>!rows.some(r=>r.group===g))){
   form+=settings({...shared,name:'共用 · '+shared.name})
  }
 }
 const jobs=snapshot.jobs[name]||[]
 if(catalog[i].district){
  const states={idle:'空闲',working:'生产中',threshold:'库存暂停',waiting_material:'等待原料',occluded:'遮挡',overflow:'溢出',no_workers:'缺人',unknown:'未知'}
  form+='<details class="floor-help"><summary>建筑记录 · '+jobs.length+' 座</summary>'+matrix(['城镇与序号','产物','数量','记录状态','预计完成','记录时间'],jobs.map(r=>[r.city+' '+r.index,r.resource||'—',r.amount??'—',states[r.state]||r.state,r.finish_at||'—',r.updated_at||'—'].map(escapeHtml)))+'</details>'
 }
 if(dock){
  const different=schedule.entries.filter(({group,route})=>values['JiangnanDockHarvest.'+group.id+'.Enable']!==values['JiangnanCityAllocation.'+route.id+'.Import'])
  if(different.length)form+='<p class="dock-difference">快照记录 · '+different.map(({group,route,label})=>label+'运入'+(values['JiangnanCityAllocation.'+route.id+'.Import']?'开启':'关闭')+'，到港收获'+(values['JiangnanDockHarvest.'+group.id+'.Enable']?'开启':'关闭')).join('。')+'。修改运入时同步两项。</p>'
  form+='<details class="floor-help"><summary>在途运输 · '+snapshot.shipments.length+' 笔</summary>'+matrix(['出发','到达','物资','数量','预计抵达'],snapshot.shipments.map(r=>[r.source,r.destination,r.resource,r.amount,r.finish_at].map(escapeHtml)))+'</details>'
 }
 show(name+'设置','<div class="building-form">'+title+form+'<p class="note" role="status">沿用脚本设置项 · 更改仅在样板内自动保存</p></div>')
 const box=modal.querySelector('.building-form')
 const note=box.querySelector('.note')
 for(const link of box.querySelectorAll('[data-related]'))link.onclick=()=>buildingDialog(+link.dataset.related,i)
 if(parentIndex!==null)box.querySelector('.back-production').onclick=()=>buildingDialog(parentIndex)
 for(const button of box.querySelectorAll('.shop-more')){
  button.onclick=()=>{
   const detail=button.closest('tbody').querySelector('.shop-extra')
   detail.hidden=!detail.hidden
   if(!detail.hidden)mountLists(detail)
   button.textContent=detail.hidden?'展开':'收起'
   button.setAttribute('aria-expanded',String(!detail.hidden))
  }
 }
 const allSwitches=box.querySelectorAll('[data-all]')
 function column(all){return [...box.querySelectorAll('[data-col="'+all.dataset.all+'"] input')]}
 function syncColumns(){
  for(const all of allSwitches){
   const inputs=column(all),n=inputs.filter(x=>x.checked).length
   all.checked=n===inputs.length
   all.indeterminate=n>0&&n<inputs.length
   all.title='已选 '+n+' / '+inputs.length
  }
 }
 function persist(){
  syncColumns()
  note.textContent=save()?'已保存在本机样板':'浏览器无法保存，修改仅在本页有效'
 }
 box.oninput=e=>{
  const el=e.target,entry=fields[el.dataset.field]
  if(el.dataset.all){
   for(const input of column(el)){
    input.checked=el.checked
    setValue(fields[input.dataset.field].key,el.checked)
   }
   persist();return
  }
  if(!entry)return
  const {key,f}=entry
  let v=el.value
  if(f.type==='checkbox')v=el.checked
  if(f.type==='select')v=f.options[+v][0]
  if(f.type==='datetime')v=v.replace('T',' ')+(v.length===16?':00':'')
  if(f.key==='CustomRoute'){
   const error=routeError(v)
   el.setCustomValidity(error)
   if(error){
    el.setAttribute('aria-invalid','true')
    note.textContent=error+'，已保留上次有效值'
    return
   }
  }
  let valid=el.validity.valid
  if(f.validate&&f.validate!=='datetime'){
   const expr=f.validate==='int'?'-?[0-9]+':f.validate
   valid=valid&&new RegExp('^(?:'+expr+')$').test(v)
  }
  if(typeof f.value==='number'){valid=valid&&String(v).trim()!==''&&Number.isFinite(+v);v=+v}
  el.setAttribute('aria-invalid',String(!valid))
  if(valid){setValue(key,v);persist()}
  else note.textContent='输入无效，保留原值'
 }
 function mountLists(root){
  for(const el of root.querySelectorAll('[data-field]')){
   const f=fields[el.dataset.field].f
   if(f.key==='CustomRoute'||el.closest('[hidden],.row-editor')||!(f.type==='textarea'||f.key==='Recipe'))continue
   setupRows(el,f)
  }
 }
 mountLists(box)
 syncColumns()
 modal.scrollTop=0
}


// Keep the script's original text field as the single saved representation.
const canalLinks=new Set(canalSegments.flatMap(([a,b])=>[a+'-'+b,b+'-'+a]))
function routeError(text){
 if(!text.trim())return ''
 const points=text.trim().toUpperCase().split(/\s*[-－—]\s*/)
 if(points.length<4||new Set(points).size<3)return '路线至少需要三个不同点位'
 if(points[0]!==points.at(-1))return '路线首尾点位需相同'
 for(let i=1;i<points.length;i++){
  const link=points[i-1]+'-'+points[i]
  if(!canalLinks.has(link))return '第'+i+'段 '+link+' 没有直接连接'
 }
 return ''
}
function setupRows(raw,f){
 const recipe=f.key==='Recipe',filter=f.key==='Filter'
 const herbs=['草本','薄荷','生姜','枸杞','多彩']
 const headings=recipe?['顺序','药包']:filter?['下限','物资','上限']:['物资','数量']
 const root=document.createElement('div')
 root.className='row-editor'
 raw.before(root)
 root.innerHTML='<div class="row-scroll"><table><thead><tr>'+headings.map(h=>'<th>'+h+'</th>').join('')+'<th>操作</th></tr></thead><tbody></tbody></table></div><button type="button" class="append-row">＋ 添加一行</button><details><summary>编辑原文</summary></details>'
 const body=root.querySelector('tbody'),add=root.querySelector('.append-row'),details=root.querySelector('details')
 details.append(raw)
 function read(){
  const v=raw.value.trim()
  if(!v||v==='无')return []
  if(recipe)return new RegExp('^(?:'+f.validate+')$').test(v)?v.match(/草本|薄荷|生姜|枸杞|多彩/g).map(x=>[x]):[null]
  return v.split(/\r?\n/).filter(t=>t.trim()).map(t=>{
   const m=filter?t.match(/^\s*(\d+%?)\s*<\s*([^<>]+?)\s*<\s*(\d+%?)\s*$/):t.match(/^\s*([^:：]+?)\s*[:：]\s*(\d+)\s*$/)
   return m?m.slice(1):null
  })
 }
 function draw(rows=read()){
  const bad=rows.includes(null)
  add.hidden=bad||recipe&&rows.length>=5
  if(bad){
   body.innerHTML='<tr><td colspan="4">请在原文中编辑此格式</td></tr>'
   details.open=true
   return
  }
  body.innerHTML=rows.map((row,i)=>{
   const cells=row.map((v,j)=>{
    const label='第'+(i+1)+'行'+headings[j+Number(recipe)]
    if(recipe)return '<td><select aria-label="'+label+'">'+herbs.map(h=>'<option'+(v===h?' selected':'')+'>'+h+'</option>').join('')+'</select></td>'
    const pattern=filter&&j!==1?'[0-9]+%?':!filter&&j===1?'[0-9]+':'[^:：&lt;&gt;]+'
    return '<td><input required pattern="'+pattern+'" aria-label="'+label+'" value="'+escapeHtml(v)+'"></td>'
   }).join('')
   return '<tr>'+((recipe)?'<td>'+(i+1)+'</td>':'')+cells+'<td><button type="button" aria-label="移除第'+(i+1)+'行"'+(recipe&&rows.length===1?' disabled':'')+'>×</button></td></tr>'
  }).join('')
 }
 function rows(){
  return [...body.rows].map(row=>[...row.querySelectorAll('input,select')].map(el=>el.value.trim()))
 }
 function commit(){
  for(const el of body.querySelectorAll('input')){
   if(!el.validity.valid||!el.value.trim()){
    root.closest('.building-form').querySelector('.note').textContent='请补全列表，已保留上次有效值'
    return
   }
  }
  const list=rows()
  raw.value=list.map(row=>row.join(filter?' < ':': ')).join(recipe?'、':'\n')||(filter?'':'无')
  raw.dispatchEvent(new Event('input',{bubbles:true}))
 }
 body.oninput=commit
 body.onclick=e=>{
  const button=e.target.closest('button')
  if(!button)return
  const list=rows(),at=button.closest('tr').sectionRowIndex
  list.splice(at,1)
  draw(list);commit()
 }
 add.onclick=()=>{
  const list=rows()
  const at=list.length
  list.splice(at,0,recipe?['生姜']:filter?['60%','','70%']:['','0'])
  draw(list)
  body.rows[at].querySelector('input,select').focus()
  if(recipe)commit()
 }
 raw.addEventListener('input',e=>{if(e.isTrusted)draw()})
 draw()
}
