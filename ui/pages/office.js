function restartNext(interval,daily){
  const now=new Date(),next=new Date(now)
  next.setHours(...daily.split(':').map(Number),0,0)
  if(next<=now)next.setDate(next.getDate()+1)
  return officeDate(new Date(Math.min(+next,+now+parseInt(interval)*3600000)))
}
const offices=[
 ['调度设置','调度簿',['调度策略','任务分档','档内优先级']],
 ['布政司','玉印',['每日任务','定时重启']],
 ['职方司','舆图',['分布管理','地图维护','地基识别']],
 ['仓储司','仓库',['仓库库存','行囊库','道具趋势']]
]
let storageTab=0
const officeDate=d=>new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,19).replace('T',' ')
const officePath=(task,g,f)=>(task==='Restart'?'':'Jiangnan')+task+'.'+g.id+'.'+f.key
const officeValue=(t,g,f)=>s.buildingValues[officePath(t,g,f)]??f.value
const officeGroup=(t,n=0)=>definitions[t].groups[n]
const officeTable=(head,rows,cls='')=>'<table class="config-grid '+cls+'"><thead><tr>'+head.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table>'
const officeTaskName=f=>({JiangnanAuxiliaryScan:'分布管理',JiangnanCityAllocation:'物资调配 · 运出',JiangnanDockHarvest:'物资调配 · 运入'})[f.key]||f.name
function officeDialog(section,tab=0){
 const [title,icon,tabs]=offices[section]
 const tabsHtml=section!==1&&tabs.length>1?'<div class="desk-tabs">'+tabs.map((t,i)=>'<button aria-pressed="'+(i===tab)+'">'+t+'</button>').join('')+'</div>':''
 const panel='<section class="building-form admin">'+tabsHtml+'<div class="desk-body"></div><div class="note" role="status">离线快照 · 修改仅保存在本机</div></section>'
 const root=section<2?modal:$('#page')
 if(root!==modal){
  if(section===2)geoTab=tab
  else if(section===3)storageTab=tab
  root.innerHTML='<div class="geography'+(section===3?' storage-office':'')+'">'+panel+'</div>'
 }else{
  show(section===0?title:tabs[tab],panel)
  modal.scrollTop=0
 }
 const body=root.querySelector('.desk-body'),note=root.querySelector('.admin .note'),controls=[]
 root.querySelectorAll('.desk-tabs button').forEach((b,i)=>b.onclick=()=>officeDialog(section,i))
 const saved=()=>note.textContent=save()?'已保存在本机样板':'当前浏览器无法保存'
 const values=s.buildingValues
 function control(t,g,f,label=f.name){
  const key=officePath(t,g,f),v=officeValue(t,g,f)
  const attr=' data-admin="'+controls.length+'" aria-label="'+escapeHtml(label)+'"'
  controls.push({key,f,g,t})
  if(f.type==='state')return '常开'
  if(f.type==='checkbox')return '<input type="checkbox"'+attr+(v?' checked':'')+'>'
  if(f.type==='select')return '<select'+attr+'>'+f.options.map(([k,n],i)=>'<option value="'+i+'"'+(v===k?' selected':'')+'>'+escapeHtml(t==='Restart'?n.replace('h',' 小时'):n)+'</option>').join('')+'</select>'
  const date=f.type==='datetime'
  return '<input required '+(date?'type="datetime-local" step="1"':'type="text"')+attr+' value="'+escapeHtml(date?v.replace(' ','T'):v)+'">'
 }
 function settings(t,g){
  return officeTable([g.name,'设置'],g.fields.map(f=>[officeTaskName(f),control(t,g,f,officeTaskName(f))+(f.help?'<small>'+escapeHtml(f.help)+'</small>':'')]),'desk-fields')
 }
 const stamp=(t,g)=>officePath(t,g,g.fields.find(f=>f.key==='NextRun'))
 const restartKey=stamp('Restart',officeGroup('Restart',1))
 function plan(){
  const g=officeGroup('Restart'),[interval,daily]=g.fields.map(f=>officeValue('Restart',g,f))
  values[restartKey]=restartNext(interval,daily)
 }
 function countdown(){
  const out=body.querySelector('output')
  if(!out||!body.isConnected||root===modal&&!modal.open)return
  const sec=Math.ceil((new Date(values[restartKey].replace(' ','T'))-Date.now())/1000)
  out.textContent=sec>0?'距下次重启　'+[Math.floor(sec/3600),Math.floor(sec/60)%60,sec%60].map(n=>String(n).padStart(2,'0')).join(':'):'计划已到期'
  setTimeout(countdown,1000)
 }
 function bands(){
  const t='TaskTiers',g=officeGroup(t),[limits,...tiers]=g.fields
  const initial=officeValue(t,g,limits).split(/[,，]/).map(Number)
  const inputs=['下限','上限'].map((label,i)=>
   '<label>'+label+'<input type="number" required min="1" max="96" step="1" aria-label="库存'+label+'" aria-describedby="band-error" value="'+initial[i]+'">%</label>').join('')
  const columns=tiers.map((f,i)=>{
   const name=['低库存','中库存','高库存'][i]
   return '<div><b>'+name+'</b><span></span>'+control(t,g,f,name+'生产档位')+'</div>'
  }).join('')
  body.innerHTML='<section class="stock-bands"><div class="band-heading">普通生产</div><div class="band-limits"><strong>库存分界线</strong>'+inputs+'</div><div id="band-error" role="alert"></div><div class="band-columns">'+columns+'</div></section>'+settings(t,officeGroup(t,1))
  const fields=[...body.querySelectorAll('.band-limits input')]
  const error=body.querySelector('#band-error')
  function preview(a,b){
   const labels=['低于 '+a+'%',a+'% 至 '+b+'%（含）','高于 '+b+'%']
   body.querySelectorAll('.band-columns span').forEach((el,i)=>el.textContent=labels[i])
  }
  preview(...initial)
  body.querySelector('.band-limits').oninput=()=>{
   const [a,b]=fields.map(el=>el.valueAsNumber)
   const ok=fields.every(el=>el.validity.valid)&&a<b
   fields.forEach(el=>el.setAttribute('aria-invalid',String(!el.validity.valid||a>=b)))
   error.textContent=ok?'':'请输入 1 至 96 的整数，下限须小于上限。当前仍使用上次有效分界线。'
   if(!ok)return
   values[officePath(t,g,limits)]=a+','+b
   preview(a,b)
   saved()
  }
 }
 body.addEventListener('input',e=>{
  const el=e.target,item=controls[el.dataset.admin]
  if(!item)return
  const {key,f,g,t}=item
  let v=el.value.trim(),ok=el.validity.valid
  if(f.type==='checkbox')v=el.checked
  if(f.type==='select')v=f.options[+v][0]
  if(f.type==='datetime')v=v.replace('T',' ')+(v.length===16?':00':'')
  if(f.type==='input'&&f.validate)ok=ok&&new RegExp('^(?:'+f.validate+')$').test(v)
  el.setAttribute('aria-invalid',String(!ok))
  if(!ok){note.textContent='输入无效，保留上次有效值';return}
  values[key]=typeof f.value==='number'?Number(v):v
  if(t==='Restart'&&g.id==='RestartSettings'){
   plan()
   body.querySelector('input[type=datetime-local]').value=values[restartKey].replace(' ','T')
  }
  saved()
 })
 if(section===0){
  if(tab===0)body.innerHTML=definitions.DispatchSettings.groups.map(g=>settings('DispatchSettings',g)).join('')
  if(tab===1)bands()
  if(tab===2)priorityList(body,saved)
 }else if(section===1&&tab===1){
   if(!values[restartKey]){plan();save()}
   body.innerHTML='<output></output>'+definitions.Restart.groups.map(g=>settings('Restart',g)).join('')+'<p>每日时间与重启间隔以先到的为准。离线倒计时不会触发重启。</p>'
   countdown()
 }else if(section===1){
  dailyTasks(body,control)
 }else if(section===3&&tab===0){
  warehouseView(body,note)
 }else if(section===3){
  bagPreview(body,tab-1,saved)
 }else if(tab===2){
  mountFoundations(body,note)
 }else if(tab===1){
  mountMaps(body,note)
 }else if(tab===0){
  const t='AuxiliaryScan',groups=definitions[t].groups
  body.innerHTML=settings(t,groups[0])+officeTable(['分布项目','定时扫描','间隔（天）','下次扫描时间','操作'],groups.slice(1).map((g,i)=>{
   const input=k=>control(t,g,g.fields.find(f=>f.key===k),g.name+k)
   return [g.name,input('AutoScan'),input('IntervalDays'),input('NextRun'),'<div class="scan-actions"><button data-layout-edit="'+g.id+'" aria-label="编辑'+g.name+'">编辑分布</button><button data-scan="'+i+'">模拟扫描</button></div>']
  }),'scan-list')+'<p>模拟扫描仅按间隔重算下次扫描时间，不连接设备。</p>'
  if(live){
   body.querySelector('p').innerHTML='<button class="scan-all">全部扫描</button>'
   body.querySelector('.scan-all').onclick=()=>runScan('all')
   body.querySelectorAll('[data-scan]').forEach(b=>b.textContent='立即扫描')
  }
  body.querySelectorAll('[data-layout-edit]').forEach(b=>b.onclick=()=>openDistribution(b.dataset.layoutEdit))
  body.querySelectorAll('[data-scan]').forEach((button,i)=>button.onclick=()=>{
   if(live)return runScan(groups[i+1].id.slice(9,-4).toLowerCase())
   const g=groups[i+1],next=new Date()
   next.setDate(next.getDate()+Number(officeValue(t,g,g.fields.find(f=>f.key==='IntervalDays'))))
   const input=button.closest('tr').querySelector('[type=datetime-local]')
   input.value=officeDate(next).replace(' ','T')
   input.dispatchEvent(new Event('input',{bubbles:true}))
  })
 }
}
function openDistribution(scanId){
 const group=definitions.AuxiliaryScan.groups.find(g=>g.id===scanId)
 const kind=/^Auxiliary(City|Warehouse|Allocation|Production)Scan$/.exec(scanId)?.[1]
 if(!kind||!group)return
 show(group.name,'<section class="building-form admin"><div class="desk-body"></div><div class="note" role="status">离线快照 · 修改仅保存在本机</div></section>')
 modal.scrollTop=0
 const note=modal.querySelector('.note')
 layoutEditor(modal.querySelector('.desk-body'),kind,()=>{
  note.textContent=save()?'已保存在本机样板':'当前浏览器无法保存'
 })
}
function priorityList(body,saved){
 const t='TaskPriority',g=officeGroup(t),tier=officeGroup('TaskTiers',1)
 const ordered=[...g.fields].sort((a,b)=>officeValue(t,g,a)-officeValue(t,g,b))
 const ranks=ordered.map(f=>officeValue(t,g,f))
 function move(i,j){
  if(j<0||j>=ordered.length||i===j)return
  ordered.splice(j,0,ordered.splice(i,1)[0])
  ordered.forEach((f,n)=>s.buildingValues[officePath(t,g,f)]=ranks[n])
  saved();draw()
 }
 function draw(){
  body.innerHTML='<p>数字越小越优先。拖动行或用箭头排序，仅同档任务比较顺序。</p>'+officeTable(['顺位','任务','档位','调整'],ordered.map((f,i)=>{
   const band=tier.fields.find(k=>k.key===f.key)
   return [ranks[i],officeTaskName(f),band?'第 '+officeValue('TaskTiers',tier,band)+' 档':'随库存',arrows(i,ordered.length)]
  }),'rank-list')
  let from
  ;[...body.querySelectorAll('tbody tr')].forEach((tr,i)=>{
   tr.draggable=true
   tr.ondragstart=e=>{from=i;e.dataTransfer.setData('text/plain',String(i))}
   tr.ondragover=e=>e.preventDefault()
   tr.ondrop=e=>{e.preventDefault();if(Number.isInteger(from))move(from,i)}
   tr.querySelectorAll('button').forEach((b,k)=>b.onclick=()=>move(i,i+(k?1:-1)))
  })
 }
 draw()
}
function arrows(i,n){
 return '<button aria-label="上移" '+(i?'':'disabled')+'>↑</button><button aria-label="下移" '+(i<n-1?'':'disabled')+'>↓</button>'
}
function townRegister(){
 const t='AuxiliaryCityLayout',g=officeGroup(t)
 const names=new Map()
 for(const [id,name] of Object.entries(definitions[t].cities)){
  names.set(name,id)
  names.set(name.replace(/府$/,''),id)
 }
 const ids=new Set(),unknown=new Set(),duplicates=new Set()
 for(const line of officeValue(t,g,g.fields[0]).split('\n')){
  for(const part of line.replace(/^\s*\d+\s*[:：]/,'').split(/[,，]/)){
   const name=part.trim(),id=names.get(name)
   if(!name)continue
   if(!id)unknown.add(name)
   else if(ids.has(id))duplicates.add(name)
   else ids.add(id)
  }
 }
 return {ids:[...ids],unknown:[...unknown],duplicates:[...duplicates]}
}
function layoutEditor(body,kind,saved){
 const task='Auxiliary'+kind+'Layout',all=definitions[task].groups
 const n=({Allocation:4,Production:5})[kind]||2
 const byCity=kind==='Allocation'||kind==='Production'
 const preference=byCity?'preview.layoutCity':'preview.warehouse'
 const identity=g=>byCity?g.id.split('_').at(-1):g.id
 const groups=byCity?townRegister().ids.map(id=>all.find(g=>identity(g)===id)).filter(Boolean):all
 body.dataset.layout=kind
 if(!groups.length){
  body.innerHTML='<p>暂无可选城镇，请先在「城镇分布」中填写脚本支持的城镇名称。</p>'
  return
 }
 let selected=groups.find(g=>identity(g)===s.buildingValues[preference])||groups[0]
 const choices=!byCity&&groups.length===1?'':'<div class="register-picker '+(byCity?'towns':'stores')+'" role="group" aria-label="'+(byCity?'选择城市':'选择仓库')+'">'+groups.map(g=>
  '<button>'+escapeHtml(byCity?g.name.replace(/(出发|生产设施)$/,''):g.name)+'</button>').join('')+'</div>'
 body.innerHTML=choices+'<div class="desk-line"><strong></strong><button class="add-line">＋ 添加一行</button></div><div class="layout-sheet"></div>'
 const buttons=body.querySelectorAll('.register-picker button'),sheet=body.querySelector('.layout-sheet')
 function describeTowns(){
  if(kind!=='City')return
  const {ids,unknown,duplicates}=townRegister()
  const info=[ids.length+' 个城镇，按行从左到右同步至物资调配、生产设施和仓库库存']
  if(unknown.length)info.push('未识别 '+unknown.join('、'))
  if(duplicates.length)info.push('已合并重复项 '+duplicates.join('、'))
  body.querySelector('.town-summary').textContent=info.join(' · ')
 }
 if(kind==='City'){
  sheet.insertAdjacentHTML('beforebegin','<p class="town-summary" role="status"></p>')
  describeTowns()
 }
 function load(){
  const g=selected,f=g.fields[0],key=officePath(task,g,f)
  buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(groups[i]===g)))
  body.querySelector('strong').textContent=kind==='Warehouse'?(g===groups[0]?'普通仓库':'绍兴商行仓库')+' · 货物分布':
   byCity?g.name.replace(/(出发|生产设施)$/,'')+' · '+(kind==='Allocation'?'运出货物分布':'生产设施分布'):g.name
  sheet.scrollLeft=0
  const rows=[]
  if(snapshot.missing.includes(key)&&!Object.hasOwn(s.buildingValues,key))body.querySelector('strong').textContent+='（脚本默认顺序）'
  const raw=officeValue(task,g,f)
  if(['无生产','无生产设施'].includes(raw))body.querySelector('strong').textContent+=' · '+raw
  for(const line of officeValue(task,g,f).split('\n').filter(Boolean)){
   const [index,items]=line.split(/[:：]/)
   if(items===undefined)continue
   while(rows.length<Number(index))rows.push([])
   rows[index-1]=items.split(/[,，]/).map(x=>x.trim())
  }
  if(!rows.length)rows.push([])
  function storeRows(){
   s.buildingValues[key]=rows.map((r,i)=>r.some(Boolean)?(i+1)+': '+r.join(', '):'').filter(Boolean).join('\n')
   describeTowns()
   saved()
  }
  function draw(){
   sheet.innerHTML=officeTable(['行',...Array.from({length:n},(_,i)=>'第'+(i+1)+'列'),'操作'],rows.map((row,i)=>[i+1,...Array.from({length:n},(_,j)=>'<input type="text" aria-label="第'+(i+1)+'行第'+(j+1)+'列" value="'+escapeHtml(row[j])+'">'),arrows(i,rows.length)+'<button aria-label="移除该行">×</button>']),'position-grid')
   sheet.querySelectorAll('tbody tr').forEach((tr,i)=>{
    for(let j=1;j<=n;j++)tr.cells[j].dataset.column='第'+j+'列'
    tr.querySelectorAll('input').forEach((el,j)=>el.oninput=()=>{
     const invalid=/[,，:：]/.test(el.value)
     el.setAttribute('aria-invalid',invalid)
     if(invalid){body.closest('.admin').querySelector('.note').textContent='每格填写一个名称';return}
     rows[i][j]=el.value.trim();storeRows()
    })
    tr.querySelectorAll('button').forEach((button,k)=>button.onclick=()=>{
     const [line]=rows.splice(i,1)
     if(k<2)rows.splice(i+(k?1:-1),0,line)
     if(!rows.length)rows.push([])
     draw();storeRows()
    })
   })
  }
  body.querySelector('.add-line').onclick=()=>{
   rows.push([]);draw();sheet.querySelector('tbody tr:last-child input').focus()
  }
  draw()
 }
 buttons.forEach((button,i)=>button.onclick=()=>{
  if(selected===groups[i])return
  selected=groups[i]
  s.buildingValues[preference]=identity(selected)
  save()
  body.closest('.admin').querySelector('.note').textContent='离线快照 · 修改仅保存在本机'
  load()
 })
 load()
}

