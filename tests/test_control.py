import json,tempfile,unittest,urllib.error,os
from unittest.mock import patch
from pathlib import Path
from datetime import datetime,timezone
import control_client,schedule

class ControlTests(unittest.TestCase):
    def test_verification_queues_a_real_request_and_rejects_an_uninitialized_console(self):
        calls=[]
        def request(*args):calls.append(args);return {'ready':True,'request':12345}
        self.assertEqual(control_client.queue_verification('https://site.test',request),12345)
        self.assertEqual(calls,[('https://site.test','/api/worker/request','POST')])
        with self.assertRaises(ValueError):control_client.queue_verification('https://site.test',lambda *args:{'ready':False})
    def test_progress_uses_the_checked_request_even_after_config_was_restored(self):
        calls=[]
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'GITHUB_RUN_ID':'123','RADAR_TASK_REQUEST':'987'}):
            path=Path(folder)/'config.json';path.write_text('{"refresh_request":1}')
            control_client.publish_status('https://site.test','completed',path,lambda *args:calls.append(args))
        self.assertEqual(calls,[('https://site.test','/api/worker/status','POST',{'phase':'completed','run_id':'123','request':987})])
    def test_not_initialized_preserves_existing_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'config.json';path.write_text('{"max_nodes":1000}')
            self.assertFalse(control_client.fetch_config('https://site.test',path,lambda *a:{'ready':False}))
            self.assertEqual(json.loads(path.read_text())['max_nodes'],1000)
    def test_signed_config_is_persisted_without_auth_material(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'config.json'
            self.assertTrue(control_client.fetch_config('https://site.test',path,lambda *a:{'ready':True,'config':{'max_nodes':1000,'refresh_request':123}}))
            self.assertEqual(json.loads(path.read_text())['refresh_request'],123)
    def test_server_cleanup_uses_snapshot_operations_and_retries_conflict(self):
        calls=[];operations=[{'slot':9,'config_hash':'x'}]
        def request(*args):
            calls.append(args)
            if len(calls)==1:raise urllib.error.HTTPError('',409,'Conflict',{},None)
            return {'ready':True,'removed':1}
        self.assertEqual(control_client.clean_sources('https://site.test',operations,'BEIMUX/vpn-radar',request),1)
        self.assertEqual(calls[-1][-1],{'operations':operations})
    def test_manual_request_runs_even_when_automatic_refresh_disabled(self):
        now=datetime.now(timezone.utc)
        self.assertTrue(schedule.is_due({'refresh_enabled':False,'refresh_request':2},{'last_request':1},now,'schedule'))
        self.assertFalse(schedule.is_due({'refresh_enabled':False,'refresh_request':2},{'last_request':2},now,'schedule'))
