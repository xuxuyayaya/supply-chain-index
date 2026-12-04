"""Self-contained learning-preference demo, isolated from all other applications."""
import csv
import hashlib
import hmac
import io
import json
import re
import time
from flask import Response, abort, jsonify, request

PREFIX='/demo-vote'
ADMIN_DIGEST='b315ec3f14005bd39791e06cfc379bd6a5ea39ebd947025b7cf7c07a0cec0c60'
ASSETS={'index.html': ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>互动投票示例</title><link rel="stylesheet" href="/demo-vote/style.css"><script src="/demo-vote/phone.js" defer></script></head><body><main><p class="brand">互动投票示例</p><p id="environment"></p><h1 id="title">正在准备示例…</h1><p id="hint">可选1至3项；如选其他，请写下具体方式。</p><form id="vote"><div id="choices"></div><label id="other-box" hidden>你的其他学习方式<textarea id="other" maxlength="200" rows="3" placeholder="写下你的想法（最多200字）"></textarea></label><button id="submit" type="submit" disabled>发送选择</button></form><p id="status" role="status" aria-live="polite"></p></main></body></html>', 'text/html; charset=utf-8'], 'phone.js': ["const $=id=>document.getElementById(id),session='demo';\n$('environment').textContent='体验模式';\nlet participant;\ntry{participant=localStorage.getItem('sample-vote-device');if(!participant){participant=Array.from(crypto.getRandomValues(new Uint8Array(20)),b=>b.toString(16).padStart(2,'0')).join('');localStorage.setItem('sample-vote-device',participant);}}catch{participant=Array.from(crypto.getRandomValues(new Uint8Array(20)),b=>b.toString(16).padStart(2,'0')).join('');}\nlet questions=[],state=null,signature='',choices=new Set(),pending=false,connected=false,lastGood=0;\nasync function fetchJSON(url,opts){const c=new AbortController(),timer=setTimeout(()=>c.abort(),6000);try{const r=await fetch(url,{...opts,signal:c.signal,cache:'no-store'}),b=await r.json();if(!r.ok)throw Error(b.error||'连接未完成，请重试');return b;}finally{clearTimeout(timer);}}\nfunction refreshInput(){const show=choices.has('G');$('other-box').hidden=!show;$('other').required=show;if(!show)$('other').value='';$('submit').disabled=pending||!connected||!state?.open;}\nfunction render(){\n const q=questions.find(q=>q.number===state.question);if(!q)throw Error('题目未加载');\n $('title').textContent=String(q.number).padStart(2,'0')+'\u3000'+q.title;$('choices').replaceChildren();choices.clear();$('other').value='';\n for(const option of q.choices){\n  const label=document.createElement('label');label.className='choice';const input=document.createElement('input');input.type='checkbox';input.value=option.key;\n  const content=document.createElement('span'),title=document.createElement('strong'),desc=document.createElement('small');title.textContent=option.key+'. '+option.label;desc.textContent=option.description;content.append(title,desc);label.append(input,content);\n  input.addEventListener('change',()=>{if(input.checked&&choices.size===3){input.checked=false;$('status').textContent='最多选择3项';return;}if(input.checked)choices.add(option.key);else choices.delete(option.key);refreshInput();if(input.checked&&option.key==='G')$('other').focus();});$('choices').append(label);\n }\n $('status').textContent=state.open?'请选择喜欢的方式':'示例暂时暂停接收';refreshInput();\n}\nasync function poll(){try{\n const s=await fetchJSON('/demo-vote/api/state?session='+session);connected=true;lastGood=Date.now();state=s;\n const next=s.question+':'+s.generation;if(next!==signature){signature=next;render();}\n refreshInput();\n}catch{connected=false;refreshInput();if(Date.now()-lastGood>6000)$('status').textContent='连接中断，正在重连。请保留页面。';}finally{setTimeout(poll,1000);}}\n$('vote').addEventListener('submit',async e=>{\n e.preventDefault();if(pending)return;\n if(choices.size<1||choices.size>3){$('status').textContent='请选择1—3项';return;}\n if(choices.has('G')&&!$('other').value.trim()){$('status').textContent='选择G后，请先填写具体内容';$('other').focus();return;}\n const request={session,participant,question:state.question,generation:state.generation,choices:[...choices],other:choices.has('G')?$('other').value.trim():''};\n pending=true;refreshInput();\n try {await fetchJSON('/demo-vote/api/vote',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(request)});if(state.question===request.question&&state.generation===request.generation)$('status').textContent='已收到你的选择，谢谢参与。再次发送会覆盖本题记录。';}\n catch(err){$('status').textContent=err.name==='AbortError'?'提交状态未确认，请重试。重复提交不会重复计票。':err.message;}\n finally{pending=false;refreshInput();}\n});\n(async()=>{try{questions=await fetchJSON('/demo-vote/questions.json');poll();}catch{$('status').textContent='题目加载失败，请刷新页面。';}})();", 'application/javascript; charset=utf-8'], 'style.css': ['*{box-sizing:border-box}body{margin:0;background:#fff;color:#26323f;font-family:"Microsoft YaHei",Arial,sans-serif}main{max-width:720px;margin:auto;padding:24px 18px 40px}.brand{font-size:13px;color:#2563eb;font-weight:bold}h1{font-size:23px;line-height:1.45}#hint,#environment{font-size:14px;color:#69717d}.choice{display:flex;gap:12px;padding:13px 0;border-bottom:1px solid #e5e7eb;align-items:center;cursor:pointer}.choice input{width:21px;height:21px;flex:none;accent-color:#2563eb}.choice strong{display:block;font-size:18px}.choice small{display:block;font-size:13px;color:#68717e;line-height:1.4;margin-top:2px}textarea,input[type=password],select{display:block;font:inherit;width:100%;border:1px solid #b7bdc5;border-radius:4px;padding:10px;margin-top:8px}#other-box{margin-top:20px;font-size:16px}#other-box[hidden]{display:none}button{font:inherit;border:0;background:#2563eb;color:white;padding:12px 20px;cursor:pointer;margin-top:20px;width:100%;border-radius:4px}button:disabled{background:#b1b6bd;cursor:default}#status{line-height:1.5;color:#2563eb}section{margin:24px 0;padding:16px 0;border-top:1px solid #ddd}\n', 'text/css; charset=utf-8'], 'questions.json': ['[{"number": 1, "title": "你更喜欢哪种学习方式？", "choices": [{"key": "A", "label": "阅读资料", "description": "阅读书籍、文章等内容"}, {"key": "B", "label": "观看视频", "description": "观看讲解或演示"}, {"key": "C", "label": "动手实践", "description": "通过练习、实验或项目学习"}, {"key": "D", "label": "参加课程", "description": "按课程计划系统学习"}, {"key": "E", "label": "交流讨论", "description": "与他人分享经验、讨论问题"}, {"key": "F", "label": "收听音频", "description": "收听播客或音频课程"}, {"key": "G", "label": "其他方式", "description": "选中后写下你的想法"}]}]', 'application/json; charset=utf-8']}


def register_demo_vote(app, connect):
    with connect() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS demo_vote_state (
          scope TEXT PRIMARY KEY, generation INTEGER NOT NULL, open_flag INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS demo_vote_ballots (
          participant TEXT PRIMARY KEY, choices TEXT NOT NULL, other TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        ''')
        con.execute("INSERT INTO demo_vote_state(scope,generation,open_flag) VALUES ('default',1,1) ON CONFLICT(scope) DO NOTHING")

    def state(con, locked=False):
        if locked and not con.postgres:
            con.execute('BEGIN IMMEDIATE')
        sql="SELECT generation,open_flag FROM demo_vote_state WHERE scope='default'"
        if locked and con.postgres:
            sql+=' FOR UPDATE'
        row=con.execute(sql).fetchone()
        return {'question':1,'open':bool(row['open_flag']),'generation':int(row['generation'])}

    def protected():
        bearer=request.headers.get('Authorization','')
        digest=hashlib.sha256(bearer[7:].encode()).hexdigest() if bearer.startswith('Bearer ') else ''
        if not hmac.compare_digest(digest,app.config.get('DEMO_ADMIN_DIGEST',ADMIN_DIGEST)):
            abort(401)

    @app.get(PREFIX+'/')
    @app.get(PREFIX+'/<name>')
    def demo_asset(name='index.html'):
        if name not in ASSETS:abort(404)
        body,mime=ASSETS[name]
        response=Response(body,content_type=mime)
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        return response

    @app.get(PREFIX+'/api/state')
    def demo_state():
        with connect() as con:return jsonify(state(con))

    @app.get(PREFIX+'/api/snapshot')
    def demo_snapshot():
        with connect() as con:
            rows=con.execute('SELECT choices,other FROM demo_vote_ballots ORDER BY updated_at,participant').fetchall()
        counts=[0]*7;responses=[]
        for row in rows:
            choices=json.loads(row['choices'])
            for key in choices:counts['ABCDEFG'.index(key)]+=1
            if 'G' in choices and row['other']:responses.append(row['other'])
        return jsonify(session='demo',questions=[{'question':1,'total':len(rows),'counts':counts,'responses':responses}])

    @app.post(PREFIX+'/api/vote')
    def demo_vote():
        b=request.get_json()
        if not isinstance(b,dict) or b.get('session')!='demo' or b.get('question')!=1:abort(400)
        participant=b.get('participant');choices=b.get('choices');other=b.get('other')
        if not isinstance(participant,str) or not re.fullmatch(r'[-a-zA-Z0-9_]{16,100}',participant):abort(400)
        if not isinstance(choices,list) or not 1<=len(choices)<=3 or any(not isinstance(k,str) or k not in 'ABCDEFG' or len(k)!=1 for k in choices) or len(set(choices))!=len(choices):
            return jsonify(error='请选择1至3项'),400
        if not isinstance(other,str) or len(other)>200 or ('G' in choices and not other.strip()) or ('G' not in choices and other.strip()):
            return jsonify(error='选择其他时，请填写具体方式（最多200字）'),400
        with connect() as con:
            current=state(con,True)
            if not current['open'] or b.get('generation')!=current['generation']:
                return jsonify(error='示例状态已更新，请重新选择后提交'),409
            now=str(time.time_ns())
            con.execute('''INSERT INTO demo_vote_ballots(participant,choices,other,created_at,updated_at) VALUES (?,?,?,?,?)
              ON CONFLICT(participant) DO UPDATE SET choices=excluded.choices,other=excluded.other,updated_at=excluded.updated_at''',
              (participant,json.dumps(choices),other.strip(),now,now))
        return jsonify(ok=True,question=1)

    @app.post(PREFIX+'/api/control')
    def demo_control():
        protected();b=request.get_json()
        if not isinstance(b,dict) or b.get('session')!='demo' or b.get('question',1)!=1:abort(400)
        action=b.get('action')
        if action in ('export','export-question'):
            with connect() as con:rows=con.execute('SELECT choices,other,created_at FROM demo_vote_ballots ORDER BY created_at,participant').fetchall()
            stream=io.StringIO();writer=csv.writer(stream)
            writer.writerow(['示例题','选项','其他想法','提交时间'])
            for row in rows:
                text=row['other']
                if text.startswith(('=','+','-','@')):text="'"+text
                writer.writerow([1,'、'.join(json.loads(row['choices'])),text,row['created_at']])
            return Response('\ufeff'+stream.getvalue(),content_type='text/csv; charset=utf-8')
        if action=='set':
            if not isinstance(b.get('open'),bool):abort(400)
            with connect() as con:
                state(con,True)
                con.execute("UPDATE demo_vote_state SET open_flag=? WHERE scope='default'",(int(b['open']),))
                result=state(con)
            return jsonify(ok=True,**result)
        if action=='reset-question':
            if b.get('confirm')!='确认重置示例':abort(400)
            with connect() as con:
                state(con,True)
                con.execute('DELETE FROM demo_vote_ballots')
                con.execute("UPDATE demo_vote_state SET generation=generation+1 WHERE scope='default'")
                result=state(con)
            return jsonify(ok=True,clearedQuestion=1,**result)
        abort(400)
