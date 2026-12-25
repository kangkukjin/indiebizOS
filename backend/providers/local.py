"""이 컴퓨터에서 도는 OpenAI 호환 서버(llama.cpp 등). 스트리밍·도구 루프는 OpenAI 경로를 공유한다.

어떤 모델이 있는지와 켜는 방법은 local_models(data/local_models.json)가 갖는다.
"""
import local_models

from .openai import OpenAIProvider


class LocalProvider(OpenAIProvider):
    """등록된 로컬 모델. 서버는 첫 요청 직전에 확인하고 꺼져 있으면 켠다."""

    CONTEXT_PROVIDER = "local"
    DEFAULT_MAX_TOKENS = 8192   # 추론과 답변이 함께 쓴다. 창이 작아 크게 잡지 않는다.
    preserve_reasoning_content = True

    def init_client(self) -> bool:
        # 여기서 서버를 켜지 않는다: 초기화는 설정 변경·러너 기동 때도 불린다.
        import openai
        try:
            self._entry = local_models.find(self.model)
        except local_models.LocalModelError as exc:
            print(f"[Local] {self.agent_name}: {exc}")
            return False
        self._client = openai.OpenAI(api_key="local", base_url=self._entry["base_url"])
        self.context_window_tokens = self._entry.get("context_window_tokens")
        return True

    def _openai_compaction_ack(self):
        return None     # 합성 ACK에는 모델이 만든 추론 이력이 없다.

    def _thinking_off_params(self):
        return {"chat_template_kwargs": {"enable_thinking": False}}

    def _create_stream_with_retry(self, create_params):
        local_models.ensure_running(self._entry)
        self.context_window_tokens = local_models.context_window(self._entry) or self.context_window_tokens
        return super()._create_stream_with_retry(create_params)
