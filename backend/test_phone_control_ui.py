"""Phone picker regression: local IBL bindings, list shape and runtime readiness."""
import boot_paths  # noqa: F401
import json
from pathlib import Path
import subprocess

import yaml
import pytest

pytestmark = pytest.mark.usefixtures("installed_functions")

ROOT = Path(__file__).resolve().parents[1]


def test_phone_picker_on_both_surfaces():
    manifest = yaml.safe_load((ROOT / 'data/instruments/phone_control.yaml').read_text())
    picker = manifest['modes'][0]['inputs'][0]
    script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const ts=require('./frontend/node_modules/typescript');
const inp=JSON.parse(process.argv[1]);
const core=fs.readFileSync('backend/static/app_render_core.js','utf8').split('/* --- ESM export')[0];
const desktop=fs.readFileSync('frontend/src/components/GenericInstrument.tsx','utf8');
const resolver=desktop.slice(desktop.indexOf('function resolveOptionsAction('),desktop.indexOf('// 배열은 option_value'));
const scope={};vm.createContext(scope);vm.runInContext(core+ts.transpile(resolver),scope);
assert.equal(scope.resolveOptionsAction(inp.options_action,{}).missing,false);
assert.equal(scope.resolveOptionsAction('$r = [n:a]{}; return $r.items >> [t:f]{where: ($p) => $p.id == $parent}',{}).missing,true);
assert.equal(scope.resolveOptionsAction('return [n:a]{id:$parent}',{parent:'some"value'}).code,'return [n:a]{id:$parent}');
const source=fs.readFileSync('frontend/surfaces/remote/launcher_appmode_rest_js.js','utf8');
const selected={dataset:{},options:[{value:'',textContent:inp.label}],value:'',remove(i){this.options.splice(i,1)},appendChild(o){this.options.push(o)}};
const elements={in_target:selected,in_parent:{value:''}};
const rows=['삼성0','삼성1','예나폰'].map((alias,i)=>({alias,device_id:'phone-'+i}));
let requests=[];
Object.assign(scope,{document:{getElementById:k=>elements[k]||null,createElement:()=>({})},
 CUR:{mode:{edition:2},optCache:{}},gatherInputs:()=>({target:''}),
 ibl:async req=>{requests.push(req);return {items:rows}}});
