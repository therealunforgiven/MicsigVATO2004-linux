import sys,zipfile,re,numpy as np
for path in sys.argv[1:]:
    try: z=zipfile.ZipFile(path)
    except Exception as e: print(path,'cannot open',e); continue
    meta=z.read('metadata').decode(); print('==',path); print(meta.strip())
    m=re.search(r'samplerate=([\d.]+)\s*(\w*)',meta); rate=float(m.group(1))*{'MHz':1e6,'kHz':1e3,'GHz':1e9}.get(m.group(2),1)
    names=[n for n in z.namelist() if n.startswith('analog-1-1-')]
    names.sort(key=lambda s:int(s.split('-')[-1]))
    v=np.concatenate([np.frombuffer(z.read(n),'<f4') for n in names]) if names else np.array([])
    if not len(v): print('no CH1 analog data; members',z.namelist()[:10]); continue
    k=np.convolve(v,np.ones(51)/51,'valid')
    lo,hi=np.percentile(k,[10,90]); d=[]
    for i in range(0,len(k),100000):
        s=k[i:i+100000]>(lo+hi)/2; e=np.flatnonzero(s[1:]&~s[:-1]); d+=list(np.diff(e))
    d=np.array(d); d=d[d>rate/20000]
    print('CH1 samples %d rate %.0f  low %.3f V high %.3f V  Vpp %.3f V'%(len(v),rate,lo,hi,hi-lo),
          ' freq %.1f Hz'%(rate/np.median(d)) if len(d) else ' freq n/a')
