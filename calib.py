import json,llm
P=json.load(open('state.json'))['published'][-60:];Q=json.load(open('queue.json'))
for name,L in(('PUB',P),('Q',Q)):
    for s in range(0,len(L),40):
        b=L[s:s+40]; m=llm.read_mood(b) or {}
        for n,i in enumerate(b): print('MOOD',name,m.get(n,('?','','')),'|',(i.get('title_ru') or i['title'])[:85])
