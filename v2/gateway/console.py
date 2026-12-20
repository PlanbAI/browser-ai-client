"""Self-contained same-origin operator test console; no stored credentials."""
from fastapi.responses import HTMLResponse, Response

HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI Gateway Test Console</title><link rel="stylesheet" href="/test/style.css"><script defer src="/test/app.js"></script></head>
<body><main><h1>AI Gateway / Test Console</h1><p>Send through the same authenticated API as your applications. No automatic retries.</p>
<label>Gateway token <input id="token" type="password" autocomplete="off" spellcheck="false"></label>
<label class="inline"><input id="showtoken" type="checkbox"> Show token</label>
<button id="refresh">Refresh providers</button><p id="status" role="status"></p>
<section><h2>Providers</h2><pre id="providers">Not loaded</pre><p id="availability"></p></section>
<section><h2>Manual fallback</h2><p>Requests sent through explicit or configured manual fallback appear here. Copy the prompt, download attachments if present, add them in an AI website in your browser, then paste its finished answer below. No automatic AI-provider access.</p>
<label>Manual operator token <input id="manualtoken" type="password" autocomplete="off" spellcheck="false"></label>
<button id="manualnext">Check manual queue</button><p id="manualstatus" role="status">No request loaded</p>
<label>Prompt to copy <textarea id="manualprompt" rows="6" readonly></textarea></label>
<button id="copymanual">Copy prompt</button>
<div id="manualattachments" aria-live="polite"></div>
<label>Answer from browser AI <textarea id="manualanswer" rows="6"></textarea></label>
<button id="submitmanual">Return answer to waiting client</button></section>
<section><h2>Request</h2><label>Strategy <select id="strategy"><option>fixed</option><option>first_available</option><option>fallback</option><option>priority</option></select></label>
<label>Model <select id="model"></select></label>
<label>Ordered model IDs (comma-separated, alternatives only for fallback) <input id="order" placeholder="deepseek-web,gemini-web"></label>
<label><input id="skip" type="checkbox"> Skip busy providers</label>
<label><input id="requireimages" type="checkbox"> Require image upload support</label>
<label><input id="requirefiles" type="checkbox"> Require file upload support</label>
<label>Prompt <textarea id="prompt" rows="6"></textarea></label>
<label>Images and files <input id="attachments" type="file" multiple></label>
<button id="send">Send request</button> <button id="clear">Clear output</button> <button id="copycurl">Copy curl (token placeholder)</button></section>
<section><h2>Result</h2><p id="summary" role="status"></p><pre id="answer"></pre><button id="copy">Copy answer</button> <button id="copyresponse">Copy response JSON</button>
<details><summary>Request JSON</summary><pre id="request"></pre></details>
<details><summary>Response JSON</summary><pre id="response"></pre></details></section>
</main></body></html>"""

CSS = """*{box-sizing:border-box}body{font:16px system-ui,sans-serif;background:#f4f6fa;color:#172135;margin:0}main{max-width:960px;margin:auto;padding:24px}section{background:white;border:1px solid #d5dce7;border-radius:12px;padding:18px;margin:18px 0}label{display:block;margin:12px 0}label.inline{display:inline-flex;align-items:center;gap:8px;margin-top:0}input:not([type=checkbox]),textarea,select{display:block;width:100%;padding:10px;border:1px solid #aeb8c7;border-radius:6px;font:inherit}button{padding:9px 14px;border:1px solid #7891b4;background:#e9f1fb;border-radius:6px;color:#152943;font:inherit;cursor:pointer;margin:4px 0}button:disabled{opacity:.5;cursor:default}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:420px;overflow:auto;background:#f0f3f8;padding:12px;border-radius:6px}h1{font-size:26px}h2{font-size:18px}"""

JS = r"""
'use strict';
const el = id => document.getElementById(id);
let pending = false;
let lastRequest = null;
let manualJob = null;
const show = (id, value) => { el(id).textContent = String(value ?? ''); };
async function call(path, options = {}) {
    const headers = {'Authorization': 'Bearer ' + el('token').value};
    if (options.body) headers['Content-Type'] = 'application/json';
    const res = await fetch(path, {...options, headers, cache:'no-store', credentials:'omit', redirect:'error'});
    const raw = await res.text();
    let data;
    try { data = JSON.parse(raw); } catch { data = {error:{message:raw}}; }
    return {res, data, bytes:new TextEncoder().encode(raw).length};
}
function sync() {
    const s = el('strategy').value;
    el('model').disabled = s === 'first_available' || s === 'priority';
    el('order').disabled = s === 'fixed';
    el('skip').disabled = s === 'fixed' || s === 'first_available';
}
async function refresh() {
    el('refresh').disabled = true;
    try {
        const [models, states, working, free] = await Promise.all([
            call('/v1/models'), call('/providers'), call('/v1/models/available?mode=working'), call('/v1/models/available?mode=free')]);
        for (const x of [models,states,working,free]) {
            if (!x.res.ok) throw Error(x.data.error?.message || 'HTTP ' + x.res.status);
        }
        const previous = el('model').value;
        el('model').replaceChildren();
        for (const m of models.data.data) {
            const opt = document.createElement('option');
            opt.value = m.id; opt.textContent = m.id;
            el('model').appendChild(opt);
        }
        if ([...el('model').options].some(o => o.value === previous)) el('model').value = previous;
        show('providers',JSON.stringify(states.data,null,2));
        const workingIds = working.data.data.map(m=>m.id);
        const freeIds = free.data.data.map(m=>m.id);
        const detail = Object.entries(states.data).map(([id,s]) =>
            id+': '+(s.status ?? s.state)+' working='+s.working+' free='+s.free+' queue='+(s.queue_size ?? s.queued)+' last_error='+(s.last_error ?? 'none')+' routable='+s.routable
        ).join(' | ');
        show('availability','Working: '+workingIds.join(', ')+' | Free: '+freeIds.join(', ')+' | '+detail);
        show('status', models.data.data.length ? 'Catalog refreshed' : 'No enabled providers');
    } catch (e) { show('status',e.message); el('model').replaceChildren(); show('providers','Unavailable'); show('availability',''); }
    finally { el('refresh').disabled = false; sync(); }
}
function readDataURL(file) {
    return new Promise((resolve,reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(Error('Could not read attachment'));
        reader.readAsDataURL(file);
    });
}
function manualHeaders() {
    const operator = el('manualtoken').value;
    return operator ? {'X-Manual-Operator-Token':operator}
                    : {'Authorization':'Bearer '+el('token').value};
}
async function callManual(path, options = {}) {
    const headers = manualHeaders();
    if (options.body) headers['Content-Type'] = 'application/json';
    const res = await fetch(path,{...options,headers,cache:'no-store',credentials:'omit',redirect:'error'});
    const raw = await res.text();
    let data;
    try { data = JSON.parse(raw); } catch { data = {error:{message:raw}}; }
    return {res,data};
}
async function build() {
    const strategy = el('strategy').value;
    const auto = strategy === 'first_available' || strategy === 'priority';
    const model = auto ? 'auto' : el('model').value;
    const files = [...el('attachments').files];
    if (!model || (!el('prompt').value.trim() && !files.length)) throw Error('Select a model and enter a prompt or attachment');
    const routing = {strategy};
    if (strategy !== 'fixed') {
        const order = el('order').value.split(',').map(s=>s.trim()).filter(Boolean);
        if (order.length) routing.order = order;
        if (strategy !== 'first_available') routing.skip_busy = el('skip').checked;
    }
    const required = [];
    if (el('requireimages').checked || files.some(f=>f.type.startsWith('image/'))) required.push('images');
    if (el('requirefiles').checked || files.some(f=>!f.type.startsWith('image/'))) required.push('files');
    if (required.length) routing.require_capabilities = [...new Set(required)];
    const content = [];
    if (el('prompt').value) content.push({type:'text',text:el('prompt').value});
    for (const file of files) {
        const data = await readDataURL(file);
        if (file.type.startsWith('image/')) content.push({type:'image_url',image_url:{url:data}});
        else content.push({type:'file',file:{filename:file.name,mime_type:file.type || 'application/octet-stream',data:data.split(',')[1]}});
    }
    return {model, messages:[{role:'user',content}], routing};
}
async function send() {
    if (pending) return;
    pending = true; el('send').disabled = true; el('clear').disabled = true;
    let request;
    try { request = await build(); }
    catch(e) {
        show('summary',e.message); pending=false;
        el('send').disabled=false; el('clear').disabled=false;
        return;
    }
    lastRequest = request;
    show('request',JSON.stringify(request,null,2)); show('response',''); show('answer','');
    show('summary','Request pending; do not retry.');
    const started = performance.now();
    try {
        const {res,data,bytes} = await call('/v1/chat/completions',{method:'POST',body:JSON.stringify(request)});
        const routing = data.routing || data.error?.routing || {};
        const attempts = Array.isArray(routing.attempts) && routing.attempts.length
            ? routing.attempts.map(a => [a.model, a.code, a.submission].filter(Boolean).join(':')).join(', ')
            : 'none';
        show('summary','HTTP '+res.status+' | '+((performance.now()-started)/1000).toFixed(2)+' s | '+bytes+' bytes | '+(data.model || routing.selected || 'no selected model')+' | '+(data.error?.code || 'ok')+' | attempts: '+attempts);
        show('answer',res.ok ? data.choices?.[0]?.message?.content : (data.error?.message || 'Request failed')+' (submission: '+(data.error?.submission || 'unknown')+')');
        show('response',JSON.stringify(data,null,2));
    } catch(e) { show('summary','Network error: submission outcome may be unknown. Inspect before retrying. '+e.message); }
    finally { pending=false; el('send').disabled=false; el('clear').disabled=false; }
}
async function copy(value) {
    try { await navigator.clipboard.writeText(value); show('status','Copied'); }
    catch { show('status','Clipboard unavailable; select text manually'); }
}
async function loadManual() {
    el('manualnext').disabled = true;
    try {
        const {res,data} = await callManual('/operator/manual/next');
        if (res.status === 204) {
            manualJob = null; show('manualprompt',''); show('manualstatus','Queue empty'); return;
        }
        if (!res.ok) throw Error(data.error?.message || 'HTTP '+res.status);
        manualJob = data; show('manualprompt',data.prompt); show('manualanswer','');
        const files = el('manualattachments');
        files.replaceChildren();
        for (const [index,file] of (data.attachments || []).entries()) {
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = 'Download '+file.filename+' ('+file.size+' bytes)';
            button.addEventListener('click',()=>downloadManualAttachment(index));
            files.appendChild(button);
        }
        show('manualstatus','Request '+data.id+' is ready. Copy the prompt and download attachments to your workstation before using the browser AI.');
    } catch(e) { show('manualstatus',e.message); }
    finally { el('manualnext').disabled = false; }
}
async function downloadManualAttachment(index) {
    if (!manualJob) { show('manualstatus','Load a request first'); return; }
    try {
        const res = await fetch('/operator/manual/'+encodeURIComponent(manualJob.id)+'/attachments/'+index,{
            headers:manualHeaders(),
            cache:'no-store', credentials:'omit', redirect:'error'
        });
        if (!res.ok) throw Error('Attachment download failed (HTTP '+res.status+')');
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url; link.download = manualJob.attachments[index].filename;
        document.body.appendChild(link); link.click(); link.remove();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
        show('manualstatus','Downloaded '+manualJob.attachments[index].filename+'; attach it in your browser AI.');
    } catch(e) { show('manualstatus',e.message); }
}
async function submitManual() {
    if (!manualJob) { show('manualstatus','Load a request first'); return; }
    const answer = el('manualanswer').value;
    if (!answer.trim()) { show('manualstatus','Paste the completed answer first'); return; }
    el('submitmanual').disabled = true;
    try {
        const {res,data} = await callManual('/operator/manual/answer',{method:'POST',body:JSON.stringify({id:manualJob.id,answer})});
        if (!res.ok) throw Error(data.error?.message || 'HTTP '+res.status);
        show('manualstatus','Answer returned to waiting client'); manualJob = null;
        show('manualprompt',''); show('manualanswer','');
    } catch(e) { show('manualstatus',e.message); }
    finally { el('submitmanual').disabled = false; }
}
el('strategy').addEventListener('change',sync);
el('showtoken').addEventListener('change',()=>{ el('token').type = el('showtoken').checked ? 'text' : 'password'; });
el('refresh').addEventListener('click',refresh);
el('send').addEventListener('click',send);
el('clear').addEventListener('click',()=>{lastRequest=null; for(const id of ['summary','answer','request','response'])show(id,'');});
el('copy').addEventListener('click',()=>copy(el('answer').textContent));
el('copyresponse').addEventListener('click',()=>{
    const text = el('response').textContent;
    if (!text) { show('status','No response to copy'); return; }
    copy(text);
});
el('copycurl').addEventListener('click',async ()=>{
    try {
        const req=lastRequest || await build();
        const q=s=>"'"+s.replace(/'/g,"'\\''")+"'";
        copy('curl '+q(location.origin+'/v1/chat/completions')+' -H '+q('Authorization: Bearer YOUR_GATEWAY_TOKEN')+' -H '+q('Content-Type: application/json')+' --data-binary '+q(JSON.stringify(req)));
    } catch(e){show('status',e.message);}
});
el('manualnext').addEventListener('click',loadManual);
el('copymanual').addEventListener('click',()=>manualJob ? copy(el('manualprompt').value) : show('manualstatus','Load a request first'));
el('submitmanual').addEventListener('click',submitManual);
sync();
"""

HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
           'Referrer-Policy': 'no-referrer',
           'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"}

def install_console(app):
    @app.get('/test', include_in_schema=False)
    async def console():
        return HTMLResponse(HTML, headers=HEADERS)

    @app.get('/test/app.js', include_in_schema=False)
    async def script():
        return Response(JS, media_type='application/javascript', headers=HEADERS)

    @app.get('/test/style.css', include_in_schema=False)
    async def style():
        return Response(CSS, media_type='text/css', headers=HEADERS)
