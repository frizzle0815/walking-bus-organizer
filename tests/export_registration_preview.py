"""Export the real Flask templates as a standalone, offline HTML design preview.

Usage: python tests/export_registration_preview.py /path/Walking-Bus-Vorschau.html
Only fictional data; interactions use an in-memory demo backend, never the real API.
"""
import base64
import json
import mimetypes
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from registration_preview import create_preview

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'app' / 'static'


def data_uri(path):
    kind = mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
    return f'data:{kind};base64,' + base64.b64encode(path.read_bytes()).decode()


def inline_assets(html):
    scripts = []

    def css(match):
        path = STATIC / unquote(urlsplit(match.group(1)).path.removeprefix('/static/'))
        if path.suffix != '.css':
            return match.group(0)
        content = path.read_text()
        def css_url(url):
            name = url.group(2).strip()
            if name.startswith(('data:', 'http:', 'https:', '#')):
                return url.group(0)
            target = path.parent / unquote(urlsplit(name).path)
            return f'url("{data_uri(target)}")' if target.is_file() else url.group(0)
        content = re.sub(r'url\(\s*([\'"]?)([^)\'"]+)\1\s*\)', css_url, content)
        return '<style>' + content + '</style>'

    def js(match):
        path = STATIC / match.group(1).removeprefix('/static/')
        scripts.append(path.read_text().replace('</script', '<\\/script'))
        return ''

    def image(match):
        prefix, source = match.groups()
        path = STATIC / source.removeprefix('/static/')
        return prefix + data_uri(path) + '"'

    html = re.sub(r'<link rel="stylesheet" href="(/static/[^"]+)">', css, html)
    html = re.sub(r'<script defer src="(/static/[^"]+)"></script>', js, html)
    html = re.sub(r'((?:src="|href="))(/static/[^"]+?\.(?:png|ico))"', image, html)
    return html.replace('</body>', '<!-- PREVIEW_SCRIPTS -->' + ''.join('<script>' + s + '</script>' for s in scripts) + '</body>')


