# REFERENCE — AI model catalog (snapshot)

Snapshot of `artificemachine/ai-model-catalog` (`model-catalog.json`, schema 1), verified 2026-12-03. Prices in USD per million tokens, list price; DeepSeek at peak rates. Blended = (3 × input + output) / 4.

- Machine copy next to this file: `docs/reference/model-catalog.json` (schema `model-catalog.schema.json`).
- The source of truth stays the private repo, refreshed daily by the scheduled task; this copy is refreshed by hand (copy the two files, re-render this table).
- Use: `uv run shux models sync --from-catalog docs/reference/model-catalog.json` (dry run; `--apply` writes the bindings with a backup).
- Tier map used by the sync: bulk → fast, default → mid, escalate-1 → flagship, escalate-2 and final-review → frontier.

| Provider | Tier | Model | API id | In $/M | Out $/M | Blended | Open weights | Status |
|---|---|---|---|---|---|---|---|---|
| Alibaba | frontier | Qwen4-Max | `qwen4-max` | 1.5 | 4.5 | 2.25 | no | active |
| Alibaba | flagship | Qwen3.8-Max | `qwen3.8-max` | 2 | 6 | 3 | yes | active |
| Alibaba | mid | Qwen3.7-Plus | `qwen3.7-plus` | 0.4 | 1.6 | 0.7 | no | active |
| Alibaba | fast | Qwen3.8-Flash | `qwen3.8-flash` | 0.15 | 0.47 | 0.23 | no | active |
| Alibaba | local | Qwen3.8-27B | `qwen3.8-27b` | — | — | — | yes | active |
| Amazon | flagship | Amazon Nova Premier | `amazon.nova-premier-v1:0` | 2.5 | 12.5 | 5 | no | active |
| Amazon | mid | Amazon Nova 2 Pro | `—` | 1.25 | 10 | 3.438 | no | active |
| Amazon | fast | Amazon Nova 2 Lite | `amazon.nova-2-lite-v1:0` | 0.3 | 2.5 | 0.85 | no | active |
| Amazon | fast | Amazon Nova Micro | `amazon.nova-micro-v1:0` | 0.035 | 0.14 | 0.061 | no | active |
| Anthropic | frontier | Claude Fable 5.2 | `claude-fable-5-2` | 8 | 40 | 16 | no | active |
| Anthropic | flagship | Claude Opus 5.5 | `claude-opus-5-5` | 4 | 20 | 8 | no | active |
| Anthropic | mid | Claude Sonnet 5.5 | `claude-sonnet-5-5` | 2 | 10 | 4 | no | active |
| Anthropic | fast | Claude Haiku 5.5 | `claude-haiku-5-5` | 0.1 | 0.5 | 0.2 | no | active |
| DeepSeek | flagship | DeepSeek V4 Pro | `deepseek-v4-pro` | 1.32 | 3.96 | 1.98 | yes | active |
| DeepSeek | fast | DeepSeek V4.1 Flash | `deepseek-flash` | 0.3 | 1.2 | 0.525 | yes | active |
| Google | frontier | Gemini 4 Argon | `gemini-4-argon` | 4 | 20 | 8 | no | active |
| Google | flagship | Gemini 3.1 Pro | `gemini-3.1-pro-preview` | 2 | 12 | 4.5 | no | active |
| Google | mid | Gemini 3.8 Flash | `gemini-3.8-flash` | 1.5 | 7.5 | 3 | no | active |
| Google | fast | Gemini 3.1 Flash-Lite | `gemini-3.1-flash-lite` | 0.25 | 1.5 | 0.562 | no | active |
| Microsoft | mid | MAI-Thinking-1 | `—` | 0.15 | 0.6 | 0.262 | no | active |
| Mistral | frontier | Mistral Large 4 | `mistral-large-4` | 1.36 | 4.18 | 2.065 | no | active |
| Mistral | flagship | Mistral Medium 3.5 | `mistral-medium-3-5` | 1.5 | 7.5 | 3 | yes | active |
| Mistral | mid | Mistral Small 4 | `mistral-small-2603` | 0.15 | 0.6 | 0.262 | yes | active |
| Mistral | fast | Ministral 3 8B | `ministral-8b-2512` | 0.15 | 0.15 | 0.15 | yes | active |
| Mistral | local | Ministral 3 / Small 4 | `—` | — | — | — | yes | active |
| Moonshot | flagship | Kimi K3.1 Pro | `kimi-k3.1-pro` | 2 | 10 | 4 | yes | active |
| OpenAI | frontier | GPT-6.2 Astra | `gpt-6.2-astra` | 8 | 40 | 16 | no | active |
| OpenAI | flagship | GPT-6.2 Sol | `gpt-6.2-sol` | 2 | 10 | 4 | no | active |
| OpenAI | mid | GPT-6.1 Terra | `gpt-6.1-terra` | 1 | 5 | 2 | no | active |
| OpenAI | fast | GPT-6 Luna | `gpt-6-luna` | 0.1 | 0.5 | 0.2 | no | active |
| OpenAI | local | gpt-oss-120b / 20b | `gpt-oss-120b` | — | — | — | yes | active |
| Z.ai | flagship | GLM 5.3 | `glm-5.3` | 1.4 | 4.4 | 2.15 | yes | active |
| Z.ai | fast | GLM 5.3 Flash | `glm-5.3-flash` | — | — | — | no | active |
| xAI | frontier | Grok 4.7 | `grok-4.7` | 2 | 6 | 3 | no | active |
| xAI | fast | Grok 4.3 | `grok-4.3` | 1.25 | 2.5 | 1.562 | no | active |