const bagIcons=new Map()
function renderBagIcon(image){
 const source=image.dataset.card
 if(!source)return
 delete image.dataset.card
 if(!bagIcons.has(source)){
  const card=new Image()
  bagIcons.set(source,new Promise(resolve=>{
   card.onerror=()=>resolve('')
   card.onload=()=>{
    if(card.naturalWidth!==112||card.naturalHeight!==174){resolve('');return}
    const canvas=document.createElement('canvas')
    const width=102,height=93
    canvas.width=width;canvas.height=height
    const ctx=canvas.getContext('2d')
    ctx.drawImage(card,5,43,width,height,0,0,width,height)
    const pixels=ctx.getImageData(0,0,width,height)
    const data=pixels.data
    const background=[0,1,2].map(channel=>{
     const values=Array.from({length:height*2},(_,i)=>{
      const row=i%height,col=i<height?0:width-1
      return data[(row*width+col)*4+channel]
     }).sort((a,b)=>a-b)
     return values[height]
    })
    // Clear the neutral card paper connected to the crop edges, keeping fills inside outlines.
    const seen=new Uint8Array(width*height),queue=[]
    function visit(index){
     if(seen[index])return
     seen[index]=1
     const at=index*4
     if(background.some((value,c)=>Math.abs(data[at+c]-value)>26))return
     data[at+3]=0
     queue.push(index)
    }
    for(let x=0;x<width;x++){visit(x);visit((height-1)*width+x)}
    for(let y=0;y<height;y++){visit(y*width);visit(y*width+width-1)}
    for(let i=0;i<queue.length;i++){
     const index=queue[i],x=index%width
     if(x>0)visit(index-1)
     if(x<width-1)visit(index+1)
     if(index>=width)visit(index-width)
     if(index<(height-1)*width)visit(index+width)
    }
    ctx.putImageData(pixels,0,0)
    resolve(canvas.toDataURL('image/png'))
   }
   card.src='data:image/jpeg;base64,'+source
  }))
  if(bagIcons.size>400)bagIcons.delete(bagIcons.keys().next().value)
 }
 bagIcons.get(source).then(src=>{
  if(!image.isConnected)return
  if(src){image.src=src;image.hidden=false}
  else image.remove()
 })
}

