import json,io,os
from concurrent.futures import ThreadPoolExecutor
from PIL import Image,ImageDraw
import images
L=json.load(open('audit_list.json'))
def one(x):
    out=[]
    urls=[('feed',x['image'])]*bool(x['image'])
    if x['image'] and images.larger(x['image'])!=x['image']: urls.append(('big',images.larger(x['image'])))
    urls+= [('page',u) for u in dict.fromkeys(images.page_images(x['link']))][:1]
    if not urls: out.append((x,'none','',None,None))
    for k,u in urls:
        try:
            d=images.download(u); im=Image.open(io.BytesIO(d)); f=im.format; im=im.convert('RGB'); m=images.measure(im); m.update(kb=len(d)//1024,fmt=f); out.append((x,k,u,m,im))
        except Exception as e: out.append((x,k,u,{'err':f'{type(e).__name__} {str(e)[:60]}'},None))
    return out
rows=[r for o in ThreadPoolExecutor(8).map(one,L) for r in o]
os.makedirs('sheet',exist_ok=True)
json.dump([dict(n=i,src=x['source'],title=x['title'],kind=k,url=u,m=m) for i,(x,k,u,m,_) in enumerate(rows)],open('sheet/m.json','w'),ensure_ascii=False)
ims=[(i,r) for i,r in enumerate(rows) if r[4]]
for p in range(0,len(ims),16):
    S=Image.new('RGB',(1640,1320),'white'); d=ImageDraw.Draw(S)
    for q,(i,r) in enumerate(ims[p:p+16]):
        X,Y=(q%4)*410,(q//4)*330; im=r[4]; m=r[3]; s=min(400/im.width,290/im.height); im=im.resize((max(1,int(im.width*s)),max(1,int(im.height*s))),Image.BICUBIC); S.paste(im,(X,Y+28))
        d.text((X+2,Y),f"#{i} {r[1]} {m['w']}x{m['h']} {m['kb']}kb\nsh{m['sharp']:.1f} de{m['detail']:.2f} bl{m['block']:.2f} co{m['colors']:.0f}",fill='black')
    S.save(f'sheet/s{p//16:02}.jpg',quality=88)
for i,(x,k,u,m,_) in enumerate(rows):
    print('IMG',i,k,x['source'][:14],'|','-' if not m else m.get('err') or f"{m['w']}x{m['h']} {m['kb']}kb {m['fmt']} sh{m['sharp']:.1f} de{m['detail']:.2f} bl{m['block']:.2f} co{m['colors']:.0f}",'|',x['title'][:38],'|',u[:110])
