# Kitool AI for Dify: privacy notice

This notice covers the `kitool-inc/kitool` model provider plugin. **Saving a model checks access and usage. Running a model sends the conversation supplied by Dify to Kitool and, for inference, to the model provider that handles the request.** Kitool, Inc. operates the gateway. Your Dify workspace and upstream model providers have separate data practices.

## What the plugin sends and receives

The plugin authenticates to `https://kitool.ai` over HTTPS with your Kitool API key in the `Authorization` header. It does not accept a replacement gateway URL or follow redirects for these calls.

| Operation | Data and purpose |
| --- | --- |
| Check model access (`GET /v1/models`) | Read the key's model IDs, aliases, capabilities and available routing groups. The plugin uses these to validate the selected model and present its controls in Dify. |
| Check usage (`GET /v1/usage`) | Read key status, quota and usage when validating credentials and, if a daily threshold is set, before generation. The plugin compares the threshold locally with the key's posted daily spend. Neither metadata request includes a chat prompt. |
| Generate a reply (`POST /v1/chat/completions`) | Send the selected model, generation options and messages. Depending on the app, these can include system instructions, conversation history, images or image URLs, tool definitions, tool calls and tool results. The plugin returns the response, tool calls and usage information to Dify. |

The plugin does not add the separate Dify user ID, the key or the spend threshold to the chat body. Information embedded in messages or tool results is part of the request. Keep secrets out of prompts, image links and tool output.

## Storage, logs and third parties

- **Plugin and Dify.** The plugin uses credentials and model metadata in memory. It does not maintain its own persistent store or analytics log of keys, prompts or responses. It maps gateway failures to error messages rather than returning raw error bodies. Dify manages saved credentials, application history and execution logs under your deployment's settings. Ask the workspace administrator about their retention and access controls.
- **Token counting.** If tokenizer files are not cached, the SDK may download them from `openaipublic.blob.core.windows.net` and cache them locally. This download does not include the Kitool key or conversation. The file host can receive ordinary network information such as the requesting IP address.
- **Kitool gateway.** For requests that are simply forwarded, complete normally and do not trigger risk controls, Kitool retains usage and billing records rather than request or response bodies. Records include timestamps, request identifiers, model names, token counts and costs, and may include IP address, latency, request path and client identifiers. They are kept as needed for billing, measurement, troubleshooting and disputes.
- **Exceptions.** Errors may require retaining diagnostic details and redacted request excerpts while resolving a fault. For requests flagged by risk controls, Kitool may keep relevant content as evidence for 30 days from recording. Legal obligations, open disputes or security investigations can require longer retention.
- **Model providers.** Kitool routes inference content to the provider serving the selected model. That provider may process or retain inputs and outputs independently, including in another jurisdiction. Check the applicable provider terms before submitting sensitive information. Do not use this service to process restricted data about minors.

## Questions and requests

See the [Kitool Privacy Policy](https://kitool.ai/privacy?text=en) and [Model Terms](https://kitool.ai/model-terms?text=en) for the full service rules. To ask about data access, correction, deletion or processing locations, contact [support@kitool.ai](mailto:support@kitool.ai). Identify the product and account, but do not send passwords, full API keys or private conversations. For data held by Dify, contact your workspace administrator.
