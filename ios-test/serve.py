import json, os, re, ssl, time, threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime
import requests
from scripts.check_android_arrival_alert import LocalBucket
from backend.arrival_alerts import dispatch,public_key,signing_key
from backend.collector import collect_once,_artifact_body
from backend.replay import PT,activate_replay
from backend.database import init_db
from tests.scenarios import scenario_en_route_delayed

folder=Path('/tmp/nf-ios')
os.environ['RAILWAY_VOLUME_MOUNT_PATH']=str(folder)
init_db()
key=signing_key()
raw=scenario_en_route_delayed()
shift=int(time.time()-datetime.fromisoformat(raw['captured_at']).timestamp())
raw=json.loads(re.sub(r'(/Date\()(\d+)',lambda m:m[1]+str(int(m[2])+1000*shift),json.dumps(raw)))
path=folder/'scenario.json'
def snapshot():
    raw['captured_at']=datetime.now(PT).isoformat();path.write_text(json.dumps(raw))
    activate_replay(str(path));return collect_once(persist_history=False)
bucket=LocalBucket()
assets=snapshot()
assets['meta.json']['push_key']=public_key(key)
for n,c in assets.items():bucket.put_object(Key='live/'+n,Body=_artifact_body(c))
class Proxy(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):self.serve()
    def do_POST(self):self.serve()
    def serve(self):
        if self.path=='/_dispatch':
            raw['vessels'][0]['Eta']=f'/Date({int((time.time()+240)*1000)}{datetime.now(PT):%z})/'
            active=sum(row['Size']>0 for page in bucket.paginate(Prefix="private-alerts/live/") for row in page['Contents'])
            print("Closed-app dispatch; active subscriptions:", active, flush=True)
            dispatch(SimpleNamespace(client=bucket,prefix='live',bucket='nextferry-live'),key,snapshot()['meta.json'],time.time)
            self.send_response(200);self.end_headers();return
        body=self.rfile.read(int(self.headers.get('Content-Length',0)))
        headers={k:v for k,v in self.headers.items() if k.lower() not in ('host','accept-encoding')}
        if headers.get('Origin')=='https://localhost:8443':headers['Origin']='http://localhost:8789'
        r=requests.request(self.command,'http://localhost:8789'+self.path,data=body,headers=headers)
        if self.path == "/api/arrival-alert": print("Worker alert endpoint:",r.status_code,flush=True)
        self.send_response(r.status_code)
        for k in ('Content-Type','Cache-Control','ETag','Service-Worker-Allowed'):
            if k in r.headers:self.send_header(k,r.headers[k])
        self.end_headers();self.wfile.write(r.content)
server=ThreadingHTTPServer(('127.0.0.1',8443),Proxy)
ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(folder/'tls.pem',folder/'tls.key')
server.socket=ctx.wrap_socket(server.socket,server_side=True);server.serve_forever()
