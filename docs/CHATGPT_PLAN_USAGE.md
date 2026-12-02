# ChatGPT plan usage in Scribe

SCR-142 investigated OpenAI's published rules on 2026-11-23. SCR-147 is the
planned follow-up for optional ChatGPT sign-in. Scribe currently uses an
OpenAI API key for cloud processing. The findings below come from the
documentation and Scribe's code. Compatibility with a signed-in account still
needs a trial.

## What pays for a text request?

| How Scribe sends the request | What pays for it | What it means for Scribe |
| --- | --- | --- |
| API key | The key owner's API organization pays at the model's rates for input and output tokens. Cost varies with the model and amount of text. | This works today. A service can pay with its own key, or a local user can supply theirs. [API pricing](https://developers.openai.com/api/docs/pricing) |
| Sign in with ChatGPT | With the user's separate permission, eligible Responses requests use their included ChatGPT allowance. Within that allowance there is no separate API-platform charge. | A Plus subscriber at $20/month could run supported text stages without creating an API key. Plus grants no monthly dollar balance for an API organization. [ChatGPT Plus](https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus) · [Plan usage in apps](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites) |
| API key with a Pro credit grant | An eligible $100/month Pro subscriber can claim $100 in monthly API credits for an API organization they own. The first grant is prorated and unused credits expire at the end of the billing cycle. | The current Scribe can already use that organization's key for text requests. Normal API rates draw down its credit balance. Activating the grant is separate from giving Scribe permission to use the ChatGPT allowance. [API credit eligibility, activation and coverage](https://developers.openai.com/api/docs/guides/chatgpt-api-credits) |

On Plus, connected apps share a five-hour limit. Users can also set the
percentage of their weekly allowance available to Scribe in **Settings → Usage**.
At the applicable limit, processing stops by default. Using ChatGPT credits
beyond included usage requires a separate opt-in, available credits and a 100%
app limit. Automatic credit purchases have their own setting and can incur
additional charges. The number of recordings a subscription can cover and the
cost advantage over API billing depend on the workload.
[Shared Plus limits](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions#tracking-usage) · [Usage controls and credit purchases](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)

## Who can offer the integration?

| How Scribe is distributed | Access to the user's ChatGPT allowance |
| --- | --- |
| Open-source Scribe that people run locally | OpenAI documents a public registration flow. Each eligible user connects their own account and authorizes plan usage. |
| A private personal copy that the developer runs locally | OpenAI explicitly includes personal projects that run locally. Publishing the source on GitHub is optional for this case. |
| A closed-source product distributed to other people | OpenAI lists selected private apps. A developer needs approval to offer plan usage through this route. For a paid or remotely hosted product, OpenAI asks developers to apply before offering the integration. Ordinary API-key access remains an option. |

The documented flow registers the app for a user and workspace. The app sends
its name and a stable identifier for the local installation, and OpenAI issues
a client ID when the user authorizes it. The public docs describe no automatic
GitHub visibility check. A successful personal sign-in establishes access for
that registration only. OpenAI reserves the right to monitor usage and suspend
an integration. Each user authorizes their own work. Sign-in gives Scribe no
access to ChatGPT conversation history or memories.
[OpenAI Cookbook eligibility](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt) · [Application form](https://openai.com/form/sign-in-with-chatgpt-interest/) · [Registration](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [Sign in with ChatGPT terms](https://openai.com/policies/sign-in-with-chatgpt-terms/)

## Which parts of Scribe could use the plan?

| Stage | Effect of adding sign-in |
| --- | --- |
| WhisperX or MLX recognition and local speaker detection | Already run on the user's machine after setup and consume no OpenAI allowance. |
| Transcript reconciliation, recording summaries, local report headers and YouTube comment analysis | Candidates for subscription-backed text requests. If the account supports the required models and output formats, the default local-recognition workflow could produce its full HTML report without an API key. |
| GPT-Transcribe audio recognition | The subscription route excludes audio/video input and the transcription endpoint. The audio upload in `gpt-transcribe-online`, `gpt-transcribe+whisperx` and `all` still needs an API key. Later text stages could use the plan. |
| Fully offline mode | Already produces a local transcript without a sign-in or cloud processing. |

[Scribe modes](USAGE.md#transcription-modes) · [OpenAI preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

## Proposed scope and first check

Offer ChatGPT plan usage as an explicit choice alongside API-key billing.
Show which one pays for each cloud stage. When a plan limit interrupts work,
preserve completed stages and let the user resume. Switching to API-key billing
should require an explicit choice. Obtain express consent for background use
such as directory monitoring. [OpenAI usage controls](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites) · [Sign in with ChatGPT terms](https://openai.com/policies/sign-in-with-chatgpt-terms/)

The reference DevKit supplies a local Node.js SDK under a noncommercial license.
For Scribe's MIT-licensed Python CLI, the proposed starting point is OpenAI's
documented OAuth and HTTP flow, which includes a Python inference example.
Use protected local credential storage and discover models for the signed-in
account. Scribe currently sends a string input with `max_output_tokens` and reads
one JSON response. The plan flow requires array input, `store: false` and
`stream: true`, rejects `max_output_tokens`, and can report a limit error after
streaming starts. [DevKit and license](https://github.com/openai/sign-in-with-chatgpt-devkit#licence) · [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) · [Request restrictions](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

Start with a short, nonprivate test transcript on an eligible Plus account.
Record the model and reasoning effort offered to that account, whether Scribe's
strict reconciliation and summary schemas validate, and the usage returned at
completion. Longer recordings and comment processing still need checks for
input and output budgets, supported reasoning and service tiers, and recovery
from an interrupted stream. The trial should establish which stages can be
offered and what users should see when a setting or model is unavailable.
