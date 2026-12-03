# Usage and spending

Winston counts what every call to his brain and his hearing used, his own servers and hosted ones
alike, and what each hosted call cost. Status shows this month on its Spending card, `winston usage`
prints it, and a monthly budget warns before the money runs away.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/status-spending-dark.png">
  <img src="images/status-spending-light.png" alt="The Spending card on Status: 53 cents this month of a 60 cent budget, the bar in the warning colour, a row per model with its calls, tokens or minutes heard and cost, who asked, and the monthly budget" width="720">
</picture>

## What is counted

Each call is one line in `logs/usage.jsonl`, written by whichever process made it. A line holds
counts only, never what was said.

| Slot | Calls | Counted |
| --- | --- | --- |
| Brain | Spoken and typed replies, warm-ups, the diary, extensions' background asks, translating his set lines, the Brain page's Check | Tokens in (cached and cache-written among them) and out |
| Hearing | Each utterance sent to a transcription server (hosted, or Qwen3-ASR on your own) | Seconds heard |

Each call is listed under who asked: a way to talk (room boxes, the Talk page, Discord, Home
Assistant Assist), the diary, or an extension by its id.

Hearing that runs inside Winston (Parakeet) is not a call and is not counted. The hosted voice is not
counted yet: see [known issues](known-issues.md).

## What it cost

| Where the call went | Cost | Shown as |
| --- | --- | --- |
| OpenRouter, or any provider that puts `cost` in the reply's usage | What the provider billed, in US dollars | $0.47 |
| Claude's own API (Anthropic) | Its tokens at Claude's listed prices, cache reads and writes at their own; Claude sends no cost | ≈$0.47 |
| A server here or on your network (loopback, a private address, a name with no dot or under `.local`, `.lan`, `.home.arpa`) | Nothing | Free |
| Any other provider that sends no cost | Unknown, never counted as free | Not reported, and a line says the total is short |

Claude's prices are read once a day from OpenRouter's public model list, which carries Anthropic's own
prices. Days and months are your computer's.

## The provider's own count

Where a hosted slot's provider keeps a count for its key (OpenRouter's `GET /key`), the card adds it:
this month and today, and what is left of the key's limit. It counts in UTC days and covers everything
that uses the key, Winston or not, the hosted voice included. It is read at most every five minutes.

## The budget

**Monthly budget** on the Spending card (`spending.monthly_budget`, US dollars, 0 for none). Once the
month passes 80% of it, Needs you says so, the bar turns the warning colour and Status is marked in the
sidebar. It stops nothing. For a hard stop, set a limit on the key at the provider: Winston then reports
its refusal as Out of credit ([status and errors](running.md#status-and-errors)).

## From the command line

```
uv run winston usage
```

Prints today and the month against the budget, a line per model with its calls, use and cost, who
asked, and each provider's own count. The API is `GET /api/usage`.