vm.runInContext(source.slice(source.indexOf('function resolveOptionsAction('),source.indexOf('/* select 변경 시')),scope);
(async()=>{
 await scope.fillOptions(inp);
 assert.equal(requests.length,1);assert.equal(requests[0].code,inp.options_action);
 assert.deepEqual(selected.options.slice(1).map(o=>o.textContent),['삼성0','삼성1','예나폰']);
 assert.deepEqual(selected.options.slice(1).map(o=>o.value),['phone-0','phone-1','phone-2']);
 assert.equal(scope.resolveOptionsAction('return [n:a]{id:$parent}').missing,true);
 elements.in_parent.value='ok';assert.equal(scope.resolveOptionsAction('return [n:a]{id:$parent}').missing,false);
 const mod={exports:{}};
 vm.runInNewContext(ts.transpile(fs.readFileSync('frontend/src/lib/phone-control.ts','utf8'),{module:ts.ModuleKind.CommonJS}),
  {exports:mod.exports,require:()=>({}),Error});
 const target=(id,extra={})=>({device_id:id,alias:id,connected:true,env:{os:'android'},registration:{state:'active',capabilities:{execution_contract:1,python:'3.12.7',runtimes:{python:{ready:true}}}},...extra});
 const list=mod.exports.phoneTargets({limbs:[target('s1'),target('s0'),target('yena'),target('removed',{revoked:true}),target('pc',{env:{os:'linux'}})]});
 assert.equal(list.length,3);assert.ok(list.every(p=>p.ready));
 const paused=target('paused');paused.registration.paused=true;
 const stopped=mod.exports.phoneTargets({limbs:[paused]})[0];assert.equal(stopped.ready,false);assert.equal(stopped.paused,true);
 assert.equal(mod.exports.phoneTargets({limbs:[target('invite',{invitation:true}),target(null),target('legacy',{registration:null})]}).length,0);
 assert.equal(mod.exports.phoneTargets({limbs:[target('old',{registration:{state:'active',capabilities:{execution_contract:1,python:'3.11'}}})]})[0].ready,false);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run(['node', '-e', script, json.dumps(picker)], cwd=ROOT,
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_template_guard_accepts_declared_envelope_inputs(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    from iblbuild_appview import validate_app_template_params
    action = {'params': {'inputs': 'object'}, 'app': {
        'action': 'return [limbs:test]{inputs:{op:"status"}}'}}
    data = {'nodes': {'limbs': {'actions': {'test': action}}}}
    assert validate_app_template_params(data, tmp_path) == []
    action['app']['action'] = 'return [limbs:test]{inputz:{op:"status"}}'
    assert any('inputz' in issue for issue in validate_app_template_params(data, tmp_path))


def test_phone_picker_handles_legacy_and_paused_devices_in_every_mode():
    from ibl_v2_entry import handle_request
    manifest = yaml.safe_load((ROOT / 'data/instruments/phone_control.yaml').read_text())
    row = {'device_id': 'phone', 'connected': True, 'revoked': False, 'expired': False,
           'registration': {'state': 'active', 'paused': False}, 'env': {'os': 'android'}}
    fixtures = [row, {**row, 'registration': None},
                {**row, 'device_id': 'paused', 'registration': {'state': 'active', 'paused': True}},
                {**row, 'device_id': 'pc', 'env': {'os': 'windows'}},
                {**row, 'device_id': 'offline', 'connected': False}]
    for mode in manifest['modes']:
        picker = next(i for i in mode['inputs'] if i['key'] == 'target')
        code = picker['options_action'].replace('[self:limb]{op: "list"}', '$fixture')
        result = handle_request({'edition': 2, 'code': code, 'inputs': {'fixture': {'limbs': fixtures}},
                                 'declared_inputs': ['fixture']}, str(ROOT), None)
        assert result['success'], result.get('error')
        assert result['value']['items'] == [row]


def test_phone_commands_read_current_hub_scripts_and_compile():
    from ibl_v2_compile import compile_program
    from ibl_v2_adapters import load_registry
    script = r'''
const fs=require('fs'),vm=require('vm'),ts=require('./frontend/node_modules/typescript');
const driver={exports:{}};
vm.runInNewContext(ts.transpile(fs.readFileSync('frontend/src/lib/android-control.ts','utf8'),{module:ts.ModuleKind.CommonJS}),{exports:driver.exports,require:()=>({}),Error});
const result=[];
for(const name of ['phone-control','phone-actions']) {
 const m={exports:{}};
 vm.runInNewContext(ts.transpile(fs.readFileSync('frontend/src/lib/'+name+'.ts','utf8'),{module:ts.ModuleKind.CommonJS}),
  {exports:m.exports,require:()=>driver.exports,Error});
 result.push(name==='phone-control'?m.exports.phoneCommandCode('phone "one"','set',4):m.exports.phoneActionCode('phone "one"','torch',{enabled:false}));
}
console.log(JSON.stringify(result));
'''
    output = subprocess.run(['node', '-e', script], cwd=ROOT, text=True, capture_output=True, timeout=30)
    assert output.returncode == 0, output.stderr
    codes = json.loads(output.stdout)
    from ibl_v2_store import installed_definitions
    for code in codes:
        assert code.count('[fn:Android제어]') == 1
        assert '[limbs:guestpc]' not in code
        plan = compile_program(code, load_registry(), definitions=installed_definitions())
        assert not plan.issues, plan.report()


def test_phone_app_propagates_device_failure_without_retry():
    from ibl_v2_entry import handle_request
    manifest = yaml.safe_load((ROOT / 'data/instruments/phone_control.yaml').read_text())
    # Every app result retains the complete failed task and its recovery evidence.
    task = {'status':'unknown','verified':False,'result':None,'task_ref':{'kind':'guestpc','task_id':'one'},
            'failure':{'message':'permission','next':'query original'}}
    for mode in manifest['modes']:
        for command in [mode, *mode.get('buttons', [])]:
            code = command['action']
            if '[fn:Android제어]' not in code:
                continue  # 유튜브음악 모드는 폰 몸의 limbs:youtube 경로 — 아래 별도 검사
            start = code.index('$state =')
            result = handle_request({'edition': 2, 'code': code[start:], 'inputs': {'r': task},
                'declared_inputs': ['r']}, str(ROOT), None)
            assert result['success'], result
            assert result['value']['control_task'] == task
            assert result['value']['status'] == 'unknown'
            assert result['value']['verified'] is False

def _youtube_mode():
    manifest = yaml.safe_load((ROOT / 'data/instruments/phone_control.yaml').read_text())
    return next(m for m in manifest['modes'] if m['name'] == '유튜브음악')


def _run_with_phone_reply(code, reply, inputs):
    """[limbs:guestpc] 호출 자리를 고정 응답($fixture)으로 바꿔 실행한다."""
    from ibl_v2_entry import handle_request
    head, rest = code.split('; ', 1)
    assert head.startswith('$r = [limbs:guestpc]{op:"ibl"'), head
    return handle_request({'edition': 2, 'code': '$r = $fixture; ' + rest,
                           'inputs': {**inputs, 'fixture': reply},
                           'declared_inputs': [*inputs, 'fixture']}, str(ROOT), None)


def test_youtube_mode_plays_on_selected_phone_only():
    mode = _youtube_mode()
    text = yaml.safe_dump(mode, allow_unicode=True)
    assert 'download' not in text  # 저장 없음 — 검색·재생·정지만
    assert '[limbs:youtube]{op' not in text  # 허브(본체)가 아니라 폰 몸에서 실행
    play = mode['view'][1]['button']['action']
    stop = mode['buttons'][0]['action']
    assert 'limb:$target' in mode['action'] and 'limb:$target' in stop and 'limb:$item.limb' in play

    items = [{'video_id': 'v1', 'title': 'T', 'channel': 'C', 'duration': '1:00'}]
    ok = _run_with_phone_reply(mode['action'], {'limb': 'phone-a', 'result': {'success': True,
        'value': {'success': True, 'items': items}}}, {'target': 'phone-a', 'q': '노래 "따옴표"'})
    assert ok['success'], ok
    assert ok['value']['items'] == [{**items[0], 'limb': 'phone-a'}]

    wrong = _run_with_phone_reply(mode['action'], {'limb': 'phone-b', 'result': {'success': True,
        'value': {'success': True, 'items': items}}}, {'target': 'phone-a', 'q': 'x'})
    assert not wrong['success']

    failed = _run_with_phone_reply(play, {'limb': 'phone-a', 'result': {'success': False, 'error': 'offline'}},
                                   {'item': {**items[0], 'limb': 'phone-a'}})
    assert failed['success'] and failed['value'] == {'success': False, 'error': 'offline'}

    played = _run_with_phone_reply(play, {'limb': 'phone-a', 'result': {'success': True,
        'value': {'success': True, 'title': 'T'}}}, {'item': {**items[0], 'limb': 'phone-a'}})
    assert played['value']['success'] is True and 'T' in played['value']['message']

    stopped = _run_with_phone_reply(stop, {'limb': 'phone-a', 'result': {'success': True,
        'value': {'success': True, 'observation': {'status': 'confirmed'}}}}, {'target': 'phone-a'})
    assert stopped['value']['stop_status'] == 'confirmed'


def test_desktop_youtube_requests_compile_for_selected_phone():
    from ibl_v2_compile import compile_program
    from ibl_v2_adapters import load_registry
    script = r'''
const fs=require('fs'),vm=require('vm'),ts=require('./frontend/node_modules/typescript');
const m={exports:{}};
vm.runInNewContext(ts.transpile(fs.readFileSync('frontend/src/lib/phone-youtube.ts','utf8'),{module:ts.ModuleKind.CommonJS}),
 {exports:m.exports,require:()=>({}),Error});
console.log(JSON.stringify([m.exports.phoneYoutubeCode('phone "one"','search',{query:'a "b"',limit:15}),
 m.exports.phoneYoutubeCode('phone "one"','play',{query:'https://www.youtube.com/watch?v=x',limit:1,if_playing:'replace'}),
 m.exports.phoneYoutubeCode('phone "one"','stop')]));
let threw=false;try{m.exports.phoneYoutubeValue('a',{limb:'b',result:{success:true,value:{success:true}}})}catch(e){threw=true}
if(!threw) process.exit(2);
'''
    output = subprocess.run(['node', '-e', script], cwd=ROOT, text=True, capture_output=True, timeout=30)
    assert output.returncode == 0, output.stderr
    for code in json.loads(output.stdout):
        assert '[limbs:guestpc]' in code and 'phone \\"one\\"' in code
        plan = compile_program(code, load_registry())
        assert not plan.issues, plan.report()
        inner = json.loads(code.split('[limbs:guestpc]', 1)[1])['code']
        assert not compile_program(inner, load_registry()).issues



if __name__ == '__main__':
    import sys
    import pytest

    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
