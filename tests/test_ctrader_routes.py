import json, os, tempfile, threading, unittest
from http.server import HTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch
from railway_app.server import Handler

class CTraderRouteTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.server=HTTPServer(("127.0.0.1",0),Handler)
  cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True); cls.thread.start()
  cls.url="http://127.0.0.1:%d"%cls.server.server_port
 @classmethod
 def tearDownClass(cls):
  cls.server.shutdown(); cls.server.server_close(); cls.thread.join(timeout=2)
 def test_status_fails_closed_without_tokens(self):
  with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"CTRADER_TOKEN_STORE_PATH":d+"/tokens.enc","CTRADER_TOKEN_ENCRYPTION_KEY":"x"},clear=False):
   data=json.loads(urlopen(self.url+"/copytrade/ctrader/status").read().decode())
  self.assertFalse(data["oauth_authorized"]); self.assertFalse(data["account_history_connected"])
  self.assertFalse(data["provider_history_verified"]); self.assertEqual(data["trade_execution"],"disabled")
 def test_connect_requires_all_credentials(self):
  with patch.dict(os.environ,{},clear=True):
   with self.assertRaises(HTTPError) as err: urlopen(self.url+"/copytrade/ctrader/connect")
  self.assertEqual(err.exception.code,503)
 def test_callback_without_valid_state_cannot_authorize(self):
  with patch.dict(os.environ,{"CTRADER_OAUTH_STATE_SECRET":"state"},clear=True):
   with self.assertRaises(HTTPError) as err: urlopen(self.url+"/copytrade/ctrader/callback?code=fake&state=bad")
  self.assertEqual(err.exception.code,400)
  body=json.loads(err.exception.read().decode())
  self.assertFalse(body["oauth_authorized"]); self.assertFalse(body["orders_placed"])

if __name__=="__main__": unittest.main()
