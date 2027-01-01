"""Looks for what makes a page crash. Made-up page with a code editor, or a public one by address; nobody signs in."""
import http.server, json, os, sys, tempfile, threading, time
from pathlib import Path
from aura.config import Config
from aura.browser import chrome as C
from aura.browser.cdp import CDPError
from aura.tools.base import ToolError

MON = os.environ.get("MONACO", "")
PAGE = """<!doctype html><title>Problem</title><style>body{margin:0;display:flex;height:100vh}#l{width:45%%;overflow:auto}#r{flex:1;display:flex;flex-direction:column}#ed{flex:1}</style>
<div id=l><h1>First one</h1><div id=tabs></div><div id=list></div></div><div id=r><div><button id=run>Run</button><button id=reset>Reset</button></div><div id=ed></div><div id=out>-</div></div>
<script src="/m/vs/loader.js"></script><script>
for(let i=0;i<1500;i++){const d=document.createElement('div');d.innerHTML='<span>row '+i+'</span><svg width=12 height=12><path d="M0 0L9 9"/></svg>';d.addEventListener('click',()=>{d.dataset.n=(+d.dataset.n||0)+1});d.addEventListener('pointerdown',()=>{});list.append(d)}
for(const t of ['Description','Editorial','Solutions']){const b=document.createElement('button');b.textContent=t;b.onclick=()=>{list.innerHTML='';for(let i=0;i<700;i++){const d=document.createElement('div');d.textContent=t+' '+i;d.onclick=()=>1;list.append(d)}};tabs.append(b)}
for(let i=0;i<4;i++){const f=document.createElement('iframe');f.width=200;f.height=40;f.src='/f?'+i;l.append(f)}
run.onclick=()=>{out.innerHTML='<b>Accepted</b>';for(let i=0;i<200;i++){const d=document.createElement('p');d.onclick=()=>1;d.textContent='case '+i;out.append(d)}setTimeout(()=>out.innerHTML='Accepted',300)};
require.config({paths:{vs:'/m/vs'}});require(['vs/editor/editor.main'],()=>{window.ed=monaco.editor.create(document.getElementById('ed'),{value:'class Solution {\\n    public int first(int n) {\\n        \\n    }\\n}',language:'java'})});
</script>"""


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        p = self.path.split("?")[0]
        b = PAGE.replace("%%", "%").encode() if p == "/" else b"<p>frame</p><button onclick=1>x</button>" if p == "/f" else b""
        t = "text/html"
        if p.startswith("/m/"):
            f = Path(MON) / p[3:]
            b = f.read_bytes() if f.is_file() else b""
            t = {".js": "text/javascript", ".css": "text/css", ".ttf": "font/ttf"}.get(f.suffix, "text/plain")
        self.send_response(200 if b else 404); self.send_header("Content-Type", t); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass


class Trace:
    def add(self, kind, **k): print("   ", kind, json.dumps(k, default=str)[:300], flush=True)
    tell = add


def main(url, rounds, offs):
    for off in offs:
        home = Path(tempfile.mkdtemp())
        cfg = Config(home=home, workspace=home)
        cfg.browser.update(allow_local=True, throwaway=True, off=[x for x in off.split("+") if x and x != "none"], path=os.environ.get("CHROME_PATH", ""), headless=os.environ.get("HEADLESS") == "1")
        b = C.Browser(cfg)
        from types import SimpleNamespace as N
        from aura.loop import Refs
        run = N(id="r1", depth=0, background=False, folder=home, trace=Trace(), without=set(), refs=Refs(), tag=lambda *_: None, outside=lambda u, t: t, moved="", aura=N(desktop=None, browser=b), stop_event=threading.Event())
        run.root = run
        print(f"== off: {off}", flush=True)
        did = 0
        try:
            p = b.open_tab(run)
            print("   ", b.version, flush=True)
            p.goto(url)
            first = p.look()
            print("    first look:", len(first), repr(first[:160]), flush=True)
            if any(w in first.lower() for w in ("just a moment", "verify you are human", "access denied", "cloudflare")):
                print("    the site turned it away: stopping", flush=True); return
            second = os.environ.get("SECOND", "")
            if second:
                p.run_code(f"window.open({second!r}); 1"); time.sleep(4); p = b.page(run); print("    second tab:", repr(p.look()[:160]), flush=True)
            time.sleep(float(os.environ.get("REST", "3")))
            for n in range(rounds):
                for what in ("write", "click", "look", "look"):
                    try:
                        if what == "write":
                            p.run_code("(()=>{const e=(window.monaco?.editor.getModels()||[])[0];if(!e)return 'no editor';e.setValue('class A {\\n  int x = %d;\\n}'.repeat(5));return e.getValue().length})()" % n)
                        elif what == "click":
                            v = p.look()
                            import re
                            refs = [m[1] for w in os.environ.get("PRESS", "Solutions|Description|Run|Editorial").split("|") for m in re.finditer(r'\[(e\d+)\] \w+ "' + w, v)]
                            if refs:
                                p.click(refs[n % len(refs)]); p.changed("x")
                            p = b.page(run)
                        else:
                            p.look()
                        did += 1
                    except ToolError as e:
                        print("   ", what, n, str(e)[:150].replace("\n", " "), flush=True)
                        p = b.page(run)
                        if p.left: raise
                if n % 10 == 0: print("    round", n, "tabs", len(b.tabs(run)), flush=True)
        except (ToolError, CDPError) as e:
            print("    ended:", str(e)[:200], flush=True)
        print(f"== off: {off}: {did} steps, crashes {dict(b.crashes)}", flush=True)
        b.close()


def old(self):
    """How Aura asked before."""
    try:
        world = self._ready()
        doc = self.cmd("Runtime.evaluate", {"expression": "document", "contextId": world})["result"]["objectId"]
        got = self.cmd("DOMDebugger.getEventListeners", {"objectId": doc, "depth": -1, "pierce": True}, timeout=5)["listeners"]
        for n in list(dict.fromkeys(x["backendNodeId"] for x in got if x.get("backendNodeId")))[:400]:
            try: self.cmd("DOM.resolveNode", {"backendNodeId": n, "executionContextId": world})
            except CDPError: pass
    except (CDPError, KeyError): pass


if __name__ == "__main__":
    if os.environ.get("OLD") == "1":
        C.Page._hear = old
    url = sys.argv[1]
    if url == "made-up":
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{s.server_port}/"
        if os.environ.get("SECOND"): os.environ["SECOND"] = "/"
    main(url, int(sys.argv[2]), sys.argv[3].split(","))
