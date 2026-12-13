# Model and token usage report

## Scored run

- Input requests processed: 500
- External model providers used by the executable: none
- External model names used by the executable: none
- External model/API calls: 0
- Input tokens for the executable run: 0
- Output tokens for the executable run: 0
- Total model tokens: 0
- Average model tokens per request: 0
- Estimated model API cost for the executable run: USD 0.00
- Estimated model API cost per request: USD 0.00

The submitted planner is a deterministic Python/pandas program. It does not call an LLM, embedding service, vision API, or other metered model endpoint. The reported zeroes therefore describe the program's scored run, not the broader ChatGPT product interaction used to assist with development.

## Development-session limitation

The code was developed in a ChatGPT conversation using GPT-6. This environment does not expose a complete per-session token ledger or a billable API usage record for that hosted conversation. Accordingly, exact development-session input/output token counts and attributable cost are **not available** and are not estimated or fabricated here. The development session is also not counted as a programmatic model call made by the planner.

## Reproducibility

For a fixed release dataset and compatible Python/pandas versions, the planner is deterministic. No stochastic model sampling or external API dependency affects the scored output.
