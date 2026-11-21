import imp
import os
import unittest

from fakes import FakeJob

parameter_functions_py = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    '../zuul/parameter_functions.py')
imp.load_source('zuul_config', parameter_functions_py)
import zuul_config


class TestZuulSetParameters(unittest.TestCase):

    def test_debian_glue_default_to_no_network(self):
        job = FakeJob('debian-glue')
        params = {'ZUUL_PROJECT': 'some/project'}
        zuul_config.set_parameters(None, job, params)
        self.assertNotIn('PBUILDER_USENETWORK', params)

    def test_zuul_debian_glue_with_network(self):
        job = FakeJob('debian-glue')
        params = {'ZUUL_PROJECT': 'integration/zuul'}
        zuul_config.set_parameters(None, job, params)
        self.assertIn('PBUILDER_USENETWORK', params)

    def test_debian_glue_backports(self):
        # Zuul injects BACKPORTS=yes - T173999
        for job_name in (
                'debian-glue-backports',
                'debian-glue-backports-non-voting',
                ):
            job = FakeJob(job_name)
            params = {'ZUUL_PROJECT': 'fake_project'}
            zuul_config.set_parameters(None, job, params)
            self.assertIn('BACKPORTS', params)
            self.assertEquals('yes', params['BACKPORTS'])

    def test_quibble_with_gated_extensions_jobs_are_gated(self):
        job = FakeJob('quibble-with-gated-extensions-anything')
        params = {
            'ZUUL_PROJECT': 'mediawiki/core',
            'ZUUL_PIPELINE': 'test',
            'ZUUL_BRANCH': 'master',
            }
        zuul_config.set_parameters(None, job, params)

        self.assertIn('EXT_DEPENDENCIES', params)
        self.assertIn('mediawiki/extensions/AbuseFilter\\n',
                      params['EXT_DEPENDENCIES'])

    def test_quibble_jobs_are_parallel_and_results_cache_server_set(self):
        job = FakeJob('quibble-anything')
        params = {
            'ZUUL_PROJECT': 'mediawiki/core',
            'ZUUL_PIPELINE': 'test',
            'ZUUL_BRANCH': 'master',
            }
        zuul_config.set_parameters(None, job, params)

        self.assertIn('QUIBBLE_PHPUNIT_PARALLEL', params)
        self.assertIn('MW_RESULTS_CACHE_SERVER_BASE_URL', params)

    def test_cache_proxy_trial_disables_castor_in_test_pipeline_only(self):
        job = FakeJob('mediawiki-node26')
        for pipeline, disabled in (('test', True), ('gate-and-submit', False)):
            params = {
                'ZUUL_PROJECT': 'mediawiki/extensions/UploadWizard',
                'ZUUL_PIPELINE': pipeline,
                'ZUUL_BRANCH': 'master',
                }
            zuul_config.set_parameters(None, job, params)

            if disabled:
                self.assertEqual('1', params['CASTOR_DISABLED'])
                self.assertIn('CACHE_PROXY_NPM_URL', params)
                self.assertTrue(
                    params['npm_config_userconfig'].startswith('/cache/'))
                # npm_config_registry would override the userconfig
                self.assertNotIn('npm_config_registry', params)
            else:
                self.assertNotIn('CASTOR_DISABLED', params)
                self.assertNotIn('CACHE_PROXY_NPM_URL', params)

    CACHE_PROXY_TRIAL_JOB = \
        'quibble-vendor-mysql-php85-cache-proxy-non-voting'

    def cache_proxy_trial_params(self, job_name, change):
        params = {
            'ZUUL_PROJECT': 'mediawiki/extensions/AbuseFilter',
            'ZUUL_PIPELINE': 'postmerge',
            'ZUUL_BRANCH': 'master',
            }
        if change is not None:
            params['ZUUL_CHANGE'] = change
        zuul_config.set_parameters(None, FakeJob(job_name), params)
        return params

    def test_cache_proxy_trial_sampled_change_uses_the_proxy(self):
        params = self.cache_proxy_trial_params(
            self.CACHE_PROXY_TRIAL_JOB, '1371230')

        self.assertNotIn('CACHE_PROXY_TRIAL_SKIP', params)
        self.assertEqual('1', params['CASTOR_DISABLED'])
        self.assertEqual('1', params['CACHE_PROXY_NO_FALLBACK'])
        self.assertIn('CACHE_PROXY_COMPOSER_URL', params)
        self.assertIn('CACHE_PROXY_NPM_URL', params)
        # The builders only write their config under /cache
        self.assertTrue(params['COMPOSER_HOME'].startswith('/cache/'))
        self.assertTrue(params['npm_config_userconfig'].startswith('/cache/'))

    def test_cache_proxy_trial_other_changes_skip(self):
        # None: no ZUUL_CHANGE at all.  Real postmerge builds always set it.
        for change in ('1371234', None):
            params = self.cache_proxy_trial_params(
                self.CACHE_PROXY_TRIAL_JOB, change)

            self.assertEqual('1', params['CACHE_PROXY_TRIAL_SKIP'])
            self.assertEqual('1', params['CASTOR_DISABLED'])
            # A proxy URL would mark the build as a proxy build
            self.assertNotIn('CACHE_PROXY_COMPOSER_URL', params)
            self.assertNotIn('CACHE_PROXY_NPM_URL', params)

    def test_cache_proxy_trial_otherwise_matches_the_original(self):
        trial_keys = (
            'CASTOR_DISABLED',
            'CACHE_PROXY_SAMPLE_EVERY',
            'CACHE_PROXY_COMPOSER_URL',
            'COMPOSER_HOME',
            'COMPOSER_CACHE_DIR',
            'CACHE_PROXY_NPM_URL',
            'npm_config_userconfig',
            'CACHE_PROXY_NO_FALLBACK',
            )
        original = self.cache_proxy_trial_params(
            'quibble-vendor-mysql-php85', '1371230')
        trial = self.cache_proxy_trial_params(
            self.CACHE_PROXY_TRIAL_JOB, '1371230')

        for key in trial_keys:
            self.assertNotIn(key, original)
            del trial[key]
        self.assertEqual(original, trial)