function bagOverview(charts,end,n){
 const dayMs=86400000,start=end-(n-1)*dayMs
 // After the original eight, maximize the minimum OKLab distance on the paper background.
 const colors=[
  '#206454','#bc502c','#476ba0','#936096','#aa7818','#20858b','#9b394e','#617833',
  '#08089e','#e408f8','#7608f8','#580858','#f8268a','#443008','#8a089e','#0808f8',
  '#7676f8','#1c3a62','#4e3ab2','#76081c','#c608a8','#f8081c','#0862e4','#a844e4',
  '#62446c','#764e12','#089408','#084e08','#088ada','#d00858','#d06280','#44088a',
  '#8a0862','#086c08','#7658c6','#084e94','#c658bc','#7680b2','#bc0808','#a8766c',
  '#a83080','#808a62','#3008c6','#309462','#ee12bc','#4e263a','#8a624e','#443af8',
  '#622680','#e45808','#12443a','#9e6cd0','#804494','#623a30','#9408d0','#804ef8',
  '#941c08','#6c08c6','#808a08','#0844c6','#4e5808','#26308a','#d03a8a','#086280',
  '#9e3ab2','#b24e6c','#6c264e','#9e4408','#c608da','#4458bc','#a8769e','#da444e',
  '#765876','#4e3062','#264e62','#584e94','#08803a','#3a76f8','#6244da','#8a6c1c',
  '#4e1cda','#4e08b2','#a80858','#6276d0','#4e7662','#9e12f8','#4e4412','#0880b2',
  '#c66c44','#f83a62','#763abc','#76444e','#da0808','#c644f8','#9e62f8','#5858f8',
  '#62623a','#8a123a','#b24e94','#6c089e','#8a3a6c','#62083a','#a8089e','#e444a8',
  '#588a9e','#30266c','#802680','#bc3a44','#a8621c','#da3ada','#0862a8','#622608',
  '#803a1c','#3a4476','#6c62a8','#263a12','#94586c','#30129e','#3a6c3a','#0876d0',
  '#0830a8','#9458bc','#4e8a30','#4e3a8a','#265830','#94764e','#bc6262','#a80830',
 ]
 const lines=charts.map(({label,points},i)=>{
  const base=points.length?points.reduce((sum,[,value])=>sum+value,0)/points.length:0
  const values=points.map(([day,value])=>[day,value,base?100*value/base:0])
  return {label,values,color:colors[i]||('hsl('+Math.round(i*137.508%360)+' 54% 37%)')}
 })
 const all=lines.flatMap(line=>line.values.map(point=>point[2]))
 const min=Math.min(100,...all),max=Math.max(100,...all)
 const step=Math.max(1,Math.ceil(Math.max(100-min,max-100)/2))
 const low=Math.max(0,100-2*step),high=100+2*step
 const ticks=[high,(high+100)/2,100,(100+low)/2,low].filter((v,i)=>i<=2||(100-v)/(high-low)>=.15)
 const y=v=>100*(high-v)/(high-low)
 const grid=ticks.map(v=>'<div class="bag-tick'+(v===100?' baseline':'')+'" style="top:'+y(v)+'%"><span>'+v+'%</span></div>').join('')
 const dates=[0,.5,1].map(t=>'<span>'+new Date(start+Math.round(t*(n-1))*dayMs).toISOString().slice(5,10)+'</span>').join('')
 const plot=lines.map(({label,color,values},i)=>{
  const xy=values.map(([day,,v])=>[100*(Date.parse(day)-start)/(end-start),y(v)])
  if(!xy.length)return ''
  return '<g data-line="'+i+'" style="color:'+color+'"><svg viewBox="0 0 100 100" preserveAspectRatio="none"><polyline vector-effect="non-scaling-stroke" fill="none" stroke="currentColor" stroke-width="2" points="'+xy.join(' ')+'"/></svg>'+
   xy.map(([x,h],j)=>{
    const [day,count,ratio]=values[j]
    return '<circle cx="'+x+'%" cy="'+h+'%" r="'+(values.length>30?2:3.5)+'" fill="currentColor"><title>'+escapeHtml(label)+' · '+day+' · '+count+'（'+Number(ratio.toFixed(2))+'%）</title></circle>'
   }).join('')+'</g>'
 }).join('')
 const legend=lines.map(({label,color,values},i)=>'<button type="button" data-series="'+i+'" aria-pressed="false" '+(values.length?'':'disabled')+'><i style="background:'+color+'"></i>'+escapeHtml(label)+(values.length?'':'（暂无记录）')+'</button>').join('')
 return '<section class="bag-chart bag-overview"><b>整体趋势</b><p>各项以所选时段内有记录日期的平均数量为 100%。零值计入平均，缺失日期跳过，全为零时显示 0%。点击图例可突出单项。</p>'+
  (all.length?'<div class="bag-plot">'+grid+'<svg aria-label="各项相对数量">'+plot+'</svg><div class="bag-dates">'+dates+'</div></div>':'<p>所选时段暂无记录。</p>')+
  '<div class="bag-legend">'+legend+'</div></section>'
}

function bagEndIcons(area){
 const plot=area.querySelector('.bag-plot')
 if(!plot)return
 const svg=plot.querySelector('svg'),cards=area.querySelectorAll('.bag-details .bag-chart')
 const markers=[]
 for(const line of svg.querySelectorAll('[data-line]')){
  const index=line.dataset.line,source=cards[index].querySelector('img')
  if(!source)continue
  const point=line.lastElementChild
  const guide=document.createElementNS(svg.namespaceURI,'line')
  guide.setAttribute('stroke',line.style.color)
  guide.setAttribute('x1',point.getAttribute('cx'))
  guide.setAttribute('y1',point.getAttribute('cy'))
  if(point.getAttribute('cx')!=='100%')guide.setAttribute('stroke-dasharray','3 4')
  guide.setAttribute('pointer-events','none')
  svg.prepend(guide)
  const icon=source.cloneNode()
  icon.className='bag-end-icon'
  icon.loading='eager'
  icon.title=point.textContent
  plot.append(icon)
  markers.push({line,icon,guide,ratio:parseFloat(point.getAttribute('cy'))/100})
 }
 if(!markers.length)return
 plot.classList.add('with-icons')
 function layout(){
  const h=plot.clientHeight,w=plot.clientWidth,gap=26
  const visible=markers.filter(m=>!m.line.classList.contains('faded')&&m.icon.isConnected&&!m.icon.hidden)
   .sort((a,b)=>a.ratio-b.ratio)
  for(const m of markers){
   m.icon.style.display='none'
   m.guide.style.display='none'
  }
  // Keep the extremes and sample the sorted endpoints when the margin is full.
  const count=Math.min(visible.length,Math.floor(h/gap)+1)
  let previous=-gap
  for(let i=0;i<count;i++){
   const m=visible[count===1?0:Math.round(i*(visible.length-1)/(count-1))]
   const top=Math.min(h-(count-1-i)*gap,Math.max(previous+gap,m.ratio*h))
   previous=top
   m.icon.style.top=top+'px'
   m.icon.style.display=''
   m.guide.setAttribute('x2',w+17)
   m.guide.setAttribute('y2',top)
   m.guide.style.display=''
  }
 }
 const observer=new ResizeObserver(()=>plot.isConnected?layout():observer.disconnect())
 observer.observe(plot)
 plot.addEventListener('load',layout,true)
 plot.updateIcons=layout
 layout()
}

