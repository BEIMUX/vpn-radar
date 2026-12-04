import unittest
from datetime import datetime,timezone
import relay,schedule


class RelayTests(unittest.TestCase):
    def request(self,wait=5,repo=None,rules=None):
        calls=[]
        def api(path,method='GET',payload=None):
            calls.append((path,method,payload))
            if path==f'/repos/{relay.REPOSITORY}':
                return repo or {'private':False,'full_name':relay.REPOSITORY,'default_branch':'main'}
            if '/environments/' in path:
                return {'protection_rules':rules if rules is not None else [{'type':'wait_timer','wait_timer':wait}]}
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

    def test_private_or_wrong_repository_stops_without_scheduling(self):
        for repo in ({'private':True,'full_name':relay.REPOSITORY,'default_branch':'main'},
                     {'private':False,'full_name':'another/repo','default_branch':'main'},
                     {'private':False,'full_name':relay.REPOSITORY,'default_branch':'development'}):
            calls,api=self.request(repo=repo)
            with self.assertRaises(ValueError):relay.schedule_next({'enabled':True},api)
            self.assertTrue(all(c[1]=='GET' for c in calls))

    def test_missing_short_or_manual_wait_environment_stops_fast_dispatch_loop(self):
        variants=[[],[{'type':'wait_timer','wait_timer':0}],
                  [{'type':'wait_timer','wait_timer':4}],
                  [{'type':'wait_timer','wait_timer':True}],
                  [{'type':'wait_timer','wait_timer':5},{'type':'required_reviewers'}]]
        for rules in variants:
            calls,api=self.request(rules=rules)
            with self.assertRaises(ValueError):relay.schedule_next({'enabled':True},api)
            self.assertTrue(all(c[1]=='GET' for c in calls))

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

    def test_only_relay_has_actions_write_and_no_workflow_sleeps(self):
        import yaml
        from pathlib import Path
        workflow=yaml.safe_load((Path(__file__).resolve().parents[1]/'.github/workflows/check.yml').read_text())
        self.assertEqual(workflow['jobs']['continue-scheduler']['permissions'],{'contents':'read','actions':'write'})
        self.assertEqual(workflow['permissions'],{'contents':'read'})
        for job in workflow['jobs'].values():
            self.assertEqual(job['runs-on'],'ubuntu-24.04')
            self.assertNotIn('sleep ',str(job.get('steps',[])))
        self.assertIn('radar-schedule-delay',workflow['jobs']['due']['environment']['name'])
