import unittest
from datetime import datetime,timezone
import relay,schedule


class RelayTests(unittest.TestCase):
    def request(self,repo=None):
        calls=[]
        def api(path,method='GET',payload=None):
            calls.append((path,method,payload))
            if path==f'/repos/{relay.REPOSITORY}':
                return repo or {'private':False,'full_name':relay.REPOSITORY,'default_branch':'main'}
            if '/runs?' in path:return {'workflow_runs':[]}
        return calls,api

    def test_relay_dispatches_exactly_one_delayed_tick_with_only_repository_job_token(self):
        calls,api=self.request()
        self.assertTrue(relay.schedule_next({'enabled':True},api))
        self.assertEqual(calls[-1],('/repos/BEIMUX/vpn-radar/actions/workflows/check.yml/dispatches','POST',{'ref':'main','inputs':{'timer_tick':True}}))
        self.assertEqual(sum(c[1]=='POST' for c in calls),1)

    def test_disabled_scheduler_never_calls_github(self):
        calls,api=self.request()
        self.assertFalse(relay.schedule_next({'enabled':False},api))
        self.assertEqual(calls,[])

    def test_existing_manual_run_is_not_replaced_by_a_new_timer(self):
        calls,api=self.request()
        def existing(path,method='GET',payload=None):
            if '/runs?' in path:return {'workflow_runs':[{'id':222,'status':'pending'}]}
            return api(path,method,payload)
        self.assertEqual(relay.schedule_next({'enabled':True},existing),'pending')
        self.assertTrue(all(c[1]=='GET' for c in calls))

    def test_private_or_wrong_repository_stops_without_scheduling(self):
        for repo in ({'private':True,'full_name':relay.REPOSITORY,'default_branch':'main'},
                     {'private':False,'full_name':'another/repo','default_branch':'main'},
                     {'private':False,'full_name':relay.REPOSITORY,'default_branch':'development'}):
            calls,api=self.request(repo=repo)
            with self.assertRaises(ValueError):relay.schedule_next({'enabled':True},api)
            self.assertTrue(all(c[1]=='GET' for c in calls))

    def test_incomplete_delay_stops_fast_dispatch_loop(self):
        calls,api=self.request()
        with self.assertRaises(ValueError):relay.schedule_next({'enabled':True},api,timer_tick=True,wait_confirmed=False)
        self.assertTrue(all(c[1]=='GET' for c in calls))
        self.assertTrue(relay.schedule_next({'enabled':True},api,timer_tick=True,wait_confirmed=True))

    def test_tick_waits_five_minutes_in_bounded_intervals_before_reading_queue(self):
        calls,api=self.request();now=[0];sleeps=[]
        def sleep(seconds):
            sleeps.append(seconds);now[0]+=seconds
        self.assertTrue(relay.wait_for_tick({'enabled':True},api,sleep=sleep,clock=lambda:now[0]))
        self.assertEqual(sum(sleeps),300)
        self.assertTrue(all(0<s<=30 for s in sleeps))
        self.assertTrue(all(c[1]=='GET' for c in calls))

    def test_disabled_or_private_tick_does_not_wait(self):
        calls,api=self.request();sleeps=[]
        self.assertFalse(relay.wait_for_tick({'enabled':False},api,sleep=sleeps.append))
        self.assertEqual(calls,[]);self.assertEqual(sleeps,[])
        calls,api=self.request(repo={'private':True})
        with self.assertRaises(ValueError):relay.wait_for_tick({'enabled':True},api,sleep=sleeps.append)
        self.assertEqual(sleeps,[])

    def test_background_tick_obeys_interval_and_does_not_force_a_file_check(self):
        now=datetime.now(timezone.utc)
        config={'refresh_enabled':True,'refresh_hours':2,'refresh_request':123}
        previous={'last_attempt':now.isoformat(),'last_request':123}
        self.assertFalse(schedule.is_due(config,previous,now,'timer'))
        self.assertTrue(schedule.is_due({**config,'refresh_request':124},previous,now,'timer'))
        self.assertTrue(schedule.is_due({**config,'refresh_enabled':False,'refresh_request':124},previous,now,'timer'))
        self.assertFalse(schedule.is_due({**config,'refresh_enabled':False},previous,now,'timer'))
        self.assertTrue(schedule.is_due(config,previous,now,'workflow_dispatch'))

    def test_github_token_cannot_target_another_repository(self):
        with self.assertRaises(ValueError):relay.github_request('/repos/another/repo')

    def test_only_relay_has_actions_write_and_all_jobs_use_standard_free_runners(self):
        import yaml
        from pathlib import Path
        workflow=yaml.safe_load((Path(__file__).resolve().parents[1]/'.github/workflows/check.yml').read_text())
        self.assertEqual(workflow['jobs']['continue-scheduler']['permissions'],{'contents':'read','actions':'write'})
        self.assertEqual(workflow['permissions'],{'contents':'read'})
        for job in workflow['jobs'].values():
            self.assertEqual(job['runs-on'],'ubuntu-24.04')
        due=workflow['jobs']['due'];wait=next(s for s in due['steps'] if s.get('id')=='cooldown')
        self.assertEqual(wait['if'],'inputs.timer_tick')
        self.assertEqual(wait['run'],'python3 relay.py --wait')
        self.assertIn('steps.cooldown.outputs.waited',due['outputs']['waited'])
        self.assertGreaterEqual(due['timeout-minutes'],6)