function bagPreview(body,tab,saved){
 const currencies=['铜钱','补天石']
 const prefs=s.buildingValues['preview.bag']??={pin:[...snapshot.prefs.pins],track:Object.keys(snapshot.prefs.tracked)}
 prefs.hiddenBalances??=[...(snapshot.prefs.hiddenBalances||[])]
 const days=Object.keys(snapshot.bag).sort().reverse()
 if(!days.length&&!tab)days.push(...Object.keys(snapshot.balances||{}).sort().reverse().slice(0,7))
 const options=tab?['近 7 天','近 120 天']:days
 body.innerHTML=(tab?'':'<div class="bag-currencies"></div>')+
  '<div class="desk-line bag-head"><b>'+(tab?'长期趋势':'行囊记录')+'</b>'+
  '<select aria-label="查看日期或时段">'+options.map(x=>'<option>'+x+'</option>').join('')+'</select></div>'+
  (tab?'':'<div class="desk-line"><select aria-label="行囊分类"><option value="items">道具</option><option value="tasks">任务</option></select><input type="search" placeholder="搜索名称" aria-label="搜索行囊"></div>')+'<div class="bag-items"></div>'
 const select=body.querySelector('select'),area=body.querySelector('.bag-items')
 const category=body.querySelector('[aria-label="行囊分类"]'),query=body.querySelector('input')
 function bagName(row,group){
  const key=group+':'+row.name
  const asset=typeof bagArt!=='undefined'&&Object.hasOwn(bagArt,key)?bagArt[key]:'wares/'+row.name+'.png'
  const original=asset&&typeof assets!=='undefined'?assets[asset]:''
  const card=row.card
  const picture=original?'<img class="bag-icon" src="'+original+'" loading="lazy" alt="">':
   typeof card==='string'&&card.startsWith('/9j/')?'<img class="bag-icon" data-card="'+escapeHtml(card)+'" hidden alt="">':''
  return '<span class="bag-name">'+picture+escapeHtml(row.name)+'</span>'
 }
 function toggle(k,id){
  const list=prefs[k],at=list.indexOf(id)
  if(live){
   const op=k==='hiddenBalances'?(at<0?'hide':'show'):k==='pin'?(at<0?'pin':'unpin'):(at<0?'place':'remove')
   request('bag',{op,key:id,before:at<0?list[0]:null}).then(({prefs:next})=>{
    snapshot.prefs=next
    prefs.pin=next.pins;prefs.track=Object.keys(next.tracked);prefs.hiddenBalances=next.hiddenBalances||[]
    paint()
   }).catch(e=>feedback(e.message,true))
   return
  }
  if(at<0)list.unshift(id);else list.splice(at,1)
  saved();paint()
 }
 function fillTable(container,rows,prefix=''){
   const items=rows.map(row=>({...row,id:row.group+':'+row.name}))
   items.sort((a,b)=>Number(prefs.pin.includes(b.id))-Number(prefs.pin.includes(a.id)))
   const head=['置顶','名称','数量','长期趋势'],lines=[]
   items.forEach((row,i)=>{
    const {id,name,count,limit,uncertain}=row
    const currency=row.group==='balance',valid=Number.isSafeInteger(count)&&count>=0
    const hint=valid?'识别于 '+select.value+' '+(row.time||''):'当日未识别'
    const quantity=currency?'<span title="'+escapeHtml(hint)+'">'+(valid?count.toLocaleString('zh-CN'):'—')+'</span>':
     escapeHtml(count??'—')+(limit==null?'':' / '+escapeHtml(limit))+(uncertain?'（待核对）':'')
    const tracked=currency?!prefs.hiddenBalances.includes(id):prefs.track.includes(id)
    if(!paired||i%2===0)lines.push([])
    lines.at(-1).push(
     '<button data-pin="'+i+'" aria-label="置顶'+escapeHtml(name)+'" aria-pressed="'+prefs.pin.includes(id)+'">'+(prefs.pin.includes(id)?'★':'☆')+'</button>',
     bagName(row,row.group),quantity,
     '<input type="checkbox" aria-label="追踪'+escapeHtml(name)+'" data-track="'+i+'" '+(tracked?'checked':'')+'>')
   })
   if(paired&&items.length%2)lines.at(-1).push('','','','')
   container.innerHTML=prefix+
    officeTable(paired?head.concat(head):head,lines,paired?'bag-table paired':'bag-table')
   container.querySelectorAll('img[data-card]').forEach(renderBagIcon)
   container.querySelectorAll('[data-pin]').forEach(b=>b.onclick=()=>toggle('pin',items[b.dataset.pin].id))
   container.querySelectorAll('[data-track]').forEach(b=>b.onchange=()=>{
    const row=items[b.dataset.track]
    toggle(row.group==='balance'?'hiddenBalances':'track',row.id)
   })
 }
 function paint(){
  if(!tab){
   const record=snapshot.bag[select.value],group=category.value
   const balances=snapshot.balances?.[select.value]
   fillTable(body.querySelector('.bag-currencies'),currencies.map(name=>({name,group:'balance',...balances?.[name]})))
   if(!record){area.innerHTML='<p>快照中暂无行囊记录。</p>';return}
   const rows=(record[group]||[]).filter(row=>row.name.includes(query.value.trim())).map(row=>({...row,group}))
   fillTable(area,rows,'<p>扫描于 '+escapeHtml(record.scanned)+' · '+rows.length+' 项</p>')
   return
  }
  const n=select.selectedIndex?120:7
  const end=Date.parse(snapshot.time.slice(0,10))
  const charts=[...currencies.filter(name=>!prefs.hiddenBalances.includes('balance:'+name)),...prefs.track].map(id=>{
   const currency=currencies.includes(id)
   const at=id.indexOf(':'),group=id.slice(0,at),name=id.slice(at+1)
   const series=currency?new Map(Object.entries(snapshot.balances||{}).filter(([,row])=>Number.isSafeInteger(row[id]?.count)).map(([day,row])=>[day,row[id].count])):new Map(snapshot.prefs.tracked[id]||[])
   if(!currency)for(const day of days){
    const rows=snapshot.bag[day][group].filter(row=>row.name===name)
    if(rows.length===1&&Number.isFinite(rows[0].count))series.set(day,rows[0].count)
   }
   const points=[...series].filter(([day,v])=>Number.isFinite(v)&&v>=0&&Date.parse(day)<=end&&end-Date.parse(day)<n*86400000).sort()
   const item=!currency&&days.map(day=>snapshot.bag[day][group]?.find(row=>row.name===name&&row.card)).find(Boolean)
   const title='<b>'+(currency?bagName({name:id},'balance'):bagName(item||{name},group))+'</b>'
   return {label:currency?id:name,points,title}
  })
  const cards=charts.map(({title,points})=>{
   if(points.length<2)return '<div class="bag-chart">'+title+'　'+(points.length?points[0].join('　')+'　仅有一天记录，无法计算趋势':'暂无记录')+'</div>'
   const counts=points.map(p=>p[1]),lo=Math.min(...counts),hi=Math.max(...counts)
   const xy=points.map(([day,v])=>[515-510*(end-Date.parse(day))/86400000/(n-1),80-(v-lo)*70/(hi-lo||1)])
   return '<div class="bag-chart">'+title+'　'+points.length+' 天记录<svg viewBox="0 0 520 90"><polyline fill="none" stroke="#236553" stroke-width="2" points="'+xy.join(' ')+'"/>'+xy.map(([x,y],j)=>'<circle cx="'+x+'" cy="'+y+'" r="3" fill="#a7442b"><title>'+points[j].join('　')+'</title></circle>').join('')+'</svg>'+points[0].join('　')+' → '+points.at(-1).join('　')+'</div>'
  }).join('')
  area.innerHTML=charts.length?bagOverview(charts,end,n)+'<div class="bag-details">'+cards+'</div>':'<p>没有追踪项目。可在行囊中勾选长期趋势。</p>'
  const legend=area.querySelectorAll('[data-series]')
  bagEndIcons(area)
  legend.forEach(button=>button.onclick=()=>{
   const selected=button.getAttribute('aria-pressed')==='true'?null:button.dataset.series
   legend.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.series===selected)))
   area.querySelectorAll('[data-line]').forEach(line=>{
    const active=line.dataset.line===selected
    line.classList.toggle('faded',selected!==null&&!active)
    if(active)line.parentNode.append(line)
   })
   area.querySelector('.bag-plot')?.updateIcons?.()
  })
  area.querySelectorAll('img[data-card]').forEach(renderBagIcon)
 }
 let paired=area.clientWidth>=800
 if(!tab){
  const resize=new ResizeObserver(()=>{
   if(!area.isConnected){resize.disconnect();return}
   const wide=area.clientWidth>=800
   if(wide!==paired){paired=wide;paint()}
  })
  resize.observe(area)
 }
 select.onchange=paint
 area.refreshBalances=paint
 if(query){query.oninput=paint;category.onchange=paint}
 paint()
}

