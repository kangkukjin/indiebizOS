"""The desktop and phone/remote app transports submit the same typed answer."""
from pathlib import Path
import subprocess

import boot_paths  # noqa: F401
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.system
def test_question_app(installed_functions, monkeypatch, tmp_path):
    from playwright.sync_api import sync_playwright, expect
    import api_ibl
    from project_manager import ProjectManager
    from surface_assets import source_build
    from launcher_render_core import load_core_js

    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: True)
    monkeypatch.setattr(ProjectManager, 'get_project_path', lambda self, name: tmp_path)
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    template = yaml.safe_load((ROOT / 'data/instruments/templates/question.yaml').read_text())['modes'][0]
    app = FastAPI()
    app.include_router(api_ibl.router)
    desktop = subprocess.check_output(['node', '-e', '''
      process.stdout.write(require('./frontend/node_modules/esbuild').buildSync({
        entryPoints:['frontend/src/components/generic/manifest.ts'], bundle:true,
        write:false,platform:'browser',format:'iife',globalName:'app',
        define:{'import.meta.env':'{}'},logLevel:'silent'}).outputFiles[0].text)
    '''], cwd=ROOT, text=True)
    with source_build():
        remote = load_core_js() + (ROOT / 'frontend/surfaces/shared/launcher_common_js.js').read_text()
    requests = []
    def respond(route):
        request = route.request
        if request.method != 'POST':
            return route.fulfill(content_type='text/html', body='<!doctype html><html><body></body></html>')
        path = '/ibl/' + request.url.split('/ibl/')[-1]
        requests.append((path, request.post_data_json))
        response = client.post(path, json=request.post_data_json, headers={
            'origin': 'http://localhost', 'sec-fetch-mode': 'cors'})
        route.fulfill(status=response.status_code, content_type='application/json', body=response.content)

    with TestClient(app, base_url='http://localhost') as client, sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for script, fn in [(remote, 'ibl'), (desktop, 'app.runIBL')]:
                requests.clear()
                page = browser.new_page(viewport={'width': 375, 'height': 700})
                page.route('**/*', respond)
                page.goto('http://localhost:8765/')
                page.add_script_tag(content=script)
                page.evaluate('([fn,mode])=>{const api=fn==="ibl"?window:app; window.pending=api[fn.split(".").pop()](api.actionRequest(mode,mode.action,{topic:"집중 <b>시험</b>"}))}', [fn, template])
                dialog = page.get_by_role('dialog')
                expect(dialog).to_be_visible(timeout=12000)
                assert dialog.locator('b').count() == 0
                dialog.locator('select').select_option(label='50분')
                dialog.get_by_role('button', name='답변 보내기').click()
                result = page.evaluate('window.pending')
                assert result['items'][0]['minutes'] == 50
                assert [path for path, _ in requests] == ['/ibl/execute', '/ibl/questions', '/ibl/answer', '/ibl/execute']
                assert requests[2][1]['values'] == {'분': 50}
                assert requests[3][1].pop('resume')['run_id']
                assert requests[3][1] == requests[0][1]
                page.close()
        finally:
            browser.close()
