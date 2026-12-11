from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import HTTPException
from server import ha_setup as setup


class SetupTests(TestCase):
    @patch.object(setup, 'get_ha_config', return_value=('', ''))
    @patch.object(setup.socket, 'create_connection', side_effect=ConnectionRefusedError)
    def test_dependency_states(self, *_):
        with patch.object(setup.shutil, 'which', return_value=None):
            self.assertEqual(setup.state(), 'missing_docker')
        for results, expected in [([False], 'daemon_unavailable'), ([True, False], 'missing_compose'), ([True, True], 'ready')]:
            with patch.object(setup.shutil, 'which', return_value='docker'), patch.object(setup, 'docker', side_effect=results):
                self.assertEqual(setup.state(), expected)

    def test_start_is_local_and_requires_fresh_preflight(self):
        request = SimpleNamespace(client=SimpleNamespace(host='127.0.0.1'), url=SimpleNamespace(hostname='localhost'))
        with patch.object(setup, 'state', return_value='configured_reachable'), patch.object(setup, 'docker') as docker:
            with self.assertRaises(HTTPException): setup.start(request)
            docker.assert_not_called()
        with patch.object(setup, 'state', return_value='ready'), patch.object(setup, 'docker', return_value=True) as docker:
            self.assertEqual(setup.start(request), {'state':'started'})
            args = docker.call_args.args[0]
            self.assertEqual(args[-5:], ['up','-d','--no-deps','--no-recreate','homeassistant'])
            self.assertEqual(docker.call_args.kwargs['config'], setup.COMPOSE)
            request.client.host = '192.168.1.55'
            with self.assertRaises(HTTPException): setup.start(request)
            docker.assert_called_once()
