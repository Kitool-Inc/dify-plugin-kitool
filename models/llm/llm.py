"""按 Kitool 实际授权目录适配 Dify 对话模型。"""

from collections.abc import Generator, Mapping
from hashlib import sha256

import dify_plugin
from dify_plugin.entities import I18nObject
from dify_plugin.entities.model import (
    AIModelEntity,
    FetchFrom,
    ModelFeature,
    ModelPropertyKey,
    ModelType,
    ParameterRule,
    ParameterType,
)
from dify_plugin.entities.model.llm import LLMResultChunk
from dify_plugin.entities.model.message import (
    PromptMessage,
    PromptMessageContentType,
    PromptMessageFunction,
    PromptMessageTool,
)
from dify_plugin.errors.model import (
    InvokeBadRequestError,
    InvokeError,
    InvokeServerUnavailableError,
)

from provider import gateway


def _positive(value: object, fallback: int) -> int:
    """容量字段未声明或不合法时采用保守值，避免把布尔值当作整数。"""
    return value if type(value) is int and value > 0 else fallback


def model_schema(model: str, entry: dict) -> AIModelEntity:
    """把当前密钥的上下文、模态、工具和推理档位映射为 Dify 动态参数。"""
    context = _positive(
        entry.get("contextWindow"), _positive(entry.get("maxInputTokens"), 8192)
    )
    output = min(context, _positive(entry.get("maxOutputTokens"), 4096))
    rules = [
        ParameterRule(
            name="max_tokens",
            type=ParameterType.INT,
            label=I18nObject(en_us="Max output tokens", zh_hans="最大输出 Token 数"),
            min=1,
            max=output,
            default=min(4096, output),
        )
    ]
    # 旧模型不一定返回采样能力；允许用户选填，但不主动注入采样默认值。
    for name, field, title, zh, maximum in (
        ("temperature", "temperature", "Temperature", "温度", 2),
        ("top_p", "topP", "Top P", "核采样", 1),
    ):
        if entry.get(field) is not False:
            rules.append(
                ParameterRule(
                    name=name,
                    label=I18nObject(en_us=title, zh_hans=zh),
                    type=ParameterType.FLOAT,
                    min=0,
                    max=maximum,
                )
            )
    # 只公布服务端确认可传的档位，不按模型名称猜测，也不发送桌面端的本地档位。
    efforts = entry.get("reasoningEfforts")
    if isinstance(efforts, list) and entry.get("supportsReasoningEffort") is not False:
        options = [
            item["value"]
            for item in efforts
            if isinstance(item, dict)
            and item.get("value")
            in ("minimal", "low", "medium", "high", "xhigh", "max")
        ]
        if options:
            rules.append(
                ParameterRule(
                    name="reasoning_effort",
                    type=ParameterType.STRING,
                    options=options,
                    label=I18nObject(en_us="Reasoning effort", zh_hans="推理强度"),
                )
            )
    features = []
    if entry.get("toolCall") is True:
        features.extend([ModelFeature.MULTI_TOOL_CALL, ModelFeature.STREAM_TOOL_CALL])
    if "image" in (entry.get("inputModalities") or []):
        features.append(ModelFeature.VISION)
    # 在模型标签中提示可选分组数，不把内部组名、ID 或用量写入模型消息。
    groups = entry.get("aggregate_groups")
    routes = len(groups) if isinstance(groups, list) else 0
    label = I18nObject(en_us=model)
    if routes > 1:
        label = I18nObject(
            en_us=f"{model} · {routes} groups", zh_hans=f"{model} · {routes} 个分组"
        )
    return AIModelEntity(
        model=model,
        label=label,
        model_type=ModelType.LLM,
        fetch_from=FetchFrom.CUSTOMIZABLE_MODEL,
        features=features,
        parameter_rules=rules,
        model_properties={
            ModelPropertyKey.MODE: "chat",
            ModelPropertyKey.CONTEXT_SIZE: context,
        },
    )


class KitoolLLM(dify_plugin.OAICompatLargeLanguageModel):
    """复用 SDK 消息、工具调用、流事件与用量解析，固定使用 Kitool 的中转服务。"""

    def validate_credentials(self, model: str, credentials: dict) -> None:
        """验证精确模型 ID，包括当前密钥专属别名。"""
        gateway.validate(credentials, model)

    def _entry(self, model: str, credentials: Mapping) -> dict:
        """SDK 每个请求创建模型实例；同次参数校验、调用、计量仅查一次目录。"""
        key = gateway.api_key(credentials)
        identity = (sha256(key.encode()).digest(), model)
        if getattr(self, "_identity", None) != identity:
            entry = gateway.chat_models(key).get(model)
            if not entry:
                raise InvokeBadRequestError(
                    "This chat model is not available to your Kitool key."
                )
            self._selected, self._identity = entry, identity
        return self._selected

    def get_customizable_model_schema(
        self, model: str, credentials: Mapping
    ) -> AIModelEntity:
        """生成对应密钥和模型独有的参数表，不维护全站固定模型名单。"""
        return model_schema(model, self._entry(model, credentials))

    def _invoke(
        self,
        model: str,
        credentials: dict,
        prompt_messages: list[PromptMessage],
        model_parameters: dict,
        tools: list[PromptMessageTool] | None = None,
        stop: list[str] | None = None,
        stream: bool = True,
        user: str | None = None,
    ) -> Generator[LLMResultChunk, None, None]:
        """在发送提示词前检查能力与预算；只调用一次，由 Kitool 负责分组路由。"""
        entry = self._entry(model, credentials)
        if tools and entry.get("toolCall") is False:
            raise InvokeBadRequestError("This Kitool model cannot call tools.")
        for message in prompt_messages:
            if not isinstance(message.content, list):
                continue
            for part in message.content:
                if part.type == PromptMessageContentType.TEXT:
                    continue
                if part.type != PromptMessageContentType.IMAGE or "image" not in (
                    entry.get("inputModalities") or []
                ):
                    raise InvokeBadRequestError(
                        "Unsupported input type for this Kitool model."
                    )

        key = gateway.api_key(credentials)
        budget = gateway.daily_budget(credentials)
        if budget is not None:
            gateway.check_usage(key, budget)

        # 只保留 SDK 解析所需的协议配置。不要转发 Dify 用户标识、任意头或地址覆盖项。
        config = {"mode": "chat", "function_calling_type": "tool_call", "api_key": key}
        payload = {
            **model_parameters,
            "model": model,
            "messages": [
                self._convert_prompt_message_to_dict(m, config) for m in prompt_messages
            ],
            "stream": stream,
        }
        if stream and entry.get("streamUsage") is True:
            payload["stream_options"] = {"include_usage": True}
        if tools:
            payload["tools"] = [
                PromptMessageFunction(function=t).model_dump() for t in tools
            ]
        if stop:
            payload["stop"] = stop

        with gateway.request(key, "chat/completions", payload=payload) as response:
            try:
                if stream:
                    yield from self._handle_generate_stream_response(
                        model, config, response, prompt_messages, tools
                    )
                else:
                    result = self._handle_generate_response(
                        model, config, response, prompt_messages, tools
                    )
                    yield result.to_llm_result_chunk()
            except (
                InvokeError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
            ):
                # 包括 SSE 内嵌错误、截断流、损坏的响应；绝不透传网关原始错误或重放请求。
                raise InvokeServerUnavailableError(
                    "Invalid or interrupted Kitool response."
                ) from None
