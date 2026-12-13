import tempfile, unittest
from pathlib import Path
from cryptography.fernet import Fernet
from railway_app.ctrader_oauth import authorization_url, issue_state, consume_state, save_tokens, token_status

class CTraderOAuthTests(unittest.TestCase):
 def test_accounts_scope_only(self):
  url=authorization_url("id","https://x/callback","state")
  self.assertIn("scope=accounts",url); self.assertNotIn("scope=trading",url)
 def test_state_one_time(self):
  with tempfile.TemporaryDirectory() as d:
   p=str(Path(d)/"state.json"); s=issue_state("secret",p,now=1000)
   self.assertTrue(consume_state(s,"secret",p,now=1001))
   with self.assertRaises(ValueError): consume_state(s,"secret",p,now=1001)
 def test_bad_and_expired_state(self):
  with tempfile.TemporaryDirectory() as d:
   p=str(Path(d)/"state.json"); s=issue_state("secret",p,now=1000)
   with self.assertRaises(ValueError): consume_state(s+"x","secret",p,now=1001)
   with self.assertRaises(ValueError): consume_state(s,"secret",p,now=2000)
 def test_encrypted_token_store(self):
  with tempfile.TemporaryDirectory() as d:
   p=str(Path(d)/"tokens.enc"); k=Fernet.generate_key().decode()
   save_tokens({"accessToken":"secret-a","refreshToken":"secret-r","expiresIn":3600},p,k)
   self.assertNotIn(b"secret-a",Path(p).read_bytes())
   status=token_status(p,k); self.assertTrue(status["oauth_authorized"])
   self.assertNotIn("refreshToken",status)
 def test_wrong_key_fails_closed(self):
  with tempfile.TemporaryDirectory() as d:
   p=str(Path(d)/"tokens.enc")
   save_tokens({"accessToken":"a","refreshToken":"r"},p,Fernet.generate_key().decode())
   self.assertFalse(token_status(p,Fernet.generate_key().decode())["oauth_authorized"])

if __name__=="__main__": unittest.main()
