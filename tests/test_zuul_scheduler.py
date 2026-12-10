# Verify Wikimedia Zuul scheduler functionalities
#
# Copyright (c) 2014 - Antoine "hashar" Musso
# Copyright (c) 2014 - Wikimedia Foundation Inc.

import ConfigParser
import re
import shutil
import tempfile
import imp
import os
import unittest

import zuul.scheduler
from zuul.scheduler import ReconfigureEvent
from zuul.reporter.gerrit import GerritReporter
import zuul.model

from zuul.connection import BaseConnection
from zuul.connection.gerrit import GerritConnection

from fakes import FakeJob

parameter_functions_py = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    '../zuul/parameter_functions.py')
imp.load_source('zuul_config', parameter_functions_py)
import zuul_config


MEDIAWIKI_VERSIONS = {
    'WMF': {
        'branch': 'wmf/1.35.0-wmf.20',
        'pipeline-suffix': 'wmf',
    },
    'WMF_pretest': {
        'branch': 'wmf/branch_cut_pretest',
        'pipeline-suffix': 'wmf',
    },
    'WMF_next': {
        'branch': 'wmf/next',
        'pipeline-suffix': 'wmf',
    },
    'Fundraising 1.43': {
        'branch': 'fundraising/REL1_43',
        'pipeline-suffix': 'fundraising-1_43',
    },
    'Fundraising 1.47': {
        'branch': 'fundraising/REL1_47',
        'pipeline-suffix': 'fundraising-1_47',
    },
    'Release 1.43': {
        'branch': 'REL1_43',
        'pipeline-suffix': '1_43',
    },
    'Release 1.45': {
        'branch': 'REL1_45',
        'pipeline-suffix': '1_45',
    },
    'Release 1.46': {
        'branch': 'REL1_46',
        'pipeline-suffix': '1_46',
    },
    'Release 1.47': {
        'branch': 'REL1_47',
        'pipeline-suffix': '1_47',
    },
}


class FakeConnection(BaseConnection):
    """
    Simulate a Zuul connection
    """

    def __init__(self, connection_name, connection_config):
        super(FakeConnection, self).__init__(connection_name,
                                             connection_config)
        self.driver_name = connection_name


