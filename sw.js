// Ưu tiên mạng (luôn lấy bản tin mới), mất mạng thì dùng bản đã lưu
const C='btc-v1',F=['./','index.html','data.json','manifest.json','icon-192.png','icon-512.png','apple-touch-icon.png'];
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(F)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{if(e.request.method!=='GET')return;
 const u=new URL(e.request.url),key=u.origin===location.origin?u.pathname:e.request;
 e.respondWith(fetch(e.request).then(n=>{if(n.ok&&(u.origin===location.origin||u.host.endsWith('gstatic.com')||u.host.endsWith('googleapis.com'))){const cp=n.clone();caches.open(C).then(c=>c.put(key,cp))}return n})
  .catch(()=>caches.match(key).then(r=>r||caches.match('index.html'))))});
