"""Incremental final-sentence translation over compatible chat endpoints."""
import io
import json
from pathlib import Path
import sys
import unittest
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/live_translate'))
from options import Options
from translation import translate


def event(content=None, *, finish=None, **delta):
    if content is not None:
        delta['content'] = content
    data = {'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
    return b'data: ' + json.dumps(data, ensure_ascii=False).encode() + b'\r\n\r\n'


def completion(text):
    return io.BytesIO(json.dumps({'choices': [{'message': {'content': text}}]}).encode())


class StreamingTests(unittest.TestCase):
    def setUp(self):
        self.options = Options(endpoint='http://localhost/v1')
        self.source = '今日は行くつもりはない。'
        self.previews = []
        self.requests = []
        self.review = {}

    def run_responses(self, *responses, **kwargs):
        responses = iter(responses)

        def opener(request, timeout):
            self.requests.append(json.loads(request.data))
            response = next(responses)
            if isinstance(response, Exception):
                raise response
            return response

        return translate(self.source, self.options, opener=opener, diagnostics=self.review,
                         on_partial=self.previews.append, **kwargs)

    def test_stream_yields_cumulative_visible_content_and_preserves_negation(self):
        data = (b': ping\r\n\r\n' + event(role='assistant') + event(reasoning_content='内部说明')
                + event('<th') + event('ink>内部推理') + event('</thi') + event('nk>今天')
                + event('不打算去。') + event(finish='stop'))
        self.assertEqual(self.run_responses(io.BytesIO(data)), ('今天不打算去。', ''))
        self.assertEqual(self.previews, ['今天', '今天不打算去。'])
        self.assertTrue(self.requests[0]['stream'])
        self.assertEqual(self.requests[0]['messages'][-1]['content'], self.source)

    def test_multiple_data_fields_and_done_marker(self):
        data = ('data: {"choices": [\ndata: {"delta": {"content": "今天"}}]}\n\n'.encode()
                + b'data: [DONE]\n\n')
        self.assertEqual(self.run_responses(io.BytesIO(data)), ('今天', ''))
        self.assertEqual(self.previews, ['今天'])

    def test_dropped_invalid_or_truncated_stream_retracts_preview(self):
        for ending in (b'', b'data: {bad}\n\n', event(finish='length'),
                       b'data: {"error":{"message":"secret error"}}\n\n',
                       b'data: ' + b'x' * 65536):
            with self.subTest(ending=ending[:25]):
                self.previews.clear()
                text, warning = self.run_responses(io.BytesIO(event('今天') + ending))
                self.assertFalse(text)
                self.assertTrue(warning)
                self.assertNotIn('secret', warning)
                self.assertEqual(self.previews, ['今天', ''])

    def test_source_change_after_first_delta_retracts_and_stops(self):
        response = io.BytesIO(event('今天') + event('不打算去。') + event(finish='stop'))
        text, _ = self.run_responses(response, current=lambda: not self.previews)
        self.assertFalse(text)
        self.assertEqual(self.previews, ['今天', ''])
        self.assertTrue(response.closed)
        self.assertEqual(len(self.requests), 1)

    def test_invalid_translation_is_retracted_before_review_retry(self):
        invalid = event('今天') + event('です') + event(finish='stop')
        valid = event('不去。') + event(finish='stop')
        self.assertEqual(self.run_responses(io.BytesIO(invalid), io.BytesIO(valid)), ('不去。', ''))
        self.assertEqual(self.previews, ['今天', '', '不去。'])
        self.assertEqual(self.review, dict(attempts=2, reasons=['wrong_language']))

    def test_service_can_return_json_or_explicitly_reject_streaming(self):
        self.assertEqual(self.run_responses(completion('不去。')), ('不去。', ''))
        self.assertEqual(self.previews, [])
        self.requests.clear()
        error = HTTPError('http://localhost/v1', 422, '', {}, io.BytesIO(b'stream unsupported'))
        self.assertEqual(self.run_responses(error, completion('不去。')), ('不去。', ''))
        self.assertEqual([request['stream'] for request in self.requests], [True, False])
        self.assertEqual(self.review['attempts'], 2)

    def test_unrelated_client_error_does_not_retry(self):
        error = HTTPError('http://localhost/v1', 400, '', {}, io.BytesIO(b'unknown model'))
        self.assertEqual(self.run_responses(error), ('', '翻译接口 HTTP 400，已保留原文'))
        self.assertEqual(len(self.requests), 1)


if __name__ == '__main__':
    unittest.main()
