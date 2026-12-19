"""Exercise disposable lab cleanup without starting Docker."""

import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import call, patch

from apps.stats.tests import catalog_mysql_lab as lab

HOST = 'unix:///test.sock'
CONTAINER = 'a' * 64
REMOVE = call(f'--host={HOST}', 'rm', '--force', CONTAINER)


class LabTests(unittest.TestCase):
    """Clean up only the container owned by the current test run."""

    def setUp(self):
        """Replace the Docker and database clients."""
        self.docker = self.enterContext(patch.object(lab, '_docker'))
        self.enterContext(patch.object(lab, '_connect'))

    def test_incomplete_start(self):
        """Find a detached lab even if the client lost its ID."""
        timeout = subprocess.TimeoutExpired('docker', 30)
        names = set()
        for result, error in [(timeout, type(timeout)), ('bad', RuntimeError)]:
            with self.subTest(result=result), self.assertRaises(error):
                self.docker.side_effect = [HOST, result, CONTAINER, '']
                with lab.mysql_lab():
                    self.fail('Startup should have failed')
            _, run, lookup, remove = self.docker.call_args_list
            options = dict(s.split('=', 1) for s in run.args if '=' in s)
            name, label = options['--name'], options['--label']
            self.assertIn('--no-trunc', lookup.args)
            self.assertIn(f'--filter=name=^/{name}$', lookup.args)
            self.assertIn(f'--filter=label={label}', lookup.args)
            self.assertEqual(remove, REMOVE)
            names.add(name)
            self.docker.reset_mock()
        self.assertEqual(len(names), 2)

    def test_no_owned_container(self):
        """Never remove a container on a missing or ambiguous match."""
        for result in ('', 'bad', f'{CONTAINER}\n{CONTAINER}'):
            error = subprocess.CalledProcessError(125, 'docker')
            self.docker.side_effect = [HOST, error, result]
            with self.assertRaises(type(error)) as caught, lab.mysql_lab():
                self.fail('Startup should have failed')
            self.assertIs(caught.exception, error)
            self.assertEqual(self.docker.call_args.args[1], 'ps')

    def test_setup_failure(self):
        """Keep the setup error even when removal fails too."""
        cleanup = subprocess.CalledProcessError(1, 'docker')
        self.docker.side_effect = [HOST, CONTAINER, 'invalid', cleanup]
        with self.assertRaisesRegex(RuntimeError, 'loopback'), lab.mysql_lab():
            self.fail('Setup should have failed')
        self.assertEqual(self.docker.call_args, REMOVE)

    def test_after_setup(self):
        """Remove by full ID after both success and a failing test."""
        for fail in (False, True):
            self.docker.side_effect = [HOST, CONTAINER, '127.0.0.1:1234', '']
            expected = self.assertRaises(ValueError) if fail else nullcontext()
            with expected, lab.mysql_lab():
                if fail:
                    raise ValueError('test failure')
            self.assertEqual(self.docker.call_args, REMOVE)
