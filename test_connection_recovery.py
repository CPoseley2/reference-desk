"""Regression checks for revoked file access and slow local-service startup."""
import io
import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch, Mock
import library_server
import launch_review

class StorageFailureTests(unittest.TestCase):
 def test_storage_failure_returns_response_and_unhealthy_status(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp).resolve()
   shutil.copytree(Path(__file__).parent/'library-templates',root/'library-templates')
   (root/'app.html').write_text('<html>Reference Desk</html>')
   server=library_server.create_app_server(root,root/'.state',0)
   thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
   def request(path):
    try:response=urllib.request.urlopen(server.origin+path)
    except urllib.error.HTTPError as error:response=error
    with response:return response.status,response.read()
   original=Path.open
   def denied(path,*args,**kwargs):
    if root in path.parents:raise PermissionError('Access revoked')
    return original(path,*args,**kwargs)
   try:
    self.assertEqual(request('/api/health')[0],200)
    with patch.object(Path,'open',denied):
     for path in ('/api/health','/','/api/libraries'):
      status,body=request(path);self.assertEqual(status,503,path)
      self.assertEqual(json.loads(body)['code'],'storage_unavailable')
    self.assertEqual(request('/')[0],200)
    self.assertEqual(request('/api/health')[0],200)
   finally:server.shutdown();server.server_close();thread.join()

class LauncherTests(unittest.TestCase):
 def test_python39_socket_timeout_is_treated_as_startup_pending(self):
  import socket
  with patch.object(launch_review.urllib.request,'urlopen',side_effect=socket.timeout('timed out')):
   self.assertIsNone(launch_review.health())

 def test_timeout_waits_for_existing_server_without_launching_duplicate(self):
  ready={'asset_root':str(launch_review.ROOT),'service':'desk.local-review'}
  with tempfile.TemporaryDirectory() as temp, patch.object(launch_review,'STATE',Path(temp)), patch('sys.argv',['launch_review.py','--no-open']), patch.object(launch_review,'health',return_value=None), patch.object(launch_review,'port_open',return_value=True), patch.object(launch_review,'wait_ready',return_value=ready) as wait, patch.object(launch_review,'check_files'), patch.object(launch_review.subprocess,'Popen') as start:
   launch_review.main();start.assert_not_called();wait.assert_called_once_with(None)
 def test_wait_handles_slow_startup(self):
  with patch.object(launch_review,'health',side_effect=[None,None,{'ready':True}]),patch.object(launch_review.time,'sleep'):
   self.assertEqual(launch_review.wait_ready(seconds=1),{'ready':True})
 def test_http503_storage_failure_keeps_verified_service_identity(self):
  data={'service':'desk.local-review','asset_root':str(launch_review.ROOT),'code':'storage_unavailable','error':'Drive access unavailable'}
  error=urllib.error.HTTPError(launch_review.URL,503,'Unavailable',{},io.BytesIO(json.dumps(data).encode()))
  with patch.object(launch_review.urllib.request,'urlopen',side_effect=error):
   self.assertEqual(launch_review.health(),data)
  with self.assertRaisesRegex(RuntimeError,'Drive access'):launch_review.check_files(data)
 def test_legacy_false_health_detects_dropped_connection(self):
  import http.client
  with patch.object(launch_review.urllib.request,'urlopen',side_effect=http.client.RemoteDisconnected()):
   with self.assertRaisesRegex(RuntimeError,'internet connection is not required'):launch_review.check_files({})

if __name__=='__main__':unittest.main()
