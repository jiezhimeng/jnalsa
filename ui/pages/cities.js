const states={working:'生产中',due:'预计已完成'}
function townJobs(city){
 const rows=Object.entries(snapshot.jobs).flatMap(([name,items])=>items.filter(r=>r.city===city).map(r=>({...r,name})))
 for(const row of rows){
  if(row.state==='working'&&row.finish_at&&row.finish_at>='2021'&&row.finish_at<=snapshot.time.slice(0,19))row.state='due'
 }
 return rows
}
function productionLayout(id){
 return s.buildingValues['JiangnanAuxiliaryProductionLayout.production_layout_'+id+'.Distribution']||''
}
// The scan groups buildings by level and type. The trailing quantity defaults to one.
function productionFacilities(layout){
 const text=layout.trim()
 if(text==='无生产设施')return []
 const facilities=[]
 for(const raw of text.split(/\r?\n/)){
  const line=raw.trim()
  if(!line)continue
  const grid=line.match(/^\d+\s*[:：](.+)$/)
  const single=line.match(/^([^:：]+)[:：]\s*\d+\s*[,，]\s*\d+$/)
  if(!grid&&!single)return null
  const items=grid?grid[1].split(/[,，]/):[single[1]]
  for(const item of items){
   if(!item.trim())continue
   const match=item.replace(/\s/g,'').match(/^(\d+级)?([\u3400-\u9fff]+)(\d*)$/)
   if(!match)return null
   facilities.push({level:match[1]||'',name:match[2],count:Number(match[3]||1)})
  }
 }
 return facilities.length?facilities:null
}
function productionSummary(id,rows){
 const facilities=productionFacilities(productionLayout(id))
 const total=facilities?.reduce((sum,row)=>sum+row.count,0)??null
 const working=rows.filter(r=>r.state==='working').length
 const due=rows.filter(r=>r.state==='due').length
 const known=total!==null&&total>=working+due
 const label=!known?'设施总数待核对':total===0?'无生产设施':'共 '+total+' 座，生产中 '+working+'，预计已完成 '+due+'，其他或未记录 '+(total-working-due)
 return {total,working,due,known,label,facilities}
}
function cargo(name,iconOnly=false){
 if(!name||name==='未知产物')return '未知产物'
 const path='wares/'+name+'.png',src=typeof assets==='undefined'?'assets/'+path:assets[path]
 return '<span class="cargo">'+(src?'<img alt="" src="'+src+'">':'')+(iconOnly&&src?'':escapeHtml(name))+'</span>'
}
const townsInfo=definitions.AuxiliaryCityLayout
function townIcon(city){
 const path='towns/'+city+'.png'
 return '<img draggable="false" alt="" src="'+(typeof assets==='undefined'?'assets/'+path:assets[path])+'">'
}
let transitList=false
function transitPage(){
 const toggle=$('#transit-mode')
 toggle.textContent=transitList?'环形':'列表'
 toggle.onclick=()=>{transitList=!transitList;render()}
 if(transitList)return cityList()
 const ids=townRegister().ids
 const pageRoot=$('#page')
 if(!ids.length){
  pageRoot.innerHTML='<p>请先在职方司的「城镇」中填写可用城市。</p>'
  return
 }
 const nodes=ids.map(id=>{
  const city=townsInfo.cities[id]
  const summary=productionSummary(id,townJobs(city))
  return {id,city,...summary}
 })
 const ports=new Map(nodes.map(n=>[n.city,n]))
 const routes=new Map()
 for(const r of snapshot.shipments){
  const a=ports.get(r.source),b=ports.get(r.destination)
  if(!a||!b||a===b)continue
  const key=a.id+'-'+b.id
  if(!routes.has(key))routes.set(key,{a,b,loads:[]})
  routes.get(key).loads.push(r)
 }
 const lines=[...routes.values()]
 pageRoot.innerHTML='<section class="transit" aria-label="各城生产和在途运输"><svg aria-hidden="true"><defs><marker id="waytip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" orient="auto"><path d="M0 0L10 5L0 10L2 5Z" fill="#27685e"/></marker></defs><ellipse/>'+
  lines.map(()=>'<path class="voyage" marker-end="url(#waytip)"/>').join('')+'</svg>'+
  nodes.map(n=>{
   const pct=v=>n.known&&n.total?100*v/n.total:0
   return '<button class="transit-town" data-act="town:'+n.id+'" title="'+n.city+' · '+n.label+'" aria-label="'+n.city+'"><span class="town-meter'+(n.known&&n.total?'':' empty')+'" style="--busy:'+pct(n.working)+'%;--used:'+pct(n.working+n.due)+'%">'+townIcon(n.city)+'</span><b>'+n.city+'</b></button>'
  }).join('')+lines.map(({a,b,loads})=>{
   const description=a.city+' → '+b.city+' · '+loads.map(r=>r.resource+' × '+r.amount+' · '+r.finish_at+' 抵达').join('，')
   return '<button class="manifest" data-act="town:'+b.id+'" aria-label="'+escapeHtml(description)+'" title="'+escapeHtml(description)+'">'+loads.map(r=>'<span>'+cargo(r.resource,true)+r.amount+'</span>').join('')+'</button>'
  }).join('')+'</section>'
 const root=pageRoot.firstElementChild
 const ellipse=root.querySelector('ellipse')
 const pins=root.querySelectorAll('.transit-town'),paths=root.querySelectorAll('.voyage'),labels=root.querySelectorAll('.manifest')
 function focus(town,line){
  nodes.forEach((n,i)=>pins[i].classList.toggle('muted',line?line.a!==n&&line.b!==n:false))
  lines.forEach((l,i)=>{
   const dim=line?line!==l:town&&l.a!==town&&l.b!==town
   for(const el of [paths[i],labels[i]])el.classList.toggle('muted',!!dim)
  })
 }
 for(const [group,items] of [[pins,nodes],[labels,lines]])group.forEach((el,i)=>{
  el.onmouseenter=el.onfocus=()=>group===pins?focus(items[i]):focus(null,items[i])
  el.onmouseleave=el.onblur=()=>focus()
 })
 const place=(el,x,y)=>{el.style.left=x+'px';el.style.top=y+'px'}
 function draw(){
  const w=root.clientWidth,h=root.clientHeight,cx=w/2,cy=h/2
  const radius=pins[0].firstChild.offsetWidth/2
  const title=pins[0].querySelector('b')
  const below=title.offsetTop+title.offsetHeight-radius
  const halfLabel=title.offsetWidth/2
  const rx=Math.max(1,cx-Math.max(radius,halfLabel)-10),ry=Math.max(1,cy-radius-below/2-10)
  const oy=cy-below/2
  for(const [key,v] of Object.entries({cx,cy:oy,rx,ry}))ellipse.setAttribute(key,v)
  // Equal arc lengths keep adjacent ports separated on narrow screens.
  const arc=[0],step=Math.PI/360
  for(let j=1;j<=720;j++)arc.push(arc[j-1]+Math.hypot(rx*Math.cos((j-.5)*step),ry*Math.sin((j-.5)*step)))
  const boxes=[]
  nodes.forEach((n,i)=>{
   const angle=step*arc.findIndex(d=>d>=arc[720]*i/nodes.length)
   n.x=cx+rx*Math.sin(angle);n.y=oy-ry*Math.cos(angle)
   place(pins[i],n.x,n.y)
   boxes.push({x:n.x,y:n.y+below/2,w:2*Math.max(radius,halfLabel)+6,h:2*radius+below+6})
  })
  const dist=(a,b)=>Math.hypot(b.x-a.x,b.y-a.y)
  const mix=(a,b,t)=>({x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t})
  lines.forEach((l,i)=>{
   const {a,b}=l,mid=mix(a,b,.5),length=dist(a,b)||1
   const arcGap=Math.abs(nodes.indexOf(a)-nodes.indexOf(b))
   const gap=Math.min(arcGap,nodes.length-arcGap)
   const bend=gap===1 ? .53 : gap===2 ? .36 : gap===3 ? .12 : 0
   const c=mix(mid,{x:cx,y:oy},bend)
   const fan=lines.filter(other=>other.b===b&&other!==l)
   let offset=0
   for(const other of fan){
    const dx=other.a.x-b.x,dy=other.a.y-b.y
    const dot=(a.x-b.x)*dx+(a.y-b.y)*dy
    const cross=(a.x-b.x)*dy-(a.y-b.y)*dx
    const angle=Math.atan2(cross,dot)
    if(Math.abs(angle)<.8)offset+=Math.sign(angle)*radius*(.8-Math.abs(angle))*1.8
   }
   c.x+=(a.y-b.y)/length*(radius*.48+offset)
   c.y+=(b.x-a.x)/length*(radius*.48+offset)
   const point=t=>mix(mix(a,c,t),mix(c,b,t),t)
   function trim(port,dir){
    let t=dir>0?0:1
    while(Math.abs(t-(dir>0?0:1))<.44){
     const p=point(t)
     const underLabel=p.y>port.y+radius-6&&p.y<port.y+radius+below+6&&Math.abs(port.x-p.x)<halfLabel+6
     if(!underLabel&&dist(port,p)>=radius+7)break
     t+=.005*dir
    }
    return t
   }
   const u=trim(a,1),v=trim(b,-1),start=point(u),end=point(v)
   const control=mix(start,mix(c,b,u),(v-u)/(1-u))
   paths[i].setAttribute('d','M'+start.x+' '+start.y+' Q'+control.x+' '+control.y+' '+end.x+' '+end.y)
   l.sample=t=>point(u+(v-u)*t)
   l.points=Array.from({length:41},(_,k)=>l.sample(k/40))
   l.length=length
  })
  // Short links have less room for labels. Reserve their space first.
  const order=lines.map((l,i)=>i).sort((a,b)=>lines[a].length-lines[b].length)
  for(const i of order){
   const label=labels[i],width=label.offsetWidth,height=label.offsetHeight
   let best,score=Infinity
   for(let j=5;j<=35;j++){
    const p=lines[i].points[j]
    let cost=Math.abs(20-j)
    for(const box of boxes){
     const x=(box.w+width)/2+4-Math.abs(p.x-box.x),y=(box.h+height)/2+4-Math.abs(p.y-box.y)
     if(x>0&&y>0)cost+=1000+x*y
    }
    lines.forEach((l,k)=>{
     if(i!==k&&l.points.some(q=>Math.abs(q.x-p.x)<width/2+4&&Math.abs(q.y-p.y)<height/2+3))cost+=50
    })
    if(cost<score){score=cost;best=p}
   }
   boxes.push({...best,w:width,h:height})
   place(label,best.x,best.y)
  }
 }
 const observer=new ResizeObserver(draw)
 observer.observe(root)
 listLifetime=new AbortController()
 listLifetime.signal.addEventListener('abort',()=>observer.disconnect())
 draw()
}
function cityList(){
 const {query,results,note}=listPage('搜索城市或在途货物')
 const ids=townRegister().ids
 function draw(){
  const word=query.value.trim()
  const rows=[]
  for(const id of ids){
   const city=townsInfo.cities[id]
   const ships=snapshot.shipments.filter(r=>r.source===city||r.destination===city)
   if(word&&!city.includes(word)&&!ships.some(r=>r.resource.includes(word)))continue
   const {total,working,due,known}=productionSummary(id,townJobs(city))
   const loads=inbound=>ships.filter(r=>(inbound?r.destination:r.source)===city).map(r=>
    '<div class="shipment">'+cargo(r.resource)+' × '+r.amount+'<small>'+(inbound?'来自':'发往')+escapeHtml(inbound?r.source:r.destination)+' · '+escapeHtml(r.finish_at?.slice(5,16)||'待定')+'</small></div>').join('')||'—'
   rows.push('<tr><th scope="row">'+btn('town:'+id,townIcon(city)+'<span>'+city+'</span>')+'</th><td>'+(known?total:'待核对')+'</td><td class="working">'+working+'</td><td class="due">'+due+'</td><td>'+loads(true)+'</td><td>'+loads(false)+'</td><td>'+btn('town:'+id,'详情')+'</td></tr>')
  }
  note.textContent=rows.length+' 座城镇 · 快照 '+snapshot.time.slice(0,16)
  results.innerHTML=rows.length?'<table class="city-list"><thead><tr><th>城镇</th><th>设施总数</th><th>生产中</th><th>预计已完成</th><th>在途运入</th><th>在途运出</th><th>操作</th></tr></thead><tbody>'+rows.join('')+'</tbody></table>':'<p>没有匹配的城镇</p>'
  results.scrollTop=0
 }
 query.oninput=draw
 draw()
}
function townDialog(id){
 const city=townsInfo.cities[id],keys=townRegister().ids
 const values=s.buildingValues
 const stateOrder=Object.keys(states)
 const jobs=townJobs(city)
 const rows=jobs.filter(r=>stateOrder.includes(r.state))
 rows.sort((a,b)=>stateOrder.indexOf(a.state)-stateOrder.indexOf(b.state))
 const ships=snapshot.shipments.filter(r=>r.source===city||r.destination===city)
 const on=v=>v?'开启':'关闭'
 const time=t=>!t||t.startsWith('2020-01-01')?'—':t.slice(5,16)
 const table=(head,data)=>officeTable(head,data.map(row=>row.map(escapeHtml)),'town-table')

 const route=k=>values['JiangnanCityAllocation.'+id+'.'+k],dock=k=>values['JiangnanDockHarvest.dock_'+id+'.'+k]
 const strategy=definitions.CityAllocation.groups.find(g=>g.id===id).fields.find(f=>f.key==='Strategy').options.find(([v])=>v===route('Strategy'))?.[1]
 const incoming=ships.filter(r=>r.destination===city)
 const outgoing=ships.filter(r=>r.source===city)
 function tradeSide(routes,inbound){
  const direction=inbound?'运入':'运出'
  if(!routes.length)return '<small class="no-route">暂无'+direction+'</small>'
  const loads=routes.map(r=>{
   const name=inbound?r.source:r.destination
   const key=keys.find(k=>townsInfo.cities[k]===name)
   const port=key?'<button data-port="'+key+'">'+townIcon(name)+escapeHtml(name)+'</button>':escapeHtml(name)
   return '<div class="load">'+port+'<div>'+cargo(r.resource)+' × '+r.amount+'<small>抵达 '+escapeHtml(time(r.finish_at))+'</small></div></div>'
  }).join('')
  const middle=routes.length*30
  const lines=routes.map((_,i)=>{
   const edge=i*60+30,start=inbound?edge:middle,end=inbound?middle:edge
   return '<path d="M0 '+start+' C40 '+start+' 60 '+end+' 90 '+end+'" fill="none" stroke="currentColor" vector-effect="non-scaling-stroke" stroke-width="1.6"/><path d="M86 '+(end-5)+' l14 5 -14 5Z" fill="currentColor"/>'
  }).join('')
  return '<div class="trade-side '+(inbound?'inbound':'outbound')+'" aria-label="'+direction+'"><div>'+loads+'</div><svg aria-hidden="true" viewBox="0 0 100 '+middle*2+'" preserveAspectRatio="none">'+lines+'</svg></div>'
 }
 const diagram=ships.length?'<div class="trade-flow">'+tradeSide(incoming,true)+'<div class="home-port">'+townIcon(city)+escapeHtml(city)+'</div>'+tradeSide(outgoing,false)+'</div>':'<p>暂无在途运输</p>'
 const settings='<details class="floor-help"><summary>调配设置 · '+escapeHtml(strategy||route('Strategy'))+'</summary>'+
  table(['方向','本城设置','下次运行时间'],[['运出',on(route('Export')),route('NextRun')],['运入',on(route('Import'))+' · 收获'+on(dock('Enable')),dock('NextRun')]])+
  '<h3>目标库存范围</h3><pre>'+escapeHtml(route('Filter')||'未单独设置')+'</pre></details>'
 show(city,'<div class="building-form admin town-info"><div class="register-picker towns" role="group" aria-label="切换城镇">'+keys.map(key=>'<button aria-pressed="'+(key===id)+'">'+townsInfo.cities[key].replace(/府$/,'')+'</button>').join('')+'</div>'+
  '<div class="trade-head"><span>运入 '+incoming.length+' 笔</span><b>物资调配</b><span>运出 '+outgoing.length+' 笔</span></div>'+
  diagram+settings+'<div class="town-content"></div><div class="note">离线快照 · '+snapshot.time.slice(0,19)+'　状态以最后记录为准</div></div>')
 modal.scrollTop=0
 modal.querySelectorAll('.town-info .towns button').forEach((b,i)=>b.onclick=()=>townDialog(keys[i]))
 modal.querySelectorAll('[data-port]').forEach(b=>b.onclick=()=>townDialog(b.dataset.port))
 const view=$('.town-content')
 const special={huizhoufu:'HuizhouSpecialtyProduction',shaoxingfu:'ShaoxingTradeGoodsProduction'}[id]
 const layout=productionLayout(id)
 const summary=productionSummary(id,jobs)
 const countLabel=summary.known?'共 '+summary.total+' 座':'总数待核对'
 const specialIndex=catalog.findIndex(p=>p.ids.includes(special))
 const productionSettings=specialIndex<0?'':'<button type="button" class="town-setting" data-town-setting="'+specialIndex+'">'+drawing(specialIndex)+
  '<span>'+escapeHtml(definitions[special].name)+'<small>'+on(values['Jiangnan'+special+'.Scheduler.Enable'])+'</small></span></button>'
 const facilityIndex=name=>catalog.findIndex(p=>p.district&&p.name===name)
 function facilityLabel(name,label){
  const index=facilityIndex(name)
  return index<0?escapeHtml(label):'<button type="button" class="town-setting" data-town-setting="'+index+'">'+drawing(index)+'<span>'+escapeHtml(label)+'</span></button>'
 }
 const distribution=summary.facilities?.length
  ?'<ul class="town-facilities">'+summary.facilities.map(row=>'<li>'+facilityLabel(row.name,row.level+row.name)+'<small>× '+row.count+'</small></li>').join('')+'</ul>'
  :'<pre>'+escapeHtml(layout)+'</pre>'
 const configured=layout?'<details class="floor-help" '+(jobs.length?'':'open')+'><summary>生产设施分布</summary>'+distribution+'</details>':''
 view.innerHTML='<div class="production-title"><b>生产信息 · '+countLabel+'</b>'+
   '</div>'+(productionSettings?'<div class="town-production-settings">'+productionSettings+'</div>':'')+
   (rows.length?'<div class="town-legend">'+stateOrder.map(k=>{
    const n=rows.filter(r=>r.state===k).length
    return '<button data-state="'+k+'" title="再次点击显示两种状态" '+(n?'':'disabled')+'>'+states[k]+' '+n+'</button>'
   }).join('')+'</div><div class="town-query"><input type="search" placeholder="搜索设施或产物" aria-label="搜索设施或产物"></div><div class="town-records"></div>':jobs.length?'<p>暂无生产中或预计已完成的设施。</p>':summary.total===0?'<p>本城无生产设施。</p>':'<p>当前快照暂无本城建筑实例记录。</p>')+configured
 view.onclick=event=>{
  const button=event.target.closest('[data-town-setting]')
  if(!button)return
  buildingDialog(Number(button.dataset.townSetting))
  const back=document.createElement('button')
  back.type='button';back.className='back-production';back.textContent='‹ 返回'+city
  back.onclick=()=>townDialog(id)
  modal.querySelector('.building-form').prepend(back)
 }
 if(!rows.length)return
 const q=$('.town-query input'),filters=view.querySelectorAll('[data-state]'),list=$('.town-records')
 let state=''
 function eta(r){
  if(r.state!=='working'||time(r.finish_at)==='—')return time(r.finish_at)
  const m=Math.ceil((Date.parse(r.finish_at.replace(' ','T')+'+08:00')-Date.parse(snapshot.time.replace(' ','T')))/60000)
  return time(r.finish_at)+(m>0?'<small>还需 '+(m>=60?Math.floor(m/60)+'时':'')+m%60+'分</small>':'')
 }
 function draw(){
  filters.forEach(b=>b.setAttribute('aria-pressed',b.dataset.state===state))
  const visible=rows.filter(r=>(!state||r.state===state)&&[r.name,r.resource].some(x=>(x||'').includes(q.value.trim())))
  list.innerHTML=visible.length?officeTable(['设施 · 序号','产物','数量','状态','预计完成','最后记录'],visible.map(r=>[facilityLabel(r.name,r.name+' '+r.index),cargo(r.resource),r.amount??'—','<strong class="job-label '+r.state+'">'+escapeHtml(states[r.state]||r.state)+'</strong>',eta(r),time(r.updated_at)]),'town-table'):'<p>没有匹配的生产记录</p>'
  list.scrollTop=0
 }
 filters.forEach(b=>b.onclick=()=>{state=state===b.dataset.state?'':b.dataset.state;draw()})
 q.oninput=draw;draw()
}