class TestZuulScheduler(unittest.TestCase):

    sched = None

    @classmethod
    def setUpClass(cls):
        # Craft our own zuul.conf
        wmf_zuul_layout = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '../zuul/layout.yaml')
        cfg = ConfigParser.ConfigParser()
        cfg.add_section('zuul')
        cfg.set('zuul', 'layout_config', wmf_zuul_layout)

        cls.state_dir = tempfile.mkdtemp()
        cfg.set('zuul', 'state_dir', cls.state_dir)

        # Reporters and Triggers are registered by zuul-server, not the
        # Scheduler class:
        cls.sched = zuul.scheduler.Scheduler(cfg)
        cls.sched.registerConnections({
            'gerrit': FakeConnection('gerrit', {})
        })
        cls.sched._doReconfigureEvent(ReconfigureEvent(cfg))

    @classmethod
    def tearDownClass(cls):
        cls.sched.exit()
        if cls.state_dir:
            shutil.rmtree(cls.state_dir)

    # Helpers

    def getPipeline(self, name):
        """Return the Pipeline object for name"""
        pipeline = self.sched.layout.pipelines.get(name)
        if pipeline is None:
            raise Exception("No such pipeline: %s" % name)
        return pipeline

    def getPipelines(self):
        """Returns all pipeline objects"""
        return self.sched.layout.pipelines.values()

    def getPipelineProjects(self, pipeline_name):
        """Returns Projects object for given pipeline"""
        return self.getPipeline(pipeline_name).getProjects()

    def getPipelineProjectsNames(self, pipeline_name):
        """Returns name of projects for a given pipeline"""
        return [p.name for p in self.getPipeline(pipeline_name).getProjects()]

    def getProjectDef(self, project):
        """Returns pipelines and their jobs for a given project"""
        ret = {}
        for pipeline in self.sched.layout.pipelines.values():

            if project not in [pj.name for pj in pipeline.getProjects()]:
                continue

            tree = [t for (p, t) in pipeline.job_trees.iteritems()
                    if p.name == project]
            ret[pipeline.name] = [job.name for job in tree[0].getJobs()]
        return ret

    def getProjectsDefs(self):
        """Map projects, pipelines and their jobs (as strings, not objects)"""
        ret = {}
        for pipeline in self.sched.layout.pipelines.values():
            for (project, tree) in pipeline.job_trees.iteritems():
                ret.setdefault(project.name, {})[pipeline.name] = \
                    [job.name for job in tree.getJobs()]
        return ret

    def getJob(self, project, pipeline, job):
        """
        project: Gerrit project name
        pipeline: Zuul pipeline
        job: Job name to fetch for that project/pipeline
        """
        job_tree = [
            t for (p, t) in
            self.getPipeline(pipeline).job_trees.iteritems()
            if p.name == project][0]

        try:
            job = [
                j for j in job_tree.getJobs()
                if j.name == job][0]
        except IndexError:
            raise Exception('No such job %s for %s in pipeline %s' % (
                job, project, pipeline))

        return job

    def test_only_voting_jobs_in_gate(self):
        gate = self.getPipeline('gate-and-submit')
        non_voting = {}
        for gated_project in gate.getProjects():
            for job in gate.getJobTree(gated_project).getJobs():
                if not job.voting:
                    non_voting.setdefault(
                        gated_project.name, []
                    ).append(job.name)
        self.longMessage = True
        self.maxDiff = None
        self.assertDictEqual(
            {}, non_voting,
            'non voting jobs are not allowed in gate-and-submit')

    def getProjectsPipelines(self):
        """Map of projects -> pipelines names"""
        projects_pipelines = {}
        for pipeline in self.getPipelines():
            for project in self.getPipelineProjectsNames(pipeline.name):
                projects_pipelines.setdefault(project, []) \
                                  .append(pipeline.name)
        return projects_pipelines

    # Tests

    def assertProjectHasComposerValidate(self, name, definition, pipeline):
        # composer-validate-package
        # composer-test-*
        # mediawiki-composer-*
        if pipeline in ['experimental', 'gate-and-submit-l10n']:
            return
        self.assertTrue(
            any([job for job in definition
                 if (
                     job.startswith(('composer', 'mediawiki-composer'))
                     # BlueSpice extensions are allowed to just have 'noop'
                     or job.startswith('noop')
                     or job.startswith('quibble-')
                 )]),
            'Project %s pipeline %s must have either '
            'composer-validate or a composer-* job, '
            'has: %s'
            % (name, pipeline, definition))

    def assertProjectHasPhplint(self, name, definition, pipeline):
        if pipeline in ['experimental', 'gate-and-submit-l10n']:
            return
        self.assertTrue(
            any([job for job in definition
                 if job.startswith('quibble-')
                # BlueSpice extensions are allowed to just have 'noop'
                 or job.startswith('noop')
                 or job.startswith(('composer-', 'mediawiki-composer'))]),
            'Project %s pipeline %s must have either a composer-* job'
            % (name, pipeline))

    def assertProjectHasSkinTests(self, name, definition, pipeline):
        if pipeline != 'test':
            return
        self.assertTrue(
            any([job for job in definition
                 if job.startswith('quibble-')]),
            'Project %s pipeline %s must have job '
            'starting with quibble-'
            % (name, pipeline)
            )

    def assertProjectHasNoExtensionTests(self, name, definition, pipeline):
        self.longMessage = True
        self.assertEqual(
            [],
            [job for job in definition if 'testextension' in job],
            'Project %s pipeline %s cannot have "testextension" jobs'
            % (name, pipeline)
        )

    def assertProjectHasVotingPHP85(self, name, definition, pipeline):
        if pipeline != 'gate-and-submit':
            return
        self.assertTrue(
            any([job for job in definition
                 if 'quibble' in job and 'php85' in job]),
            'Project %s pipeline %s must have quibble job for PHP 8.5'
            % (name, pipeline)
            )

    def assertQuibbleHasNpmTest(self, name, definition, pipeline):
        if pipeline != 'experimental':
            return
        has_quibble = any([job for job in definition if 'quibble' in job])
        has_npm_test = any([job for job in definition if 'npm-node-6' in job])
        self.assertEqual(has_npm_test, has_quibble,
                         'Project %s pipeline %s must have both a quibble and '
                         'npm job' % (name, pipeline))

    def assertProjectHasI18nChecker(self, name, definition, pipeline):
        if pipeline != 'gate-and-submit-l10n':
            return
        self.assertTrue(
            any([job for job in definition
                 if 'mediawiki-i18n-check' == job]),
            'Project %s pipeline %s must have job mediawiki-i18n-check'
            % (name, pipeline)
            )

    def test_repos_have_required_jobs(self):
        repos = {
            r'mediawiki/core$': [
                self.assertProjectHasComposerValidate,
                self.assertProjectHasPhplint,
                self.assertProjectHasVotingPHP85,
                self.assertProjectHasI18nChecker,
            ],
            r'mediawiki/extensions/\w+$': [
                self.assertProjectHasComposerValidate,
                self.assertProjectHasPhplint,
                self.assertProjectHasI18nChecker,
            ],
            r'mediawiki/skins/': [
                self.assertProjectHasComposerValidate,
                self.assertProjectHasPhplint,
                self.assertProjectHasSkinTests,
                self.assertProjectHasNoExtensionTests,
                self.assertProjectHasI18nChecker,
            ],
            r'mediawiki/vendor$': [
                self.assertProjectHasComposerValidate,
                self.assertProjectHasPhplint,
                self.assertProjectHasI18nChecker,
            ],
        }

        # Pre compile above regular expressions
        repos_compiled = {}
        for (regex, assertions) in repos.iteritems():
            repos_compiled[re.compile(regex)] = assertions
        del repos

        # Dict of projects -> assertions
        mediawiki_projects = {}
        for project_name in self.getProjectsPipelines().keys():
            project_assertions = None
            for regex_compiled, assertions in repos_compiled.items():
                if regex_compiled.match(project_name):
                    project_assertions = assertions
                    break
            # Project did not match
            if project_assertions is None:
                continue
            mediawiki_projects[project_name] = assertions

        all_defs = self.getProjectsDefs()
        for (project_name, assertions) in mediawiki_projects.iteritems():

            project_def = all_defs[project_name]

            # If the project is archived, skip it
            if 'gate-and-submit' in project_def:
                gate_jobs = project_def['gate-and-submit']
                if 'fail-archived-repositories' in gate_jobs:
                    continue

            # Pipelines that must be set
            requirements = {'gate-and-submit', 'experimental'}
            for default_requirement in [
                    'test', 'gate-and-submit-l10n']:
                requirements.add(default_requirement)
                self.assertIn(default_requirement, project_def.keys(),
                              'Project %s must have a %s pipeline'
                              % (project_name, default_requirement))

            # Validate the pipeline has the proper jobs
            for req_pipeline in requirements:
                for func in assertions:
                    func(project_name,
                         project_def.get(req_pipeline, []), req_pipeline)

        return

    def test_projects_have_pipeline_gate_and_submit(self):
        lacks_gate = []
        for (project, pipelines) in self.getProjectsPipelines().iteritems():
            if(
                'gate-and-submit' in pipelines
                # Zuul account cant merge for ops:
                or project.startswith('operations/')
                # Weird edge cases:
                or project in [
                    'integration/zuul',
                    # Only touched by l10n-bot T321350
                    'phabricator/translations',
                    ]
                # Some repos just have experimental:
                or pipelines == ['experimental']
            ):
                continue
            lacks_gate.append(project)

        self.maxDiff = None
        self.assertEqual([], sorted(lacks_gate))

    def assertPipelinesDoNotOverlap(self, pipeline_name_1, pipeline_name_2,
                                    msg=None):
        first = set(self.getPipelineProjectsNames(pipeline_name_1))
        second = set(self.getPipelineProjectsNames(pipeline_name_2))

        self.longMessage = True
        self.maxDiff = None
        self.assertEqual(set(), first & second, msg)

    def test_post_on_ref_update(self):
        manager = self.getPipeline('post').manager

        change = zuul.model.Change('mediawiki/core')

        event = zuul.model.TriggerEvent()
        event.type = 'ref-updated'
        event.ref = 'refs/heads/wmf/1.29.0-wmf.20'

        self.assertTrue(manager.eventMatches(event, change))

    def test_no_post_on_ref_tag_update(self):
        manager = self.getPipeline('post').manager

        change = zuul.model.Change('mediawiki/core')

        event = zuul.model.TriggerEvent()
        event.type = 'ref-updated'
        event.ref = 'refs/tags/wmf/1.29.0-wmf.20'

        self.assertFalse(manager.eventMatches(event, change))

    def test_testpipelines(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')

        event = zuul.model.TriggerEvent()
        event.type = 'patchset-created'
        event.account = {'email': 'anonymous@wikimedia.org'}

        for (desc, config) in MEDIAWIKI_VERSIONS.iteritems():
            pipeline = 'test-%s' % config['pipeline-suffix']
            manager = self.getPipeline(pipeline).manager

            change.branch = config['branch']
            event.branch = change.branch

            self.assertTrue(
                manager.eventMatches(event, change),
                '%s pipeline accepts changes to %s branch' % (
                    pipeline, config['branch']))
            self.assertFalse(
                test_manager.eventMatches(event, change),
                'test pipeline rejects changes to %s branch' % (
                    config['branch']))

            change.branch = 'master'
            event.branch = change.branch

            self.assertFalse(
                manager.eventMatches(event, change),
                '%s pipeline rejects changes to master branch' % pipeline)
            self.assertTrue(
                test_manager.eventMatches(event, change),
                'test pipeline accepts changes to master branch')

    def test_gate_and_submit_wmf(self):
        gs_wmf_manager = self.getPipeline('gate-and-submit-wmf').manager
        gs_manager = self.getPipeline('gate-and-submit').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'wmf/1.29.0-wmf.20'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Code-Review+2'
        event.branch = change.branch
        event.approvals = [{
            'description': 'Code-Review', 'type': 'CRVW', 'value': '2'}]

        self.assertTrue(gs_wmf_manager.eventMatches(event, change))
        self.assertFalse(gs_manager.eventMatches(event, change))

    def test_projects_have_both_associated_pipelines(self):

        errors = []
        for (project, pipelines) in sorted(self.getProjectsDefs().iteritems()):
            for (desc, config) in MEDIAWIKI_VERSIONS.iteritems():
                try:
                    test_pipeline = 'test-%s' % config['pipeline-suffix']
                    gate_pipeline = 'gate-and-submit-%s' % (
                        config['pipeline-suffix'])
                    if test_pipeline in pipelines:
                        self.assertIn(
                            gate_pipeline, pipelines,
                            '%s must have "%s" pipeline since it has "%s"' % (
                                project, gate_pipeline, test_pipeline)
                        )
                    if gate_pipeline in pipelines:
                        self.assertIn(
                            test_pipeline, pipelines,
                            '%s must have "%s" since it has "%s"' % (
                                project, test_pipeline, gate_pipeline)
                        )
                except AssertionError, e:
                    errors.append(str(e))

        self.maxDiff = None
        self.assertListEqual([], errors)

    def test_recheck_comment_trusted_user(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1:\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_comment_untrusted_user(self):
        test_manager = self.getPipeline('test').manager
        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1:\n\nrecheck'
        event.account = {'email': 'untrusted@example.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_comment_untrusted_user_with_code_review(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: -Code-Review\n\nrecheck'
        event.account = {'email': 'untrusted@example.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_with_code_review_vote_removed(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: -Code-Review\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_with_verified_vote_removed(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: -Verified\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_with_code_review_vote_plus_one(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Code-Review+1\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_with_code_review_vote_plus_two(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Code-Review+2\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_with_code_review_vote_minus_one(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Code-Review-1\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_with_code_review_vote_minus_two(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Code-Review-2\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_with_verified_vote_minus_two(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Verified-2\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_with_verified_vote_minus_one(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Verified-1\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_with_verified_vote_plus_one(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Verified+1\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_with_verified_vote_plus_2(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Verified+2\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_with_inline_comment(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1:\n\n(1 comment)\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_with_inline_comment_changed_review(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: Code-Review+1\n\n(1 comment)\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_with_inline_comment_removed_review(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.comment = 'Patch Set 1: -Code-Review\n\n(2 comments)\n\nrecheck'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_comment_trusted_user_extra_comment_1(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        extra_comment = 'recheck because CI failed due to Txxxxxx'
        event.comment = 'Patch Set 1:\n\n' + extra_comment
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_comment_trusted_user_extra_comment_2(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        extra_comment = 'recheck \u2013 Jenkins failure looks unrelated'
        event.comment = 'Patch Set 1:\n\n' + extra_comment
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_comment_trusted_user_extra_comment_3(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        extra_comment = 'recheck, is it still failing?'
        event.comment = 'Patch Set 1:\n\n' + extra_comment
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertTrue(test_manager.eventMatches(event, change))

    def test_recheck_comment_trusted_user_recheck_buried_in_comment_1(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        extra_comment = "let's wait a bit before recheck, Zuul looks busy"
        event.comment = 'Patch Set 1:\n\n' + extra_comment
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_recheck_comment_trusted_user_recheck_buried_in_comment_2(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        extra_comment = 'a recheck will not help here, you need to fix this'
        event.comment = 'Patch Set 1:\n\n' + extra_comment
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(event, change))

    def test_pipelines_trustiness(self):
        test_manager = self.getPipeline('test').manager
        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        # Untrusted user
        untrusted_event = zuul.model.TriggerEvent()
        untrusted_event.type = 'patchset-created'
        untrusted_event.account = {'email': 'untrusted@example.org'}
        untrusted_event.branch = change.branch
        self.assertFalse(test_manager.eventMatches(untrusted_event, change))

        # Trusted user
        trusted_event = zuul.model.TriggerEvent()
        trusted_event.type = 'patchset-created'
        trusted_event.account = {'email': 'jdoe@wikimedia.org'}
        trusted_event.branch = change.branch
        self.assertTrue(test_manager.eventMatches(trusted_event, change))

    def test_rake_docker_files_filters(self):
        # FIXME: should be more generic
        jobs_tree = [t for (p, t) in
                     self.getPipeline('test').job_trees.iteritems()
                     if p.name == 'mediawiki/ruby/api'][0]
        rake_docker_job = [j for j in jobs_tree.getJobs()
                           if j.name.endswith('rake')][0]

        def change_with_files(files):
            change = zuul.model.Change('mediawiki/ruby/api')
            change.branch = 'master'
            change.files.extend(files)
            return change

        cases = [
            (True, ['rakefile']),
            (True, ['tests/browser/Rakefile']),
            (True, ['foo/task.rb']),
            (True, ['module/spec/foo']),
            (True, ['Gemfile.lock']),
            (True, ['mediawiki_api.gemspec']),

            (False, ['foo.php']),
        ]
        errors = []
        for (expect, files) in cases:
            change = change_with_files(files)
            try:
                if expect:
                    self.assertTrue(
                        rake_docker_job.changeMatches(change),
                        'rake should run with files: %s' % files)
                else:
                    self.assertFalse(
                        rake_docker_job.changeMatches(change),
                        'rake should NOT run with files: %s' % files)
            except AssertionError, e:
                errors.append(str(e))

        self.assertListEqual([], errors)

    def test_debian_glue_triggers_for_debian_directory_changes(self):
        job = self.getJob('operations/debs/jenkins-debian-glue',
                          'test', 'debian-glue')

        change = zuul.model.Change('operations/debs/jenkins-debian-glue')
        change.files.extend(['debian/changelog'])

        self.assertTrue(job.changeMatches(change))

    def test_debian_glue_filtered_for_non_debian_changes(self):
        job = self.getJob('operations/debs/jenkins-debian-glue',
                          'test', 'debian-glue')

        change = zuul.model.Change('operations/debs/jenkins-debian-glue')
        change.files.extend(['README'])

        self.assertFalse(job.changeMatches(change))

    def test_l10nbot_patchets_are_ignored(self):
        test_manager = self.getPipeline('test').manager
        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'

        l10n_event = zuul.model.TriggerEvent()
        l10n_event.type = 'patchset-created'
        l10n_event.account = {'email': 'l10n-bot@translatewiki.net'}
        l10n_event.branch = change.branch

        self.assertFalse(test_manager.eventMatches(l10n_event, change),
                         'l10-bot should not enter %s pipeline' %
                         test_manager.pipeline.name)

    # Currently failing since we're ignoring l10n-bot until we can fix
    # issues with CI being overloaded (T91707)
    @unittest.expectedFailure
    def test_l10nbot_allowed_in_gate_and_submit(self):
        gate = self.getPipeline('gate-and-submit').manager
        change = zuul.model.Change('mediawiki/core')

        l10n_event = zuul.model.TriggerEvent()
        l10n_event.type = 'comment-added'
        l10n_event.account = {'email': 'l10n-bot@translatewiki.net'}
        l10n_event.approvals = [{'type': 'Code-Review',
                                 'description': 'Code Review',
                                 'value': '2',
                                 'by': {'email': 'l10n-bot@translatewiki.net'},
                                 }]

        self.assertTrue(gate.eventMatches(l10n_event, change))

    def test_trusted_cr_vote_tests_untested_change(self):
        test_manager = self.getPipeline('test').manager

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'
        change.approvals = [
            {'description': 'Verified',
             'type': 'VRFY',
             'value': '1',
             'by': {'username': 'jenkins-bot'},
             },
            {'description': 'Code-Review',
             'type': 'CRVW',
             'value': '1',
             'by': {'email': 'jdoe@wikimedia.org'},
             },
        ]

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.account = {'email': 'untrusted@example.org'}
        event.approvals = [
            {'description': 'Code-Review',
             'type': 'CRVW',
             'value': '1',
             'by': {'email': 'unstrusted@example.org'},
             },
        ]
        event.branch = change.branch
        self.assertFalse(test_manager.eventMatches(event, change))

        event = zuul.model.TriggerEvent()
        event.type = 'comment-added'
        event.account = {'email': 'jdoe@wikimedia.org'}
        event.approvals = [
            {'description': 'Code-Review',
             'type': 'CRVW',
             'value': '1',
             },
        ]
        event.branch = change.branch
        self.assertTrue(test_manager.eventMatches(event, change))

        change.approvals = [{
            'description': 'Verified',
            'type': 'VRFY',
            'value': '-1',
            'by': {'username': 'jenkins-bot'},
        }]
        self.assertFalse(
            test_manager.eventMatches(event, change),
            'Verified -1 prevents CR+1 from triggering tests'
        )

        change.approvals[0]['value'] = 2
        self.assertFalse(
            test_manager.eventMatches(event, change),
            'Verified +2 prevents CR+1 from triggering tests'
        )

    def test_gated_extensions_lists_are_in_sync(self):
        self.longMessage = True

        # Variables come from parameter_functions
        allextensions = set(zuul_config.tarballextensions).union(
            set(zuul_config.gatedextensions))

        # Grab projects having the gate job 'quibble-with-gated-extensions-*'
        gated_in_zuul = set([
            ext_name.split('/')[-1]  # extension basename
            for (ext_name, pipelines) in self.getProjectsDefs().iteritems()
            if (ext_name.startswith('mediawiki/extensions/')
                or ext_name.startswith('mediawiki/services/'))
            and 'quibble-with-gated-extensions-vendor-mysql-php85'
                in pipelines.get('test', {})
        ])

        self.assertSetEqual(
            gated_in_zuul, allextensions,
            msg='Zuul projects triggering gate jobs (first set) and '
            'dependencies list in zuul/parameter_functions.py (second set) '
            'must be equals.\n'
            'In Zuul: apply the template extension-gate\n'
            'In JJB: add extension to "gatedextensions"')

    def test_gated_extensions_for_wikibase_selenium(self):
        self.longMessage = True

        job = FakeJob('quibble-with-Wikibase-extensions-browser-tests-only-x-y')
        params = {
            'ZUUL_PROJECT': 'mediawiki/extensions/Wikibase',
            'ZUUL_BRANCH': 'master',
        }
        zuul_config.set_parameters(None, job, params)
        injected_deps = set(params['EXT_DEPENDENCIES'].split('\\n'))
        self.assertIn('mediawiki/extensions/UniversalLanguageSelector',
                      injected_deps)

        gated_in_zuul = set([
            ext_name
            # FIXME We could parse the Zuul layout looking up for
            # wikibase-selenium-gate job template.
            for (ext_name, pipelines) in self.getProjectsDefs().iteritems()
            if ext_name.startswith('mediawiki/')
            and 'quibble-with-Wikibase-extensions-browser-tests-only-vendor-php85' \
                in pipelines.get('test', {})
        ])

        # Cloned by Quibble regardless of injected dependencies
        built_in_deps = (
            'mediawiki/core',
            'mediawiki/vendor',
            'mediawiki/skins/Vector',
        )

        self.assertSetEqual(
            gated_in_zuul, injected_deps.union(built_in_deps),
            msg='Zuul projects triggering Wikibase Selenium jobs (first set) '
                'and dependency list in zuul/parameter_functions.py (2nd set) '
                'must be equals.\n'
                'In Zuul layout: apply the template wikibase-selenium-gate\n'
                'In Zuul parameter function add the missing repo')

    def test_gated_extensions_for_growth_experiments_selenium(self):
        self.longMessage = True

        job = FakeJob(
            'quibble-with-GrowthExperiments-extensions-browser-tests-only-x-y')
        params = {
            'ZUUL_PROJECT': 'mediawiki/extensions/GrowthExperiments',
            'ZUUL_BRANCH': 'master',
        }
        zuul_config.set_parameters(None, job, params)
        injected_deps = set(params['EXT_DEPENDENCIES'].split('\\n'))
        self.assertIn('mediawiki/extensions/CommunityConfiguration',
                      injected_deps)

        gated_in_zuul = set([
            ext_name
            # FIXME We could parse the Zuul layout looking up for
            # growth-experiments-selenium-gate job template.
            for (ext_name, pipelines) in self.getProjectsDefs().iteritems()
            if ext_name.startswith('mediawiki/')
            and 'quibble-with-GrowthExperiments-extensions-browser-tests-only-vendor-php85' \
                in pipelines.get('test', {})
        ])

        # Cloned by Quibble regardless of injected dependencies
        built_in_deps = (
            'mediawiki/core',
            'mediawiki/vendor',
            'mediawiki/skins/Vector',
        )

        self.assertSetEqual(
            gated_in_zuul, injected_deps.union(built_in_deps),
            msg='Zuul projects triggering GrowthExperiments cypress jobs (first set) '
                'and dependency list in zuul/parameter_functions.py (2nd set) '
                'must be equal.\n'
                'In Zuul layout: apply the template growth-experiments-selenium-gate\n'
                'In Zuul parameter function add the missing repo')

    def test_pipelines_have_report_action_to_gerrit(self):
        not_reporting = ['post', 'publish', 'codehealth']
        required_actions = ['success', 'failure']
        reporting_pipelines = [
            p for p in self.getPipelines()
            if p.name not in not_reporting]

        for pipeline in reporting_pipelines:
            for action in required_actions:
                reporters = pipeline.__getattribute__(action + '_actions')
                self.assertTrue(
                    # At least one reporter is to Gerrit
                    any([isinstance(reporter, GerritReporter)
                         for reporter in reporters]
                        ),
                    'Pipeline %s must have a GerritReporter on %s got %s' % (
                        pipeline.name, action, reporters)
                )

    # Gerrit review command tends to change between release
    #
    # The Zuul layout configuration must not vote on a closed change.
    # T153737
    def test_postmerge_gerrit_review_command(self):
        pipe = self.getPipeline('postmerge')
        # Pick the first Gerrit success reporter
        gerrit_reporter = [r for r in pipe.success_actions
                           if isinstance(r, GerritReporter)][0]

        # There is no verified/code-review configured:
        self.assertEquals(
            {'tag': 'autogenerated:ci-postmerge'},
            gerrit_reporter.reporter_config)

        gerrit = GerritConnection('fake_gerrit',
                                  {'server': 'localhost', 'user': 'john'})
        # Fake ssh (stdout, stderr) so the command is returned by review()
        gerrit._ssh = lambda x: ['', x]
        cmd = gerrit.review('some/project', '12345,42', 'hello world',
                            gerrit_reporter.reporter_config)
        self.longMessage = True
        self.assertEquals(
            ('gerrit review '
             '--project some/project '
             '--message "hello world" '
             '--tag autogenerated:ci-postmerge 12345,42'
             ),
            cmd,
            'gerrit review command does not match Gerrit 2.13 expectation: %s')

    # We tag our messages in Gerrit for easy filtering out - T48148
    def test_all_gerrit_reporters_use_tagged_comment(self):
        gerrit = GerritConnection('fake_gerrit',
                                  {'server': 'localhost', 'user': 'jane'})
        # Fake ssh (stdout, stderr) so the command is returned by review()
        gerrit._ssh = lambda x: ['', x]

        errors = []
        for pipeline in self.getPipelines():

            tag_suffix = pipeline.name

            # Map some other more specific pipelines
            if pipeline.name.startswith('test-'):
                # eg 'test-prio', 'test-fundraising-1_43'
                tag_suffix = 'test'
            elif pipeline.name.startswith('gate-and-submit-'):
                tag_suffix = 'gate-and-submit'
            elif pipeline.name.startswith('puppet-'):
                tag_suffix = 'puppet'

            expected_tag = 'autogenerated:ci-%s' % tag_suffix

            for action in self.sched._reporter_actions.values():
                # Note: when unset:
                # merge-failure action defaults to failure action
                # disabled action defaults to success action
                for reporter in [r for r in getattr(pipeline, action, [])
                                 if isinstance(r, GerritReporter)]:
                    cmd = gerrit.review(
                        'some/project', '12345,42',
                        '%s action on %s pipeline' % (action, pipeline.name),
                        reporter.reporter_config)
                    try:
                        self.assertIn(
                            ' --tag %s ' % expected_tag, cmd,
                            'Pipeline %s action %s must use '
                            'tag: %s' % (
                                pipeline.name, action, expected_tag))
                    except AssertionError as e:
                        errors.append(str(e))

        self.maxDiff = None
        self.assertListEqual([], errors)

    def test_gate_has_a_mediawiki_queue(self):
        gate = self.getPipeline('gate-and-submit')
        queue_names = [q.name for q in gate.queues]
        self.assertIn(
            'mediawiki', queue_names,
            'gate-and-submit must have a queue named "mediawiki"')

    def test_only_mediawiki_projects_in_mediawiki_gate(self):

        def _mw_filter(zuul_project, is_mw):
            p_name = zuul_project.name
            if (
                p_name.startswith('mediawiki/extensions/')
                or p_name.startswith('mediawiki/skins/')
                or p_name == 'mediawiki/services/parsoid'
                or p_name == 'mediawiki/vendor'
                or p_name == 'mediawiki/core'
                or p_name == 'data-values/value-view'
            ):
                return is_mw
            return not is_mw

        def isMediaWiki(zuul_project):
            return _mw_filter(zuul_project, is_mw=True)

        def isNotMediaWiki(zuul_project):
            return _mw_filter(zuul_project, is_mw=False)

        gate = self.getPipeline('gate-and-submit')
        mw_queue = [q for q in gate.queues if q.name == 'mediawiki'][0]

        # Gather a set of jobs for MediaWiki repositories as defined in the
        # layout, ie before the projects are merged in the change queue.
        mw_defined_jobs = set()
        for project in filter(isMediaWiki, mw_queue.projects):
            mw_defined_jobs.update([
                j.name for j in gate.getJobTree(project).getJobs()
                ])

        # noop job does not merge queues on Wikimedia setup
        # https://review.openstack.org/#/c/361505/2
        mw_defined_jobs.discard('noop')

        errors = {}
        # Projects that are not supposed to be in the 'mediawiki' queue. Either
        # because they share a job with a mediawiki repository either directly
        # or transitively.
        unintended = filter(isNotMediaWiki, mw_queue.projects)
        for project in unintended:
            project_jobs = {j.name for j in gate.getJobTree(project).getJobs()}
            unintended_jobs = list(project_jobs.intersection(mw_defined_jobs))
            if unintended_jobs:
                errors[project.name] = unintended_jobs
            # Else project got merged in the change queue transitively, ie
            # because it shares jobs with an other unintended project.

        self.maxDiff = None
        self.longMessage = True
        self.assertDictEqual(
            {}, errors, "\nNon-MediaWiki projects must not have jobs "
                        "in common with the mediawiki queue.")

    def test_mwcore_master_branch_has_expected_values(self):
        expected_test = {
            'mediawiki-core-phan-only-php85': True,
            'quibble-for-mediawiki-core-vendor-mysql-php85': True,
            'quibble-for-mediawiki-core-composertest-only-php85': True,
            'quibble-apitests-only-vendor-php85': True,
            'quibble-for-mediawiki-core-browser-tests-only-vendor-mysql-php85': True,
            'quibble-with-Wikibase-extensions-browser-tests-only-vendor-php85': True,
            'quibble-with-GrowthExperiments-extensions-browser-tests-only-vendor-php85': True,
            'quibble-with-gated-extensions-vendor-mysql-php85': True,
            'quibble-with-gated-extensions-selenium-php85': True,
            'mediawiki-node26': True,
        }
        expected_gate = {
            'mediawiki-core-phan-only-php85': True,
            'quibble-for-mediawiki-core-composer-mysql-php85': True,
            'quibble-for-mediawiki-core-vendor-mysql-php83': True,
            'quibble-for-mediawiki-core-vendor-mysql-php84': True,
            'quibble-for-mediawiki-core-vendor-mysql-php85': True,
            'quibble-for-mediawiki-core-composertest-only-php85': True,
            'quibble-apitests-only-vendor-php85': True,
            'quibble-for-mediawiki-core-browser-tests-only-vendor-mysql-php85': True,
            'quibble-for-mediawiki-core-vendor-sqlite-php85': True,
            'quibble-for-mediawiki-core-vendor-postgres-php85': True,
            'mediawiki-node26': True,
            'quibble-with-Wikibase-extensions-browser-tests-only-vendor-php85': True,
            'quibble-with-GrowthExperiments-extensions-browser-tests-only-vendor-php85': True,
            'quibble-vendor-mysql-php85-phpunit-standalone': True,
            'quibble-with-gated-extensions-vendor-mysql-php85': True,
            'quibble-with-gated-extensions-selenium-php85': True,
        }

        change = zuul.model.Change('mediawiki/core')
        change.branch = 'master'
        change.files.extend(['foo.php', 'composer.json'])

        job_tree = [t for (p, t) in
                    self.getPipeline('test').job_trees.iteritems()
                    if p.name == 'mediawiki/core'][0]
        test_jobs = job_tree.getJobs()
        job_tree = [t for (p, t) in
                    self.getPipeline('gate-and-submit').job_trees.iteritems()
                    if p.name == 'mediawiki/core'][0]
        gate_jobs = job_tree.getJobs()

        expected_jobs = {
            'test': set(expected_test),
            'gate-and-submit': set(expected_gate),
        }

        self.maxDiff = None
        self.longMessage = True
        self.assertEqual(
            expected_jobs,
            {
                'test': {j.name for j in test_jobs},
                'gate-and-submit': {j.name for j in gate_jobs}
            },
            'The test jobs list must match the defined jobs for mediawiki/core'
        )

        for job in test_jobs:
            self.assertEqual(
                expected_test[job.name],
                job.changeMatches(change),
                'test: %s expected match == %s '
                'but change matching returned %s' % (
                    job.name, expected_test[job.name],
                    job.changeMatches(change))
                )
        for job in gate_jobs:
            self.assertEqual(
                expected_gate[job.name],
                job.changeMatches(change),
                'gate: %s expected match == %s '
                'but change matching returned %s' % (
                    job.name, expected_gate[job.name],
                    job.changeMatches(change))
                )

    def test_mwcore_release_branches_have_expected_values(self):

        # Note that these are checked for 'prefixes', not exact matches
        expected_job_prefices = [
            # A regular quibble job
            'quibble-for-mediawiki-core-composer-mysql-php',
            # A composer test job (PHP linting)
            'quibble-for-mediawiki-core-composertest-only-php',
            # Disabled: A 'mediawiki' selenium test (bundled extensions browser testing)
            # 'quibble-for-mediawiki-core-browser-tests-only-composer-mysql-php',
            # A phan job (PHP static analysis)
            'mediawiki-core-phan-only-php',
            # A node job (JS linting)
            'mediawiki-node26',
        ]

        for (desc, config) in MEDIAWIKI_VERSIONS.iteritems():
            change = zuul.model.Change('mediawiki/core')
            change.branch = config['branch']

            if not config['branch'].startswith('REL'):
                # Ignore special branches, this is just for release branches
                continue

            test_pipeline = 'test-%s' % config['pipeline-suffix']
            job_tree = [t for (p, t) in self.getPipeline(test_pipeline).job_trees.iteritems()
                        if p.name == 'mediawiki/core'][0]
            test_jobs = job_tree.getJobs()

            for expected_job in expected_job_prefices:
                self.assertTrue(
                    any([job for job in test_jobs
                        if (
                            job.name.startswith(expected_job)
                        )]),
                    'MW pipeline %s must have a %s job'
                    % (test_pipeline, expected_job))

            gate_pipeline = 'gate-and-submit-%s' % config['pipeline-suffix']
            job_tree = [t for (p, t) in self.getPipeline(gate_pipeline).job_trees.iteritems()
                        if p.name == 'mediawiki/core'][0]
            gate_jobs = job_tree.getJobs()

            for expected_job in expected_job_prefices:
                self.assertTrue(
                    any([job for job in gate_jobs
                        if (
                            job.name.startswith(expected_job)
                        )]),
                    'MW pipeline %s must have a %s job'
                    % (gate_pipeline, expected_job))

    def test_gated_extension_run_tests_on_feature_branch(self):
        repo = 'mediawiki/extensions/CirrusSearch'
        release_job = self.getJob(
            repo, 'test',
            'quibble-with-gated-extensions-vendor-mysql-php85')

        change = zuul.model.Change(repo)

        change.branch = 'es6'
        self.assertTrue(release_job.changeMatches(change))

    def test_cache_proxy_trial_is_non_voting_on_master_only(self):
        repo = 'mediawiki/extensions/AbuseFilter'
        job = self.getJob(
            repo, 'postmerge',
            'quibble-vendor-mysql-php85-cache-proxy-non-voting')

        self.assertFalse(job.voting)
        self.assertIn('safe to ignore', job.failure_message)

        change = zuul.model.Change(repo)
        change.branch = 'master'
        self.assertTrue(job.changeMatches(change))
        # Release branches are not part of the trial
        change.branch = 'REL1_45'
        self.assertFalse(job.changeMatches(change))

    def test_wmf_pipelines_are_only_for_mediawiki(self):
        p = [p.name for p in self.getPipelineProjects('test-wmf')
             if not p.name.startswith((
                 'mediawiki/core',
                 'mediawiki/vendor',
                 'mediawiki/extensions/',
                 'mediawiki/services/parsoid',  # Parsoid is a special case
                 'mediawiki/skins/',
                 'VisualEditor/VisualEditor',  # T231394
                 ))
             ]
        self.longMessage = True
        self.assertEquals(
            [], p,
            'test-wmf pipeline is only for MediaWiki core, vendor, '
            'extensions and skins')

    def test_all_jobs_have_function_set_parameters(self):
        for pipeline in self.sched.layout.pipelines.values():
            for project in pipeline.getProjects():
                for job in pipeline.getJobTree(project).getJobs():
                    job.parameter_function.__name__
