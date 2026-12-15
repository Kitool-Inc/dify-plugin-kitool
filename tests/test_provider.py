"""通过 Dify SDK 的公开入口测试插件；只替换 HTTP 传输层，不使用真实密钥。"""

import json
import unittest
from unittest.mock import patch

from dify_plugin import DifyPluginEnv
from dify_plugin.core.plugin_registration import PluginRegistration
from dify_plugin.entities.model import ModelFeature, ModelPropertyKey, ModelType
from dify_plugin.entities.model.message import (
    ImagePromptMessageContent,
    PromptMessageTool,
    UserPromptMessage,
)
from dify_plugin.errors.model import (
    CredentialsValidateFailedError,
    InvokeAuthorizationError,
    InvokeBadRequestError,
    InvokeConnectionError,
    InvokeRateLimitError,
    InvokeServerUnavailableError,
)
from requests import Response, Session, Timeout

MODEL = "team/chat"
USAGE = {"prompt_tokens": 6, "completion_tokens": 2}
KEY = "fake-local-test-key"


def reply(data, status=200):
    """构造真实 Response 对象，覆盖 JSON 及 SSE 解码而不访问网络。"""
    response = Response()
    response.status_code = status
    stream = isinstance(data, str)
    response.headers["Content-Type"] = (
        "text/event-stream" if stream else "application/json"
    )
    response._content = (data if stream else json.dumps(data)).encode()
    response._content_consumed = True
    return response