def export(path):
    with tempfile.TemporaryDirectory() as tmp:
        app = create_preview(Path(tmp) / 'preview.sqlite')
        client = app.test_client()
        pages = {url: inline_assets(client.get(url).text) for url in ('/', '/register', '/admin', '/datenschutz', '/impressum')}
        data = {
            'config': client.get('/api/config').json,
            'areas': client.get('/api/interest-areas').json,
            'routes': client.get('/api/routes').json,
        }
        client.post('/api/auth/login', json={'password':'preview-only'})
        data['adminRoutes'] = client.get('/api/admin/routes').json
        data['prospects'] = client.get('/api/prospects').json
        data['school'] = client.get('/api/admin/school').json
    # Prevent embedding a closing script tag when serializing document markup.
    packed = json.dumps({'pages': pages, 'data': data}, ensure_ascii=False).replace('<', '\\u003c')
    shell = r'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Walking Bus – interaktive HTML-Vorschau</title><style>
    *{box-sizing:border-box}body{margin:0;font:14px system-ui,sans-serif;background:#f4f7f9;color:#172e3b;display:flex;flex-direction:column;height:100dvh}.bar{display:flex;gap:12px;align-items:center;justify-content:space-between;background:#172e3b;color:white;padding:10px 14px;flex-wrap:wrap}.bar strong{font-size:15px}.bar small{display:block;color:#cadadf;font-size:11px;margin-top:3px}.tabs{display:flex;gap:5px;flex-wrap:wrap}.tabs button{border:1px solid #6c818d;color:white;background:transparent;border-radius:8px;padding:8px 10px;font-weight:650;cursor:pointer}.tabs button.active{background:#e2f2eb;color:#172e3b;border-color:#e2f2eb}iframe{display:block;border:0;width:100%;flex:1;min-height:0;background:#f4f7f9}@media(max-width:600px){.bar{padding:9px;gap:7px}.tabs button{font-size:12px}}
    </style></head><body><header class="bar"><div><strong>Interaktive Designvorschau · Walking Bus</strong><small>Fiktive Testdaten · keine Übermittlung · Änderungen nur im Browser · Demo-Passwort: preview-only</small></div><div class="tabs"><button data-page="/" class="active">Startseite</button><button data-page="/register">Anmeldung</button><button data-page="/admin">Verwaltung</button></div></header><iframe title="Registrierungs-App Vorschau" sandbox="allow-scripts allow-forms allow-modals"></iframe>
    <script>const pack=__PACK__;const state=pack.data;let admin=true, selectedRoute='';const iframe=document.querySelector('iframe');
    const bridge = `<script>
    (()=>{let serial=0;const waiting=new Map();window.fetch=(path,options={})=>new Promise((resolve,reject)=>{const id=++serial;waiting.set(id,{resolve,reject});parent.postMessage({kind:'preview-api',id,path:String(path),method:options.method||'GET',body:options.body},'*');});addEventListener('message',e=>{if(e.source!==parent||e.data?.kind!=='preview-result')return;const w=waiting.get(e.data.id);if(!w)return;waiting.delete(e.data.id);w.resolve(new Response(JSON.stringify(e.data.body),{status:e.data.status,headers:{'Content-Type':'application/json'}}));});
    document.addEventListener('click',e=>{const a=e.target.closest('a[href]');if(!a)return;const href=a.getAttribute('href');if(href.startsWith('#'))return;e.preventDefault();if(href.startsWith('/'))parent.postMessage({kind:'preview-nav',path:href},'*');else alert('Externe Links sind in dieser Offline-Vorschau deaktiviert.');});
    addEventListener('DOMContentLoaded',()=>{for(const id of ['public-tiles','prospect-tiles','route-tiles','school-tiles']){const b=document.getElementById(id);if(b){b.disabled=true;b.textContent='Straßenkarte nur in der Test-App';}}const school=window.__demoSchool;if(school){for(const node of document.querySelectorAll('[data-school-name]'))node.textContent=school.school_name;for(const node of document.querySelectorAll('[data-school-address]'))node.textContent=school.school_address;const classes=document.getElementById('school_class');if(classes){classes.replaceChildren(new Option('Bitte auswählen','',true,true));classes.options[0].disabled=true;for(const c of school.school_classes)classes.add(new Option(c==='offen'?'Noch nicht bekannt':c,c));}}const field=document.getElementById('walking_bus_route_id');if(field&&window.__routeChoice)field.value=window.__routeChoice;});
    })();
    <\/script>`;
    function change(url){const [path,query]=url.split('?');const key=path==='/routes'?'/admin':path;if(!pack.pages[key])return;selectedRoute=new URLSearchParams(query||'').get('route')||'';document.querySelectorAll('[data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===key));const init='<script>window.__routeChoice='+JSON.stringify(selectedRoute)+';window.__demoSchool='+JSON.stringify(state.config).replace(/</g,'\\u003c')+';<\/script>';iframe.srcdoc=pack.pages[key].replace('<!-- PREVIEW_SCRIPTS -->',init+bridge);}
    function result(path,method,raw){const body=raw?JSON.parse(raw):{};const id=Number(path.split('/').pop());const json=(body,status=200)=>({body,status});
      if(path==='/api/config')return json(state.config);
      if(path==='/api/interest-areas')return json(state.areas);
      if(path==='/api/auth/status')return json({is_admin:admin,csrf_token:admin?'demo-token':''});
      if(path==='/api/auth/login'){admin=body.password==='preview-only';return admin?json({is_admin:true,csrf_token:'demo-token'}):json({error:'Demo-Passwort: preview-only'},401);}
      if(path==='/api/auth/logout'){admin=false;return json({message:'Abgemeldet'});}
      if(path==='/api/routes'&&method==='GET')return json(state.adminRoutes.filter(r=>r.is_active).map(({prospect_count,...r})=>r));
      if(path==='/api/register'){if(!body.privacy_acknowledged)return json({error:'Bitte Datenschutzhinweise bestätigen.',field:'privacy_acknowledged'},400);state.prospects.unshift({...body,walking_bus_route_id:Number(body.walking_bus_route_id)||null,id:Date.now(),child_first_name:'Demo-Anmeldung',child_last_name:'Muster',phone:'00000000',email:'',phone_secondary:'',latitude:52.519,longitude:13.402,status:'active',walking_bus_route_name:state.adminRoutes.find(r=>r.id==body.walking_bus_route_id)?.name||'Nur Interesse',created_at:new Date().toISOString(),notes:''});return json({message:'Demo-Anmeldung erfolgreich.',location_pending:false},201);}
      if(!admin)return json({error:'Bitte anmelden.'},403);
      if(path==='/api/admin/school'){if(method==='PUT'){Object.assign(state.school,body);state.school.school_classes=[...new Set(body.school_classes.filter(c=>c!=='offen')),'offen'];for(const key of ['school_name','school_address','school_coordinates','school_classes'])state.config[key]=state.school[key];state.config.school_configured=true;return json({profile:state.school,config:state.config,message:'Schulprofil gespeichert.'});}return json(state.school);}
      if(path==='/api/admin/routes')return json(state.adminRoutes);
      if(path==='/api/prospects')return json(state.prospects);
      if(path.startsWith('/api/prospects/')){const p=state.prospects.find(p=>p.id===id);if(!p)return json({error:'Nicht gefunden'},404);if(method==='PUT'){Object.assign(p,body);p.walking_bus_route_id=Number(p.walking_bus_route_id)||null;p.walking_bus_route_name=state.adminRoutes.find(r=>r.id==p.walking_bus_route_id)?.name||'Nur Interesse';return json({message:'Gespeichert'});}if(method==='DELETE'){state.prospects=state.prospects.filter(p=>p.id!==id);return json({message:'Gelöscht'});}return json(p);}
      if(path.startsWith('/api/routes')){if(method==='POST'){const r={...body,id:Date.now(),prospect_count:0};state.adminRoutes.push(r);return json(r,201);}const r=state.adminRoutes.find(r=>r.id===id);if(!r)return json({error:'Nicht gefunden'},404);if(method==='PUT'){Object.assign(r,body);return json(r);}if(method==='DELETE'){state.adminRoutes=state.adminRoutes.filter(r=>r.id!==id);return json({message:'Gelöscht'});}}
      return json({error:'Nur Demo-Vorschau'},404);
    }
    window.addEventListener('message',e=>{if(e.source!==iframe.contentWindow)return;const m=e.data;if(m?.kind==='preview-nav')change(m.path);if(m?.kind==='preview-api'){let response;try{response=result(m.path,m.method,m.body);}catch{response={body:{error:'Demo-Anfrage fehlgeschlagen'},status:400};}e.source.postMessage({kind:'preview-result',id:m.id,...response},'*');}});document.querySelectorAll('[data-page]').forEach(b=>b.addEventListener('click',()=>change(b.dataset.page)));change('/admin');
    </script></body></html>'''
    Path(path).write_text(shell.replace('__PACK__', packed), encoding='utf-8')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    export(sys.argv[1])
