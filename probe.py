import requests,json,feedparser,datetime
H={"User-Agent":"goodnews-bot/1.0 (+https://github.com/ckmrvs/goodnews)"}
try:
    r=requests.get("https://www.nasa.gov/feeds/iotd-feed/",headers=H,timeout=20); f=feedparser.parse(r.content)
    print("PR NASA",r.status_code,len(f.entries))
    for e in f.entries[:5]: print("PR",e.get("published"),"|",e.title,"|",e.link,"|",[x.get("href") for x in e.get("enclosures",[])],"|",e.get("summary","")[:200])
except Exception as e: print("PR NASA",repr(e))
A="https://commons.wikimedia.org/w/api.php"
for k in range(5):
    d=(datetime.date.today()-datetime.timedelta(days=k)).isoformat()
    try:
        r=requests.get(A,headers=H,timeout=20,params=dict(action="query",format="json",generator="images",titles=f"Template:Potd/{d}",prop="imageinfo",iiprop="url|size|mime|extmetadata",iiurlwidth=1600)); j=r.json()
        for p in j.get("query",{}).get("pages",{}).values():
            i=p["imageinfo"][0];m=i["extmetadata"]; print("PR",d,r.status_code,p["title"],i["mime"],i["width"],i["height"],i.get("thumburl"),"|",{x:m.get(x,{}).get("value","")[:200] for x in("Artist","LicenseShortName","ImageDescription","AttributionRequired")})
        if "query" not in j: print("PR",d,r.status_code,str(j)[:300])
    except Exception as e: print("PR",d,repr(e),r.status_code,r.text[:200])
