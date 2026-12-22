"""Edition-aware reusable definitions in the existing workflow store.

No legacy asset is upgraded in place. Definition source is pinned by compilation;
subsequent edits cannot change a running plan's function bodies.
"""
from ibl_v2_ir import Fault
from ibl_v2_parser import parse, edition_of
from common.expression_parser import called_as, definition_key

class Library(dict):
    """이름→원문 해소 사전. 겹친 이름은 싣지 않고 `conflicts`에 출처를 남긴다(71회차 B71-1).

    이름 하나에 정의 하나는 저장(쓰기)에서 막는다. 손 복사 등으로 그래도 겹치면 그 이름을
    부르는 호출 자리만 DUPLICATE_LIBRARY 로 진단하고 무관한 프로그램은 계속 돈다 — 원장
    항목 하나가 언어 전체를 멈추지 않는다(list_workflows 의 깨진 항목 규율과 같다).
    `origins`는 이름마다 "관용구:별칭" 또는 "저장본:저장 ID"."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.origins, self.conflicts = {}, {}
        self.references = {}
        self.interfaces = {}
        self.interface_limits = {}
        self.project = None     # 이 사전으로 읽는 프로그램이 쓰인 프로젝트(noun_scope)
        self.aliases = {}       # 이름을 바꾼 정의의 옛 이름 → 지금 이름

    def add(self, name, source, origin):
        if name in self.conflicts:
            self.conflicts[name].append(origin)
        elif name in self:
            self.conflicts[name] = [self.origins[name], origin]
            del self[name]
        else:
            self[name] = source
            self.origins[name] = origin

    def interfaces_only(self):
        """Authoring view with no implementation text; execution needs full definitions."""
        import copy
        result = copy.deepcopy(self)
        for name in result:
            result[name] = None
        return result

    def owners(self, name):
        return list(self.conflicts.get(name) or ([self.origins[name]] if name in self.origins and name in self else []))


def definitions():
    from noun_scope import scoped
    return scoped(_definitions())


def _definitions():
    from member_runtime import is_member
    if is_member():
        # 주인이 열어 준 정의 < 회원이 저장한 정의(회원 폴더의 원장) < 이 턴에 함께 온 정의.
        # 열려도 본문은 회원의 권한으로 돈다 — 주인 전용 원천에 닿으면 그 자리에서 거절된다.
        from boot_paths import member_folder
        from function_library import definitions as current, opened
        from ibl_member_library import definitions as member_definitions
        own = current() if member_folder() is not None else Library()
        given = {k: r['source'] for k, r in opened().items()} if member_folder() is not None else {}
        result = Library({**given, **{k: own[k] for k in own}, **member_definitions()})
        result.conflicts, result.aliases = own.conflicts, own.aliases
        return result
    from function_library import definitions as current
    return current()


def installed_definitions():
    """Installed definitions are catalog entries, never a runtime file fallback."""
    import function_store
    return {r['name']: r['source'] for r in function_store.snapshot()['records'].values()
            if r.get('state') == 'active'
            and r.get('origin') == 'core' and not r.get('problem')}


def library():
    """definitions() 를 Library 로 — 시험·회원 경로가 평범한 사전을 돌려줘도 겹침 기록 자리가 있다."""
    known = definitions()
    return known if isinstance(known, Library) else Library(known)


def definition_name(source):
    edition_of(source, 2)
    statements = parse(source).data["statements"]
    if len(statements) != 1 or statements[0].kind != "def":
        names = [s.data["name"] for s in statements if s.kind == "def"]
        if len(names) > 1 and len(names) == len(statements):
            # 교재의 기본 작성법(지역 함수 분해)을 그대로 저장하려는 예측 가능한 다음 행동 (71회차 F71-2).
            helpers = [n for n in names if any(f"[fn:{n}]" in source[s.start:s.end]
                                                for s in statements if s.data["name"] != n)]
            first = ", ".join(helpers or names[:-1])
            raise Fault("LIBRARY_FORM", f"저장본은 정의 하나입니다 — 받은 정의 {len(names)}개: {', '.join(names)}. "
                        f"다른 정의가 부르는 보조 함수({first})부터 먼저 하나씩 저장하세요. 저장 함수끼리는 "
                        f"[fn:이름]으로 부를 수 있으므로 마지막 정의를 그대로 저장하면 됩니다.", kind="compile")
        raise Fault("LIBRARY_FORM", '저장본은 하나의 [def:이름](명시 인자){몸통} 또는 [noun:이름]($역할:"종류"){행 반환}이어야 합니다.', kind="compile")
    return definition_key(statements[0])


def action(action_name, params, project_path):
    if action_name == "save":
        from workflow_store import workflow_transaction
        with workflow_transaction():
            return _action(action_name, params, project_path)
    return _action(action_name, params, project_path)


def _action(action_name, params, project_path):
    from workflow_store import save_workflow, get_workflow, _resolve_workflow_id
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_entry import handle_request
    try:
        if action_name == "save":
            if params.get('bundle') is not None:
                from noun_bundle import unpack
                return unpack(params['bundle'], project_path, params)
            source = params.get("code")
            if not isinstance(source, str):
                raise Fault("LIBRARY_FORM", "edition:2 저장에는 code가 필요합니다.", kind="compile")
            name = definition_name(source)
            from function_library import register
            import function_store
            import noun_scope
            here, asked = noun_scope.current(project_path), params.get('scope')
            if asked not in (None, 'project', 'personal') or asked == 'project' and (not here or not name.startswith('noun:')):
                raise Fault('NOUN_SCOPE', 'scope는 "personal" 또는 "project"이고, project는 프로젝트 안에서 명사에만 씁니다.', kind='compile')
            head, seen = name, noun_scope.find(library(), name, here)
            name = noun_scope.ledger_key(name, here) if asked == 'project' else name if asked else seen
            wf_id = params.get('workflow_id') or params.get('id') or name
            previous = get_workflow(wf_id)
            if previous and not asked and noun_scope.project_of(previous['name']):
                name = noun_scope.ledger_key(head, noun_scope.project_of(previous['name']))     # 이름을 바꿔도 범위는 그대로
            description = params.get('description', (previous or {}).get('description', ''))
            if 'description' not in params:
                from noun_library import description_of
                description = description_of(source, (previous or {}).get('code'), description)
            report, registry = {}, load_registry(project_path)
            import noun_library
            if noun_library.is_noun(source):
                before = library()
                prior = (previous or {}).get('code') if (previous or {}).get('state') == 'active' else None
                report = noun_library.review(source, prior, before, registry, params, name=name, was=(previous or {}).get('name'))
            provenance = _opening(name, source, previous, params.get('members'))
            if params.get('dry_run') is True:
                return _preview(name, source, registry, report)
            ref = register(name, source, description, provenance, edition=2,
                           function_id=(previous or {}).get('function_id'),
                           expected_revision=params.get('expected_revision', (previous or {}).get('revision')),
                           workflow_id=wf_id, request_id=params.get('request_id'), request_payload=params,
                           reason=params.get('reason', ''), state=params.get('state'))
            plan = compile_program(source, registry, definitions=noun_library._at(library(), name))
            from noun_catalog import UNLISTED, listed
            hidden = name.startswith('noun:') and not listed(name)
            return {'success': True, 'edition': 2, 'workflow_id': wf_id, 'name': name, **report,
                    'function_ref': ref, 'check': plan.report(), **({'exposure': UNLISTED} if hidden else {})}
        if action_name == "run":
            wf_id = params.get("workflow_id") or _resolve_workflow_id(params.get("name") or params.get("id") or "")
            wf = get_workflow(wf_id)
            if not wf:
                raise Fault("FUNCTION_MISSING", "등록된 함수를 찾을 수 없습니다.", kind="compile")
            if wf.get('state') != 'active':
                raise Fault('FUNCTION_INACTIVE', '활성 함수만 실행할 수 있습니다.', kind='compile')
            name = definition_name(wf["code"])
            inputs = {} if params.get("params") is None else params["params"]
            if not isinstance(inputs, dict) or any(not isinstance(k, str) or not k.isidentifier() for k in inputs):
                raise Fault("INPUTS", "params는 명시 이름→값 Record입니다.", kind="compile")
            code = f'[{called_as(name)}]' + '{' + ','.join(f'{k}:${k}' for k in inputs) + '}'
            from thread_context import get_current_agent_id
            request = {"edition": 2, "code": code, "inputs": inputs}
            if params.get("function_refs") is not None:
                request["function_refs"] = params["function_refs"]
            return handle_request(request, project_path,
                                  agent_id=get_current_agent_id())
        raise Fault("WORKFLOW_OPERATION", "edition:2는 save/run에 지정합니다. 조회·삭제는 기존 관리 경로입니다.", kind="compile")
    except (Fault, ValueError) as exc:
        broken = getattr(exc, "broken_callers", None)
        if not isinstance(exc, Fault):
            exc = Fault("FUNCTION_MUTATION", str(exc), kind="compile")
        source = params.get("code") if action_name == "save" and isinstance(params.get("code"), str) else ""
        return {"success": False, "edition": 2, "error": str(exc), "diagnostic": exc.view(source),
                **({"broken_callers": broken} if broken else {})}


def _opening(name, source, previous, asked):
    """회원에게 열기 — 기대는 정의가 모두 열려 있어야 한다. 말하지 않으면 지금 상태를 잇는다."""
    from member_runtime import is_member
    import function_store
    row = function_store.resolve(function_id=previous['function_id'], include_inactive=True) if (previous or {}).get('function_id') else None
    before = dict((row or {}).get('provenance') or {})
    if asked is None and not before.get('members') or is_member():
        return before or None
    if asked not in (None, True, False):
        raise Fault('NOUN_SCOPE', 'members는 true(회원에게 연다) 또는 false입니다.', kind='compile')
    if asked is False:
        return {**before, 'members': False}
    from function_library import opened
    from noun_bundle import leans_on
    from noun_scope import project_of
    if project_of(name):
        raise Fault('NOUN_SCOPE', '프로젝트 명사는 회원에게 열 수 없습니다. scope:"personal"로 저장한 것만 엽니다.', kind='compile')
    known = library()
    known[name] = source
    closed = [n for n in leans_on(name, known) if n not in opened()]
    if closed:
        raise Fault('NOUN_SCOPE', f"회원에게 열려면 이것들도 먼저 열어야 합니다: {', '.join(closed)}", kind='compile')
    return {**before, 'members': True}


def _preview(name, source, registry, report):
    """저장하지 않고 저장 관문만 — 무엇이 달라지고 무엇이 깨지는지 먼저 본다."""
    from ibl_v2_compile import compile_program
    import copy
    import noun_library
    known = library()
    after = copy.deepcopy(known)
    after[name] = source
    after.interfaces.clear()
    plan = compile_program(source, registry, definitions=noun_library._at(after, name))
    if plan.issues:
        raise Fault(plan.issues[0]['code'], plan.issues[0]['message'], kind='compile')
    noun_library.verify({name}, after, registry)
    broken = [user for user in noun_library.used_by(name, known)
              if compile_program(after[user], registry, definitions=noun_library._at(after, user)).issues]
    return {'success': True, 'edition': 2, 'dry_run': True, 'name': name, **report, 'broken_callers': broken,
            'note': '아직 저장하지 않았습니다. 같은 호출에서 dry_run을 빼면 저장합니다.'}


def program_functions(code, allowed_nodes=None):
    """Contracts of the definitions written in a submitted program (70회차 B70-1).

    `describe` with code must answer the same names the executor resolves: a
    program's own definition shadows a stored one. The program is compiled,
    never run; unrelated issues elsewhere in it do not hide its signatures.
    """
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_parser import edition_of
    if not isinstance(code, str) or '[def:' not in code and '[noun:' not in code or edition_of(code, 2) != 2:
        return {}
    registry = load_registry()
    if allowed_nodes is not None:
        registry = {key: value for key, value in registry.items()
                    if key.split(':')[0] in allowed_nodes or key.startswith('fn:')}
    try:
        plan = compile_program(code, registry, definitions=definitions())
    except Exception:
        return {}  # 구문 오류는 실행 경로가 정직하게 보고한다.
    out = {}
    for contract in plan.function_contracts.values():
        if (contract.get('definition') or {}).get('source') == '<program>':
            out.setdefault(('noun:' if 'noun' in contract else '') + contract['name'], {'callable_contract': contract, 'source': 'program',
                                              'status': 'invalid' if plan.issues else 'valid'})
    return out


def describe(name, allowed_nodes=None):
    from contextlib import nullcontext
    from member_runtime import is_member
    import function_store
    with nullcontext() if is_member() else function_store.using(function_store.snapshot()):
        return _describe(name, allowed_nodes)


def describe_in_view(allowed_nodes=None):
    """한 원장 사본을 조회하는 동안만 컴파일러 사전과 라이브러리를 공유한다."""
    from ibl_v2_adapters import load_registry
    registry = load_registry()
    if allowed_nodes is not None:
        registry = {key:value for key,value in registry.items()
                    if key.split(':')[0] in allowed_nodes or key.startswith('fn:')}
    sources = library()
    return lambda name: _describe_in_view(name, registry, sources)


def _describe(name, allowed_nodes=None):
    return describe_in_view(allowed_nodes)(name)


def _describe_in_view(name, registry, sources):
    from ibl_v2_compile import compile_program
    if name in sources.conflicts:
        return {'error': f"같은 이름의 저장 정의가 여럿이라 고를 수 없습니다: {', '.join(sources.conflicts[name])}"}
    from noun_scope import base, find
    name = sources.aliases.get(name, name)
    name = find(sources, name, getattr(sources, 'project', None))
    if name not in sources:
        from ibl_v2_methods import methods
        if found := methods(sources, name):
            return {'methods': {kind: _describe_in_view(key, registry, sources) for kind, key in found.items()},
                    'note': f"종류마다 방법이 다른 동사입니다. 부르기: [fn:{name}]{{…}} — 받은 사물의 종류가 방법을 고릅니다."}
        adapter = registry.get('fn:'+name)
        if adapter:
            return {'callable_contract': adapter.contract}
        if not name.startswith('noun:'):
            return {'error': '등록된 함수가 없습니다'}
        from difflib import get_close_matches
        from noun_scope import visible
        known = [key[5:] for key in visible(sources, sources.project)]
        near = get_close_matches(name[5:], known, 4, 0.5)
        return {'error': f"없는 명사: {name[5:]}." + (f" 비슷한 명사: {', '.join(near)}." if near else '')
                + (f" 있는 명사: {', '.join(known[:40])}." if known else '')}
    interface = sources.interfaces.get(name)
    from ibl_v2_ir import digest
    from ibl_v2_semantic_store import contracts_current
    if interface and not contracts_current(interface, sources, registry):
        sources.interface_limits[name] = 'primitive contract changed: revalidation required'
        interface = None
    if interface:
        from ibl_v2_compile import Compiler
        from ibl_v2_requirements import finish
        from ibl_v2_component import compiled_contracts
        from ibl_v2_ir import digest
        compiler = Compiler('', registry, {}, sources.interfaces_only())
        sid = compiler.resolve_function(name, {})
        compiler.function(sid, {})
        finish(compiler)
        if compiler.issues:
            return {'error': '함수 인터페이스 검사 실패', 'issues': compiler.issues}
        components = compiled_contracts(compiler)
        from ibl_v2_semantic_store import application_view
        return {'function_ref': sources.references.get(name),
                'function_refs': [sources.references[n] for n in compiler.external if n in sources.references],
                'semantic_interface': interface, 'status': 'parameterized',
                'application_view': application_view(interface, compiler.function_contracts[sid]),
                'plan_hash': digest([interface, sources.references]), 'hash_kind': 'semantic-interface',
                'source_hash': interface['source_hash'],
                'callable_contract': compiler.function_contracts[sid],
                'component_contract': components[sid], 'components': components,
                'guards': compiler.guards, 'guards_total': len(compiler.guards),
                'guards_inner': 0, 'warnings': compiler.warnings,
                'note': '인자를 대입해 결과·효과·완료 의무를 검사합니다. 실행 영수증은 포함하지 않습니다.'}
    import noun_library
    here = sources.project
    try:
        plan = compile_program(sources[name], registry, definitions=noun_library._at(sources, name))
    finally:
        sources.project = here
    report = plan.report()
    node = next((n for n in plan.root.data['statements'] if n.kind == 'def' and definition_key(n) == base(name)), None)
    if node is None or plan.issues:
        return {'error':'함수 계약 검사 실패', 'issues':plan.issues}
    return {'function_ref': getattr(sources, "references", {}).get(name),
            'function_refs': ([sources.references[name]] if name in sources.references else []) +
                             plan.dependencies.get('function_refs', []),
            'callable_contract': plan.function_contracts[node.id],
            'component_contract': plan.components[node.id],
            'components': plan.components,
            'status': report['status'], 'guards': report['guards'],
            'guards_total': report['guards_total'], 'guards_inner': report['guards_inner'],
            'plan_hash': plan.fingerprint,
            'source_hash': report['source_hash'], 'warnings': report['warnings'],
            'semantic_limit': sources.interface_limits.get(name, 'source checking required')}
