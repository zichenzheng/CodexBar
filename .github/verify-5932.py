import json, os, subprocess, sys, sqlite3, tempfile, time, datetime, shutil, hashlib
from pathlib import Path
old,new,prerelease,premirrors,priorpricing = map(lambda p: Path(p).resolve(), sys.argv[1:])
today=datetime.datetime.now().astimezone().date()
day2=today-datetime.timedelta(days=3)
def ts(n,d=today):return f'{d}T00:00:{n:02d}Z'
def meta(id,at,parent=None,d=today):
    m={'id':id,'timestamp':ts(at,d)}
    if parent: m['forked_from_id']=parent
    return dict(type='session_meta',timestamp=m['timestamp'],payload=m)
def token(n,at,d=today):
    t=dict(input_tokens=n,cached_input_tokens=0,output_tokens=0)
    return dict(type='event_msg',timestamp=ts(at,d),payload=dict(type='token_count', info=dict(model='gpt-5.4',total_token_usage=t)))
def put(p,*rows):
    p.parent.mkdir(exist_ok=True,parents=True)
    with p.open('a') as f:
        for row in rows: print(json.dumps(row,separators=(',',':')),file=f)
def files(home):return home/'.codex'/'sessions'/today.strftime('%Y/%m/%d')
def order(paths):
    for i,p in enumerate(paths):
        when=time.time()-10-i
        os.utime(p,(when,when))
