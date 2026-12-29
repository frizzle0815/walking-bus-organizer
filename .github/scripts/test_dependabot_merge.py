"""Die Freigaberegeln ohne GitHub-Zugriff testen."""

import os
import unittest
from unittest.mock import patch

from dependabot_merge import merge_update, minor_or_patch


class UpdateTests(unittest.TestCase):
    def test_patch_minor_and_groups(self):
        self.assertTrue(minor_or_patch('Flask==3.1.3', 'Flask==3.1.4'))
        self.assertTrue(minor_or_patch('Flask==3.1.3\nredis==8.1.0', 'Flask==3.2.0\nredis==8.1.1'))

    def test_manual_review(self):
        for update in ['Flask==4.0.0', 'Flask==3.1.1', 'Flask==3.2.0rc1', 'Flask==3.1.3',
                       'Flask>=3.1.4', 'Flask==3.1.4\nredis==8.1.1', 'Other==3.1.4',
                       'Flask==3.1.4; python_version < "3.11"']:
            with self.subTest(update=update):
                self.assertFalse(minor_or_patch('Flask==3.1.3', update))
        self.assertFalse(minor_or_patch('Flask==3.1.3\nredis==8.1.0', 'Flask==3.2.0\nredis==9.0.0'))

    def setUp(self):
        branch = 'dependabot/pip/group'
        self.event = {
            'repository': {'id': 42, 'default_branch': 'main', 'full_name': 'test/repo'},
            'workflow_run': {'head_sha': 'new', 'head_branch': branch, 'pull_requests': [
                {'number': 7, 'head': {'sha': 'new'}, 'base': {'sha': 'old'}}
            ]},
        }
        self.pr = {
            'user': {'login': 'dependabot[bot]'}, 'state': 'open', 'draft': False, 'changed_files': 1,
            'head': {'repo': {'id': 42}, 'ref': branch, 'sha': 'new'},
            'base': {'ref': 'main', 'sha': 'old'},
        }
        self.files = [{'filename': 'requirements.txt', 'status': 'modified'}]
        self.main = {'commit': {'sha': 'old'}}

    def check_merge(self, allowed):
        with patch.dict(os.environ, GITHUB_SHA='old'), \
                patch('dependabot_merge.api', side_effect=[self.pr, self.files, self.main, {'merged': True}]) as api, \
                patch('dependabot_merge.requirements', side_effect=['Flask==3.1.3', 'Flask==3.2.0']), \
                patch('dependabot_merge.subprocess.run') as dispatch:
            self.assertEqual(merge_update(self.event), allowed)
            if allowed:
                api.assert_called_with('pulls/7/merge', '-X', 'PUT', '-f', 'sha=new', '-f', 'merge_method=squash')
                dispatch.assert_called_once_with(['gh', 'workflow', 'run', 'publish-images.yml',
                                                  '--repo', 'test/repo', '--ref', 'main'], check=True)
            else:
                self.assertFalse(any('PUT' in call.args for call in api.call_args_list))
                dispatch.assert_not_called()

    def test_merge_and_rebuild(self):
        self.check_merge(True)

    def test_wrong_author_or_file(self):
        with patch.dict(self.pr['user'], login='alice'):
            self.check_merge(False)
        with patch.dict(self.pr, changed_files=2):
            self.check_merge(False)
        with patch.dict(self.files[0], filename='Dockerfile'):
            self.check_merge(False)

    def test_stale_test_results(self):
        with patch.dict(self.pr['head'], sha='newer'):
            self.check_merge(False)
        with patch.dict(self.pr['base'], sha='other'):
            self.check_merge(False)
        self.main['commit']['sha'] = 'other'
        self.check_merge(False)
