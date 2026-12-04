"""Isolated 1219 voting gateway; records remain in the existing polling database."""
import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler

from flask import Response, abort, jsonify, request

PREFIX = "/meeting-poll"
UPSTREAM = "https://meeting-1219-live-poll.right-ibis-5215.chatgpt.site"
ASSETS = {'index.html': ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>1219会议 · 现场作答</title><link rel="stylesheet" href="/meeting-poll/style.css"><script src="/meeting-poll/phone.js" defer></script></head><body><main><p class="brand">中国数联 · 区域物流大数据平台交流</p><p id="environment"></p><div id="answer-page"><h1 id="title" tabindex="-1">正在连接会场…</h1><p id="hint">每题选择1—3项，选择G后直接填写。</p><form id="vote"><div id="choices"></div><label id="other-box" hidden>请填写G项的具体内容<textarea id="other" maxlength="200" rows="3" placeholder="请输入补充内容（最多200字）"></textarea></label><button id="submit" type="submit" disabled>提交作答</button></form><p id="status" role="status" aria-live="polite"></p></div><section id="thanks-page" hidden aria-labelledby="thanks-title"><div class="success-mark" aria-hidden="true">✓</div><h1 id="thanks-title" tabindex="-1">感谢您的参与！</h1><p class="thanks-confirm">您的作答已成功提交。</p><p id="next-hint" role="status" aria-live="polite">请关注大屏，下一题开始后将自动进入作答页。</p><button id="edit-answer" type="button">返回修改本题</button></section></main></body></html>', 'text/html; charset=utf-8'], 'phone.js': ["const $=id=>document.getElementById(id),session=new URLSearchParams(location.search).get('session')==='test'?'test':'live';\n$('environment').textContent=session==='test'?'联测环境':'正式活动';\nlet participant;\ntry{participant=localStorage.getItem('1219-device');if(!participant){participant=Array.from(crypto.getRandomValues(new Uint8Array(20)),b=>b.toString(16).padStart(2,'0')).join('');localStorage.setItem('1219-device',participant);}}catch{participant=Array.from(crypto.getRandomValues(new Uint8Array(20)),b=>b.toString(16).padStart(2,'0')).join('');}\nconst receiptKey='1219-receipt-'+session;\nlet questions=[],state=null,signature='',choices=new Set(),pending=false,connected=false,lastGood=0,thanked=false,failures=0,receipt=null;\ntry{receipt=JSON.parse(sessionStorage.getItem(receiptKey)||'null');}catch{}\nconst sameQuestion=(a,b)=>a&&b&&a.question===b.question&&a.generation===b.generation;\nasync function fetchJSON(url,opts){\n const c=new AbortController(),timer=setTimeout(()=>c.abort(),opts?.method==='POST'?18000:6000);\n try{\n  const r=await fetch(url,{...opts,signal:c.signal,cache:'no-store'});\n  let b;try{b=await r.json();}catch{const err=Error('暂未收到提交确认');err.status=r.status;throw err;}\n  if(!r.ok){const err=Error(b.error||'连接未完成，请重试');err.status=r.status;err.retryAfter=Math.min(5,Number(r.headers.get('Retry-After'))||0);throw err;}\n  return b;\n }finally{clearTimeout(timer);}\n}\nfunction refreshInput(){\n const show=choices.has('G');$('other-box').hidden=!show;$('other').required=show;\n if(!show)$('other').value='';\n $('submit').disabled=pending||!connected||!state?.open;\n $('submit').textContent=pending?'正在提交，请稍候…':'提交作答';\n}\nfunction showThanks(){\n thanked=true;$('answer-page').hidden=true;$('thanks-page').hidden=false;\n $('thanks-title').focus();history.replaceState(null,'','#thanks');\n}\nfunction showAnswer(){\n thanked=false;$('thanks-page').hidden=true;$('answer-page').hidden=false;\n if(location.hash==='#thanks')history.replaceState(null,'',location.pathname+location.search);\n}\nfunction render(){\n const q=questions.find(q=>q.number===state.question);if(!q)throw Error('题目未加载');\n $('title').textContent=String(q.number).padStart(2,'0')+'\u3000'+q.title;$('choices').replaceChildren();choices.clear();$('other').value='';\n for(const option of q.choices){\n  const label=document.createElement('label');label.className='choice';const input=document.createElement('input');input.type='checkbox';input.value=option.key;\n  const content=document.createElement('span'),title=document.createElement('strong'),desc=document.createElement('small');title.textContent=option.key+'. '+option.label;desc.textContent=option.description;content.append(title,desc);label.append(input,content);\n  input.addEventListener('change',()=>{if(input.checked&&choices.size===3){input.checked=false;$('status').textContent='最多选择3项';return;}if(input.checked)choices.add(option.key);else choices.delete(option.key);refreshInput();if(input.checked&&option.key==='G')$('other').focus();});$('choices').append(label);\n }\n $('status').textContent=state.open?'请选择并提交':'主持人已暂停收票';refreshInput();\n if(sameQuestion(receipt,state))showThanks();else showAnswer();\n}\nasync function poll(){\n try{\n  const s=await fetchJSON('/meeting-poll/api/state?session='+session);connected=true;lastGood=Date.now();failures=0;state=s;\n  const next=s.question+':'+s.generation;if(next!==signature){signature=next;render();}\n  $('next-hint').textContent=s.open?'请关注大屏，下一题开始后将自动进入作答页。':'本题已暂停收票，请关注主持人安排。';refreshInput();\n }catch{\n  failures++;connected=false;refreshInput();\n  if(Date.now()-lastGood>6000){$('status').textContent='连接中断，正在重连。请保留页面。';if(thanked)$('next-hint').textContent='本题已提交，正在重新连接会场，请保留页面。';}\n }finally{\n  const wait=failures?Math.min(8000,1500*2**Math.min(failures,3)):(thanked?2500:1500);\n  setTimeout(poll,wait+Math.random()*700);\n }\n}\nconst pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));\nasync function submitWithRetry(payload){\n const began=Date.now();\n for(let attempt=0;;attempt++){\n  try{\n   const result=await fetchJSON('/meeting-poll/api/vote',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});\n   if(result.ok!==true)throw Error('提交尚未确认，请重试');return result;\n  }catch(err){\n   const retryable=err.name==='AbortError'||!err.status||[429,502,503,504].includes(err.status);\n   if(!retryable||attempt>=11||Date.now()-began>90000)throw err;\n   $('status').textContent='正在连接会场并提交，请稍候，无需重复点击。';\n   const delay=Math.max((err.retryAfter||0)*1000,Math.min(4000,500*2**Math.min(attempt,3)))*(0.8+Math.random()*0.4);\n   await pause(delay);\n  }\n }\n}\n$('vote').addEventListener('submit',async e=>{\n e.preventDefault();if(pending||!state)return;\n if(choices.size<1||choices.size>3){$('status').textContent='请选择1—3项';return;}\n if(choices.has('G')&&!$('other').value.trim()){$('status').textContent='选择G后，请先填写具体内容';$('other').focus();return;}\n const request={session,participant,question:state.question,generation:state.generation,choices:[...choices],other:choices.has('G')?$('other').value.trim():''};\n pending=true;refreshInput();$('status').textContent='正在提交，请稍候…';\n try{\n  await submitWithRetry(request);\n  receipt={question:request.question,generation:request.generation};try{sessionStorage.setItem(receiptKey,JSON.stringify(receipt));}catch{}\n  if(sameQuestion(state,request))showThanks();\n }catch(err){$('status').textContent=err.name==='AbortError'?'提交状态未确认，请重试。重复提交不会重复计票。':err.message;}\n finally{pending=false;refreshInput();}\n});\n$('edit-answer').addEventListener('click',()=>{\n receipt=null;try{sessionStorage.removeItem(receiptKey);}catch{}showAnswer();\n $('status').textContent='可修改后重新提交；再次提交会更新本题答案。';$('title').focus();\n});\n(async()=>{try{questions=await fetchJSON('/meeting-poll/questions.json');setTimeout(poll,Math.random()*500);}catch{$('status').textContent='题目加载失败，请刷新页面。';}})();\n", 'application/javascript; charset=utf-8'], 'style.css': ['*{box-sizing:border-box}body{margin:0;background:#fff;color:#26323f;font-family:"Microsoft YaHei",Arial,sans-serif}main{max-width:720px;margin:auto;padding:24px 18px 40px}.brand{font-size:13px;color:#a51d2d;font-weight:bold}h1{font-size:23px;line-height:1.45}#hint,#environment{font-size:14px;color:#69717d}.choice{display:flex;gap:12px;padding:13px 0;border-bottom:1px solid #e5e7eb;align-items:center;cursor:pointer}.choice input{width:21px;height:21px;flex:none;accent-color:#a51d2d}.choice strong{display:block;font-size:18px}.choice small{display:block;font-size:13px;color:#68717e;line-height:1.4;margin-top:2px}textarea,input[type=password],select{display:block;font:inherit;width:100%;border:1px solid #b7bdc5;border-radius:4px;padding:10px;margin-top:8px}#other-box{margin-top:20px;font-size:16px}#other-box[hidden]{display:none}button{font:inherit;border:0;background:#a51d2d;color:white;padding:12px 20px;cursor:pointer;margin-top:20px;width:100%;border-radius:4px}button:disabled{background:#b1b6bd;cursor:default}#status{line-height:1.5;color:#a51d2d}section{margin:24px 0;padding:16px 0;border-top:1px solid #ddd}\n\n[hidden]{display:none!important}#thanks-page{text-align:center;border:0;padding:40px 0}#thanks-title{font-size:30px;margin:22px 0 12px}.success-mark{width:76px;height:76px;line-height:76px;margin:0 auto;background:#a51d2d;color:#fff;border-radius:50%;font-size:48px}.thanks-confirm{font-size:20px;color:#26323f}#next-hint{font-size:16px;line-height:1.8;color:#69717d;max-width:440px;margin:22px auto}#edit-answer{width:auto;background:#fff;color:#a51d2d;border:1px solid #a51d2d;padding:10px 24px;font-size:16px}#title:focus,#thanks-title:focus{outline:none}\n', 'text/css; charset=utf-8'], 'questions.json': ['[\n  {\n    "number": 1,\n    "title": "现阶段，推动区域物流大数据平台建设运营，最关键的支撑因素有哪些？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "政策统筹",\n        "description": "政府支持、部门协调及任务落实机制"\n      },\n      {\n        "key": "B",\n        "label": "数据供给",\n        "description": "公共数据授权、企业数据接入及持续更新"\n      },\n      {\n        "key": "C",\n        "label": "业务资源",\n        "description": "货源、运力、仓储、枢纽和通道资源"\n      },\n      {\n        "key": "D",\n        "label": "市场需求",\n        "description": "真实使用需求、用户规模及服务购买意愿"\n      },\n      {\n        "key": "E",\n        "label": "运营能力",\n        "description": "专业主体、业务人才及生态组织能力"\n      },\n      {\n        "key": "F",\n        "label": "投入保障",\n        "description": "建设资金、运营经费及长期回报安排"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  },\n  {\n    "number": 2,\n    "title": "明确区域平台的建设与运营边界，最需要优先协调哪些关系？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "政府与企业",\n        "description": "统筹指导、建设投入、数据授权和运营责任如何划分"\n      },\n      {\n        "key": "B",\n        "label": "不同层级平台",\n        "description": "国家、省、市、县分别建设什么、承担什么"\n      },\n      {\n        "key": "C",\n        "label": "新建与存量系统",\n        "description": "哪些需要新建，哪些可以整合、接入或复用"\n      },\n      {\n        "key": "D",\n        "label": "公益与市场服务",\n        "description": "哪些免费提供，哪些可以收费，由谁承担成本"\n      },\n      {\n        "key": "E",\n        "label": "平台与经营主体",\n        "description": "平台如何服务企业，如何处理客户归属与竞争关系"\n      },\n      {\n        "key": "F",\n        "label": "牵头方与参与方",\n        "description": "股东、资源方、技术方和运营方如何决策、履责及投入资源"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  },\n  {\n    "number": 3,\n    "title": "实现平台可持续运营，最需要优先破解哪些问题？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "投入与成本",\n        "description": "建设、数据采购、接口维护、运维及迭代费用如何持续保障"\n      },\n      {\n        "key": "B",\n        "label": "公益服务付费",\n        "description": "政府购买、股东支持和参与方分担如何安排"\n      },\n      {\n        "key": "C",\n        "label": "商业收入形成",\n        "description": "产品卖给谁、怎样定价、如何结算与回款"\n      },\n      {\n        "key": "D",\n        "label": "专业团队建设",\n        "description": "业务、产品、数据和运营人才如何配置、引进与激励"\n      },\n      {\n        "key": "E",\n        "label": "合作伙伴运营",\n        "description": "如何吸引伙伴持续导入资源、共同服务并分享收益"\n      },\n      {\n        "key": "F",\n        "label": "考核与迭代机制",\n        "description": "如何协调项目验收、经营考核、采购管理与持续创新"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  },\n  {\n    "number": 4,\n    "title": "推动物流数据持续、可信地流通，当前最突出的障碍有哪些？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "公共数据获取",\n        "description": "共享渠道、授权范围及使用条件尚需明确"\n      },\n      {\n        "key": "B",\n        "label": "企业共享动力",\n        "description": "企业提供数据后，难以获得相应业务或服务回报"\n      },\n      {\n        "key": "C",\n        "label": "标准与关联",\n        "description": "编码、字段、单证和业务口径不同，难以关联同一票货或同一主体"\n      },\n      {\n        "key": "D",\n        "label": "质量与时效",\n        "description": "数据不完整、不准确或更新不及时，影响实际应用"\n      },\n      {\n        "key": "E",\n        "label": "安全与使用边界",\n        "description": "客户、价格等敏感信息的用途控制、保护和追溯安排不足"\n      },\n      {\n        "key": "F",\n        "label": "成本收益与责任",\n        "description": "接入维护、数据定价、收益分配及错误使用责任难以协调"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  },\n  {\n    "number": 5,\n    "title": "让平台应用进入企业日常业务，最需要优先突破哪些环节？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "需求识别",\n        "description": "找准主导产业、目标客户及高频业务，明确先服务谁"\n      },\n      {\n        "key": "B",\n        "label": "资源兑现",\n        "description": "将货源、运力和仓储信息转化为实际可调用的服务"\n      },\n      {\n        "key": "C",\n        "label": "便捷接入",\n        "description": "降低系统对接、操作和填报成本，兼顾中小企业使用条件"\n      },\n      {\n        "key": "D",\n        "label": "业务闭环",\n        "description": "贯通需求、委托、执行、交接和异常处理，明确各方责任"\n      },\n      {\n        "key": "E",\n        "label": "价值验证",\n        "description": "衡量成本、时效、库存和履约改善，形成用户认可的效果"\n      },\n      {\n        "key": "F",\n        "label": "用户持续使用",\n        "description": "解决获客、活跃、付费、续约及场景复制推广问题"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  },\n  {\n    "number": 6,\n    "title": "推进国家、区域、行业和企业平台协同，最需要优先达成哪些共识？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "双向服务",\n        "description": "各方分别提供哪些数据、产品和能力，能够获得什么支持"\n      },\n      {\n        "key": "B",\n        "label": "互联规则",\n        "description": "数据目录、接口、身份认证、授权及服务标准如何衔接"\n      },\n      {\n        "key": "C",\n        "label": "资源协作",\n        "description": "货源、运力、班次、仓储和节点服务如何跨区域组织"\n      },\n      {\n        "key": "D",\n        "label": "市场分工",\n        "description": "客户由谁维护、服务由谁提供、地方与行业特色如何保留"\n      },\n      {\n        "key": "E",\n        "label": "商业安排",\n        "description": "接入费用、调用价格、运营成本和服务收益如何分担"\n      },\n      {\n        "key": "F",\n        "label": "协同治理",\n        "description": "监管要求、服务承诺、异常处置和争议解决如何协调"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  },\n  {\n    "number": 7,\n    "title": "推进平台数智化与“人工智能＋”，现阶段最需要补齐哪些能力？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "系统连接能力",\n        "description": "衔接既有业务系统、设备和外部平台，保持数据链路稳定"\n      },\n      {\n        "key": "B",\n        "label": "高质量数据能力",\n        "description": "持续采集、治理、关联和积累可用于分析及模型应用的数据"\n      },\n      {\n        "key": "C",\n        "label": "专业模型能力",\n        "description": "融合物流规则、行业知识、运筹优化和预测算法"\n      },\n      {\n        "key": "D",\n        "label": "业务执行能力",\n        "description": "让模型建议进入实际流程，衔接人员、权限与协同操作"\n      },\n      {\n        "key": "E",\n        "label": "效果与成本评价",\n        "description": "验证准确性、业务收益及算力、开发和使用成本"\n      },\n      {\n        "key": "F",\n        "label": "安全与运行保障",\n        "description": "明确人工复核、操作边界、责任承担及持续运维机制"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  },\n  {\n    "number": 8,\n    "title": "面向“十五五”，您认为区域物流平台最值得提前布局哪些发展方向？",\n    "choices": [\n      {\n        "key": "A",\n        "label": "全国网络协同",\n        "description": "连接各地区域平台，实现跨省货源、运力和物流服务协同"\n      },\n      {\n        "key": "B",\n        "label": "产业深度融合",\n        "description": "延伸至采购、生产、库存和交付，深入服务重点产业链"\n      },\n      {\n        "key": "C",\n        "label": "智能决策与执行",\n        "description": "运用人工智能和智能体，发展主动预测、决策辅助和协同执行能力"\n      },\n      {\n        "key": "D",\n        "label": "数据服务生态",\n        "description": "围绕数据集、数据产品和模型应用，与伙伴共同开发服务、分享收益"\n      },\n      {\n        "key": "E",\n        "label": "国际供应链服务",\n        "description": "连接境内外枢纽、口岸和海外节点，支撑跨境物流与企业出海"\n      },\n      {\n        "key": "F",\n        "label": "绿色与能源协同",\n        "description": "连接运输、补能和能耗数据，发展新能源运力组织、绿色路径及碳排服务"\n      },\n      {\n        "key": "G",\n        "label": "其他",\n        "description": ""\n      }\n    ]\n  }\n]', 'application/json; charset=utf-8']}
MAX_VOTE_INFLIGHT = 16
STATE_CACHE_SECONDS = 0.8
RESULT_CACHE_SECONDS = 0.4


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def register_meeting_poll(app):
    condition = threading.Condition()
    cache, loading = {}, set()
    epochs = {"state": 0, "results": 0}
    vote_slots = threading.BoundedSemaphore(MAX_VOTE_INFLIGHT)

    @app.get(PREFIX)
    @app.get(PREFIX + "/")
    @app.get(PREFIX + "/<name>")
    def meeting_asset(name="index.html"):
        if name not in ASSETS:
            abort(404)
        content, mime = ASSETS[name]
        response = Response(content, content_type=mime)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'"
        )
        return response

    def upstream(endpoint, query):
        url = UPSTREAM + "/api/" + endpoint + ("?" + urlencode(query) if query else "")
        headers = {"Accept": "application/json", "User-Agent": "1219-Meeting-Gateway/1.0"}
        body = None
        if request.method == "POST":
            body = request.get_data()
            headers["Content-Type"] = "application/json"
            # A host credential is forwarded only to this fixed control endpoint.
            if endpoint == "control" and request.headers.get("Authorization"):
                headers["Authorization"] = request.headers["Authorization"]
        req = Request(url, data=body, headers=headers, method=request.method)
        try:
            with build_opener(NoRedirect()).open(req, timeout=12) as remote:
                payload = remote.read(2097153)
                status = remote.status
                mime = remote.headers.get("Content-Type", "application/json")
        except HTTPError as err:
            payload, status, mime = err.read(2097153), err.code, err.headers.get("Content-Type", "")
        except (URLError, TimeoutError, OSError):
            return json.dumps({"error": "会场连接暂时中断，请保留页面并重试"}, ensure_ascii=False).encode(), 502, "application/json"
        if len(payload) > 2097152 or not any(t in mime for t in ("application/json", "text/csv")):
            return b'{"error":"Invalid upstream response"}', 502, "application/json"
        return payload, status, mime

    @app.route(PREFIX + "/api/<endpoint>", methods=["GET", "POST"])
    def meeting_api(endpoint):
        expected = {"state": "GET", "results": "GET", "snapshot": "GET", "vote": "POST", "control": "POST"}
        if endpoint not in expected:
            abort(404)
        if request.method != expected[endpoint]:
            abort(405)
        if request.method == "POST":
            if not request.is_json:
                abort(415)
            # Reserve capacity for the presenter and shared status reads. This is
            # per running gateway instance, not per IP: a shared Wi-Fi is safe.
            acquired = endpoint != "vote" or vote_slots.acquire(blocking=False)
            if not acquired:
                response = jsonify(error="当前提交较多，正在自动重试，请勿关闭页面")
                response.status_code = 503
                response.headers["Retry-After"] = "1"
                return response
            try:
                result = upstream(endpoint, {})
            finally:
                if endpoint == "vote":
                    vote_slots.release()
            with condition:
                epochs["results"] += 1
                if endpoint == "control":
                    epochs["state"] += 1
                    cache.clear()
                else:
                    # A vote does not change the current question. Keeping its
                    # status cache prevents 80 submissions causing 80 state reads.
                    for key in list(cache):
                        if key[0] != "state":
                            del cache[key]
                condition.notify_all()
        else:
            # Bound cache keys; never accept a target URL, cookie or arbitrary path.
            query = {"session": "test" if request.args.get("session") == "test" else "live"}
            if endpoint == "results":
                q = request.args.get("q", "1")
                if q not in [str(i) for i in range(1, 9)]:
                    abort(400)
                query["q"] = q
            key = (endpoint, tuple(query.items()))
            family = "state" if endpoint == "state" else "results"
            ttl = STATE_CACHE_SECONDS if family == "state" else RESULT_CACHE_SECONDS
            deadline = time.monotonic() + 14
            with condition:
                while key in loading:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return jsonify(error="会场连接繁忙，请重试"), 503
                    condition.wait(remaining)
                saved = cache.get(key)
                if saved and time.monotonic() - saved[0] < ttl:
                    return Response(saved[1][0], status=saved[1][1], content_type=saved[1][2])
                loading.add(key)
                started_epoch = epochs[family]
            try:
                result = upstream(endpoint, query)
                with condition:
                    if started_epoch == epochs[family] and result[1] == 200:
                        cache[key] = (time.monotonic(), result)
            finally:
                with condition:
                    loading.discard(key)
                    condition.notify_all()
        response = Response(result[0], status=result[1], content_type=result[2])
        response.headers["Cache-Control"] = "no-store"
        return response
