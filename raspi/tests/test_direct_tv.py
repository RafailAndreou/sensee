import asyncio
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from gesture_engine import ha_startup
from gesture_engine.runtime import GestureRuntime
from server import direct_tv as tv, ha_transport, main


async def idle(_port):
    await asyncio.Event().wait()


class DirectTVTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(tv, 'activate', lambda: setattr(tv, 'service', tv.DirectTV(self.root))))
        stack.enter_context(patch.object(main, 'register_mdns_service', idle))
        stack.enter_context(patch.object(main, 'start_udp_discovery_service', idle))
        stack.enter_context(patch.object(tv, 'discover', return_value=[]))
        self.remote = Mock()
        self.remote.host = '192.168.1.22'
        for name in ('async_generate_cert_if_missing', 'async_start_pairing', 'async_finish_pairing', 'async_connect'):
            setattr(self.remote, name, AsyncMock())
        self.remote._transport.is_closing.return_value = False
        for transport in (self.remote._transport, self.remote._pairing_message_protocol.transport):
            transport.get_extra_info.return_value.getpeercert.return_value = b'fixture-cert'
        stack.enter_context(patch.object(tv.DirectTV, 'client', return_value=self.remote))
        self.client = stack.enter_context(TestClient(main.app))

    def start(self):
        response = self.client.post('/direct-tv/pair', json={'host': self.remote.host})
        self.assertEqual(response.status_code, 200)
        return response.json()['flow']

    def confirm(self, flow):
        return self.client.post('/direct-tv/confirm', json={'flow': flow, 'code': 'ABC123'})

    def test_fresh_install_and_manual_volume_dispatch(self):
        with patch.dict(os.environ, {'SENSEE_HA_AUTOSTART': 'auto'}), patch('server.ha_config.get_ha_config', return_value=('', '')), patch.object(ha_startup.subprocess, 'run') as docker:
            self.assertFalse(ha_startup.ensure_home_assistant_started())
            docker.assert_not_called()
        self.assertEqual(self.client.get('/direct-tv/devices').json(), {'devices': [], 'host': None, 'paired': None})
        entity = self.confirm(self.start()).json()['entity']
        mapping = {'entityId': entity, 'sound': 'TV', 'gesture': 'Victory', 'hand': 'Right Hand',
                   'action': 'Increase volume', 'connectionType': 'smart'}
        runtime = GestureRuntime(Mock(), lambda: [mapping], ha_transport.trigger_ha_action)
        now = time.monotonic_ns() // 1_000_000
        runtime.agreement.observe({'Right Hand': 'Victory'}, now)
        runtime.take_action('Victory', 'Right Hand', event_ts_ms=now)
        self.assertTrue(runtime.send_queued_action(*runtime.volume_queue.get_nowait()))
        self.remote.send_key_command.assert_called_once_with('VOLUME_UP')
        self.assertFalse(ha_transport.trigger_ha_action(entity, 'Decrease volume', is_current=lambda: False))
        self.assertNotIn('ABC123', (self.root / 'paired.json').read_text())

    def test_failed_replacement_keeps_existing_pair(self):
        entity = self.confirm(self.start()).json()['entity']
        self.remote.async_finish_pairing.side_effect = tv.InvalidAuth('sensitive fixture')
        response = self.confirm(self.start())
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('sensitive', response.text)
        self.assertEqual(self.client.get('/direct-tv/devices').json()['paired'], entity)

    def test_rejects_changed_peer_before_control(self):
        self.remote._transport.get_extra_info.return_value.getpeercert.return_value = b'different'
        self.assertEqual(self.confirm(self.start()).status_code, 503)
        self.assertFalse((self.root / 'paired.json').exists())
        self.remote.send_key_command.assert_not_called()

    def test_manual_target_is_private_ipv4_and_origin_is_checked(self):
        for host in ('8.8.8.8', '127.0.0.1', '169.254.1.1', 'example.com'):
            self.assertEqual(self.client.post('/direct-tv/pair', json={'host': host}).status_code, 400)
        response = self.client.post('/direct-tv/pair', json={'host': self.remote.host}, headers={'Origin':'https://other.test'})
        self.assertEqual(response.status_code, 403)
        self.remote.async_start_pairing.assert_not_awaited()

    def test_corrupt_or_changed_peer_on_restart_sends_no_key(self):
        entity = self.confirm(self.start()).json()['entity']
        self.remote._transport.get_extra_info.return_value.getpeercert.return_value = b'other'
        async def restart():
            service = tv.DirectTV(self.root)
            self.assertEqual(service.entity, entity)
            await service.warm_connection()
            return await service.send(entity, 'Increase volume', lambda: True)
        self.assertFalse(asyncio.run(restart()))
        self.remote.send_key_command.assert_not_called()


class DiscoveryTests(unittest.TestCase):
    def test_uses_advertised_remote_service_and_filters_non_lan_addresses(self):
        kind = tv.SERVICE
        zc = Mock()
        zc.get_service_info.return_value.parsed_addresses.return_value = ['127.0.0.1', '192.168.1.12']
        def announce(client, service_type, listener):
            self.assertIs(client, zc)
            self.assertEqual(service_type, '_androidtvremote2._tcp.local.')
            listener.add_service(client, kind, 'Living Room.' + kind)
            return Mock()
        with patch.object(tv, 'Zeroconf') as factory, patch.object(tv, 'ServiceBrowser', side_effect=announce), patch.object(tv.threading, 'Event'):
            factory.return_value.__enter__.return_value = zc
            self.assertEqual(tv.discover(), [{'name':'Living Room', 'host':'192.168.1.12'}])
