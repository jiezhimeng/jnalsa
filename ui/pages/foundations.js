async function mountFoundations(body,note){
 body.innerHTML=`<section class="plot-book">
 <div class="plot-tools"><input type="search" placeholder="城市或建筑" aria-label="搜索地基">
 <select aria-label="标注状态"><option value="all">全部</option><option value="new">未标注</option><option value="changed">布局变更</option><option value="done">已标注</option></select>
 <button data-refresh>刷新</button><span></span></div>
 <div class="plot-view"><div class="plot-list"></div><div class="plot-detail"></div></div></section>`
 const find=q=>body.querySelector(q),list=find('.plot-list'),detail=find('.plot-detail')
 const search=find('input'),filter=find('select')
 let rows=[],selected,busy=false,serial=0
 const say=t=>note.textContent=t
 if(!live){say('请在运行中的江南巡抚内查看本配置的地基记录');return}
 const factory=r=>[r.facility,r.name].some(n=>/^(?:[1-5]级)?(?:香粉厂|印刷厂)\d*$/.test(n))
 const missing=r=>r.missing??[...(!r.label?[factory(r)?'主厂':'搜索目标']:[]),
  ...(factory(r)&&!r.marks.some(m=>m.name==='职工宿舍')?['职工宿舍']:[])]
 const category=r=>!missing(r).length?'done':r.reason==='画面变化'||r.reason==='布局变更'?'changed':'new'
 const ordinal=r=>r.instance?' · 第'+r.instance+'座':''
 const matchesSearch=r=>(r.city+r.name+(r.title||'')+ordinal(r)+r.marks.map(m=>m.name).join('')).includes(search.value.trim())
 const visible=r=>matchesSearch(r)&&(filter.value==='all'||filter.value===category(r))
 const headings={all:'全部',new:'未标注',changed:'布局变更',done:'已标注'}
 function draw(nextIndex=0,keepEditor=false){
  const results=rows.filter(matchesSearch)
  const items=results.filter(visible)
  for(const option of filter.options){
   const count=option.value==='all'?results.length:results.filter(r=>category(r)===option.value).length
   option.textContent=headings[option.value]+'（'+count+'）'
  }
  find('.plot-tools span').textContent=items.length+' 份布局 · 未匹配次数 ↓'
  list.replaceChildren()
  for(const r of items){
   const b=document.createElement('button')
   b.setAttribute('aria-pressed',String(r===selected))
   b.innerHTML='<strong>'+escapeHtml(r.city+' · '+(r.title||r.name)+ordinal(r))+'</strong><b>'+r.misses+'</b><small>'+
    headings[category(r)]+(factory(r)&&missing(r).length?' · 待标'+missing(r).join('、'):'')+' · '+r.marks.length+' 处附加 · #'+r.id+'</small>'
   b.onclick=()=>open(r)
   list.append(b)
  }
  if(!items.includes(selected)){
   if(keepEditor)return
   if(items.length)return open(items[nextIndex]||items[0])
   selected=null
   serial++
   detail.textContent=!rows.length?'暂无记录。脚本搜索建筑并定位地基后会自动收录。':
    !results.length?'没有符合搜索条件的布局':
    filter.value==='changed'?'当前范围内没有待复核的布局变更。':
    filter.value==='new'?'当前范围内没有待标注的新布局。':'没有符合条件的布局'
  }else{
   const active=list.querySelector('[aria-pressed=true]')
   const top=active.getBoundingClientRect().top-list.getBoundingClientRect().top
   if(top<0||top+active.offsetHeight>list.clientHeight)list.scrollTop+=top
  }
 }
 async function open(r){
  if(busy)return
  const token=++serial
  selected=r
  draw()
  detail.textContent='正在读取地基框架…'
  try{
   const data=await request('foundation-image',{plot:r.id})
   const decode=async(src)=>{
    const image=new Image()
    image.src=src
    await image.decode()
    return image
   }
   const img=document.createElement('canvas')
   img.width=1280
   img.height=720
   const bg=img.getContext('2d')
   bg.fillStyle='#eee5cd'
   bg.fillRect(0,0,1280,720)
   if(data.image){
    const [dx,dy]=data.shift||[0,0]
    bg.drawImage(await decode('data:image/jpeg;base64,'+data.image),-dx,-dy)
   }else{
    const glyphs=new Map()
    await Promise.all(Object.entries(data.glyphs).map(async([key,value])=>{
     glyphs.set(key,await decode('data:image/png;base64,'+value))
    }))
    data.boxes.forEach(([x,y],i)=>{
     const glyph=glyphs.get(data.icons[i])
     if(glyph)bg.drawImage(glyph,x-28,y-28,56,56)
    })
   }
   if(token!==serial||!body.isConnected)return
   const auto=data.validGuess?JSON.parse(r.guess):null,boxes=data.boxes
   const covered=data.covered,spring=data.spring
   let west=!!spring?.west
   let label=JSON.parse(r.label),marks=r.marks,hover=null
   detail.innerHTML=`<strong></strong><p data-status></p>
    <div class="plot-tools"><select aria-label="标注对象"><option>搜索目标</option><option>其他建筑</option></select>
     <input aria-label="建筑名称" placeholder="自动推荐或输入名称" maxlength="64" list="plot-names">
     <select data-plot-level aria-label="生产等级"><option value="">等级待确认</option>${[1,2,3,4,5].map(i=>'<option value="'+i+'">'+i+'级</option>').join('')}</select>
     <button data-smart>自动推荐</button><button data-pin-name>加入常用</button>
     <datalist id="plot-names"></datalist><label><input type="checkbox"> 显示网格</label>
     <button data-confirm>采用原识别框</button></div>
    <div data-special></div>
    <div class="plot-tools" data-cell-tools><button data-cells>按格标注点击区</button>
     <select aria-label="选格对象" data-role></select><input data-new-role aria-label="新增选格建筑" list="plot-names" placeholder="输入建筑名称" maxlength="64" hidden>
     <button data-reset-cells>清除此建筑选格</button><span></span></div>
    <div class="plot-pool" data-pool></div>
    <canvas width="1280" height="720"></canvas>
    <div class="plot-tools" data-marks></div>
    <p>紫色格为搜索目标，蓝色格为其他建筑。香粉厂和印刷厂分别读取主厂、职工宿舍的点击区。其他附加建筑的选格仅用于标注。点标签 × 可单独撤销。</p>
    <p>${r.reviewOnly?'城市未知或相对定位，仅存档。':'普通定位框需在箭头横坐标 '+r.axis+' 左右各 45 像素内。按格标注可选框外位置，选区内没有安全点时跳过。'}</p>`
   const canvas=find('canvas'),ctx=canvas.getContext('2d')
   let editing=false,tiles=data.tiles||[],tileIndex=0
   const origin=data.origin,cellButton=find('[data-cells]'),resetCells=find('[data-reset-cells]')
   const role=find('[data-role]'),newRole=find('[data-new-role]')
   let active=-1
   const currentTiles=()=>active===-1?tiles:marks[active]?.tiles||[]
   const dormIndex=()=>marks.findIndex(m=>m.name==='职工宿舍')
   function renderRoles(){
    role.replaceChildren(new Option((hasDorm?'主厂 · ':'目标 · ')+targetName+'（'+tiles.length+'格）','-1'))
    if(hasDorm&&dormIndex()<0)role.add(new Option('职工宿舍（0格）','-2'))
    marks.forEach((m,i)=>role.add(new Option((i+1)+' · '+m.name+'（'+(m.tiles?.length||0)+'格）',String(i))))
    role.add(new Option('＋ 新增其他建筑','-3'))
    if(!editing)active=-1
    role.value=String(active)
    role.hidden=!editing
    newRole.hidden=!editing||active!==-3
   }
   role.onchange=()=>{active=Number(role.value);hover=null;newRole.value='';update()}
   function storeOther(next){
    const n=active===-2?'职工宿舍':active===-3?clean(newRole.value):marks[active].name
    if(!n)return say('请先选择或输入建筑名称')
    if(hasDorm&&n==='职工宿舍'&&dormIndex()>=0&&active!==dormIndex())return say('请直接切换到已有的职工宿舍')
    const idx=active<0?marks.length:active
    const copy=marks.slice()
    const box=marks[idx]?.box||(next.length?tileBox(next[0]):null)
    if(next.length){
     if(same(label,box)||marks.some((m,i)=>i!==idx&&same(m.box,box)))return say('此处已有建筑，请切换选格对象')
     copy[idx]={name:n,box,tiles:next}
    }else if(boxes.some(b=>same(b,box)&&b[2]===box[2]&&b[3]===box[3])){
     copy[idx]={name:n,box}
    }else copy.splice(idx,1)
    save(label,copy,tiles,next.length||copy.length===marks.length?idx:n==='职工宿舍'&&hasDorm?-2:-1)
   }
   const tileBox=([u,v])=>[Math.round(origin[0]+80.8*(u-v)),Math.round(origin[1]+40.4*(u+v+1)),1,1]
   const cellAt=e=>{
    const rect=canvas.getBoundingClientRect()
    const x=((e.clientX-rect.left)*1280/rect.width-origin[0])/80.8
    const y=((e.clientY-rect.top)*720/rect.height-origin[1])/40.4
    return [Math.floor((y+x)/2),Math.floor((y-x)/2)]
   }
   cellButton.disabled=!origin||r.reviewOnly
   cellButton.onclick=()=>{
    editing=!editing
    hover=pending=null
    if(editing){
     tileIndex=rows.filter(visible).indexOf(r)
     if(mode.selectedIndex&&manual&&name.value.trim()){
      const n=clean(name.value)
      active=marks.findIndex(m=>m.name===n)
      if(active<0)active=hasDorm&&n==='职工宿舍'?-2:-3
      newRole.value=n
     }
     setMode(false)
    }else{
     draw(tileIndex)
     if(selected!==r)return
     setMode(!!label)
    }
    update()
   }
   resetCells.onclick=()=>{
    if(active!==-1)return storeOther([])
    const known=boxes.some(b=>same(b,label)&&b[2]===label[2]&&b[3]===label[3])
    save(known?label:auto||covered||null,marks,[])
   }
   function toggleTile(e){
    const t=cellAt(e),[x,y]=tileBox(t)
    if(x<0||x>=1280||y<0||y>=720)return
    const owner=[tiles,...marks.map(m=>m.tiles||[])].findIndex(group=>group.some(p=>p[0]===t[0]&&p[1]===t[1]))
    if(owner>=0&&owner-1!==active)return say('该格已属于'+(owner?marks[owner-1].name:targetName)+'，请先在原建筑中取消')
    const next=currentTiles().filter(p=>p[0]!==t[0]||p[1]!==t[1])
    if(next.length===currentTiles().length)next.push(t)
    if(!next.length)return resetCells.click()
    if(next.length>36)return say('每个目标最多选 36 格')
    if(active!==-1)return storeOther(next)
    const anchor=label||auto||covered||tileBox(t)
    if(anchor[0]<185||anchor[0]>958||anchor[1]<180||anchor[1]>540)
     return say('没有定位框，请先在画面中部选择一个目标格。')
    save(anchor,marks,next)
   }
   const mode=detail.querySelector('select'),name=detail.querySelector('input'),grid=find('[type=checkbox]')
   const same=(a,b)=>a&&b&&Math.abs(a[0]-b[0])<12&&Math.abs(a[1]-b[1])<12
   const pool=find('[data-pool]'),pin=find('[data-pin-name]'),smart=find('[data-smart]')
   let pending=null,manual=false
   const clean=n=>String(n||'').trim().replace(/[（(]\d+[）)]$/,'').replace(/^([一二三四五])级/,(_,k)=>('一二三四五'.indexOf(k)+1)+'级').replace(/^([1-5])(?=[\u3400-\u9fff])(?!级)/,'$1级')
   const base=n=>clean(n).replace(/^[1-5]级/,'')
   const unique=items=>[...new Set(items.map(clean).filter(Boolean))]
   const cityKey=Object.keys(townsInfo.cities).find(k=>k===r.city||townsInfo.cities[k]===r.city)
   const city=cityKey?townsInfo.cities[cityKey]:r.city
   const local=rows.filter(t=>t.id!==r.id&&city!=='未知城市'&&[cityKey,city].includes(t.city))
   const distribution=cityKey?(productionFacilities(productionLayout(cityKey))||[]).map(t=>t.level+t.name):[]
   const jobs=Object.entries(snapshot.jobs||{}).filter(([,tasks])=>tasks.some(t=>t.city===city)).map(([n])=>n)
   const library=catalog.filter(p=>p.district).map(p=>p.name)
   const production=n=>library.includes(base(n))||distribution.some(v=>base(v)===base(n))
   const levels=n=>unique(distribution.filter(v=>base(v)===base(n)&&clean(v)!==base(v)))
   const resolveName=n=>{
    const options=levels(n)
    if(options.length!==1||[...marks.map(m=>m.name),r.title].some(v=>v&&base(v)===base(n)&&clean(v)!==base(v)&&clean(v)!==options[0]))return clean(n)
    return clean(n)===base(n)&&options.length===1?options[0]:clean(n)
   }
   const rawName=clean(r.name)
   const expected=/^[A-Za-z_]+$/.test(r.name)&&r.facility?clean(r.facility):
    r.facility&&base(rawName).replace(/\d+$/,'')===r.facility?rawName.replace(/\d+$/,''):rawName
   let targetName=r.title||resolveName(expected)
   const hasDorm=factory(r)
   const display=n=>production(n)&&clean(n)===base(n)?n+'（等级待确认）':n
   const level=find('[data-plot-level]')
   function syncLevel(){
    level.hidden=!production(name.value)
    level.value=clean(name.value)===base(name.value)?'':clean(name.value)[0]
   }
   level.onchange=()=>{
    name.value=(level.value?level.value+'级':'')+base(name.value)
    if(mode.selectedIndex){
     manual=true
     if(pending)return assign(pending)
    }else{
     targetName=name.value
     if(label)return save(label,marks)
    }
    choices()
   }
   function icon(n){
    const k=base(n)
    const entry=catalog.find(p=>p.name===k)
    const keys=[n==='1级改良农田'?'一级改良农田':'',entry?.art,k,k==='职工宿舍'?'铁锤':'']
    const key=keys.find(v=>v&&(assets['art/'+v+'.webp']||assets['art/'+v+'.png']))
    if(key)return art(key)
    const example=marks.find(m=>m.name===n)?.box||(n===targetName?label:null)
    if(!example)return '<span class="plot-initial">'+escapeHtml(k[0]||'？')+'</span>'
    const crop=document.createElement('canvas')
    crop.width=crop.height=48
    crop.getContext('2d').drawImage(img,example[0]-28,example[1]-28,56,56,0,0,48,48)
    return '<img alt="" src="'+crop.toDataURL()+'">'
   }
   const namesFor=t=>[t.title,t.name,t.facility,...t.marks.map(m=>m.name)]
   function related(box){
    if(!box)return []
    const glyph=b=>data.icons[boxes.findIndex(c=>same(b,c))]
    const icon=glyph(box)
    if(!icon)return []
    const examples=label?[{name:targetName,box:label},...marks]:marks
    return unique(examples.filter(m=>!same(m.box,box)&&glyph(m.box)===icon&&
     m.box[2]===box[2]&&m.box[3]===box[3]).map(m=>m.name))
   }
   function choices(){
    syncLevel()
    const groups=[
     ['预计目标',[targetName,...(hasDorm?['职工宿舍']:[])]],
     ['其他等级',[...levels(expected),resolveName(r.facility)]],
     ['同图同类',related(pending)],
     ['常用关联',data.pinned],
     ['附近已标',marks.map(m=>m.name).concat(local.filter(t=>base(t.name)===base(targetName)).flatMap(namesFor))],
     ['本城分布',distribution.concat(jobs,local.flatMap(namesFor))],
     ['建筑目录',['民宅','税课司','仓库','驿站','客栈','商栈','码头',...library,...rows.flatMap(namesFor)]]]
    const seen=new Set()
    pool.replaceChildren()
    find('datalist').replaceChildren()
    const more=document.createElement('details')
    more.innerHTML='<summary>更多建筑</summary>'
    let count=0
    for(const [source,items] of groups){
     const line=document.createElement('div')
     line.className='plot-tools'
     const title=document.createElement('small')
     title.textContent=source
     line.append(title)
     for(const n of unique(items.map(resolveName))){
      if(seen.has(n)||n.length>64)continue
      seen.add(n)
      find('datalist').append(new Option(n,n))
      const button=document.createElement('button')
      button.innerHTML=icon(n)+escapeHtml(display(n))
      if(source==='预计目标'&&(n==='职工宿舍'?dormIndex()>=0:label))button.append(' ✓')
      button.title=source+' · '+n
      button.setAttribute('aria-pressed',String(clean(name.value)===n))
      button.onclick=()=>{
       const box=pending
       if(source==='预计目标'&&!label&&n!=='职工宿舍'){
        targetName=n
        if(box)return primary(box)
        setMode(false)
        return
       }
       if(!mode.selectedIndex&&!box&&base(n)===base(expected)){
        name.value=targetName=n
        if(label)return save(label,marks)
        choices()
        return
       }
       mode.selectedIndex=1
       name.disabled=false
       manual=true
       name.value=n
       if(box)assign(box)
       else choices()
      }
      if(source==='建筑目录'||count>=10)more.append(button)
      else{line.append(button);count++}
     }
     if(line.children.length>1)pool.append(line)
    }
    if(more.children.length>1)pool.append(more)
    smart.disabled=!mode.selectedIndex
    pin.disabled=!name.value.trim()||!mode.selectedIndex
    pin.textContent=data.pinned.includes(clean(name.value))?'移出常用':'加入常用'
   }
   pin.onclick=async()=>{
    const n=clean(name.value)
    if(!n||busy)return
    busy=true
    body.inert=true
    try{
     data.pinned=(await request('foundation-pool',{plot:r.id,name:n,pin:!data.pinned.includes(n)})).pinned
     choices()
     say('已更新本城该搜索目标的常用建筑')
    }catch(err){say(err.message)}
    finally{busy=false;body.inert=false}
   }
   function setMode(other){
    mode.selectedIndex=other?1:0
    name.disabled=!other
    name.value=other?'':targetName
    manual=false
    pending=null
    choices()
   }
   setMode(!!label)
   mode.onchange=()=>{setMode(mode.selectedIndex);paint()}
   smart.onclick=()=>{setMode(true);paint()}
   name.onfocus=()=>name.select()
   name.oninput=()=>{
    syncLevel()
    manual=!!name.value.trim()
    pin.disabled=!manual
    pin.textContent=data.pinned.includes(clean(name.value))?'移出常用':'加入常用'
   }
   name.onkeydown=e=>{if(e.key==='Enter'&&pending&&manual&&!e.isComposing)assign(pending)}
   function shape([x,y,w,h],color,width,fill=false){
    const at=(u,v)=>[x+80.8*(u-v),y+40.4*(u+v)]
    ctx.strokeStyle=color
    ctx.lineWidth=width
    ctx.beginPath()
    ctx.moveTo(...at(-w/2,-h/2))
    ctx.lineTo(...at(w/2,-h/2))
    ctx.lineTo(...at(w/2,h/2))
    ctx.lineTo(...at(-w/2,h/2))
    ctx.closePath()
    if(fill){ctx.fillStyle=color+'40';ctx.fill()}
    ctx.stroke()
    if(grid.checked){
     ctx.lineWidth=1
     ctx.beginPath()
     for(let i=1;i<w;i++){ctx.moveTo(...at(i-w/2,-h/2));ctx.lineTo(...at(i-w/2,h/2))}
     for(let i=1;i<h;i++){ctx.moveTo(...at(-w/2,i-h/2));ctx.lineTo(...at(w/2,i-h/2))}
     ctx.stroke()
    }
   }
   function paint(){
    ctx.drawImage(img,0,0)
    if(editing){
     ctx.beginPath()
     for(let i=-34;i<=34;i++){
      const y=origin[1]+80.8*i
      for(const slope of [-.5,.5]){
       ctx.moveTo(0,y-origin[0]*slope)
       ctx.lineTo(1280,y+(1280-origin[0])*slope)
      }
     }
     ctx.strokeStyle='#123b47a8'
     ctx.lineWidth=2
     ctx.stroke()
     if(label||auto||covered)shape(label||auto||covered,'#008043',4)
     for(const t of tiles)shape(tileBox(t),'#a80068',active===-1?6:3,true)
     marks.forEach((m,i)=>{
      for(const t of m.tiles||[])shape(tileBox(t),'#145bc1',active===i?6:3,true)
      if(m.tiles?.length){
       const [x,y]=tileBox(m.tiles[0])
       ctx.font='bold 20px Microsoft YaHei'
       ctx.textAlign='center'
       ctx.fillStyle='#092e66'
       ctx.fillText(String(i+1),x,y+6)
      }
     })
     if(hover)shape(hover,'#ffbb13',4,true)
     return
    }
    for(const b of boxes)shape(b,'#00868a',2)
    if(auto)shape(auto,'#e03929',3)
    if(covered){
     ctx.setLineDash([12,6])
     shape(covered,'#c4510d',6,true)
     ctx.setLineDash([])
    }
    if(label)shape(label,'#008043',6,true)
    for(const m of marks){
     shape(m.box,'#1a5fb5',5,true)
     for(const t of m.tiles||[])shape(tileBox(t),'#145bc1',4,true)
    }
    if(pending)shape(pending,'#ffbb13',5,true)
    if(hover)shape(hover,'#ffbb13',5,true)
    ctx.textAlign='center'
    ctx.font='bold 19px Microsoft YaHei'
    const caption=([x,y],s)=>{
     ctx.fillStyle='#163735eb'
     const width=Math.min(200,ctx.measureText(s).width+16)
     ctx.fillRect(x-width/2,y-16,width,30)
     ctx.fillStyle='white'
     ctx.fillText(s,x,y+6,184)
    }
    if(covered&&!label)caption(covered,'遮挡待确认 · '+targetName)
    for(const t of tiles)shape(tileBox(t),'#a80068',5,true)
    if(spring&&auto&&!tiles.length){
     const [x,y]=auto,px=x+(west?spring.west_dx:spring.dx),py=y+spring.dy
     ctx.beginPath()
     ctx.moveTo(x,y)
     ctx.lineTo(px,py)
     ctx.strokeStyle='#842362'
     ctx.lineWidth=4
     ctx.stroke()
     ctx.beginPath()
     ctx.arc(px,py,14,0,Math.PI*2)
     ctx.fillStyle='#ad2570'
     ctx.fill()
     ctx.strokeStyle='white'
     ctx.stroke()
     caption([px,py-36],'入池点')
     if(!label)caption(auto,'汤泉山庄 · 定位')
    }
    if(label)caption(label,'★ '+targetName)
    marks.forEach((m,i)=>caption(m.box,(i+1)+' '+m.name))
   }
   function update(){
    renderRoles()
    cellButton.textContent=editing?'完成选格':'按格标注点击区'
    resetCells.disabled=!currentTiles().length
    find('[data-cell-tools] span').textContent=editing?'已选 '+currentTiles().length+' 格 · 紫色为目标，蓝色为附加建筑。切换对象可继续选格。':
     tiles.length?'手动点击区 · '+tiles.length+' 格，优先于默认点击位置':!origin?'缺少网格定位依据':'可跨出建筑框，选择实际可点击的位置'
    for(const el of [detail.querySelector('.plot-tools'),pool,special,find('[data-marks]')])el.style.display=editing?'none':''
    if(spring)special.querySelector('select')?.toggleAttribute('disabled',!!tiles.length)
    find('[data-status]').textContent=(category(r)==='changed'?'布局变更待复核 · ':'')+
     (data.image?'本布局最新截图':'暂无背景，下一次匹配后自动补图')+'　最近出现 '+r.seen+'　未匹配 '+r.misses+'　匹配 '+r.hits+'　无定位结果 '+r.failures+(r.reason?'　上次'+r.reason:'')
    detail.querySelector('strong').textContent=r.city+' · '+targetName+ordinal(r)+'　#'+r.id+'　识别到 '+boxes.length+' 个候选地基'
    const tags=find('[data-marks]')
    tags.replaceChildren()
    function tag(text,box,remove){
     const b=document.createElement('button')
     b.textContent=text+'　×'
     b.onmouseenter=()=>{hover=box;paint()}
     b.onmouseleave=()=>{hover=null;paint()}
     b.onclick=remove
     tags.append(b)
    }
    if(label)tag('★ '+display(targetName),label,()=>save(null,marks))
    marks.forEach((m,i)=>tag((i+1)+' '+display(m.name),m.box,()=>save(label,marks.filter(t=>t!==m))))
    paint()
   }
   function hit(e){
    const rect=canvas.getBoundingClientRect()
    const x=(e.clientX-rect.left)*1280/rect.width,y=(e.clientY-rect.top)*720/rect.height
    return [...(covered&&!mode.selectedIndex?[covered]:[]),...boxes,...(auto?[auto]:[])].find(([cx,cy,w,h])=>{
     const a=(x-cx)/80.8,b=(y-cy)/40.4
     return Math.abs(a+b)<w&&Math.abs(b-a)<h
    })
   }
   grid.onchange=paint
   function suggest(box){
    const existing=marks.find(m=>same(m.box,box))
    if(existing)return existing.name
    const matches=unique(related(box).map(base))
    if(matches.length!==1)return ''
    const options=levels(matches[0])
    // A matching glyph identifies a family, never the level of a second building.
    return options.length===1?resolveName(matches[0]):matches[0]
   }
   canvas.onmousemove=e=>{
    if(editing){hover=tileBox(cellAt(e));paint();return}
    hover=hit(e)
    if(hover&&mode.selectedIndex&&!manual&&!pending){
     name.value=suggest(hover)
     syncLevel()
    }
    paint()
   }
   canvas.onmouseleave=()=>{hover=null;paint()}
   canvas.onclick=e=>{
    if(editing)return toggleTile(e)
    const box=hit(e)
    if(!box)return say('未确认建筑图标或完整轮廓，请点选有框的地基。')
    if(!mode.selectedIndex)return primary(box)
    if(same(label,box))return say('此处已是搜索目标。')
    if(!manual)name.value=suggest(box)
    if(!name.value.trim()||(!manual&&production(name.value)&&base(name.value)===name.value)){
     pending=box
     choices()
     paint()
     return say('已选中金框，请点选建筑名或等级。自定义名称输入后按回车。')
    }
    assign(box)
   }
   function assign(box){
    const mark={name:clean(name.value),box}
    if(!mark.name)return
    const next=marks.slice(),i=next.findIndex(m=>same(m.box,box))
    if(i<0)next.push(mark)
    else next[i]={...next[i],...mark}
    save(label,next)
   }
   function primary(box){
    if(spring&&auto)box=auto
    if(box[0]<185||box[0]>958||box[1]<180||box[1]>540||Math.abs(box[0]-r.axis)>45)
     return say('此处偏离搜索目标，请切换为「其他建筑」后标注。')
    save(box,marks.filter(m=>!same(m.box,box)),tiles)
   }
   const special=find('[data-special]')
   if(covered){
    special.textContent='图标被遮挡。点击橙色虚线框确认搜索目标。运行时会重新检查地基边缘和可点击区域。'
    find('[data-confirm]').textContent='确认遮挡地基'
   }
   if(spring&&auto){
    special.innerHTML='<label>汤泉山庄只用于定位，实际点击池水。<select aria-label="入池点"><option>默认安全点</option><option>优先西侧安全点</option></select></label>　有遮挡时自动改用可用水面。'
    const select=special.querySelector('select')
    select.selectedIndex=Number(west)
    select.onchange=()=>{west=!!select.selectedIndex;primary(auto)}
    find('[data-confirm]').textContent='确认山庄和入池点'
   }
   find('[data-confirm]').disabled=!auto&&!covered
   find('[data-confirm]').onclick=()=>primary(covered||auto)
   async function save(box,next,selection=box?tiles:[],nextRole=active){
    if(busy||token!==serial)return
    if(!box&&!label&&!spring&&!r.reviewOnly){
     const candidates=next.filter(m=>m.name===targetName)
     if(candidates.length===1){
      const m=candidates[0], [x,y]=m.box
      if(x>=185&&x<=958&&y>=180&&y<=540&&(m.tiles?.length||Math.abs(x-r.axis)<=45)){
       box=m.box
       selection=m.tiles||[]
       next=next.filter(mark=>mark!==m)
       nextRole=-1
      }
     }
    }
    const index=rows.filter(visible).indexOf(r)
    busy=true
    body.inert=true
    say('正在保存…')
    try{
     const res=await request('foundation-label',{plot:r.id,version:r.version,box,marks:next,title:targetName,
      covered:!!covered&&same(covered,box),west,tiles:selection})
     if(res.promoted){
      box=res.promoted.box
      targetName=res.promoted.name
      selection=res.promoted.tiles||[]
      next=next.filter(m=>m.name!==targetName)
      nextRole=-1
     }
     tiles=selection
     active=nextRole
     if(spring&&!box){west=false;special.querySelector('select').selectedIndex=0}
     r.version=res.version
     r.missing=res.missing
     r.reason=res.reason??(box?'已标注':'未标注')
     r.title=box?targetName:null
     if(pending){manual=false;name.value=''}
     pending=null
     if(!box&&label)targetName=resolveName(expected)
     if(label!==box)setMode(!!box)
     label=box
     marks=r.marks=next
     choices()
     r.label=box?JSON.stringify(box):null
     hover=null
    }catch(err){say('保存未确认，请刷新核对。'+err.message);return}
    finally{busy=false;body.inert=false}
    if(!body.isConnected||token!==serial)return
    if(editing){
     draw(tileIndex,true)
     update()
     say(missing(r).length?'已自动保存，还需标注'+missing(r).join('、')+'。':'预计目标已全部标注，可继续选格或点击「完成选格」切换。')
     return
    }
    if(!visible(r)){
     say('#'+r.id+' 已自动保存 · 当前筛选剩余 '+rows.filter(visible).length+' 份')
     draw(index)
     return
    }
    draw()
    update()
    say(missing(r).length?'已自动保存，还需标注'+missing(r).join('、')+'。':'预计目标已全部标注，已自动保存。')
   }
   update()
  }catch(err){if(token===serial)detail.textContent=err.message}
 }
 async function load(){
  if(busy)return
  busy=true
  body.inert=true
  try{
   rows=(await request('foundation-list')).plots
   say('预计目标全部标完后自动归入已标注。香粉厂和印刷厂需要标注主厂和职工宿舍。')
  }catch(err){say(err.message);return}
  finally{busy=false;body.inert=false}
  const prev=rows.find(r=>r.id===selected?.id)
  selected=null
  if(prev&&visible(prev))open(prev)
  else draw()
 }
 search.oninput=filter.onchange=()=>draw()
 find('[data-refresh]').onclick=load
 await load()
}
