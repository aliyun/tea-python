import asyncio
import unittest
from unittest import mock

from darabonba.utils.stream import Stream, SSEResponseWrapper, SyncSSEResponseWrapper


class TestSSEUTF8(unittest.TestCase):
    @staticmethod
    def _sample(data):
        return ('id: 7\nevent: update\nretry: 250\ndata: ' + data + '\n\n').encode('utf-8')

    @staticmethod
    def _split_inside(payload, character):
        split = payload.index(character.encode('utf-8')) + 1
        return [payload[:split], payload[split:]]

    @staticmethod
    def _sync_response(chunks):
        response = mock.Mock()
        response.iter_content.return_value = iter(chunks)
        return response

    @staticmethod
    def _async_response(chunks):
        async def iter_chunked(_size):
            for chunk in chunks:
                yield chunk

        response = mock.Mock()
        response.content.iter_chunked = iter_chunked
        return response

    @staticmethod
    def _read_async(stream):
        async def collect():
            return [event async for event in Stream.read_as_sse_async(stream)]

        return asyncio.run(collect())

    def _assert_sample(self, events, data):
        self.assertEqual(
            [(event.id, event.event, event.data, event.retry) for event in events],
            [('7', 'update', data, 250)],
        )

    def _assert_messages(self, events, messages):
        self.assertEqual(
            [(event.id, event.event, event.data, event.retry) for event in events],
            [(None, 'message', data, None) for data in messages],
        )

    def test_sync_iterable_keeps_split_chinese(self):
        chunks = self._split_inside(self._sample('你好'), '你')
        self._assert_sample(list(Stream.read_as_sse(iter(chunks))), '你好')

    def test_sync_response_keeps_split_chinese(self):
        chunks = self._split_inside(self._sample('你好'), '你')
        response = self._sync_response(chunks)
        self._assert_sample(list(Stream.read_as_sse(response)), '你好')

    def test_sync_wrapper_keeps_emoji_split_across_three_chunks(self):
        payload = self._sample('hello 🌍')
        split = payload.index('🌍'.encode('utf-8'))
        response = self._sync_response(
            [payload[:split + 1], payload[split + 1:split + 3], payload[split + 3:]],
        )
        session = mock.Mock()
        wrapper = SyncSSEResponseWrapper(session, response)

        self._assert_sample(list(Stream.read_as_sse(wrapper)), 'hello 🌍')
        response.close.assert_called_once()
        session.close.assert_called_once()

    def test_async_response_keeps_split_chinese(self):
        chunks = self._split_inside(self._sample('你好'), '你')
        self._assert_sample(self._read_async(self._async_response(chunks)), '你好')

    def test_async_response_keeps_bytewise_unicode_headers(self):
        payload = 'id: 七\r\nevent: 更新\r\ndata: 你好🌍\r\n\r\n'.encode('utf-8')
        response = self._async_response([bytes([byte]) for byte in payload])
        events = self._read_async(response)

        self.assertEqual(
            [(event.id, event.event, event.data, event.retry) for event in events],
            [('七', '更新', '你好🌍', None)],
        )

    def test_sync_iterable_keeps_bytewise_multiline_events(self):
        payload = 'data: 你好\ndata: 🌍\n\ndata: 再见\n\n'.encode('utf-8')
        chunks = [bytes([byte]) for byte in payload]
        self._assert_messages(list(Stream.read_as_sse(chunks)), ['你好\n🌍', '再见'])

    def test_sync_iterable_preserves_ascii_fragments(self):
        payload = self._sample('hello')
        self._assert_sample(
            list(Stream.read_as_sse([payload[:5], payload[5:25], payload[25:]])),
            'hello',
        )

    def test_sync_iterable_preserves_complete_unicode(self):
        self._assert_sample(list(Stream.read_as_sse([self._sample('你好🌍')])), '你好🌍')

    def test_async_response_preserves_complete_unicode(self):
        response = self._async_response([self._sample('你好🌍')])
        self._assert_sample(self._read_async(response), '你好🌍')

    def test_sync_response_still_skips_malformed_chunks(self):
        response = self._sync_response(
            [b'data: first\n\n', b'\xff\xfe', b'data: next\n\n'],
        )
        self._assert_messages(list(Stream.read_as_sse(response)), ['first', 'next'])

    def test_sync_wrapper_still_skips_malformed_chunks(self):
        response = self._sync_response(
            [b'data: first\n\n', b'\xff\xfe', b'data: next\n\n'],
        )
        session = mock.Mock()
        wrapper = SyncSSEResponseWrapper(session, response)

        self._assert_messages(list(Stream.read_as_sse(wrapper)), ['first', 'next'])
        response.close.assert_called_once()
        session.close.assert_called_once()

    def test_async_response_still_skips_malformed_chunks(self):
        response = self._async_response(
            [b'data: first\n\n', b'\xff\xfe', b'data: next\n\n'],
        )
        self._assert_messages(self._read_async(response), ['first', 'next'])

    def test_sync_iterable_recovers_after_a_malformed_pending_sequence(self):
        chunks = [b'\xe4', b'\xff', b'data: next\n\n']
        self._assert_messages(list(Stream.read_as_sse(chunks)), ['next'])

    def test_async_response_decoder_state_is_local_to_each_stream(self):
        self.assertEqual(self._read_async(self._async_response([b'\xe4'])), [])
        response = self._async_response([self._sample('next')])
        self._assert_sample(self._read_async(response), 'next')

    def test_async_wrapper_preserves_existing_incremental_decoding(self):
        chunks = self._split_inside(self._sample('你好🌍'), '你')
        response = self._async_response(chunks)
        closed_session = mock.Mock()

        async def close_session():
            closed_session()

        session = mock.Mock()
        session.close = close_session
        wrapper = SSEResponseWrapper(session, response)

        self._assert_sample(self._read_async(wrapper), '你好🌍')
        response.close.assert_called_once()
        closed_session.assert_called_once()

    def test_sync_wrapper_closes_after_an_incomplete_final_codepoint(self):
        response = self._sync_response([b'\xe4'])
        session = mock.Mock()
        wrapper = SyncSSEResponseWrapper(session, response)

        self.assertEqual(list(Stream.read_as_sse(wrapper)), [])
        response.close.assert_called_once()
        session.close.assert_called_once()
