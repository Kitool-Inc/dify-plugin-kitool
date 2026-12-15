from dify_plugin import ModelProvider

from provider.gateway import validate


class KitoolProvider(ModelProvider):
    """注册 Kitool 中转模型供应商。"""

    def validate_provider_credentials(self, credentials: dict) -> None:
        """校验密钥是否有效且至少能访问一个对话模型。"""
        validate(credentials)
