import json,requests
from concurrent.futures import ThreadPoolExecutor
import images
L=json.load(open('audit_list.json'))
def f(x):
    try: b,n,r=images.choose(x); return ('OK' if b else 'NO',n,r,len(b or b'')//1024)
    except Exception as e: return ('CRASH','',repr(e),0)
for x,r in zip(L,ThreadPoolExecutor(8).map(f,L)): print('RES',*r,'|',x['source'],'|',x['title'][:50],'|',(x['image'] or '-')[:60])
for u in ['https://tass.ru/obschestvo/28441171']:
    r=requests.get(u,timeout=15,headers=images.UA); print('TASS',r.status_code,len(r.text),'og:image' in r.text,r.text[:300].replace(chr(10),' '))
