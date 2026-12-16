const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('atlas/static/workstations.js', 'utf8');
const html = fs.readFileSync('atlas/static/index.html', 'utf8');
function page(hash = '') {
  const elements = {};
  const calls = [];
  const getElementById = id => {
    assert.ok(html.includes('id="' + id + '"'), id);
    return elements[id] ||= {classList:{toggle(){}}, querySelectorAll:()=>[], focus(){},
      showModal() {this.open=true;}, close(){this.open=false;this.onclose();}};
  };
  const ctx = {window:{confirm:()=>true}, document:{getElementById,querySelectorAll:()=>[getElementById("vpn-import-browser")]}, URLSearchParams,
    location:{protocol:'https:',hostname:'atlas.example.org',hash,pathname:'/',replace(url){ctx.redirect=url;}},
    history:{replaceState(){ctx.cleared=true;}},clearTimeout(){},setTimeout(){},
    async apiRequest(path, opts) {
      calls.push([path, opts?.body]);
      if (path.endsWith('/debug/claim')) return {url:'https://vpn.example.org/'};
      if (path.endsWith('/begin')) return {code:'testcode',fingerprint:'host'};
      if (path.endsWith('/claim')) return {fingerprint:'mac'};
      return {ready:true,admin:'admin',account:hash?'atlasws-registered':null, online:!!hash};
    }};
  vm.runInNewContext(source,ctx);
  ctx.window.syncWorkstations(true);
  return {el:id=>getElementById('ws-'+id), calls, ctx};
}
const tick = () => new Promise(resolve=>setImmediate(resolve));
(async()=>{
  const debug=page('#atlas-debug='+'f'.repeat(64));
  await tick();
  debug.ctx.window.syncWorkstations(true);
  assert.ok(debug.ctx.cleared);
  assert.equal(debug.ctx.redirect,'https://vpn.example.org/');
  assert.equal(debug.calls.filter(([p])=>p.endsWith('/debug/claim')).length,1);
  const a=page();
  a.el('settings').onclick();
  await tick();
  a.el('new').onclick();
  assert.equal(a.el('host').value,'atlas.example.org');
  a.el('label').value='Mac';
  a.el('form').onsubmit({preventDefault(){}});
  await tick();
  assert.equal(a.el('code').textContent,'testcode');
  assert.equal(a.el('install').hidden,false);
  const b=page('#atlas-pair=key=public&proof=receipt');
  await tick();
  assert.ok(b.ctx.cleared);
  assert.equal(b.el('fingerprint').textContent,'mac');
  assert.equal(b.calls.length,1);
  await b.el('approve').onclick();
  assert.equal(b.calls[1][1].fingerprint,'mac');
  assert.equal(b.el('status').textContent,'Connected');
  assert.match(b.ctx.document.getElementById('vpn-import-browser').textContent, /Paired workstation/);
  b.el('revoke').onclick();
  await tick();
  assert.ok(b.calls.some(([p])=>p.endsWith('/revoke')));
  console.log('Workstation pairing, explicit approval, status and revocation UI passed');
})().catch(err=>{console.error(err);process.exitCode=1;});