function dailyTasks(body,control){
 const tasks=['Signin','BagScan','TaskReward']
 body.innerHTML=officeTable(['任务','启用','下一次运行时间'],tasks.map(t=>{
  const g=officeGroup(t),name=definitions[t].name
  const enable=g.fields.find(f=>f.key==='Enable'),time=g.fields.find(f=>f.key==='NextRun')
  const schedule=time?control(t,g,time,name+'下一次运行时间'):
   '<div class="daily-trigger">识别到领奖提示后，等当前任务结束再领取</div>'
  return [(t==='BagScan'?'<span class="schedule-icon">'+art('行囊')+'</span>':'')+'<b>'+name+'</b><small>'+(t==='Signin'?'每日签到＋限时签到':time?'每日执行':'提示触发')+'</small>',control(t,g,enable,name),schedule+(t==='Signin'?'<div class="daily-trigger">'+escapeHtml(definitions[t].help)+'</div>':'')]
 }),'daily-list')
}

function residentPortrait(name){
 const png='portraits/'+name+'.png',wiki='art/头像_'+name+'.webp'
 const src=typeof assets==='undefined'?'assets/'+png:assets[png]||assets[wiki]
 return '<span class="resident-face">'+(src?'<img src="'+src+'" alt="">':escapeHtml(name.slice(0,1)))+'</span>'
}
function residentEditor(body){
 const task='SpecialResidentReservation',group=officeGroup(task),path=officePath(task,group,group.fields[0])
 const {activities,activityAliases,products}=definitions[task]
 const normalize=text=>text.normalize('NFKC').toLowerCase().replace(/\s+/g,'').replaceAll('麥','麦').replaceAll('滿','满').replaceAll('征','徵')
 const aliases=new Map(Object.entries(activityAliases).flatMap(([key,labels])=>
  [key,...labels].map(label=>[label,activities[key]])))
 const roster=new Map()
 for(const line of (s.buildingValues[path]||'').split('\n').filter(Boolean)){
  const [raw,rules='']=line.split(/[:：]/,2)
  const name=raw.trim().replaceAll('麥','麦').replaceAll('滿','满')
  if(!name)continue
  const existing=roster.get(name)||new Set()
  for(const token of rules.trim().split(/[,，、;；\s]+/).filter(Boolean))existing.add(aliases.get(token)||token)
  roster.set(name,existing)
 }
 const all=activities.production,blocked='禁止使用'
 const functions=Object.entries(activities).map(([key,label])=>[label,key==='production'?'全部生产设施':label,activityAliases[key].join(' ')])
 const single=[],multi=[]
 const functionArt=new Map(Object.entries({allocation:'码头',furniture:'家具铺',trade_post:'商栈',merchant:'议事堂',ship:'商船',canal:'漕运帆船',station:'驿站',production:'州府'}).map(([k,v])=>[activities[k],v]))
 const facilities=new Map()
 for(const p of catalog.filter(p=>p.district)){
  const id='Jiangnan'+p.ids[0],items=products[p.name]
  facilities.set(p.name,p)
  if(items){
   multi.push([p.name,[[id,'全部产物',p.aliases?.join(' ')],...items.map(item=>[id+'/'+item,item])]])
  }else single.push([id,p.name,[...p.products,...(p.aliases||[])].join(' ')])
 }
 const sections=[
  ['功能',[['',functions]]],
  ['多产物设施',multi],
  ['单产物设施',[['',single]]]
 ]
 const badges=new Map()
 for(const [kind,rows] of sections){
  for(const [facility,options] of rows){
   for(const [token,label] of options){
    const icon=kind==='功能'?art(functionArt.get(token)):facility&&token.includes('/')?cargo(label,true):art(facilities.get(facility||label).art)
    const title=facility?facility+' · '+label:label
    badges.set(token,'<span title="'+escapeHtml(title)+'">'+icon+'</span>')
   }
  }
 }
 function ruleIcons(rules){
  if(rules.has(blocked))return '<span class="blocked-icon" title="禁止使用" role="img" aria-label="禁止使用"></span>'
  return [...rules].map(token=>badges.get(token)||'').join('')
 }
 let active=roster.keys().next().value,filter='全部'
 body.innerHTML='<div class="command-office desk-body"><div class="residents">'+
  '<section class="staff-book"><h2>人物名册<small></small></h2><div class="staff-add"><button type="button" aria-haspopup="dialog">搜索添加人物</button></div><div class="roster"></div></section>'+
  '<section class="staff-rules"><div class="person"></div>'+
  '<div class="rule-tools"><div></div><input type="search" aria-label="搜索功能、设施或产物" placeholder="搜索任务、设施或产物"></div>'+
  '<div class="rule-list"></div><div class="staff-note" role="status">全城通用 · 优先安排勾选的工作，无人匹配时使用名单外人物。</div></section></div></div>'
 const add=body.querySelector('.staff-add button'),list=body.querySelector('.roster'),person=body.querySelector('.person')
 const tools=body.querySelector('.rule-tools'),search=tools.querySelector('input'),grid=body.querySelector('.rule-list')
 const note=body.querySelector('.staff-note')
 const saved=()=>{
  const accepted=save()
  note.textContent=live?(accepted?'正在保存':'人物规则未保存'):(accepted?'已保存在本机样板':'修改仅在本页有效，浏览器未保存')
 }
 function persist(){
  s.buildingValues[path]=Array.from(roster,([name,rules])=>name+':'+(rules.size?' '+[...rules].sort().join('、'):'')).join('\n')
  saved()
 }
 function drawRules(){
  const rules=roster.get(active),query=normalize(search.value)
  const locked=!rules||rules.has(blocked)
  const html=[]
  for(const [kind,rows] of sections){
   if(!['全部','已选',kind].includes(filter))continue
   const lines=[]
   for(const [facility,items] of rows){
    const matches=items.filter(([token,label,extra])=>
     (filter!=='已选'||rules?.has(token))&&(!query||[facility,label,extra||'',token].some(x=>normalize(x).includes(query))))
    if(!matches.length)continue
    const options=matches.map(([token,label])=>{
     const full=facility?facility+' · '+label:label
     const p=facilities.get(label)
     let icon='',text=escapeHtml(label)
     if(kind==='功能')icon=art(functionArt.get(token))
     else if(facility)icon=token.includes('/')?cargo(label,true):''
     else if(p){
      icon=art(p.art)
      text='<span>'+text+'<small>'+cargo(p.products[0])+'</small></span>'
     }
     return '<label title="'+escapeHtml(full)+'"><input type="checkbox" aria-label="'+escapeHtml(full)+'" value="'+escapeHtml(token)+'"'+(rules?.has(token)?' checked':'')+(locked?' disabled':'')+'>'+icon+text+'</label>'
    }).join('')
    lines.push(facility?'<div class="rule-row"><strong>'+art(facilities.get(facility).art)+escapeHtml(facility)+'</strong><div>'+options+'</div></div>':'<div class="rule-grid">'+options+'</div>')
   }
   if(!lines.length)continue
   const hint=kind==='多产物设施'?'优先顺序为指定产物、整座设施、全部生产设施':''
   html.push('<h3>'+kind+(hint?'<small>'+hint+'</small>':'')+'</h3>'+lines.join(''))
  }
  grid.innerHTML=html.join('')||'<p>'+(filter==='已选'&&!query?'尚未勾选项目':'没有匹配的项目')+'</p>'
  tools.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.textContent===filter)))
 }
 function drawPerson(){
  const rules=roster.get(active)
  if(!rules){
   person.innerHTML='<p>添加人物后，可勾选下方项目或将其全局禁用。</p>'
   return
  }
  const banned=rules.has(blocked),count=rules.size-Number(banned)
  person.innerHTML=residentPortrait(active)+'<strong>'+escapeHtml(active)+'</strong><span>'+(banned?'已全局禁用':count?'优先使用 · '+count+' 项':'未选项目，暂不派工')+'</span><label><input type="checkbox" '+(banned?'checked':'')+'>禁止使用</label><button>移除规则</button>'
  person.querySelector('input').onchange=e=>{
   if(e.target.checked)rules.add(blocked)
   else rules.delete(blocked)
   persist();draw()
  }
  person.querySelector('button').onclick=()=>{
   const removed=active
   roster.delete(removed)
   active=roster.keys().next().value
   persist();draw()
   note.textContent='已移除 '+removed+' 的规则，恢复默认派工。'
   const undo=document.createElement('button')
   undo.textContent='撤销'
   undo.onclick=()=>{roster.set(removed,rules);active=removed;persist();draw()}
   note.append(undo)
  }
 }
 function draw(){
  const top=list.scrollTop,left=list.scrollLeft
  body.querySelector('.staff-book small').textContent=roster.size+' 人'
  list.replaceChildren()
  for(const [name,rules] of roster){
   const b=document.createElement('button')
   b.innerHTML=residentPortrait(name)+'<span class="staff-name">'+escapeHtml(name)+'</span><span class="staff-icons">'+ruleIcons(rules)+'</span>'
   b.setAttribute('aria-label',name)
   b.setAttribute('aria-pressed',String(active===name))
   b.onclick=()=>{active=name;draw()}
   list.append(b)
  }
  list.scrollTop=top;list.scrollLeft=left
  drawPerson();drawRules()
 }
 const directory=new Map(Object.entries(residentGrades).flatMap(([grade,names])=>names.map(name=>[name,grade])))
 function selectResident(name){
  if(!directory.has(name))return
  modal.close()
  active=name
  if(!roster.has(name)){roster.set(name,new Set());persist()}
  else note.textContent='该人物已在名单中，已切换到现有规则'
  filter='全部';search.value='';grid.scrollTop=0;draw()
  list.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest',inline:'nearest'})
 }
 add.onclick=()=>{
  const grades=['全部',...Object.keys(residentGrades)]
  show('居民图鉴','<section class="resident-picker"><input autofocus type="search" autocomplete="off" aria-label="搜索人物" placeholder="输入姓名或部分名字"><div class="grade-tabs">'+
   grades.map(g=>'<button>'+g+'<small>'+(residentGrades[g]?.length??directory.size)+'</small></button>').join('')+
   '</div><div class="resident-results"></div><div role="status"></div></section>')
  const input=modal.querySelector('input'),results=modal.querySelector('.resident-results')
  const tabs=modal.querySelectorAll('.grade-tabs button'),status=modal.querySelector('[role=status]')
  let grade='全部'
  const query=()=>normalize(input.value)
  function refresh(){
   const q=query()
   const matches=[...directory].filter(([name,g])=>(grade==='全部'||grade===g)&&normalize(name).includes(q))
   tabs.forEach((tab,i)=>tab.setAttribute('aria-pressed',String(grades[i]===grade)))
   results.innerHTML=matches.map(([name,g])=>{
    const known=roster.has(name)
    return '<button data-name="'+name+'" aria-label="'+(known?'定位':'添加')+name+'"><b>'+g+'</b><span>'+name+'</span><small>'+(known?'已在册':'＋')+'</small></button>'
   }).join('')||'<p>没有匹配的居民，请更换姓名或品级。</p>'
   results.scrollTop=0
   status.textContent='匹配 '+matches.length+' 人 · 点击添加，已在册人物可直接定位'
  }
  tabs.forEach((tab,i)=>tab.onclick=()=>{grade=grades[i];refresh()})
  results.onclick=e=>{
   const button=e.target.closest('button')
   if(button)selectResident(button.dataset.name)
  }
  input.oninput=refresh
  input.onkeydown=e=>{
   if(e.key!=='Enter'||e.isComposing||e.keyCode===229)return
   e.preventDefault()
   const first=results.querySelector('[data-name]')
   const exact=[...results.querySelectorAll('[data-name]')].find(button=>normalize(button.dataset.name)===query())
   if(exact||query()&&results.querySelectorAll('[data-name]').length===1)selectResident((exact||first).dataset.name)
  }
  refresh();input.focus()
 }
 for(const kind of ['全部',...sections.map(([kind])=>kind),'已选']){
  const b=document.createElement('button')
  b.textContent=kind
  b.onclick=()=>{filter=kind;grid.scrollTop=0;drawRules()}
  tools.firstElementChild.append(b)
 }
 grid.onchange=e=>{
  const rules=roster.get(active)
  if(!rules||rules.has(blocked))return
  if(e.target.checked)rules.add(e.target.value)
  else rules.delete(e.target.value)
  persist();drawPerson()
  list.querySelector('[aria-pressed=true] .staff-icons').innerHTML=ruleIcons(rules)
  if(filter==='已选')drawRules()
 }
 search.oninput=()=>{
  if(normalize(search.value))filter='全部'
  grid.scrollTop=0
  drawRules()
 }
 search.onkeydown=e=>{
  if(e.key!=='Enter'||e.isComposing||e.keyCode===229||!normalize(search.value))return
  const matches=[...grid.querySelectorAll('input:enabled:not(:checked)')]
  if(matches.length===1){e.preventDefault();matches[0].click()}
 }
 draw()
}

