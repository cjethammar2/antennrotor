import sys,time,json,threading,os,pty,tty,urllib.request,urllib.error
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1])); import rotor as R
from http.server import ThreadingHTTPServer
assert R.packet(R.SET,123).hex(' ')=='57 34 38 33 30 00 00 00 00 00 00 2f 20'
assert R.packet(R.STATUS).hex(' ')=='57 00 00 00 00 00 00 00 00 00 00 1f 20'
assert R.parse(bytes.fromhex('5703070220'))==12
for bad in (b'',b'W\x03\x07\x02',b'X\x03\x07\x02 ',b'W\x30\x37\x32 '):
    try: R.parse(bad); assert 0
    except R.RotorError: pass
# riktig pyserial mot en pseudoterminal som beter sig som styrlådan
class Box:
    def __init__(s,**k):
        s.m,sl=pty.openpty(); tty.setraw(s.m); tty.setraw(sl); s.name=os.ttyname(sl); s.sim=R.Simulator(**k); s.dead=False; s.log=[]
        threading.Thread(target=s.run,daemon=True).start()
    def run(s):
        b=b''
        while 1:
            b+=os.read(s.m,64)
            while len(b)>=13:
                p,b=b[:13],b[13:]; s.log.append((time.monotonic(),p[11]))
                if s.dead: continue
                s.sim.write(p); o=s.sim.read(5)
                if o: time.sleep(.15); os.write(s.m,o)
def web(rot):
    srv=ThreadingHTTPServer(('127.0.0.1',0),R.make_handler(rot,{'lokator':'JO67'})); threading.Thread(target=srv.serve_forever,daemon=True).start()
    return f'http://127.0.0.1:{srv.server_port}'
def call(u,p,b=None,h={'X-Rotor':'1'}):
    r=urllib.request.Request(u+p,data=None if b is None else (b if isinstance(b,bytes) else json.dumps(b).encode()),headers=h if b is not None else {})
    try:
        with urllib.request.urlopen(r) as x: return x.status,json.loads(x.read())
    except urllib.error.HTTPError as e: return e.code,json.loads(e.read())
box=Box(); rot=R.Rotor(lambda:R.open_serial(box.name,1200)); rot.start(); u=web(rot); time.sleep(2)
s=call(u,'/api/status')[1]; assert s['ansluten'] and s['riktning']==186,s
for b in ({'riktning':361},{'riktning':-1},{'riktning':'90'},{'riktning':True},{},[1],{'riktning':float('nan')}): assert call(u,'/api/vrid',b)[0]==400,b
assert call(u,'/api/vrid',b'skrap')[0]==400
assert call(u,'/api/vrid',{'riktning':90},{})[0]==403
assert box.sim.goal==186
assert call(u,'/api/vrid',{'riktning':200})[0]==200; time.sleep(1.8); s=call(u,'/api/status')[1]; assert s['ror_sig'] and s['mal']==200,s
time.sleep(4); s=call(u,'/api/status')[1]; assert s['riktning']==200 and s['mal'] is None and not s['ror_sig'],s
call(u,'/api/vrid',{'riktning':20}); time.sleep(3); t=time.monotonic(); c,s=call(u,'/api/stopp',{}); dt=time.monotonic()-t; assert c==200
a=box.sim.pos; time.sleep(2); assert abs(box.sim.pos-a)<.1 and a>150; print('stopp svarade på %.2f s'%dt)
# tappad kontakt och återhämtning, stopp under avbrott får inte glömmas
call(u,'/api/vrid',{'riktning':20}); time.sleep(1.5); box.dead=True; time.sleep(6); s=call(u,'/api/status')[1]; assert not s['ansluten'],s
assert call(u,'/api/vrid',{'riktning':20})[0]==503
c,s=call(u,'/api/stopp',{}); assert c==503; print('avbrott:',s)
n=len(box.log); time.sleep(2); print('försök per sekund under avbrott',(len(box.log)-n)/2)
box.dead=False; time.sleep(4); s=call(u,'/api/status')[1]; assert s['ansluten'] and any(k==R.STOP for _,k in box.log[n:]) and box.sim.goal==box.sim.pos,s
# överlapp och fel läge på lådan
b2=Box(position=-20.,auto=False); r2=R.Rotor(lambda:R.open_serial(b2.name,1200)); r2.start(); u2=web(r2); time.sleep(2)
s=call(u2,'/api/status')[1]; assert s['riktning']==340 and s['overlapp'],s
call(u2,'/api/vrid',{'riktning':90}); time.sleep(10.5); assert call(u2,'/api/status')[1]['fast']
r3=R.Rotor(lambda:R.open_serial('/dev/finnsinte',1200)); r3.start(); time.sleep(.5); print(r3.status()['fel'])
print('ALLA OK')