def run(home,bin,label,narrow=False,refresh=False):
    (home/'tmp').mkdir(exist_ok=True,parents=True)
    env=dict(HOME=str(home),CFFIXED_USER_HOME=str(home),TMPDIR=str(home/'tmp')+'/',CODEX_HOME=str(home/'.codex'),CODEXBAR_DISABLE_KEYCHAIN_ACCESS='1',CODEXBAR_SUPPRESS_TEST_KEYCHAIN_ACCESS='1',TZ='UTC',PATH='/usr/bin:/bin:/usr/sbin:/sbin',LANG='en_US.UTF-8')
    args=['/usr/bin/sandbox-exec','-p','(version 1)(allow default)(deny network-outbound)(deny network-inbound)',str(bin),'cost','--provider','codex','--provider-native-only','--format','json']
    args+=['--days','1'] if narrow else ['--period','all']
    if refresh: args+=['--refresh']
    r=subprocess.run(args,cwd=home,env=env,text=True,capture_output=True,timeout=240)
    if r.returncode:
        print('CLI failed',label,r.returncode,r.stderr[-450:].replace(str(home),'<HOME>'));sys.exit(1)
    data=json.loads(r.stdout)[0]
    paths=list((home/'Library').glob('**/cost-usage.sqlite'))
    assert len(paths)==1, ('isolated store count',len(paths))
    db=sqlite3.connect(paths[0].as_uri()+'?mode=ro',uri=True)
    assert db.execute('pragma quick_check').fetchone()[0]=='ok'
    h=db.execute("select value from meta where key='parser_hash'").fetchone()[0]
    flags=[json.loads(t[0]).get('catchUpPending') for t in db.execute('select payload from scan_metadata')]
    total=db.execute('select sum(input_tokens+output_tokens),sum(request_count),sum(standard_input_tokens) from day_aggregates').fetchone()
    offsets={k:[n,size,done] for k,n,size,done in db.execute('select session_id,parsed_bytes,size,scan_complete from files order by session_id')}
    ledger={}
    byFile={}
    for id,path,blob in db.execute('select f.session_id,f.path,u.payload from files f join usage_rows u on f.id=u.file_id order by f.session_id,f.id,u.row_index'):
        digest=hashlib.sha256(blob).hexdigest()
        ledger.setdefault(id,[]).append(digest)
        byFile.setdefault(Path(path).name,[]).append(digest)
    if label=='two copies':print('rows per input file', {k:len(x) for k,x in byFile.items()})
    pricing={id:[model,amount,requests,standard,priority,nanos] for id,model,amount,requests,standard,priority,nanos in db.execute('select f.session_id,a.model,sum(a.input_tokens),sum(a.request_count),sum(a.standard_input_tokens),sum(a.priority_input_tokens),sum(a.authoritative_cost_nanos) from file_day_aggregates a join files f on f.id=a.file_id group by f.session_id,a.model order by f.session_id')}
    print('pricing',label,json.dumps(pricing),flush=True)
    db.close()
    print(json.dumps(dict(passName=label,parser=h,today=data.get('sessionTokens'),USD=data.get('sessionCostUSD'),ledger=total,offsets=offsets,rows={k:len(v) for k,v in ledger.items()},pending=flags,check='ok')),flush=True)
    return data.get('sessionTokens'),data.get('sessionCostUSD'),offsets,ledger,total,flags,h,pricing,byFile
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp).resolve()
    a,b,c=(files(root/'nested')/(n+'.jsonl') for n in ['parent','child','grandchild'])
    put(a,meta('parent',0),token(100,1))
    put(b,meta('child',1,'parent'),*(token(i*10+100,i+3) for i in range(1,17)))
    put(c,meta('grandchild',20,'child'),token(280,21))
    with c.open('ab') as f:
        pad=b'{"type":"padding","text":"'+b'x'*65500+b'"}\n'
        for _ in range(4130):f.write(pad)
    # Only the second request is Priority. It comes after the normal slice boundary.
    def traceSeed(folder):
        log=folder/'.codex'/'logs_2.sqlite'
        with sqlite3.connect(log) as trace:
            trace.execute('create table logs (id integer primary key autoincrement, ts integer not null, feedback_log_body text)')
            trace.execute('create index idx_logs_ts on logs(ts desc,id desc)')
            trace.execute('insert into logs(ts,feedback_log_body) values(?,?)',(int(time.time())-1,'thread_id=price turn.id=paid websocket request: {"type":"response.create","model":"gpt-5.4","service_tier":"priority"}'))
        trace.close()
        return log
    def priceRow(turn,at,n):
        return [dict(type='turn_context',timestamp=ts(at),payload=dict(model='gpt-5.4',turn_id=turn)),
                dict(type='event_msg',timestamp=ts(at),payload=dict(type='task_started',turn_id=turn)),
                dict(type='event_msg',timestamp=ts(at+1),payload=dict(type='token_count',turn_id=turn,info=dict(model='gpt-5.4',last_token_usage=dict(input_tokens=n,cached_input_tokens=0,output_tokens=0))))]
    def readSaved(home):
        db=sqlite3.connect(next((home/'Library').glob('**/cost-usage.sqlite')).as_uri()+'?mode=ro',uri=True)
        state=db.execute("select parsed_bytes,size,anchor_indexed_bytes,scan_complete from files where session_id='price'").fetchone()
        evidence=[json.loads(t[0]) for t in db.execute("select payload from buffered_lines where kind='pricingEvidence'")]
        db.close()
        print('saved price',home.name,'offset/size/anchor/complete',state, 'pending',json.dumps(evidence))
        return state,evidence
    def identify(file):
        s=file.stat()
        h=hashlib.sha256()
        with file.open('rb') as f:
            for block in iter(lambda:f.read(1024*1024), b''):h.update(block)
        return (s.st_dev,s.st_ino,s.st_size,h.hexdigest()),s.st_mtime_ns
    runs=[('prior pricing',priorpricing),('current pricing',new)]
    prices={}
    for label,binary in runs:
        home=root/label
        sourcePath=files(home)/'price.jsonl'
        put(sourcePath,meta('price',0),*priceRow('base',1,1000))
        with sourcePath.open('ab') as f:
            for _ in range(4130):f.write(pad)
        put(sourcePath,*priceRow('paid',3,100000))
        order([sourcePath])
        log=traceSeed(home)
        original=run(home,old,label+' v0.88.3 seed',narrow=True,refresh=True)
        assert original[7]['price'][1:5]==[101000,2,1000,100000] and abs(original[1]-0.5025)<1e-9
        with sqlite3.connect(log) as trace:
            trace.execute('delete from logs')
            trace.execute('insert into logs(ts,feedback_log_body) values(?,?)',(int(time.time()),'unrelated diagnostic'))
        trace.close()
        prices[label]=dict(original=original,path=sourcePath)
    for changed in (False, True):
        label='bare rewrite' if changed else 'bare touch'
        home=root/label
        barePath=files(home)/'price.jsonl'
        put(barePath,meta('price',0),*priceRow('paid',1,100000)[:2],dict(timestamp=ts(2)[:-1]+'.123456Z',usage=dict(prompt_tokens=100000,completion_tokens=0)))
        order([barePath])
        log=traceSeed(home)
        seedBare=run(home,old,label+' v0.88.3 seed',narrow=True,refresh=True)
        assert seedBare[7]['price'][1:5]==[100000,1,0,100000] and abs(seedBare[1]-0.5)<1e-9
        with sqlite3.connect(log) as trace:
            trace.execute('delete from logs')
            trace.execute('insert into logs(ts,feedback_log_body) values(?,?)',(int(time.time()),'unrelated diagnostic'))
        trace.close()
        beforeBare,stampBare=identify(barePath)
        if changed:
            barePath.write_bytes(barePath.read_bytes().replace(b'.123456Z',b'.123457Z'))
        os.utime(barePath,None)
        afterBare,stampNow=identify(barePath)
        assert beforeBare[:3]==afterBare[:3] and (beforeBare!=afterBare)==changed and stampBare//1_000_000!=stampNow//1_000_000
    bigHome=root/'wide bare'
    bigFile=files(bigHome)/'price.jsonl'
    put(bigFile,meta('price',0),*priceRow('paid',1,100000)[:2],dict(timestamp=ts(2)[:-1]+'.123456Z',usage=dict(prompt_tokens=100000,completion_tokens=0)))
    with bigFile.open('ab') as f:f.write(pad*3)
    order([bigFile])
    savedBig=identify(bigFile)
    bigLog=traceSeed(bigHome)
    def verifyBig(exe,label,seed=False):
        big=run(bigHome,exe,label,narrow=seed,refresh=seed)
        assert identify(bigFile)==savedBig
        with sqlite3.connect(next((bigHome/'Library').glob('**/cost-usage.sqlite')).as_uri()+'?mode=ro',uri=True) as db:
            offset,size,start,anchor,done=db.execute("select parsed_bytes,size,anchor_window_start,anchor_indexed_bytes,scan_complete from files where session_id='price'").fetchone()
            raw=db.execute('select payload from usage_rows').fetchone()[0]
            mode=('priority' if raw.endswith(b'\x10priority') else 'unknown') if raw[:1]==b'\x01' else json.loads(raw).get('pricingMode')
        db.close()
        print('Verified stable rollout, size, anchor start, saved tier',size,start,mode,flush=True)
        assert mode=='priority' and start>0 and offset==anchor==size==bigFile.stat().st_size and done
        assert big[7]['price'][1:5]==[100000,1,0,100000] and abs(big[1]-0.5)<1e-9
    verifyBig(old,'wide bare v0.88.3 seed',True)
    with sqlite3.connect(bigLog) as trace:
        trace.execute('delete from logs')
        trace.execute('insert into logs(ts,feedback_log_body) values(?,?)',(int(time.time()),'unrelated diagnostic'))
    trace.close()
    growing=root/'rewrite growing'
    pg,cg=(files(growing)/n for n in ('parent.jsonl','child.jsonl'))
    put(pg,meta('parent',0),token(100,1))
    put(cg,meta('child',1,'parent'),token(130,4))
    with cg.open('ab') as f:f.write(pad*3)
    order([pg,cg])
    rewriteSeed=run(growing,new,'completed fork before correction',refresh=True)
    assert rewriteSeed[0]==130 and rewriteSeed[7]['child'][1:3]==[30,1]
    kept=cg.read_bytes()
    beforeId=identify(cg)[0][:2]
    index=kept.index(b'"input_tokens":130')+len(b'"input_tokens":')
    with cg.open('r+b') as f:
        f.seek(index)
        f.write(b'120')
    put(cg,priceRow('more',4,30)[2])
    assert identify(cg)[0][:2]==beforeId and cg.read_bytes()[:len(kept)][-65536:]==kept[-65536:] and cg.stat().st_size>len(kept)
    shutil.copytree(growing/'.codex'/'sessions',root/'edited fresh'/'.codex'/'sessions')
    freshEdited=run(root/'edited fresh',new,'edited fork fresh',refresh=True)
    assert freshEdited[0]==150 and freshEdited[7]['child'][1:3]==[50,2]
    put(c,token(300,22))
    order([a,b,c])
    shutil.copytree(root/'nested'/'.codex'/'sessions',root/'steady'/'.codex'/'sessions')
    aa,bb,cc=(files(root/'steady')/p.name for p in (a,b,c))
    anchor=bb.stat().st_mtime_ns
    shutil.copytree(root/'nested'/'.codex'/'sessions',root/'pre'/'.codex'/'sessions')
    pa,pb,pc=(files(root/'pre')/p.name for p in (a,b,c))
    preseed=run(root/'pre',old,'adoption control v0.88.3',refresh=True)
    source,owner,copy=(files(root/'recover')/(n+'.jsonl') for n in ('source','owner','copy'))
    put(source,meta('source',0,d=day2),token(100,1,day2))
    outside=[token(100+i*10,3+i,day2) for i in range(1,11)]
    current=[token(100+i*10,3+i) for i in range(11,17)]
    fm=meta('fork',2,'source',day2)
    put(owner,fm,*outside,*current)
    order([source,owner])
    run(root/'recover',new,'former owner and parent',refresh=True)
    put(copy,fm,outside[0])
    with copy.open('ab') as f:
        for _ in range(4130):f.write(pad)
    put(copy,*outside[1:],*current,token(270,42))
    order([source,owner,copy])
    recseed=run(root/'recover',new,'overlap and unique tail',refresh=True)
    x,y,z=(files(root/'switch')/(n+'.jsonl') for n in ('parent','owner','copy'))
    put(x,meta('parent',0),token(100,1))
    put(y,meta('child',1,'parent'),*(token(i*10+100,i+3) for i in range(1,17)))
    order([x,y])
    run(root/'switch',new,'shared owner',refresh=True)
    shutil.copyfile(y,z)
    put(z,token(270,41,day2));order([x,y,z])
    switch0=run(root/'switch',new,'two copies',refresh=True)
    former=files(root/'history')/'former.jsonl'
    put(former,meta('former',0,d=day2),*(token(10*i,i+2,day2) for i in range(1,17)))
    put(former.parent/'base.jsonl',meta('base',0),token(100,1))
    history=run(root/'history',old,'history v0.88.3',refresh=True)
    def amount(i,c=0,o=0,r=0):
        return dict(input_tokens=i,cached_input_tokens=c,output_tokens=o,reasoning_output_tokens=r)
    def record(id,t,u,total):
        return dict(type='token_usage_record',timestamp=t,payload=dict(thread_id='child',session_id='child',turn_id='turn',response_id=id,usage=u,thread_token_usage=total,turn_token_usage=total))
    when=str(day2)+'T23:59:00Z'
    after=str(day2+datetime.timedelta(days=1))+'T00:01:00Z'
    forkHead=[meta('child',2,'parent',day2),dict(type='turn_context',timestamp=when,payload=dict(turn_id='turn', model='gpt-5.4'))]
    u=amount(100,20,10,4)
    cnt=amount(200,20,10,4)
    legacy=dict(type='event_msg',timestamp=after,payload=dict(type='token_count',turn_id='turn',info=dict(last_token_usage=u,total_token_usage=cnt)))
    cases=[('previous',premirrors),('reviewed',new),('upgraded',premirrors),('distinct',premirrors),('micro',premirrors),('mixed',premirrors),('precise',new)]
    initial,detached,restored,afterReopen={},{},{},{}
    for label,exe in cases:
        home=root/label
        p,q=(files(home)/n for n in ('parent.jsonl','fork.jsonl'))
        put(p,meta('parent',0,d=day2),token(100,1,day2))
        stamp=when.replace('00Z','00.123456Z') if label in ('micro','mixed','precise') else when
        extra=[record('kept',str(day2+datetime.timedelta(days=1))+'T00:01:05.123Z',amount(7),amount(207,20,10,4))] if label=='mixed' else []
        put(q,*forkHead,record('owned',stamp,u,cnt),legacy,*extra,record('recent',ts(5),amount(10),amount(217 if extra else 210,20,10,4)))
        order([p,q])
        initial[label]=run(home,exe,label+' typed and legacy',refresh=True)
    seed=run(root/'nested',old,'three sessions v0.88.3',refresh=True)
    seed2=run(root/'steady',old,'fixed middle v0.88.3',refresh=True)
    assert seed2[0]==seed[0] and seed2[2]==seed[2]
    assert seed[6]=='51b6e86bcd8ce341' and history[6]==seed[6]
    assert len(history[3]['former'])==16 and seed[0]==300
    adopted=run(root/'nested',new,'new parser before next refresh')
    assert adopted[2]==seed[2] and adopted[4]==seed[4] and adopted[6]!=seed[6]
    time.sleep(62)
    for label,binary in runs:
        home=root/label
        path=prices[label]['path']
        os.utime(path,None)
        bounded=run(home,old,label+' v0.88.3 interrupted')
        st,ev=readSaved(home)
        assert bounded[6]=='51b6e86bcd8ce341' and 0<st[0]==st[2]<st[1] and not st[3]
        assert len(ev)==1 and len(ev[0])==1
        key,value=next(iter(ev[0].items()))
        assert 'paid' in key and not key.startswith('replay:') and value.get('pricingMode')=='priority'
        before,stamp0=identify(path)
        os.utime(path,ns=(path.stat().st_atime_ns,stamp0+3_000_000_000))
        after,stamp1=identify(path)
        assert before==after and stamp0//1_000_000!=stamp1//1_000_000
        print('verified touch only',label,'file identity and content identical',before==after,'mtime change ns',stamp1-stamp0)
        prices[label].update(identity=after,mtime=stamp1)
    owner.unlink()
    for label,exe in cases:
        home=root/label
        path=files(home)/'fork.jsonl'
        newFile=path.with_suffix('.new')
        put(newFile,meta('replacement',0),token(100,1))
        newFile.replace(path)
        detached[label]=run(home,exe,label+' detached',narrow=True)
        priority=dict(type='event_msg',timestamp=when,payload=dict(type='thread_settings_applied',thread_settings=dict(service_tier='priority')))
        if label in ('micro','mixed'):
            upgraded=run(home,new,label+' before return')
            assert upgraded[4][:2]==((207,3) if label=='mixed' else (200,2))
            assert upgraded[3].get('child',[])==initial[label][3]['child'][1:-1]
            assert upgraded[6]!=detached[label][6]=='ac8a06d1c4d3e611'
        if label in ('upgraded','distinct'):
            adoptedDetached=run(home,new,label+' before return')
            assert adoptedDetached[4][:2]==(310,3)
            assert adoptedDetached[3]['child']==initial[label][3]['child'][:1]
            assert adoptedDetached[6]!=detached[label][6]=='ac8a06d1c4d3e611'
        if label=='distinct':
            different=json.loads(json.dumps(legacy))
            different['payload']['info']['total_token_usage']=amount(300,40,20,8)
            put(files(home)/'returned.jsonl',meta('child',2,d=day2),priority,forkHead[1],different)
        else:
            put(files(home)/'returned.jsonl',forkHead[0],priority,forkHead[1],legacy)
    zz=z.with_suffix('.new')
    put(zz,meta('standalone',0),token(390,5));zz.replace(z)
    y.unlink()
    switched=run(root/'switch',new,'narrow reassignment',narrow=True)
    swopen=run(root/'switch',new,'reassignment reopen')
    nxt=former.with_suffix('.new')
    put(nxt,meta('replacement',0),token(390,1))
    nxt.replace(former)
    hist1=run(root/'history',new,'replacement today',narrow=True)
    hist2=run(root/'history',new,'replacement reopen',narrow=True)
    hist3=run(root/'history',new,'replacement wide')
    snapshots=[]
    for phase,n,leaf in [(1,120,303),(2,140,306),(3,170,310)]:
        if phase>1:time.sleep(62)
        if phase in (2,3):
            for label,exe in cases:
                target,step=(restored,' returned legacy') if phase==2 else (afterReopen,' legacy reopen')
                target[label]=run(root/label,exe if label=='previous' else new,label+step)
        if phase in (2,3):
            for label,binary in runs:
                home=root/label
                tag=' resume' if phase==2 else ' reopen'
                assert identify(prices[label]['path'])==(prices[label]['identity'],prices[label]['mtime'])
                resultPrice=run(home,binary,label+tag)
                st,ev=readSaved(home)
                assert st[0]==st[1]==st[2] and st[3] and not ev
                assert resultPrice[0]==101000 and resultPrice[4][:2]==(101000,2)
                if binary==new:
                    assert resultPrice[7]['price']==prices[label]['original'][7]['price']
                    assert abs(resultPrice[1]-0.5025)<1e-9
                else:
                    assert resultPrice[7]['price'][1:5]==[101000,2,101000,0]
                    assert abs(resultPrice[1]-0.2525)<1e-9
            verifyBig(new,'wide bare upgrade' if phase==2 else 'wide bare reopen')
            edited=run(growing,new,'edited fork wider' if phase==2 else 'edited fork reopen')
            assert edited[0]==150 and edited[7]==freshEdited[7] and edited[4]==freshEdited[4]
            for changed in (False, True):
                label='bare rewrite' if changed else 'bare touch'
                valueBare=run(root/label,new,label+(' upgrade' if phase==2 else ' reopen'))
                assert valueBare[7]['price'][1:5]==([100000,1,100000,0] if changed else [100000,1,0,100000])
                assert abs(valueBare[1]-(0.25 if changed else 0.5))<1e-9
        put(a,token(n,30+phase));put(c,token(leaf,23+phase));order([c,b,a])
        result=run(root/'nested',new,'touched middle '+str(phase))
        put(aa,token(n,30+phase));put(cc,token(leaf,23+phase))
        stamp=anchor-(5-phase)*1_000_000_000
        os.utime(aa,ns=(stamp,stamp))
        assert aa.stat().st_mtime_ns < bb.stat().st_mtime_ns == anchor < cc.stat().st_mtime_ns
        fixed=run(root/'steady',new,'fixed middle '+str(phase))
        put(pa,token(n,30+phase));put(pc,token(leaf,23+phase));order([pc,pb,pa])
        bad=run(root/'pre',prerelease,'prerelease '+str(phase))
        recovered=run(root/'recover',new,'one day survivor '+str(phase),narrow=True)
        snapshots.append((result,fixed,n+leaf-100))
    touched_reopen=run(root/'nested',new,'touched immediate reopen')
    time.sleep(62)
    readopt=run(root/'pre',new,'unchanged log upgrade')
    wide=run(root/'recover',new,'survivor wide reopen')
    same=run(root/'nested',new,'bounded reopen')
    fixed2=run(root/'steady',new,'fixed middle reopen')
    shutil.copytree(root/'nested'/'.codex'/'sessions',root/'cold'/'.codex'/'sessions')
    order([files(root/'cold')/p.name for p in [a,b,c]])
    cold=run(root/'cold',new,'separate empty store',refresh=True)
    if readopt[0]!=380 or any(readopt[5]):
        time.sleep(62)
        readopt=run(root/'pre',new,'unchanged log upgrade settled')
    for h in [hist1,hist2,hist3]:
        print('retained rows byte-identical',h[3].get('former')==history[3].get('former'),'replacement rows',len(h[3].get('replacement',[])))
    for touched,unchanged,total in snapshots:
        for s in (touched,unchanged):
            assert s[0]<=total and s[4][0]<=total
            assert s[2]['grandchild'][0]>=268435456
            if not any(s[5]): assert s[0]==s[4][0]==total
    def settled(s):
        return s[0]==380 and s[4][0]==380 and not any(s[5]) and s[2]==cold[2] and s[4]==cold[4] and s[7]==cold[7] and abs(cold[1]-s[1])<1e-12
    for step in range(1,4):
        if settled(same) and settled(fixed2) and settled(readopt):break
        time.sleep(62)
        if not settled(same):same=run(root/'nested',new,'settle touched '+str(step))
        if not settled(fixed2):fixed2=run(root/'steady',new,'settle fixed '+str(step))
        if not settled(readopt):readopt=run(root/'pre',new,'settle adoption '+str(step))
    assert all(settled(s) for s in (same,cold,fixed2,readopt))
    for label in ('nested','steady'):
        assert settled(run(root/label,new,label+' final reopen'))
    assert all(h[7]['former']==history[7]['former'] and h[7]['replacement'][1:3]==[390,1] for h in (hist1,hist2,hist3))
    assert all(h[0]==490 and h[3]['former']==history[3]['former'] and len(h[3]['replacement'])==1 and h[4][0]==650 for h in (hist1,hist2,hist3))
    assert bad[6]=='1230869f8de4673d' and bad[4][0]==330
    assert readopt[0]==380 and readopt[4]==cold[4] and readopt[7]==cold[7] and not any(readopt[5])
    assert recseed[4][0]==270 and recovered[4][0]==wide[4][0]==270 and recovered[0]==wide[0]==70
    assert len(wide[3]['fork'])==17 and not any(wide[5])
    assert switch0[4][0]==270 and switch0[0]==260
    for sw in (switched,swopen):
        assert sw[0]==490 and sw[4][0:2]==(500,3)
        print('unique prior-day copy payload identical',sw[3]['child']==switch0[8]['copy.jsonl'])
        assert len(switch0[8]['copy.jsonl'])==1 and len(switch0[8]['owner.jsonl'])==16
        assert sw[3]['child']==switch0[8]['copy.jsonl']
        assert sw[7]['child'][1:4]==[10,1,10]
        assert sw[7]['standalone'][1:3]==[390,1]
    for label,exe in cases:
        if label in ('micro','mixed'):
            assert initial[label][4][:2]==((227,4) if label=='mixed' else (220,3))
            for stage in (detached,restored,afterReopen):
                step=stage[label]
                assert step[4][:2]==((317,4) if label=='mixed' else (310,3))
                assert step[0]==100
                if label=='mixed':
                    assert initial[label][3]['child'][1] in step[3]['child']
                    print('verified sibling payload retained',step[4])
            continue
        assert initial[label][4][:2]==(220,3) and initial[label][0]==10
        assert detached[label][4][:2]==(310,3) and detached[label][0]==100
        for stage in (detached,restored,afterReopen):
            step=stage[label]
            print('mirror comparison',label,step[4],step[7]['child'], 'original payload retained',initial[label][3]['child'][0] in step[3]['child'])
            if label in ('reviewed','upgraded','precise'):
                assert step[4][:2]==(310,3) and step[0]==100
                assert step[3]['child']==initial[label][3]['child'][:1] and step[7]['child'][1:5]==[100,1,100,0]
            elif stage is not detached:
                assert step[4][:2]==(420,4) and step[7]['child'][1:5]==[200,2,100,100]
    print('PASS: cold and upgraded totals agree; former rows intact after narrow replacement and reopen.')

