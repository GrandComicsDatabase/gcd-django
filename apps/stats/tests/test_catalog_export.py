"""Exercise operator safeguards without a server or real credentials."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts.catalog_export import export, mysql
from scripts.catalog_export.reader import TABLES, SelectionError
from scripts.catalog_export.runner import RunFailure

SERVER = 'b0033410-8d6b-4a35-91d0-66becc764999'


class ReplicaTests(unittest.TestCase):
    """Restrict the operator login even for otherwise valid snapshots."""

    def setUp(self):
        """Simulate only the dedicated reader's exact grants."""
        self.account = '`catalog_reader`@`%`'
        self.grants = [(f'GRANT USAGE ON *.* TO {self.account}',)]
        self.grants.extend(
            (f'GRANT SELECT ON `lab`.`{t.name}` TO {self.account}',)
            for t in TABLES
        )

    def check(self, server=SERVER, readonly=1, strict=1):
        """Use the pinned UUID and read-only server flags."""
        cursor = Mock()
        cursor.fetchall.side_effect = [
            [(server, readonly, strict, 'lab', 'catalog_reader@%')],
            self.grants,
        ]
        mysql.check_replica(cursor, 'lab', SERVER)

    def test_replica(self):
        """Never silently accept another instance or a writable server."""
        self.check()
        for args in ({'readonly': 0}, {'strict': 0}, {'server': 'other'}):
            with self.subTest(args=args), self.assertRaises(SelectionError):
                self.check(**args)

    def test_permissions(self):
        """Reject roles, grant options and broader read or write grants."""
        for grant in (
            'INSERT ON `lab`.`gcd_issue`',
            'SELECT ON `lab`.*',
            '`editor`@`%`',
        ):
            self.grants.append((f'GRANT {grant} TO {self.account}',))
            with self.subTest(grant=grant), self.assertRaises(SelectionError):
                self.check()
            self.grants.pop()
        (last,) = self.grants.pop()
        with self.assertRaises(SelectionError):
            self.check()
        self.grants.append((last + ' WITH GRANT OPTION',))
        with self.assertRaises(SelectionError):
            self.check()


class OperatorTests(unittest.TestCase):
    """Exercise explicit, private configuration of the weekly runner."""

    def setUp(self):
        """Never allow these tests to contact a database."""
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.run_once = self.enterContext(patch.object(export, 'run_once'))
        self.run_once.return_value = {'revision': 1}
        self.args = [
            str(self.root),
            '--port',
            '23456',
            '--database',
            'lab',
            '--server-uuid',
            SERVER,
            '--approved-replica',
        ]

    def run_command(self, secret='lab-secret\n'):
        """Assert neither connection details nor errors enter the report."""
        out = io.StringIO()
        with patch('sys.stdin', io.StringIO(secret)), redirect_stdout(out):
            code = export.main(self.args)
        self.assertNotIn('lab-secret', out.getvalue())
        return code, json.loads(out.getvalue())

    def test_private_run(self):
        """Bind all settings explicitly without Django or MySQL defaults."""
        code, report = self.run_command()
        self.assertEqual(code, 0)
        self.assertEqual(report['status'], 'passed')
        kwargs = self.run_once.call_args.kwargs
        self.assertIsNone(kwargs['as_of'])
        self.assertEqual(
            kwargs['source'],
            {
                'host': '127.0.0.1',
                'port': 23456,
                'database': 'lab',
                'user': 'catalog_reader',
                'password': 'lab-secret',
                'replica_uuid': SERVER,
            },
        )
        counts = dict.fromkeys((table.name for table in TABLES), 1)
        kwargs['verify'](self.root, counts)
        counts['gcd_issue'] = 0
        with self.assertRaises(ValueError):
            kwargs['verify'](self.root, counts)

    def test_required_inputs(self):
        """Missing confirmation, password or privacy must prevent the read."""
        self.assertEqual(self.run_command('')[0], 1)
        self.root.chmod(0o755)
        self.assertEqual(self.run_command()[0], 1)
        self.root.chmod(0o700)
        self.args.pop()
        self.assertEqual(self.run_command()[0], 1)
        self.run_once.assert_not_called()

    def test_reviewed_tags(self):
        """Only read an explicit operator file; never approve by default."""
        private = self.enterContext(TemporaryDirectory())
        path = Path(private).resolve() / 'reviews'
        self.args.extend(['--reviewed-unlinked-tags', str(path)])
        self.assertEqual(self.run_command()[0], 1)
        path.write_text('a' * 64 + '\nnot-reviewed\n')
        path.chmod(0o600)
        self.assertEqual(self.run_command()[0], 1)
        path.write_text('a' * 64 + '\n' + 'b' * 64 + '\n')
        path.chmod(0o644)
        self.assertEqual(self.run_command()[0], 1)
        path.chmod(0o600)
        alias = path.with_name('alias')
        alias.symlink_to(path)
        self.args[-1] = str(alias)
        self.assertEqual(self.run_command()[0], 1)
        inside = self.root / 'reviews'
        inside.write_bytes(path.read_bytes())
        inside.chmod(0o600)
        self.args[-1] = str(inside)
        self.assertEqual(self.run_command()[0], 1)
        self.run_once.assert_not_called()
        self.args[-1] = str(path)
        self.assertEqual(self.run_command()[0], 0)
        source = self.run_once.call_args.kwargs['source']
        self.assertEqual(source['reviewed_tags'], {'a' * 64, 'b' * 64})

    def test_failure(self):
        """Report an uncertain switch without retrying it."""
        self.run_once.side_effect = RunFailure('switch')
        code, report = self.run_command()
        self.assertEqual((code, report['stage']), (1, 'switch'))
        self.run_once.assert_called_once()
