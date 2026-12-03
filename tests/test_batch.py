from __future__ import annotations

import shutil
import time
import unittest
import zipfile
from io import BytesIO

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from app.batch import BATCH_DIR
from app.config import DATA_DIR
from app.main import app


def docx_bytes(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


class BatchIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.batch_ids = []
        self.job_ids = []

    def tearDown(self):
        for batch_id in self.batch_ids:
            shutil.rmtree(BATCH_DIR / batch_id, ignore_errors=True)
        for job_id in self.job_ids:
            shutil.rmtree(DATA_DIR / job_id, ignore_errors=True)

    def submit(self, files):
        response = self.client.post('/api/v1/batches', files=[
            ('files', (name, content, 'application/octet-stream')) for name, content in files
        ])
        if response.status_code == 202:
            batch = response.json()
            self.batch_ids.append(batch['batch_id'])
            self.job_ids.extend(item['job_id'] for item in batch['items'])
        return response

    def submit_structured(self, files, algorithms):
        parts = [('files', (name, content, 'application/octet-stream')) for name, content in files]
        parts.extend(('algorithms', (None, algorithm)) for algorithm in algorithms)
        response = self.client.post('/api/v1/structured/batches', files=parts)
        if response.status_code == 202:
            batch = response.json()
            self.batch_ids.append(batch['batch_id'])
            self.job_ids.extend(item['job_id'] for item in batch['items'])
        return response

    def finish(self, batch_id):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            response = self.client.get(f'/api/v1/batches/{batch_id}')
            self.assertEqual(response.status_code, 200)
            batch = response.json()
            if batch['status'] in {'completed', 'partial', 'failed'}:
                return batch
            time.sleep(0.05)
        self.fail('Batch did not finish in 30 seconds')

    def test_two_documents_have_independent_results_and_zip(self):
        response = self.submit([
            ('客户A.docx', docx_bytes('手机：13800138000')),
            ('客户B.docx', docx_bytes('手机：13900139000')),
        ])
        self.assertEqual(response.status_code, 202, response.text)
        batch_id = response.json()['batch_id']
        self.assertEqual(self.client.get(f'/api/v1/batches/{batch_id}/download').status_code, 404)
        batch = self.finish(batch_id)
        self.assertEqual(batch['status'], 'completed')
        self.assertEqual((batch['completed_count'], batch['failed_count'], batch['progress']), (2, 0, 100))
        self.assertEqual(len({item['job_id'] for item in batch['items']}), 2)
        self.assertTrue(all(item['entity_count'] >= 1 for item in batch['items']))

        archive_response = self.client.get(batch['download'])
        self.assertEqual(archive_response.status_code, 200)
        with zipfile.ZipFile(BytesIO(archive_response.content)) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), 4)
            self.assertEqual(len([name for name in names if name.endswith('.docx')]), 2)
            self.assertEqual(len([name for name in names if name.endswith('.html')]), 2)
            self.assertTrue(all('source' not in name for name in names))
            first = Document(BytesIO(archive.read(next(name for name in names if '客户A' in name and name.endswith('.docx')))))
            self.assertIn('138****8000', first.paragraphs[0].text)
            self.assertNotIn('13800138000', first.paragraphs[0].text)
        self.assertEqual(self.client.get(batch['items'][1]['downloads']['report']).status_code, 200)

    def test_bad_document_does_not_block_good_document(self):
        response = self.submit([
            ('broken.docx', b'not a docx'),
            ('valid.docx', docx_bytes('手机：13800138000')),
        ])
        self.assertEqual(response.status_code, 202)
        batch = self.finish(response.json()['batch_id'])
        self.assertEqual(batch['status'], 'partial')
        self.assertEqual([item['status'] for item in batch['items']], ['failed', 'completed'])
        self.assertEqual((batch['completed_count'], batch['failed_count']), (1, 1))
        with zipfile.ZipFile(BytesIO(self.client.get(batch['download']).content)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertTrue(all('valid' in name for name in archive.namelist()))

    def test_rejects_unsupported_and_too_many_files(self):
        self.assertEqual(self.submit([('notes.txt', b'hello')]).status_code, 415)
        self.assertEqual(self.submit([('a.docx', b'a')] * 21).status_code, 422)
        self.assertEqual(self.client.get('/api/v1/batches/not-an-id').status_code, 404)

    def test_rejects_large_file_without_leaving_job(self):
        response = self.submit([('large.pdf', b'0' * (25 * 1024 * 1024 + 1))])
        self.assertEqual(response.status_code, 413)

    def test_structured_batch_runs_individual_algorithms_and_exports_zip(self):
        response = self.submit_structured([
            ('phone.csv', b'phone\n13800138000\n'),
            ('email.json', b'{"email":"zhangsan@example.com","count":4}'),
        ], ['mask', 'sha-256'])
        self.assertEqual(response.status_code, 202, response.text)
        batch = self.finish(response.json()['batch_id'])
        self.assertEqual(batch['mode'], 'structured')
        self.assertEqual((batch['status'], batch['progress'], batch['completed_count']), ('completed', 100, 2))
        self.assertEqual([item['algorithm'] for item in batch['items']], ['mask', 'sha-256'])
        self.assertTrue(all(item['field_count'] == 1 for item in batch['items']))
        first = self.client.get(batch['items'][0]['downloads']['masked'])
        self.assertEqual(first.status_code, 200)
        self.assertIn('138****8000', first.text)
        second = self.client.get(batch['items'][1]['downloads']['masked'])
        self.assertEqual(second.status_code, 200)
        self.assertIn('sha256:', second.text)
        self.assertNotIn('zhangsan@example.com', second.text)
        detail = self.client.get(f"/api/v1/structured/tasks/{batch['items'][0]['job_id']}").json()
        self.assertEqual(detail['preview'][0]['before']['phone'], '13800138000')
        with zipfile.ZipFile(BytesIO(self.client.get(batch['download']).content)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertEqual({name.rsplit('.', 1)[-1] for name in archive.namelist()}, {'csv', 'json'})
            self.assertTrue(all('source' not in name for name in archive.namelist()))

    def test_structured_batch_preserves_excel_style_formula_and_merge(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['phone', 'calculated'])
        sheet.append(['13800138000', '=LEN(A2)'])
        sheet['A2'].font = Font(bold=True)
        sheet.merge_cells('C1:D1')
        stream = BytesIO()
        workbook.save(stream)
        response = self.submit_structured([('styled.xlsx', stream.getvalue())], ['mask'])
        self.assertEqual(response.status_code, 202, response.text)
        batch = self.finish(response.json()['batch_id'])
        self.assertEqual(batch['status'], 'completed', batch['items'][0].get('error'))
        with zipfile.ZipFile(BytesIO(self.client.get(batch['download']).content)) as archive:
            output = load_workbook(BytesIO(archive.read(archive.namelist()[0])))
            self.assertEqual(output.active['A2'].value, '138****8000')
            self.assertTrue(output.active['A2'].font.bold)
            self.assertEqual(output.active['B2'].value, '=LEN(A2)')
            self.assertIn('C1:D1', {str(merged) for merged in output.active.merged_cells.ranges})
            output.close()

    def test_structured_batch_continues_after_invalid_file(self):
        response = self.submit_structured([
            ('broken.json', b'{bad json'),
            ('valid.txt', '手机号：13800138000\n'.encode()),
        ], ['mask', 'mask'])
        self.assertEqual(response.status_code, 202)
        batch = self.finish(response.json()['batch_id'])
        self.assertEqual(batch['status'], 'partial')
        self.assertEqual([item['status'] for item in batch['items']], ['failed', 'completed'])
        with zipfile.ZipFile(BytesIO(self.client.get(batch['download']).content)) as archive:
            self.assertEqual(len(archive.namelist()), 1)
            self.assertIn('valid', archive.namelist()[0])

    def test_structured_batch_rejects_mismatched_algorithms_and_extension(self):
        files = [('a.csv', b'phone\n13800138000\n'), ('b.csv', b'phone\n13900139000\n')]
        self.assertEqual(self.submit_structured(files, ['mask']).status_code, 422)
        self.assertEqual(self.submit_structured([('a.csv', b'x\n123\n')], ['unknown']).status_code, 422)
        self.assertEqual(self.submit_structured([('a.docx', b'no')], ['mask']).status_code, 415)


if __name__ == '__main__':
    unittest.main()