class KitoolPluginTests(unittest.TestCase):
    """以实际清单加载供应商，验证中转、预算和模型适配的边界。"""

    @classmethod
    def setUpClass(cls):
        """用真实 SDK 检查包内入口、供应商配置及资源。"""
        cls.registry = PluginRegistration(DifyPluginEnv())

    def setUp(self):
        """每个测试使用独立的模型实例和可核对的请求队列。"""
        self.model = self.registry.get_model_instance("kitool", ModelType.LLM)
        self.credentials = {"api_key": KEY}
        self.catalog = {
            "data": [
                {
                    "id": MODEL,
                    "contextWindow": 32000,
                    "maxOutputTokens": 2048,
                    "temperature": False,
                    "toolCall": True,
                    "streamUsage": True,
                    "inputModalities": ["text", "image"],
                    "outputModalities": ["text"],
                    "reasoningEfforts": [
                        {"value": "low"},
                        {"value": "high"},
                        {"value": "ultra"},
                    ],
                    "aggregate_groups": [
                        {"id": 9, "name": "private-group"},
                        {"id": 12},
                    ],
                }
            ]
        }
        self.usage = {
            "isValid": True,
            "usage": {"today": {"actual_cost": 0.3, "cost": 4}},
        }
        self.queue = []
        self.sent = []
        transport = patch.object(Session, "send", autospec=True, side_effect=self.send)
        transport.start()
        self.addCleanup(transport.stop)

    def send(self, session, request, **options):
        """确保所有请求只到 Kitool，带超时和密钥，绝不跟随重定向。"""
        self.assertFalse(options["allow_redirects"])
        self.assertTrue(all(options["timeout"]))
        self.assertEqual(
            request.headers["Authorization"], "Bearer " + self.credentials["api_key"]
        )
        self.assertTrue(request.url.startswith("https://kitool.ai/v1/"))
        self.sent.append(
            (
                request.method,
                request.url.split("/v1/")[1],
                json.loads(request.body) if request.body else None,
            )
        )
        result = self.queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def chat(self, **kwargs):
        """消费 SDK 生成器，确保流尾的统计与延迟错误都被验证。"""
        messages = kwargs.pop("messages", [UserPromptMessage(content="你好")])
        return list(self.model.invoke(MODEL, self.credentials, messages, **kwargs))

    def test_validation_only_reads_key_metadata(self):
        """保存模型只读用量与授权目录，不发送测试提示词。"""
        self.queue = [reply(self.usage), reply(self.catalog)]
        self.model.validate_credentials(MODEL, self.credentials)
        self.assertEqual(self.sent, [("GET", "usage", None), ("GET", "models", None)])

    def test_wrong_model_and_invalid_credentials(self):
        """拒绝目录外模型、非聊天模型和过期凭证，不能对其扣费。"""
        for item in (
            {"id": "other"},
            {"id": MODEL, "outputModalities": ["image"]},
            {"id": MODEL, "modelType": "embedding"},
        ):
            self.queue = [reply(self.usage), reply({"data": [item]})]
            with self.assertRaises(CredentialsValidateFailedError):
                self.model.validate_credentials(MODEL, self.credentials)
        self.queue = [reply({"isValid": True, "status": "expired"})]
        with self.assertRaises(CredentialsValidateFailedError):
            self.registry.get_model_provider_instance(
                "kitool"
            ).validate_provider_credentials(self.credentials)
        self.assertTrue(all(method == "GET" for method, _, _ in self.sent))

    def test_quota_limits_and_unlimited_subscription(self):
        """总额度或窗口额度耗尽时拒绝；无限订阅不阻塞正常使用。"""
        for limits in ({"remaining": 0}, {"rate_limits": [{"remaining": 0}]}):
            self.queue = [
                reply(
                    {
                        "isValid": True,
                        "mode": "quota_limited",
                        "status": "active",
                        **limits,
                    }
                )
            ]
            with self.assertRaises(CredentialsValidateFailedError):
                self.model.validate_credentials(MODEL, self.credentials)
        self.queue = [
            reply({"isValid": True, "mode": "unrestricted", "remaining": -1}),
            reply(self.catalog),
        ]
        self.model.validate_credentials(MODEL, self.credentials)

    def test_schema_is_key_specific(self):
        """模型能力只来自当前密钥，目录不能跨密钥复用或泄露组名。"""
        self.queue = [reply(self.catalog), reply({"data": [{"id": MODEL}]})]
        schema = self.model.get_model_schema(MODEL, self.credentials)
        self.assertEqual(schema.model_properties[ModelPropertyKey.CONTEXT_SIZE], 32000)
        self.assertIn(ModelFeature.VISION, schema.features)
        self.assertIn(ModelFeature.MULTI_TOOL_CALL, schema.features)
        self.assertIn("2 个分组", schema.label.zh_hans)
        self.assertNotIn("private-group", schema.model_dump_json())
        rules = {rule.name: rule for rule in schema.parameter_rules}
        self.assertEqual(rules["max_tokens"].max, 2048)
        self.assertEqual(rules["reasoning_effort"].options, ["low", "high"])
        self.assertNotIn("temperature", rules)
        self.credentials["api_key"] = "another-fake-key"
        other = self.model.get_model_schema(MODEL, self.credentials)
        self.assertEqual(other.features, [])
        self.assertEqual(len(self.sent), 2)

    def test_nonstream_vision_and_reasoning(self):
        """图文、推理档位和终止词可透传，Dify 用户 ID 及非授权配置不外发。"""
        self.credentials.update(
            daily_budget_usd="1",
            endpoint_url="https://example.invalid",
            extra_headers={"x-test": "private"},
        )
        self.queue = [
            reply(self.catalog),
            reply(self.usage),
            reply(
                {
                    "model": MODEL,
                    "choices": [{"message": {"content": "回答"}}],
                    "usage": USAGE,
                }
            ),
        ]
        message = UserPromptMessage(
            content=[
                ImagePromptMessageContent(
                    format="png", mime_type="image/png", base64_data="AAAA"
                )
            ]
        )
        chunks = self.chat(
            stream=False,
            messages=[message],
            user="dify-user",
            stop=["END"],
            model_parameters={
                "reasoning_effort": "high",
                "temperature": 1,
                "max_tokens": 16,
                "model": "wrong",
            },
        )
        self.assertEqual(chunks[0].delta.message.content, "回答")
        self.assertEqual(chunks[0].delta.usage.total_tokens, 8)
        self.assertEqual(len(self.sent), 3)
        method, path, body = self.sent[-1]
        self.assertEqual((method, path), ("POST", "chat/completions"))
        self.assertEqual(body["model"], MODEL)
        self.assertEqual(body["reasoning_effort"], "high")
        self.assertEqual(body["stop"], ["END"])
        self.assertEqual(
            body["messages"][0]["content"][0]["image_url"]["url"],
            "data:image/png;base64,AAAA",
        )
        self.assertTrue(
            {
                "user",
                "temperature",
                "api_key",
                "daily_budget_usd",
                "stream_options",
            }.isdisjoint(body)
        )

    def test_stream_tool_call_and_usage(self):
        """流中工具参数分片要拼接一次，并保留结尾独立的真实用量事件。"""
        tool = PromptMessageTool(
            name="lookup", description="test", parameters={"type": "object"}
        )
        first = {
            "index": 0,
            "id": "call_id",
            "type": "function",
            "function": {"name": "lookup", "arguments": '{"n":'},
        }
        last = {"index": 0, "function": {"arguments": "1}"}}
        events = [
            {"choices": [{"delta": {"content": "查询"}}]},
            {"choices": [{"delta": {"tool_calls": [first]}}]},
            {
                "choices": [
                    {"delta": {"tool_calls": [last]}, "finish_reason": "tool_calls"}
                ]
            },
            {"choices": [], "usage": USAGE},
        ]
        sse = (
            "".join(
                f"data: {json.dumps(e, ensure_ascii=False)}\r\n\r\n" for e in events
            )
            + "data: [DONE]\n\n"
        )
        self.queue = [reply(self.catalog), reply(sse)]
        chunks = self.chat(tools=[tool])
        self.assertEqual(chunks[0].delta.message.content, "查询")
        final = chunks[-1].delta
        self.assertEqual(final.usage.total_tokens, 8)
        self.assertEqual(final.finish_reason, "tool_calls")
        self.assertEqual(len(final.message.tool_calls), 1)
        self.assertEqual(final.message.tool_calls[0].function.arguments, '{"n":1}')
        self.assertEqual(self.sent[-1][2]["tools"][0]["function"]["name"], "lookup")
        self.assertEqual(self.sent[-1][2]["stream_options"], {"include_usage": True})
        self.assertEqual(len(self.sent), 2)

    def test_daily_limit_and_missing_usage_stop_before_chat(self):
        """等于阈值、用量丢失或非数值时都必须在生成前停止。"""
        self.credentials["daily_budget_usd"] = "0.30"
        self.queue = [
            reply(self.catalog),
            reply(self.usage),
            reply({"isValid": True}),
            reply({"isValid": True, "usage": {"today": {"actual_cost": "NaN"}}}),
        ]
        with self.assertRaises(InvokeRateLimitError):
            self.chat()
        for _ in range(2):
            with self.assertRaises(InvokeServerUnavailableError):
                self.chat()
        self.assertTrue(all(method == "GET" for method, _, _ in self.sent))

    def test_bad_limits_and_bad_parameters_stop_before_chat(self):
        """拒绝无效阈值、超出模型容量的参数和不受支持的推理档位。"""
        self.queue = [reply(self.catalog)]
        for value in ("0", "-1", "bad", "NaN", "Infinity"):
            self.credentials["daily_budget_usd"] = value
            with self.assertRaises(InvokeBadRequestError):
                self.chat()
        self.credentials.pop("daily_budget_usd")
        for params in ({"max_tokens": 2049}, {"reasoning_effort": "ultra"}):
            with self.assertRaises(ValueError):
                self.chat(model_parameters=params)
        self.assertEqual(len(self.sent), 1)

    def test_error_sanitization_and_no_replay(self):
        """网关正文、异常与流内错误不泄漏敏感信息，生成请求也不重试。"""
        self.queue = [reply(self.catalog)]
        for response, expected in (
            (reply({"error": KEY}, 401), InvokeAuthorizationError),
            (reply({"error": KEY}, 307), InvokeBadRequestError),
            (reply({"error": KEY}, 429), InvokeRateLimitError),
            (reply({"error": KEY}, 503), InvokeServerUnavailableError),
            (Timeout(KEY), InvokeConnectionError),
            (reply('data: {"error":"' + KEY + '"}\n\n'), InvokeServerUnavailableError),
        ):
            self.queue.append(response)
            count = len(self.sent)
            with self.assertRaises(expected) as exc:
                self.chat()
            self.assertNotIn(KEY, str(exc.exception))
            self.assertEqual(
                sum(method == "POST" for method, _, _ in self.sent[count:]), 1
            )
