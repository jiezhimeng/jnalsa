// Authenticated manifest selects each record. Never restore settings or credentials.
const localRecords=new Map(), inventory={bag:{}}
let database
function openSnapshots(){
 return new Promise(resolve=>{
  const timer=setTimeout(resolve,1500)
  const request=indexedDB.open('jn-inventory-v1',1)
  request.onupgradeneeded=()=>request.result.createObjectStore('profiles')
  request.onsuccess=()=>{
   database=request.result
   database.onversionchange=()=>database.close()
   const read=database.transaction('profiles').objectStore('profiles').get(profileKey)
   read.onsuccess=()=>{clearTimeout(timer);resolve(read.result)}
   read.onerror=()=>resolve()
  }
  request.onerror=request.onblocked=()=>resolve()
 })
}
async function restoreSections(valid,pieces){
 if(!window.isSecureContext||!crypto.subtle)return
 try{
  const records=await openSnapshots()
  if(!records)return
  await Promise.all(Object.entries(sectionKeys).map(async([name,key])=>{
   const text=records[name]
   if(typeof text==='string'&&await valid(key,text))pieces.set(key,text)
  }))
 }catch{/* IndexedDB unavailable: fetch from the authenticated session. */}
}
function mergeSections(entries,removed=[]){
 const patch={}
 for(const name of removed){
  localRecords.delete(name)
  if(name.startsWith('bag:')){delete inventory.bag[name.slice(4)];patch.bag=inventory.bag}
  else{delete inventory[name];patch[name]={}}
 }
 for(const [name,[,text]] of Object.entries(entries)){
  const value=JSON.parse(text)
  if(name.startsWith('bag:')){
   inventory.bag[name.slice(4)]=value
   patch.bag=inventory.bag
  }else inventory[name]=patch[name]=value
  // Unmatched recognition crops remain in memory for the current session only.
  if(text.includes('"card":'))localRecords.delete(name)
  else localRecords.set(name,text)
 }
 try{
  database?.transaction('profiles','readwrite').objectStore('profiles')
   .put(Object.fromEntries(localRecords),profileKey)
 }catch{/* Quota and privacy restrictions must not block rendering. */}
 return patch
}
function liveDocument(pieces){
 mergeSections(Object.fromEntries(Object.entries(sectionKeys).map(([name,key])=>[name,[key,pieces.get(key)]])))
 try{
  const key='jn-resume-'+profileKey
  initial.resumePage=Number(sessionStorage.getItem(key))
  sessionStorage.removeItem(key)
 }catch{}
 const json=JSON.stringify({...initial,...inventory}).replaceAll('<','\\u003c')
 return '<script>const liveSession=true;const snapshot='+json+';</script>'
}
