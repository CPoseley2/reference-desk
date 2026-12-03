#!/usr/bin/env python3
"""Explicit start/stop only. No login item, launch agent, or public listener."""
import argparse,http.client,json,os,signal,socket,subprocess,sys,time,urllib.request,urllib.error,webbrowser
from pathlib import Path
ROOT=Path(__file__).resolve().parent
STATE=Path(__file__).resolve().parent/'.state'
URL='http://127.0.0.1:8876'
def health():
 try:
  try:
   response=urllib.request.urlopen(URL+'/api/health',timeout=2)
  except urllib.error.HTTPError as error:
   if error.code!=503:raise RuntimeError('Port 8876 is occupied by another service; nothing changed.')
   response=error
  with response as r:x=json.load(r)
  if x.get('service')!='desk.local-review' or Path(x.get('asset_root','')).resolve()!=ROOT:raise RuntimeError('Port 8876 belongs to a different service; nothing changed.')
  return x
 except urllib.error.URLError:return None
 except (ConnectionResetError,ConnectionRefusedError,TimeoutError,socket.timeout):return None

def port_open():
 try:
  with socket.create_connection(('127.0.0.1',8876),timeout=2):return True
 except OSError:return False

def wait_ready(child=None,seconds=90):
 deadline=time.monotonic()+seconds
 while time.monotonic()<deadline:
  h=health()
  if h:return h
  if child is not None and child.poll()is not None:raise RuntimeError('Server did not start. See '+str(STATE/'server.log'))
  time.sleep(.2)
 raise RuntimeError('Reference Desk is still loading or is not responding. No second service was started. Check server.log before retrying.')

def check_files(h):
 if h.get('code')=='storage_unavailable':raise RuntimeError(h['error'])
 # Also detect older services whose health endpoint never tested storage access.
 try:
  with urllib.request.urlopen(URL+'/',timeout=5) as response:response.read(1)
 except (OSError, http.client.HTTPException):
  raise RuntimeError('The local service is running but cannot load Reference Desk. Check its drive and folder access, then restart the local service. Your internet connection is not required.') from None

def main():
 p=argparse.ArgumentParser();p.add_argument('--stop',action='store_true');p.add_argument('--no-open',action='store_true');a=p.parse_args();STATE.mkdir(exist_ok=True,parents=True)
 h=health();record=STATE/'server-instance.json'
 if a.stop:
  if not h:print('DESK autosave server is already stopped.');return
  if not record.exists():raise RuntimeError('No matching launcher record; refusing to stop an unidentified process.')
  old=json.loads(record.read_text())
  if old.get('instance_id')!=h.get('instance_id')or old.get('pid')!=h.get('pid'):raise RuntimeError('Server differs from recorded instance; nothing stopped.')
  os.kill(h['pid'],signal.SIGTERM)
  for _ in range(30):
   if not health():print('Stopped. Saved choices and backups remain in',STATE);return
   time.sleep(.1)
  raise RuntimeError('Stop requested; server has not yet exited.')
 if not h:
  child=None
  # Library initialization can take longer than a request timeout; never race it.
  if not port_open():
   log=(STATE/'server.log').open('ab')
   child=subprocess.Popen([sys.executable,'-B',str(ROOT/'local_review_server.py'),'--root',str(ROOT),'--state-dir',str(STATE),'--port','8876'],stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,close_fds=True);log.close()
  h=wait_ready(child)
  record.write_text(json.dumps(h,indent=2)+'\n')
 check_files(h)
 print('DESK index:',URL,'\nServing:',h['asset_root'],'\nLibraries:',ROOT/'libraries','\nRuns until Stop Reference Desk.command or Mac shutdown. No automatic startup.')
 if not a.no_open:webbrowser.open(URL)
if __name__=='__main__':
 try:main()
 except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
