# Kitool AI for Dify

[Simplified Chinese](readme/README_zh_Hans.md) · [Source code](https://github.com/Kitool-Inc/dify-plugin-kitool) · [Privacy](PRIVACY.md)

Use [Kitool](https://kitool.ai/) chat models in Dify apps and workflows. Add a model by its ID or alias. The plugin reads the catalog for your key to determine context and output limits, image input, tool calling and reasoning options. You can also pause generation when the key's daily spend reaches a threshold.

## Setup

1. Create a dedicated [Kitool API key](https://kitool.ai/keys) and choose a chat model it can access. For an aggregate key, set the group order in Kitool. The gateway handles routing.
2. In a Dify workspace that permits local packages, open **Integrations** and install the `.difypkg` from [GitHub Releases](https://github.com/Kitool-Inc/dify-plugin-kitool/releases) using **Local Package File**. Skip this step if Kitool AI is already installed.
3. In **Integrations → Model Provider**, open **Kitool AI → Add Model**. Enter the following and save:

| Field | What to enter |
| --- | --- |
| Kitool model ID | An exact chat model ID or alias from `GET /v1/models` for this key (`data[].id`). |
| Kitool API key | The standard or aggregate key itself, without the `Bearer` prefix. |
| Pause at daily spend per key (USD) | Optional. Enter a positive amount such as `5`, or leave blank to disable the check. |

Saving checks key status, usage and model access without sending a test prompt. Repeat **Add Model** for each model you need. Saving a key does not import the entire catalog.

## Usage

Select the saved model in a workflow's **LLM** node. Try `What time does the library close? Hours: 9 AM to 6 PM.` Run the node and check that the answer says 6 PM. Both streaming and non-streaming responses are supported.

Kitool bills model usage according to your plan. The plugin can read usage but cannot change your billing settings.

**Daily spend example:** With a threshold of `5`, the plugin pauses before sending the next prompt if Kitool reports at least USD 5 spent today or cannot confirm the amount. This includes other apps and groups using the same key. The threshold applies to this configuration, not to other clients. It is not a hard cap: concurrent requests, delayed billing or one large response can exceed it.

## Connection and troubleshooting

- Allow outbound HTTPS to `kitool.ai` for `/v1/models`, `/v1/usage` and `/v1/chat/completions`. No custom base URL is needed.
- On a cold cache, the SDK may download tokenizer files from `openaipublic.blob.core.windows.net`. Token counting runs locally.
- **Model unavailable?** Check the exact ID, key permissions and remaining quota. **Missing reasoning or vision controls?** Check the capabilities reported for that model and key.

Kitool forwards inference content to the selected model provider. Review the [privacy notice](PRIVACY.md) before sending data. For help, email [support@kitool.ai](mailto:support@kitool.ai) with the plugin version and a redacted error, never your key.
