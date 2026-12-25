"""공통 인지 러너의 회원 표면. 도구·프롬프트 공급원만 제한한다."""
import json

from agent_runner import AgentRunner


def _image_blocks(raw, always=False):
    """도구 결과의 그림 봉투를 {content, images} 로 — 회원 도구 다리가 이것을 이미지 블록으로 보낸다.

    주인 턴의 수확 관문(system_tools)과 같은 추출이다. 그림이 없으면 받은 그대로 돌려준다."""
    from image_envelopes import harvest_images
    text, images = harvest_images(raw)
    if not images and not always:
        return raw
    return {'content': text,
            'images': [{'base64': i['b64'], 'media_type': i.get('media_type', 'image/png')} for i in images]}


class MemberRunner(AgentRunner):
    def _sync_execution_gear(self):
        # 세션은 턴마다 폐기된다. 초기화 때 중앙 실행 기어를 이미 해소했다.
        return

    def _build_ibl_tools(self):
        tool = self._build_execute_ibl_tool()
        if tool:
            properties = tool['input_schema']['properties']
            tool['input_schema']['properties'] = {k: v for k, v in properties.items() if k in {'code', 'edition', 'inputs', 'check', 'resume', 'reuse', 'describe', 'read_result'}}
            tool['input_schema'].setdefault('properties', {})['finish_media'] = {
                'type': 'boolean',
                'description': '현재 요청 전체가 한 번의 재생·정지·음량 조절이면 반드시 true. '
                               '기기가 성공을 확인하면 그 결과로 답변을 마친다. 다른 요구나 후속 단계가 있으면 생략.'}
            properties['code']['description'] = '현재 회원 카탈로그에 있는 액션만 실행한다. 예: [sense:search]{source:"ddg",query:"AI news",limit:5}. describe는 계약 조회이며 code를 함께 주면 조회 성공 후 한 번 실행한다.'
        tools = [tool] if tool else []
        tools.append({"name": "ask_user_question", "description": "작업에 필요한 정보를 회원에게 묻고 현재 턴을 끝낸다. 선택지는 options에 담는다. 다음 답변은 같은 작업에서 이어진다.",
                      "input_schema": {"type": "object", "properties": {
                          "question": {"type": "string"},
                          "options": {"type": "array", "items": {"type": "string"}},
                          "multiSelect": {"type": "boolean"}}, "required": ["question"]}})
        import member_runtime
        if (member_runtime.current() or {}).get("shell_available", False):
            tools.append({"name": "run_command", "description": "회원의 선택한 PC 작업 폴더에서 명령 실행. 로컬 승인 필요. 허브에서는 실행하지 않는다.",
                      "input_schema": {"type": "object", "properties": {"command": {"type": "string"}, "timeout": {"type": "integer"}}, "required": ["command"]}})
        if (member_runtime.current() or {}).get("javascript_available", False):
            tools.append({"name": "run_javascript", "description": "회원 브라우저에서 JavaScript를 실행해 입력 데이터를 계산/변환한다. input 인자, return 값. 네트워크·DOM·OS 파일 접근 없음. 파일은 IBL로 읽고 결과를 IBL로 저장한다. 회원 승인 필요.",
                          "input_schema": {"type": "object", "properties": {"code": {"type": "string"}, "input": {}}, "required": ["code"]}})
        from member_local_tools import definitions
        tools.extend(definitions(member_runtime.current() or {}))
        # 실행자 자기관리 도구(재규정·차트·할일)는 주인과 같은 정의를 쓴다 — 회원 몫만 위에서 거른다.
        from executor_self_tools import schemas as self_tool_schemas
        tools.extend(self_tool_schemas())
        return tools

    def _get_available_tools(self):
        import member_runtime
        from member_local_tools import definitions
        from executor_self_tools import EXECUTOR_SELF_TOOLS
        return [t["name"] for t in definitions(member_runtime.current() or {})] + ["execute_ibl", "ask_user_question"] + (["run_command"] if (member_runtime.current() or {}).get("shell_available", False) else []) + (["run_javascript"] if (member_runtime.current() or {}).get("javascript_available", False) else []) + list(EXECUTOR_SELF_TOOLS)

    def _libraries(self):
        """이 회원이 저장한 정의들 — 프롬프트와 실행이 같은 것을 본다."""
        config = getattr(self, "config", {})
        return [item for item in config.get("_member_libraries", [config.get("_member_sentences", "")]) if item]

    def _build_agent_prompt_split(self, role, consciousness_output=None, execution_memory=""):
        from ibl_access import build_environment
        from ibl_member_library import library
        with library(self._libraries()):      # 회원의 명사도 같은 자리에 보인다
            environment = build_environment(allowed_nodes=self.config.get("allowed_nodes"), expose_idioms=False, compact=True)
        # 주인용 교재의 미공개 낱말·허브 경로 예제를 회원에게 실행 예제로 소개하지 않는다.
        catalogue = '<ibl_actions>' + environment.split('<ibl_actions>', 1)[1] if '<ibl_actions>' in environment else ''
        from runtime_utils import get_base_path
        compact = (get_base_path() / "data/common_prompts/fragments/12_ibl_compact.md").read_text()
        grammar = compact.split("<!-- MEMBER_GRAMMAR:START -->", 1)[1].split("<!-- MEMBER_GRAMMAR:END -->", 1)[0]
        stable = role + "\n\n" + grammar + "\n" + catalogue
        dynamic = execution_memory
        definitions = self.config.get("_member_sentences", "")
        if definitions:
            dynamic += "\n<member_definitions>\n" + definitions[:16000] + "\n</member_definitions>"
        if consciousness_output:
            dynamic += "\n<task>" + json.dumps(consciousness_output, ensure_ascii=False) + "</task>"
        return stable, dynamic

    def _build_system_prompt(self, role, consciousness_output=None, execution_memory=""):
        return "\n".join(self._build_agent_prompt_split(role, consciousness_output, execution_memory))

    def _init_ai(self):
        super()._init_ai()
        self.ai._custom_execute_tool = self._member_tool
        import principal
        self.ai.agent_id = principal.current().key()
        if self.ai._provider:
            self.ai._provider.agent_id = self.ai.agent_id
            self._record_model('execution', self.ai.provider_name, self.ai.model)

    @staticmethod
    def _record_model(role, provider, model):
        import member_runtime
        state = member_runtime.current()
        if state is not None:
            item = {'role': role, 'provider': provider, 'model': model}
            if item not in state.setdefault('models', []):
                state['models'].append(item)

    def _role_provider(self, role):
        return self.member_role_provider(role, self.project_path)

    @classmethod
    def member_role_provider(cls, role, project_path):
        from model_resolver import resolve
        from providers import create_initialized_provider
        import principal
        descriptor = resolve(role)
        cls._record_model(role, descriptor['provider'], descriptor['model'])
        return create_initialized_provider(descriptor['provider'], api_key=descriptor.get('api_key', ''),
            model=descriptor['model'], system_prompt='', project_path=str(project_path),
            agent_id=principal.current().key(), isolated_session=True, no_tools=True,
            disable_thinking=role in ("classify", "background"))


    def _member_tool(self, tool_name, tool_input, work_dir=None, agent_id=None, **kwargs):
        import member_activity
        import member_runtime
        import re
        state = member_runtime.current() or {}
        base = state.get('audit_base')
        action_id = None
        if base:
            label = tool_name
            if tool_name == 'execute_ibl':
                label += ' (문장에 포함: ' + ', '.join(dict.fromkeys(re.findall(r'\[([a-z_]+:[a-z_]+)\]', str(tool_input.get('code', ''))))) + ')'
            action_id = member_activity.start_action(base, state['task_id'], label.strip())
        status = 'failed'
        try:
            raw = MemberRunner._execute_member_tool(self, tool_name, tool_input, work_dir, agent_id, **kwargs)
            try:
                value = json.loads(raw) if isinstance(raw, str) else raw
            except (ValueError, TypeError):
                value = {}
            status = 'failed' if isinstance(value, dict) and (value.get('success') is False or value.get('error')) else 'completed'
            return raw
        finally:
            if action_id is not None:
                member_activity.finish_action(base, action_id, status)

    def _execute_member_tool(self, tool_name, tool_input, work_dir=None, agent_id=None, **kwargs):
        from member_local_tools import execute, NAMES
        if tool_name in NAMES:
            result = execute(tool_name, tool_input)
            if tool_name == 'computer':
                if result.get('b64'):
                    result['image_data'] = {'b64': result.pop('b64'), 'media_type': result.get('media_type', 'image/png')}
                return _image_blocks(json.dumps(result, ensure_ascii=False), always=True)
            return _image_blocks(json.dumps(result, ensure_ascii=False)) if result.get('image_data') else json.dumps(result, ensure_ascii=False)
        from executor_self_tools import EXECUTOR_SELF_TOOLS, execute as execute_self_tool
        if tool_name in EXECUTOR_SELF_TOOLS:
            # 이번 턴의 차트·의식 통로·할일에만 닿는다. 키는 공급자 agent_id(=회원 principal 키)와 같다.
            import principal
            return execute_self_tool(tool_name, tool_input, agent_id or principal.current().key())
        if tool_name == "ask_user_question":
            import member_runtime
            question = str(tool_input.get("question") or "").strip()
            if not question or len(question) > 4000:
                return json.dumps({"success": False, "error": "질문은 1~4000자여야 합니다"})
            options = tool_input.get("options", [])
            if (not isinstance(options, list) or not all(isinstance(s, str) and s.strip() for s in options)
                    or not isinstance(tool_input.get("multiSelect", False), bool)):
                return json.dumps({"success": False, "error": "options에는 선택지 문자열 목록을 넣으세요."})
            state = member_runtime.current()
            if options:
                state["questions"] = [{"question": question, "options": [{"label": s} for s in options],
                                       "multiSelect": tool_input.get("multiSelect", False)}]
            state["input_required"] = question
            return json.dumps({"success": True, "input_required": question}, ensure_ascii=False)
        if tool_name == "run_javascript":
            import member_runtime
            from member_bridge import request
            state = member_runtime.current() or {}
            if not state.get("local_task_id") or not state.get("javascript_available"):
                return json.dumps({"success": False, "error_type": "permission", "error": "브라우저 작업 공간이 필요합니다"})
            return json.dumps(request({"op": "javascript", "code": str(tool_input.get("code", "")), "input": tool_input.get("input")}, timeout=130), ensure_ascii=False)
        if tool_name == "run_command":
            from member_bridge import request
            import member_runtime
            state = member_runtime.current() or {}
            if not state.get("local_task_id") or not state.get("shell_available"):
                return json.dumps({"success": False, "error_type": "permission", "error": "PC 작업 공간이 연결된 작업에서만 명령을 실행합니다"})
            timeout = min(300, max(1, int(tool_input.get("timeout") or 120)))
            return json.dumps(request({"op": "shell", "cmd": str(tool_input.get("command", "")),
                                       "timeout": timeout}, timeout=timeout + 125), ensure_ascii=False)
        if tool_name != "execute_ibl":
            return json.dumps({"success": False, "error_type": "permission",
                               "error": "회원에게 발행되지 않은 도구입니다"}, ensure_ascii=False)
        from system_tools_ibl import _execute_ibl_unified
        import principal
        import member_runtime
        if tool_input.get('read_result') is not None or tool_input.get('describe') is not None:
            if tool_input.get('read_result') is not None and (
                    tool_input.get('code') or tool_input.get('pipeline') or tool_input.get('describe') is not None):
                return json.dumps({'success': False, 'executed': False,
                                   'error': 'read_result는 code·pipeline·describe와 함께 사용할 수 없습니다'})
            try:
                from model_result_view import read_result, describe_actions
                if tool_input.get('read_result') is not None:
                    value = read_result(tool_input['read_result'])
                else:
                    from member_profile import visible
                    from ibl_registry import load_nodes_installed
                    names = tool_input['describe']
                    if not isinstance(names, list) or not 1 <= len(names) <= 6:
                        raise ValueError('액션 1~6개를 조회하세요')
                    nodes = load_nodes_installed().get('nodes', {})
                    for name in names:
                        node, action = name.split(':', 1)
                        cfg = nodes.get(node, {}).get('actions', {}).get(action, {})
                        if not visible(node, action, cfg):
                            raise ValueError('외부사용자에게 공개되지 않은 액션입니다')
                    if not tool_input.get('code'):
                        value = describe_actions(names, self.config.get('allowed_nodes'), edition=tool_input.get('edition', 2))
                if not tool_input.get('code'):
                    return json.dumps(value, ensure_ascii=False)
            except (ValueError, KeyError, TypeError, OSError):
                return json.dumps({'success': False, 'executed': False, 'error': '현재 회원 턴에서 해당 계약/결과를 조회할 수 없습니다'}, ensure_ascii=False)
        # Model authoring uses the same language boundary as the owner. No paths,
        # actor claims or owner libraries are accepted from the tool payload.
        from ibl_edition import authoring_request
        from ibl_member_library import library
        request = authoring_request({k: v for k, v in tool_input.items()
                                     if k in {"code", "edition", "inputs", "declared_inputs", "check", "resume", "reuse", "files", "describe"}})
        if len(json.dumps(request, ensure_ascii=False).encode()) > 4 * 1024 * 1024:
            return json.dumps({"success": False, "error": "입력은 합계 4MB 이하여야 합니다"}, ensure_ascii=False)
        with library(self._libraries()):
            project = member_runtime.current().get("program_project") or self.project_path
            # 낱말이 낸 그림(그린 그림·수집한 사진)은 주인 턴과 같이 진짜 이미지 블록으로 간다.
            # 수확하지 않으면 base64 원문이 글로 모델에 들어간다.
            return _image_blocks(_execute_ibl_unified(request, str(project),
                agent_id=principal.current().key(), cancel_check=member_runtime.current()["cancel"].is_set))

    def _classify_request(self, user_message, execution_memory=""):
        """주인 턴과 같은 분류 기준을 쓴다(조회·소개·추천은 EXECUTE, 여러 단계·위험은 THINK).

        한 줄짜리 따로 쓴 지문은 종가 조회 하나도 THINK 로 올려 의식 호출 10초를 붙였다(2026-12-10, ep7463).
        회원 세션에는 세션 초기화·사실 통보 경로가 없으므로 THINK 가 아닌 답은 모두 EXECUTE 다.
        """
        from consciousness_agent import call_oneshot_provider, get_unconscious_prompt
        result = call_oneshot_provider(self._role_provider("classify"), user_message,
                                       system_prompt=get_unconscious_prompt(), role="classify")
        return "THINK" if str(result or "").strip().upper() == "THINK" else "EXECUTE"

    @staticmethod
    def _validate_member_framing(value):
        """회원 계획도 공통 실행기가 읽는 자료형을 지킨다. 잘못된 형은 모델이 정정한다."""
        if not isinstance(value, dict) or not isinstance(value.get('task_framing'), str):
            raise ValueError('task_framing 문자열을 포함한 JSON 객체가 필요합니다')
        for key in ('history_summary',):
            if value.get(key) is not None and not isinstance(value[key], str):
                raise ValueError(f'{key}는 문자열이어야 합니다')
        if value.get('criteria') is not None and not (isinstance(value['criteria'], list) and
                all(isinstance(x, dict) and isinstance(x.get('text'), str) for x in value['criteria'])):
            raise ValueError('criteria는 text 문자열을 갖는 객체 목록이어야 합니다')
        from consciousness_agent import project_framing, validate_framing_focus
        validate_framing_focus(project_framing(value))

    def _run_consciousness(self, user_message, history, execution_memory="", revision=None):
        from consciousness_agent import ConsciousnessAgent
        from ibl_access import build_planning_environment
        agent = ConsciousnessAgent.__new__(ConsciousnessAgent)
        agent._prompt_mtime = None
        from ibl_member_library import library
        with library(self._libraries()):
            planning = build_planning_environment(self.config.get("allowed_nodes"), expose_idioms=False)
        # 주인용 싱글턴의 프롬프트/사전을 회원과 공유하지 않는다.
        agent._provider = self._role_provider("consciousness")
        agent._prompt_path = None
        agent._prompt = ("회원의 원래 요청과 명시 정정을 읽고 task_framing 문자열로 정리한다. "
                         "JSON 객체로 답하며 필요한 history_summary, assumptions, criteria:[{text:문자열}], "
                         "capability_focus:{hint:문자열}만 덧붙인다. 생성된 해석은 사용자 요구를 대체하지 않는다. "
                         "방법·세부 계획·검산은 실행자가 맡는다. "
                         "independent_review는 기본 false이며 별도 목표–결과 비교가 필요할 때만 true다. "
                         "허브 하네스 변경은 허용되지 않는다.\n" + self._load_role() + "\n"
                         + planning)
        definitions = self.config.get("_member_sentences", "")
        if definitions:
            agent._prompt += "\n<member_definitions>\n" + definitions[:16000] + "\n</member_definitions>"
        agent._supervisor_prompt = agent._prompt
        return agent.process(user_message=user_message, history=history,
            associative_memory=execution_memory, world_pulse="", agent_name="회원도우미",
            agent_role=self._load_role(), agent_notes="", available_tools=self._get_available_tools(),
            revision=revision, validate_framing=self._validate_member_framing)

    def _associate(self, message, **kwargs):
        # 로컬 SQLite 회상은 세션 입구에서 받아 회원 문맥으로만 전달한다 — 주인 기억(1상)은 돌지 않고,
        # 회원 턴도 공통 흐름의 분류 뒤 제시 기록을 확정한다.
        from associative_recall import stub
        return stub(self.config.get("_member_memory", ""))(self, message, **kwargs)

    def select_local_memory(self, message, known=()):
        """회원 원문만 선별한다. 주인 기억을 검색하거나 허브 증류 큐에 적재하지 않는다.
        known = 이 회원에게 이미 보관된 기억의 본문. 같은 사실을 턴마다 다시 쌓지 않게 선별의 입력으로 준다."""
        from memory_evidence import durable_source_units, select_units
        from consciousness_agent import call_oneshot_provider
        from voice_message import user_evidence
        current, prior = user_evidence(message)
        # 이전 발화는 이번에 그 사실을 남겨 달라는 경우에만 후보가 된다.
        # 원문·번호는 로컬에서 보관하고 모델에는 선택에 필요한 정보만 보낸다.
        units = []
        for scope, speech in [("prior", text) for text in prior] + [("current", current)]:
            for unit in durable_source_units(speech):
                if unit["eligible"] and unit["attribution"] == "user_candidate":
                    units.append({"id": len(units) + 1, "scope": scope, "text": unit["text"]})
        if not units:
            return []
        # 2026-12-12: 앞 턴이 저장한 말을 다음 턴이 다시 골라 같은 사실이 여러 행으로 쌓였다. 저장 단계의 중복 검사는
        # 글자가 같은 문장만 걸러, 묶어 저장한 기억이나 메모로 정리된 기억과는 대조하지 못한다.
        known = [text for text in known if isinstance(text, str) and text.strip()]
        raw = call_oneshot_provider(self._role_provider("background"),
            json.dumps({"known": known, "units": units}, ensure_ascii=False),
            system_prompt='각 발화에서 다음 대화에도 보존할 사용자 자신의 사실·지속 선호·확정 결정을 선별한다. '
            'JSON {"request_ids":[], "source_ids":[]}로 답한다. 먼저 질문·지시만 하는 문장 번호를 request_ids에 넣는다. '
            'source_ids에는 나중에 그 질문에 답할 값이나 사실 자체를 담은 문장 번호만 넣는다. '
            'current가 이미 맡긴 사실의 조회만 요청하면 source_ids는 비운다. prior의 사실은 current가 그 사실을 '
            '보관해 달라고 할 때만 고른다. 날짜가 붙은 일회성 사실도 명시적으로 보관을 요청하면 고른다. '
            '질문·부탁과 같은 문장에 새 사실이 함께 있으면 사실의 출처가 될 수 있다. '
            'known은 이미 보관된 기억이다. 같은 대상의 같은 값을 말하는 문장은 표현이 달라도 source_ids에 넣지 않는다. '
            '값이 달라졌거나 known에 없는 내용을 담은 문장은 넣는다. '
            '인용·타인의 의견이나 추측은 제외한다. 각 목록은 번호 오름차순이며 겹칠 수 없다.', role="member_memory")
        try:
            decision = json.loads(raw or "{}")
            requests = select_units(decision.get("request_ids"), units)
            selected = select_units(decision.get("source_ids"), units)
            chosen = [u["text"] for u in selected if u not in requests]
        except (ValueError, TypeError, AttributeError):
            chosen = []
        # 무엇이 장기 기억으로 갔는지 허브 로그에서 보이게 한다(고른 것이 없으면 답 원문의 앞머리).
        print(f"[회원기억] 선별 {len(chosen)}/{len(units)}문장 (보관된 기억 {len(known)}건과 대조)"
              + ("" if chosen else f" — 답={str(raw or '')[:120]!r}"))
        return chosen