// Fixed colors indexed by whole percentage, 0 through 100.
const stockPalette=[
 '#b03525','#b23826','#b43b27','#b63e28','#b84129','#ba442a','#bc472b','#bd4a2c','#bf4d2d','#c1502e',
 '#c3532f','#c55630','#c75931','#c95b33','#cb5e34','#cd6135','#cf6436','#d16737','#d36a38','#d46d39',
 '#d6703a','#d8733b','#da763c','#dc793d','#de7c3e','#e07f3f','#e18241','#e18543','#e28845','#e38b46',
 '#e48e48','#e4914a','#e5944c','#e6974e','#e69a50','#e79d51','#e8a053','#e9a355','#e9a757','#eaaa59',
 '#ebad5b','#ecb05c','#ecb35e','#edb660','#eeb962','#eebc64','#efbf66','#f0c267','#f1c569','#f1c86b',
 '#f2cb6d','#edca6d','#e9c96e','#e4c86e','#e0c76f','#dbc66f','#d6c570','#d2c470','#cdc371','#c9c271',
 '#c4c172','#bfc072','#bbbf73','#b6bd73','#b2bc74','#adbb74','#a8ba75','#a4b975','#9fb876','#9bb776',
 '#96b677','#91b577','#8db478','#88b378','#84b279','#7fb179','#7bad77','#76aa76','#72a674','#6ea373',
 '#6a9f71','#659c6f','#61986e','#5d956c','#58916b','#548e69','#508a67','#4c8766','#478364','#438063',
 '#3f7c61','#3b795f','#36755e','#32725c','#2e6e5b','#296b59','#256757','#216456','#1d6054','#185d53',
 '#145951'
]
function warehouseView(body,note){
 const task='WarehouseInventory',def=definitions[task],store=s.buildingValues
 const groups=townRegister().ids.map(id=>def.groups.find(g=>g.id==='warehouse_'+id)).filter(Boolean)
 body.dataset.layout='Inventory'
 if(!groups.length){
  body.innerHTML='<p>请先在职方司的「分布管理 → 城镇分布」中填写可用城市。</p>'
  return
 }
 const cityId=g=>g.id.slice('warehouse_'.length),cityName=g=>g.name.replace(/库存$/,'')
 const field=(g,k)=>g.fields.find(f=>f.key===k)
 const parse=text=>{
  const map=new Map()
  for(const line of text.split(/[\n;；]/)){
   const m=line.split('#')[0].match(/^\s*([^:：]+?)\s*[:：]\s*(-?\d+)\s*$/)
   if(m)map.set(m[1]==='海月壳'?'海月':m[1],+m[2])
  }
  return map
 }
 const regular=[...parse(field(groups[0],'Inventory').value).keys()]
 let merchant=false,selected=groups.find(g=>cityId(g)===store['preview.layoutCity'])||groups[0]
 let focus='',stocks=new Map()
 const shared=new Map(Object.entries(def.shared).flatMap(([id,names])=>names.map(n=>[n,[id,names]])))
 const hasMerchant=groups.some(g=>field(g,'MerchantInventory'))
 body.innerHTML='<section class="stock-view"><div class="stock-head stock-toolbar">'+
  (hasMerchant?'<select aria-label="选择仓库"><option>普通仓库</option><option>绍兴商行仓库</option></select>':'')+
  '<input type="search" aria-label="搜索货物" placeholder="搜索货物">'+
  '<div class="heat-key">库存占比<div class="heat-scale" style="background:linear-gradient(to right,'+stockPalette.join(',')+')"><span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div><span>未知库存</span></div></div>'+
  '<div class="heat-pages" hidden><button aria-label="上一组货物">‹ 上一组</button><span></span><button aria-label="下一组货物">下一组 ›</button></div>'+
  '<div class="heat-scroll"></div><div class="heat-read" role="status"></div>'+
  '<div class="register-picker towns" role="group" aria-label="选择城市"></div>'+
  '<div class="stock-head"><b class="stock-city"></b><select aria-label="库存排序"><option>仓库顺序</option><option>库存从低到高</option><option>库存从高到低</option></select><button class="stock-edit">库存设置</button></div>'+
  '<div class="stock-filters">库存占比 <input type="number" aria-label="最低占比" min="0" step="any" placeholder="0">% 至 <input type="number" aria-label="最高占比" min="0" step="any" placeholder="不限">% <label><input type="checkbox">仅未知库存</label><button>重置</button><small></small></div><div class="stock-bars"></div></section>'
 const get=sel=>body.querySelector(sel)
 const type=get('[aria-label="选择仓库"]'),query=get('[type=search]'),order=get('[aria-label="库存排序"]')
 const heat=get('.heat-scroll'),read=get('.heat-read'),towns=get('.towns'),bars=get('.stock-bars')
 const filters=get('.stock-filters'),[min,max,unknown]=filters.querySelectorAll('input')
 function resetRange(){min.value=max.value='';unknown.checked=false;min.disabled=max.disabled=false}
 filters.querySelector('button').onclick=()=>{resetRange();drawBars()}
 filters.oninput=()=>{min.disabled=max.disabled=unknown.checked;drawBars()}
 function cities(){return merchant?groups.filter(g=>field(g,'MerchantInventory')):groups}
 function goods(){return (merchant?def.merchant:regular).filter(name=>name.includes(query.value.trim()))}
 function compute(){
  stocks.clear()
  for(const g of cities()){
   const f=field(g,merchant?'MerchantInventory':'Inventory')
   const key=officePath(task,g,f),known=Object.hasOwn(store,key)
   const data=known?parse(store[key]):new Map()
   const cap=Number(officeValue(task,g,field(g,'Capacity')))
   const city=definitions.AuxiliaryCityLayout.cities[cityId(g)]
   const special=snapshot.capacities[city]||{},check=snapshot.checks[city]||{}
   const names=merchant?def.merchant:regular
   const entries=new Map()
   names.forEach((name,i)=>{
    const group=shared.get(name)
    const limit=Number(merchant?special['绍兴商行']:group?special[group[0]]:cap)
    const amount=data.get(name)
    const checked=check.retry_times?.[name]||check.scan_time
    const reserved=Number(snapshot.inputs[city]?.[name])||0
    const incoming=(snapshot.shipments||[]).filter(r=>r.destination===city&&r.resource===name&&!r.destination_credited_at).reduce((sum,r)=>sum+Number(r.amount),0)
    entries.set(name,{name,amount:amount>=0?amount:null,limit,group,checked,reserved,incoming})
   })
   for(const item of entries.values()){
    const amounts=item.group?item.group[1].map(n=>entries.get(n)?.amount):[item.amount]
    item.total=amounts.every(x=>x!=null)?amounts.reduce((a,b)=>a+b,0):null
    const ratio=item.limit>0&&item.total!==null?100*item.total/item.limit:null
    item.ratio=ratio
    item.color=ratio===null?'var(--unknown)':stockPalette[Math.min(100,Math.round(ratio))]
    item.percent=ratio===null?'—':Number(ratio.toFixed(1))+'%'
   }
   stocks.set(g,entries)
  }
 }
 function describe(g,item){
  return cityName(g)+' · '+item.name+'　'+(item.amount??'未核对')+
   (item.group?'　'+item.group[0]+'共享 '+(item.total??'未知'):'')+
   (item.limit?' / '+item.limit:'　上限未知')+'　'+item.percent+
   '　可用 '+(item.amount==null?'—':Math.max(0,item.amount-item.reserved))+'　未入账在途 '+item.incoming+
   '　最后核对 '+(item.checked||'未知')
 }
 function hint(){
  const item=stocks.get(selected)?.get(focus)
  read.textContent=item?describe(selected,item):'点击色块查看账面库存、可用量、在途量及最后核对时间'
 }
 function selectCity(g,name=''){
  selected=g;focus=name;resetRange()
  store['preview.layoutCity']=cityId(g);save()
  highlight();drawBars()
 }
 function highlight(){
  towns.querySelectorAll('button').forEach((b,i)=>b.setAttribute('aria-pressed',String(cities()[i]===selected)))
  heat.querySelectorAll('tbody tr').forEach((tr,i)=>tr.classList.toggle('active',cities()[i]===selected))
  heat.querySelector('.chosen')?.classList.remove('chosen')
  if(focus)heat.querySelector('tr.active [data-item="'+focus+'"]')?.classList.add('chosen')
  hint()
 }
 const pager=get('.heat-pages')
 const [prev,next]=pager.querySelectorAll('button')
 let start=0,capacity=0
 function columns(){
  const width=heat.clientWidth
  return Math.max(1,Math.floor((width-60)/(width<600?29:width<850?21:13)))
 }
 prev.onclick=()=>{start-=capacity;drawHeat()}
 next.onclick=()=>{start+=capacity;drawHeat()}
 const resizeHeat=new ResizeObserver(()=>{
  if(!heat.isConnected){resizeHeat.disconnect();return}
  if(heat.clientWidth&&capacity!==columns()){
   if(focus&&heat.querySelector('.chosen'))start=goods().indexOf(focus)
   drawHeat()
  }
 })
 resizeHeat.observe(heat)
 function drawHeat(){
  const all=goods(),rows=cities()
  capacity=columns()
  start=Math.floor(Math.max(0,Math.min(start,all.length-1))/capacity)*capacity
  const names=all.slice(start,start+capacity)
  heat.style.setProperty('--goods',Math.max(1,names.length))
  pager.hidden=all.length<=capacity
  prev.disabled=start===0
  next.disabled=start+capacity>=all.length
  pager.querySelector('span').textContent=(start+1)+'–'+(start+names.length)+' / '+all.length
  const head='<thead><tr><th>城镇</th>'+names.map(n=>'<th scope="col">'+n+'</th>').join('')+'</tr></thead>'
  heat.innerHTML=names.length?'<table>'+head+'<tbody>'+rows.map((g,i)=>'<tr><th scope="row"><button data-town="'+i+'">'+cityName(g)+'</button></th>'+names.map(n=>{
   const item=stocks.get(g).get(n)
   return '<td><button class="heat-cell" style="background-color:'+item.color+'" data-item="'+n+'" aria-label="'+escapeHtml(describe(g,item))+'"></button></td>'
  }).join('')+'</tr>').join('')+'</tbody></table>':'<p>没有匹配的货物</p>'
  towns.innerHTML=rows.map(g=>'<button>'+cityName(g)+'</button>').join('')
  towns.querySelectorAll('button').forEach((b,i)=>b.onclick=()=>selectCity(rows[i]))
  heat.onclick=e=>{
   const b=e.target.closest('button')
   if(b)selectCity(rows[b.closest('tr').sectionRowIndex],b.dataset.item)
  }
  heat.onmouseover=heat.onfocusin=e=>{if(e.target.dataset.item)read.textContent=e.target.getAttribute('aria-label')}
  heat.onmouseleave=heat.onfocusout=hint
  highlight()
 }
 function drawBars(){
  const items=goods().map(n=>stocks.get(selected).get(n))
  get('.stock-city').textContent=cityName(selected)+(merchant?'商行仓库':'仓库')
  const lo=min.value===''?0:min.valueAsNumber,hi=max.value===''?Infinity:max.valueAsNumber
  const valid=unknown.checked||(min.validity.valid&&max.validity.valid&&lo<=hi)
  const match=v=>unknown.checked?v.ratio===null:
   v.ratio===null?!min.value&&!max.value:v.ratio>=lo&&v.ratio<=hi
  const visible=items.filter(match)
  const rows=cities()
  heat.querySelectorAll('tbody tr').forEach((tr,i)=>{
   const records=stocks.get(rows[i])
   tr.querySelectorAll('[data-item]').forEach(cell=>cell.classList.toggle('muted',valid&&!match(records.get(cell.dataset.item))))
  })
  filters.querySelector('small').textContent=valid?visible.length+' / '+items.length+' 项':'请填写有效的占比范围'
  if(!valid){bars.replaceChildren();return}
  if(order.selectedIndex)visible.sort((a,b)=>a.ratio===null?Number(b.ratio!==null):b.ratio===null?-1:(a.ratio-b.ratio)*(order.selectedIndex===1?1:-1))
  bars.innerHTML=visible.length?officeTable(['货物','账面库存','库存占比','容量上限'],visible.map(item=>[
   cargo(item.name)+(item.group?'<small>四项共享</small>':''),
   item.amount??'—',
   '<div class="stock-bar" title="'+escapeHtml(describe(selected,item))+'"><i style="background:'+item.color+';width:'+Math.min(100,item.ratio??0)+'%"></i></div>'+item.percent,
   item.limit>0?item.limit:'待核对'
  ]),'stock-table'):'<p>没有匹配的货物</p>'
  const index=visible.findIndex(v=>v.name===focus)
  const tr=bars.querySelectorAll('tbody tr')[index]
  if(tr)tr.classList.add('stock-focus')
  bars.scrollTop=tr?tr.offsetTop-42:0
 }
 function refresh(){
  if(!cities().includes(selected))selected=cities()[0]
  if(!merchant)selected=cities().find(g=>cityId(g)===store['preview.layoutCity'])||selected
  start=0;focus='';resetRange()
  note.textContent='库存快照 · '+snapshot.time.slice(0,19)+' · 以各项最后核对时间为准'
  compute();drawHeat();drawBars()
 }
 if(type)type.onchange=()=>{merchant=type.selectedIndex===1;refresh()}
 query.oninput=()=>{start=0;focus='';resetRange();drawHeat();drawBars()}
 heat.refreshInventory=()=>{
  if(groups.map(cityId).join()!==townRegister().ids.filter(id=>def.groups.some(g=>g.id==='warehouse_'+id)).join())return false
  compute();drawHeat();drawBars()
  return true
 }
 order.onchange=drawBars
 get('.stock-edit').onclick=()=>{
  store['preview.layoutCity']=cityId(selected);save()
  buildingDialog(catalog.findIndex(p=>p.ids[0]===task))
  const row=modal.querySelectorAll('.schedule-list > tbody')[def.groups.filter(g=>g.id.startsWith('warehouse_')).indexOf(selected)]
  row.querySelector('.shop-more').click()
  row.scrollIntoView({block:'start'})
  const back=document.createElement('button')
  back.className='back-production'
  back.textContent='‹ 返回仓库库存'
  back.onclick=()=>modal.close()
  modal.addEventListener('close',()=>{
   if(body.isConnected){compute();drawHeat();drawBars()}
  },{once:true})
  row.querySelector('.shop-extra td').prepend(back)
 }
 refresh()
}

