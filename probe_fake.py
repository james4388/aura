import http.server,json
class H(http.server.BaseHTTPRequestHandler):
    def a(s,d):
        b=json.dumps(d).encode(); s.send_response(200); s.send_header("Content-Length",str(len(b))); s.end_headers(); s.wfile.write(b)
    def do_GET(s): s.a({"/api/tags":{"models":[{"name":"m:1","size":1}]},"/api/ps":{"models":[{"name":"m:1","context_length":64000}]}}.get(s.path,{}))
    def do_POST(s):
        d=json.loads(s.rfile.read(int(s.headers["Content-Length"])))
        if s.path=="/api/show": return s.a({"capabilities":["completion","tools"],"model_info":{"q.context_length":262144},"details":{}})
        n=[t["function"]["name"] for t in d.get("tools") or []]; k=sum(m["role"]=="tool" for m in d["messages"])
        c=lambda f,**a:{"content":"","tool_calls":[{"id":str(k),"function":{"name":f,"arguments":json.dumps(a)}}]}
        if "report_color" in n: m=c("report_color",color="green")
        elif not n: m={"content":'{"ok": true, "problems": []}'}
        else: m=[c("list_files",path=".",deep=True),c("run_python",code="import openpyxl,docx,pptx;print('here')"),{"content":"Done."}][min(k,2)]
        s.a({"model":"m:1","choices":[{"message":m,"finish_reason":"stop"}],"usage":{"prompt_tokens":100,"completion_tokens":20}})
    def log_message(*a): pass
http.server.ThreadingHTTPServer(("127.0.0.1",8777),H).serve_forever()