function mountMachine(){
 const fields=new Map(definitions.Alas.groups.flatMap(g=>g.fields.map(f=>[f.key,{...f,path:'Alas.'+g.id+'.'+f.key}])))
 const panels=[
  {title:'设备连接',icon:'机务',primary:['Serial','PackageName','ScreenshotMethod','ControlMethod'],
   more:'连接与模拟器兼容选项',advanced:['Emulator','name','path','AdbRestart','ScreenshotDedithering']},
  {title:'运行节奏',icon:'计时',primary:['ScreenshotInterval','TaskHoardingDuration','WhenTaskQueueEmpty']},
  {title:'异常处理',icon:'案卷',primary:['HandleError','SaveError','ScreenshotLength'],more:'错误推送',advanced:['OnePushConfig']}
 ]
 const labels={
  Serial:'设备串号',PackageName:'游戏版本',ScreenshotMethod:'截图方式',ControlMethod:'控制方式',
  ScreenshotDedithering:'截图去抖色',AdbRestart:'找不到设备时重启 ADB',
  Emulator:'模拟器类型',name:'模拟器实例名',path:'模拟器安装路径',HandleError:'尝试处理运行异常',
  SaveError:'保存异常日志和截图',OnePushConfig:'OnePush 配置',ScreenshotLength:'异常截图保留',
  ScreenshotInterval:'最短截图间隔',TaskHoardingDuration:'任务合并等待',WhenTaskQueueEmpty:'等待下一任务时'
 }
 const numbers={ScreenshotLength:[1,300,1,'张'],ScreenshotInterval:[.1,.3,.01,'秒'],TaskHoardingDuration:[0,null,1,'分钟']}
 const tips={
  Serial:'auto 自动选择设备。',ScreenshotMethod:'自动模式由脚本选择可用方式。',
  ControlMethod:'选择脚本用于点击和滑动的方式。',
  name:'留空时由脚本识别。',path:'留空时由脚本查找。',
  ScreenshotInterval:'0.10–0.30 秒，实际间隔也受截图耗时影响。',
  TaskHoardingDuration:'设为 0 时，任务到期后无需等待合并。',
  WhenTaskQueueEmpty:'可停留当前界面、返回主界面或关闭游戏。',
  ScreenshotLength:'保留最近 1–300 张，用于异常记录。'
 }
 const value=f=>s.buildingValues[f.path]??f.value
 function row(key){
  const f=fields.get(key)
  if(!f)return ''
  const id='machine-'+key
  const tip=key==='OnePushConfig'?(live?'填入完整 YAML，离开输入框后更新。留空保留原配置。':'错误推送可在正式 WebUI 配置。'):tips[key]
  const described=tip?' aria-describedby="'+id+'-help"':''
  let control
  if(f.type==='select')control='<select id="'+id+'"'+described+'>'+f.options.map(([v,label])=>'<option value="'+escapeHtml(v)+'">'+escapeHtml(label)+'</option>').join('')+'</select>'
  else if(f.type==='checkbox')control='<input id="'+id+'" type="checkbox"'+described+'>'
  else if(numbers[key]){
   const [min,max,step,unit]=numbers[key]
   control='<input type="number" required id="'+id+'" min="'+min+'" '+(max===null?'':'max="'+max+'"')+' step="'+step+'"'+described+'><span class="machine-unit">'+unit+'</span>'
  }else if(key==='OnePushConfig')control='<textarea id="'+id+'" spellcheck="false" rows="4" autocomplete="off" placeholder="provider: …"'+described+(live?'':' disabled')+'></textarea>'
  else control='<input type="text" spellcheck="false" autocomplete="off" id="'+id+'"'+described+'>'
  return '<div class="machine-row'+(key==='OnePushConfig'?' machine-push':'')+'"><div class="machine-label"><label for="'+id+'">'+labels[key]+'</label>'+
   (tip?'<small id="'+id+'-help">'+tip+'</small>':'')+'</div><div class="machine-control">'+control+'</div></div>'
 }
 const panel=({title,icon,primary,more,advanced})=>'<section><h2>'+art(icon)+title+'</h2>'+primary.map(row).join('')+
  (advanced?'<details><summary>'+more+'</summary>'+advanced.map(row).join('')+'</details>':'')+'</section>'
 const status='<div class="machine-status"><span>'+(live?'有效修改自动保存到脚本':'离线样板 · 只保存在本浏览器')+'</span><span role="status"></span></div>'
 const [device,...otherPanels]=panels.map(panel)
 $('#page').innerHTML='<div class="machine"><div class="machine-scroll"><div class="machine-grid">'+device+
  '<div class="machine-stack">'+otherPanels.join('')+'</div></div></div>'+status+'</div>'
 const notice=$('.machine-status [role=status]')
 function syncRelated(){
  const screenshots=$('#machine-ScreenshotLength')
  const enabled=$('#machine-SaveError').checked
  screenshots.disabled=!enabled
  $('#machine-ScreenshotLength-help').textContent=enabled?tips.ScreenshotLength:'开启保存异常日志和截图后使用。'
  const method=$('#machine-ScreenshotMethod').value
  let help=tips.ScreenshotMethod
  if(method==='nemu_ipc')help='适用于 Windows 的 MuMu 12，脚本发现不兼容时会回退。'
  if(method==='ldopengl')help='适用于 Windows 的雷电模拟器，脚本发现不兼容时会回退。'
  $('#machine-ScreenshotMethod-help').textContent=help
 }
 for(const [key,f] of fields){
  const input=$('#machine-'+key)
  if(!input)continue
  if(key==='OnePushConfig'){
   if(live)input.onchange=async()=>{
    if(!input.value.trim())return
    input.disabled=true
    notice.textContent='正在保存'
    try{
     await request('notification',{text:input.value})
     input.value=''
     feedback('推送配置已更新')
    }catch(e){feedback('推送配置未保存 · '+e.message,true)}
    finally{input.disabled=false}
   }
   continue
  }
  function setInput(current){
   if(f.type==='checkbox'){input.checked=Boolean(current);return}
   input.value=current??''
   if(f.type==='select'&&input.selectedIndex<0){
    const legacy=new Option('当前配置：'+current,current,true,true)
    legacy.disabled=true
    input.prepend(legacy)
   }
  }
  setInput(value(f))
  function apply(){
   if(!input.validity.valid){
    input.setAttribute('aria-invalid','true')
    notice.textContent=labels[key]+'无效，保留上次有效值'
    return
   }
   const next=numbers[key]?input.valueAsNumber:f.type==='checkbox'?input.checked:input.value.trim()||f.value
   input.removeAttribute('aria-invalid')
   if(next===value(f)){setInput(next);return}
   s.buildingValues[f.path]=next
   notice.textContent=save()?(live?'正在保存':'已保存在本机样板'):'浏览器无法保存，修改仅在本页有效'
   syncRelated()
  }
  input.onchange=apply
  if(numbers[key])input.oninput=()=>{
   if(!input.validity.valid){
    input.setAttribute('aria-invalid','true')
    notice.textContent=labels[key]+'无效，保留上次有效值'
   }else input.removeAttribute('aria-invalid')
  }
  if(input.tagName==='INPUT'&&f.type!=='checkbox'){
   input.onkeydown=event=>{if(event.key==='Enter'&&!event.isComposing)input.blur()}
   input.onblur=()=>{
    if(!input.validity.valid){setInput(value(f));input.removeAttribute('aria-invalid')}
   }
  }
 }
 syncRelated()
}
